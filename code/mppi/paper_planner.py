from __future__ import annotations

from dataclasses import dataclass

import numpy as np


HORIZON = 24
ROLLOUTS = 2000
HISTORY_LENGTH = 4
GAMMA = 0.95
TEMPERATURE = 0.3
UNCERTAINTY_WEIGHT = 0.5
PAPER_THRESHOLD = 0.5
CANDIDATE_MINUTES = (0, 15, 30, 45, 60)
LEGACY_CANDIDATE_MINUTES = (0, 30, 60)


@dataclass(frozen=True)
class PlanResult:
    action: float
    valid_paths: int
    total_paths: int
    fallback: bool
    uncertainty_threshold: float
    max_training_variance: float
    first_normalized_variance_min: float
    first_normalized_variance_max: float
    initial_variance: float
    weighted_delay_penalty: float
    min_score: float | None
    max_score: float | None


def stage_reward(moisture, action, eto, field_capacity, mad):
    too_wet = np.maximum(moisture - field_capacity, 0.0)
    too_dry = np.maximum(mad - moisture, 0.0)
    evaporation_factor = 0.8 if eto > 0 else 0.1
    return -10 * too_wet - 8 * too_dry - 50 * action * evaporation_factor


def _predict(predictor, features):
    mean, variance = (np.asarray(value, dtype=float) for value in predictor.predict(features))
    shape = (len(features),)
    if (mean.shape != shape or variance.shape != shape or not np.isfinite(mean).all()
            or not np.isfinite(variance).all() or (variance < 0).any()):
        raise ValueError("GP must return one finite mean and nonnegative variance per row")
    return mean, variance


def _transition(predictor, features, delay_variance, step):
    if step < 6:
        unique, inverse = np.unique(np.column_stack((features, delay_variance)), axis=0, return_inverse=True)
        features, delay_variance = unique[:, :-1], unique[:, -1]
    else:
        inverse = None
    if np.any(delay_variance > 0):
        sigma = np.sqrt(delay_variance)
        augmented = np.tile(features, (3, 1))
        count = len(features)
        augmented[count:2 * count, 0] += sigma
        augmented[2 * count:, 0] -= sigma
        all_means, all_variances = _predict(predictor, augmented)
        mean, upper_mean, lower_mean = np.split(all_means, 3)
        variance = all_variances[:count]
        propagated = ((upper_mean - lower_mean) / 2.0) ** 2
    else:
        mean, variance = _predict(predictor, features)
        propagated = np.zeros_like(variance)
    if inverse is not None:
        mean, variance, propagated = mean[inverse], variance[inverse], propagated[inverse]
    return mean, variance, propagated


def plan(predictor, *, weather, moisture, action_history, field_capacity, mad, previous_et,
         max_action, initial_variance=0.0, uncertainty_threshold=PAPER_THRESHOLD, rng=None,
         rollouts=ROLLOUTS, candidate_minutes=CANDIDATE_MINUTES, action_sequences=None):
    weather = np.asarray(weather, dtype=float)
    history = np.asarray(action_history, dtype=float)
    max_variance = float(predictor.max_training_variance)
    if weather.shape != (HORIZON, 5) or not np.isfinite(weather).all() or np.any(weather[:, 0] < 0):
        raise ValueError("Expected 24 finite hourly weather rows and nonnegative ETo")
    if history.shape != (HISTORY_LENGTH,) or not np.isfinite(history).all() or np.any(history < 0):
        raise ValueError("Expected four previous hourly water depths, newest first")
    if previous_et is not None and (not np.isfinite(previous_et) or previous_et < 0):
        raise ValueError("Observed previous-hour crop ET must be finite and nonnegative")
    limits = (moisture, mad, field_capacity, max_action, initial_variance,
              max_variance, uncertainty_threshold)
    if (not np.isfinite(limits).all() or not 0 <= mad < field_capacity or max_action <= 0
            or min(initial_variance, moisture) < 0 or max_variance <= 0
            or not 0 <= uncertainty_threshold <= 1):
        raise ValueError("Invalid moisture, variance, thresholds or hourly water limits")
    if action_sequences is None:
        if not isinstance(rollouts, (int, np.integer)) or rollouts <= 0:
            raise ValueError("rollouts must be a positive integer")
        if tuple(candidate_minutes) not in (CANDIDATE_MINUTES, LEGACY_CANDIDATE_MINUTES):
            raise ValueError("Unknown MPPI candidate-minute grid")
        rng = np.random.default_rng(rng)
        candidate_depths = (np.asarray(candidate_minutes, dtype=float) / 60) * max_action
        actions = rng.choice(candidate_depths, size=(rollouts, HORIZON))
    else:
        actions = np.asarray(action_sequences, dtype=float)
        if (actions.ndim != 2 or actions.shape[1] != HORIZON or not len(actions)
                or not np.isfinite(actions).all() or np.any((actions < 0) | (actions > max_action))):
            raise ValueError("Candidate action sequences must be nonempty bounded 24-step paths")
    total = len(actions)
    state = np.full(total, moisture, dtype=float)
    delay_variance = np.full(total, initial_variance, dtype=float)
    lags = np.tile(history, (total, 1))
    scores = np.zeros(total)
    delay_penalty = np.zeros(total)

    for step, env in enumerate(weather):
        depths = actions[:, step]
        features = np.column_stack((state, np.broadcast_to(env, (len(actions), 5)), depths, lags))
        state, variance, delay_variance = _transition(predictor, features, delay_variance, step)
        if step == 0:
            normalized = variance / max_variance
            first_min, first_max = float(normalized.min()), float(normalized.max())
            valid = normalized <= uncertainty_threshold
            if not valid.any():
                if moisture < mad and previous_et is None:
                    raise ValueError("Dry-state fallback requires observed crop ET from the preceding hour")
                depth = min(previous_et, max_action) if moisture < mad else 0.0
                return PlanResult(float(depth), 0, total, True, float(uncertainty_threshold),
                                  max_variance, first_min, first_max, float(initial_variance),
                                  0.0, None, None)
            actions, lags, depths = actions[valid], lags[valid], depths[valid]
            state, variance, delay_variance = state[valid], variance[valid], delay_variance[valid]
            scores, delay_penalty = scores[valid], delay_penalty[valid]
        discount = GAMMA ** step
        reward = stage_reward(state, depths, env[0], field_capacity, mad)
        scores += discount * (reward - UNCERTAINTY_WEIGHT * (variance + delay_variance))
        delay_penalty += discount * UNCERTAINTY_WEIGHT * delay_variance
        lags = np.column_stack((depths, lags[:, :-1]))

    if not np.isfinite(scores).all():
        raise ValueError("Nonfinite trajectory score")
    weights = np.exp((scores - scores.max()) / TEMPERATURE)
    weights /= weights.sum()
    nominal = np.clip(history[0], 0.0, max_action)
    depth = nominal + weights @ (actions[:, 0] - nominal)
    return PlanResult(float(np.clip(depth, 0, max_action)), len(actions), total, False,
                      float(uncertainty_threshold), max_variance, first_min, first_max,
                      float(initial_variance), float(weights @ delay_penalty),
                      float(scores.min()), float(scores.max()))
