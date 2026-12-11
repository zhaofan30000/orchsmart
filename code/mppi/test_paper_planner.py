import unittest

import numpy as np

from paper_planner import HORIZON, plan, stage_reward


class Predictor:
    max_training_variance = 1.0

    def __init__(self, predict):
        self.function = predict
        self.calls = []

    def predict(self, features):
        self.calls.append(features.copy())
        return self.function(features)


def run(model, **options):
    inputs = dict(weather=np.zeros((HORIZON, 5)), moisture=50.0, action_history=[0.04, 0.03, 0.02, 0.01],
                  field_capacity=60, mad=40, previous_et=0.015, max_action=0.07, rng=1729)
    inputs.update(options)
    return plan(model, **inputs)


class PlannerTests(unittest.TestCase):
    def test_reward_at_both_bounds_and_either_side_by_day_and_night(self):
        moisture = np.array([62, 60, 50, 40, 38])
        water = 0.05
        np.testing.assert_allclose(stage_reward(moisture, water, 0.03, 60, 40), [-22, -2, -2, -2, -18])
        np.testing.assert_allclose(stage_reward(moisture, water, 0.0, 60, 40), [-20.25, -.25, -.25, -.25, -16.25])

    def test_only_first_step_is_gated_and_both_score_terms_are_discounted(self):
        weather = np.zeros((HORIZON, 5))
        weather[:, 1] = np.arange(HORIZON)
        weather[1, 0] = 0.02
        paths = np.zeros((3, HORIZON))
        paths[:, 0] = [0, 0.035, 0.07]
        paths[:, 1] = [0.02, 0.01, 0]

        def predict(x):
            variance = np.where(x[:, 2] == 0, np.where(x[:, 6] == 0.07, 0.51, 0.5),
                                np.where(x[:, 2] == 1, 2 + 10 * x[:, 6], 0))
            return np.full(len(x), 50.0), variance

        model = Predictor(predict)
        result = run(model, weather=weather, action_sequences=paths)
        score_a = -0.5 * 0.5 + 0.95 * (-50 * .02 * .8 - .5 * 2.2)
        score_b = -50 * .035 * .1 - .5 * .5 + .95 * (-50 * .01 * .8 - .5 * 2.1)
        first_actions = np.array([0, .035])
        weights = np.exp((np.array([score_a, score_b]) - max(score_a, score_b)) / .3)
        self.assertEqual((result.valid_paths, result.total_paths), (2, 3))
        self.assertAlmostEqual(result.action, (weights @ first_actions) / weights.sum())
        self.assertAlmostEqual(result.min_score, min(score_a, score_b))
        self.assertAlmostEqual(result.max_score, max(score_a, score_b))
        self.assertFalse(result.fallback)

    def test_normalization_and_soil_dependent_et_fallback(self):
        model = Predictor(lambda x: (x[:, 0], np.full(len(x), 4.2)))
        model.max_training_variance = 8.0
        for moisture, expected in ((35, .015), (40, 0), (50, 0), (60, 0), (65, 0)):
            with self.subTest(moisture=moisture):
                result = run(model, moisture=moisture)
                self.assertEqual(result.action, expected)
                self.assertTrue(result.fallback)
                self.assertEqual(result.valid_paths, 0)
                self.assertAlmostEqual(result.first_normalized_variance_min, 0.525)
        self.assertEqual(run(model, moisture=35, previous_et=0.11).action, 0.07)
        self.assertFalse(run(model, uncertainty_threshold=.53).fallback)

    def test_weighted_first_action_can_fall_between_quarter_hour_candidates(self):
        rate = 0.0715
        model = Predictor(lambda x: (x[:, 0], np.zeros(len(x))))
        sequences = np.zeros((2, HORIZON))
        sequences[:, 0] = [rate / 4, rate / 2]
        result = run(model, max_action=rate, action_sequences=sequences)
        relative_weight = np.exp(-5 * (rate / 4) / .3)
        expected_minutes = (15 + 30 * relative_weight) / (1 + relative_weight)
        self.assertFalse(result.fallback)
        self.assertAlmostEqual(60 * result.action / rate, expected_minutes)
        self.assertEqual(round(expected_minutes), 21)

    def test_gp_sees_four_recent_actions_in_order_and_exactly_24_hours(self):
        model = Predictor(lambda x: (x[:, 0] + 0.25, np.zeros(len(x))))
        weather = np.arange(24 * 5, dtype=float).reshape(24, 5)
        actions = np.linspace(0.0, .07, HORIZON).reshape(1, -1)
        run(model, weather=weather, action_sequences=actions)
        self.assertEqual(len(model.calls), HORIZON)
        for i, seen in enumerate(model.calls):
            history = (actions[0, :i].tolist()[::-1] + [.04, .03, .02, .01])[:4]
            np.testing.assert_allclose(seen[0], [50 + .25 * i, *weather[i], actions[0, i], *history])
        with self.assertRaisesRegex(ValueError, "24 finite"):
            run(model, weather=weather[:-1])

    def test_unpublished_previous_et_is_required_only_for_dry_state_fallback(self):
        accepted = Predictor(lambda x: (x[:, 0], np.zeros(len(x))))
        rejected = Predictor(lambda x: (x[:, 0], np.ones(len(x))))
        self.assertFalse(run(accepted, moisture=35, previous_et=None).fallback)
        for moisture in (40, 60, 65):
            self.assertEqual(run(rejected, moisture=moisture, previous_et=None).action, 0.0)
        with self.assertRaisesRegex(ValueError, "requires observed crop ET"):
            run(rejected, moisture=35, previous_et=None)

    def test_known_delay_uncertainty_propagates_with_gp_sensitivity(self):
        model = Predictor(lambda x: (50 + 0.5 * (x[:, 0] - 50), np.zeros(len(x))))
        actions = np.zeros((1, HORIZON))
        estimated = run(model, initial_variance=4, action_sequences=actions)
        fresh = run(model, initial_variance=0, action_sequences=actions)
        expected = sum(.5 * .95 ** i * 4 * .25 ** (i + 1) for i in range(HORIZON))
        self.assertAlmostEqual(estimated.weighted_delay_penalty, expected)
        self.assertAlmostEqual(estimated.max_score, -expected)
        self.assertEqual(fresh.max_score, 0.0)
        self.assertEqual(fresh.weighted_delay_penalty, 0.0)

    def test_table_defaults_and_numerically_stable_normalization(self):
        model = Predictor(lambda x: (np.full(len(x), 1500.0), np.zeros(len(x))))
        rate = .0715
        actual_history = rate * np.array([13, 37, 4, 56]) / 60
        result = run(model, max_action=rate, action_history=actual_history)
        self.assertEqual(result.total_paths, 2000)
        self.assertFalse(result.fallback)
        self.assertTrue(0 <= result.action <= rate)
        self.assertEqual(len(model.calls), HORIZON)
        for features in model.calls:
            np.testing.assert_allclose(np.unique(features[:, 6]) * 60 / rate, [0, 15, 30, 45, 60])
        first_hour = model.calls[0]
        np.testing.assert_allclose(first_hour[:, 7:11], np.tile(actual_history, (len(first_hour), 1)))


if __name__ == "__main__":
    unittest.main()
