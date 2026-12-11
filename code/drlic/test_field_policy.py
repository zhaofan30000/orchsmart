from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drlic.field_controller import decide
from drlic.field_observation import OBSERVATION_FIELDS, site_for_row
from drlic.field_policy import compute_policy_id, default_policy_path, load_policy, policy_format


def synthetic_snapshot(row, now, moisture_fraction):
    site = site_for_row(row, public_example=True)
    return {
        "row_no": row,
        "sites_data": {site: {"reporting_ts": (now - timedelta(minutes=15)).isoformat(),
                              "moisture_percent": moisture_fraction}},
        "current_weather": {
            "ETo (in)": 0.19, "Precip (in)": 0, "Max Air Temp (F)": 80,
            "Avg Air Temp (F)": 70, "Min Air Temp (F)": 60, "Max Rel Hum (%)": 70,
            "Avg Rel Hum (%)": 50, "Min Rel Hum (%)": 30, "Sol Rad (Ly/day)": 500,
            "Avg Wind Speed (mph)": 4,
        },
        "forecast_weather": {"ETo (in)": 0.24, "Precip (in)": 0},
        "irrigation_rate_in_per_hour": 0.12,
    }


def write_test_policy(root, row):
    depth = 0.06 if row == 1 else 0.0
    metadata = {"format": policy_format(row), "row": row, "site_id": site_for_row(row),
                "observation_fields": list(OBSERVATION_FIELDS), "hidden_sizes": [1],
                "field_capacity": 80.0, "mad": 50.0, "action_max": 1.0,
                "coefficients": [1, 20, -20, 0], "crop_coefficients": [0, *([0.9] * 5), *([1.1] * 7)],
                "annual_range_c": 15.0, "et_coefficient": 0.0023}
    width = len(OBSERVATION_FIELDS)
    arrays = {"center": np.zeros(width), "scale": np.ones(width), "weight_0": np.zeros((1, width)),
              "bias_0": np.zeros(1), "weight_1": np.zeros((1, 1)), "bias_1": np.array([2 * depth - 1])}
    metadata["policy_id"] = compute_policy_id(metadata, arrays)
    path = Path(root) / f"row{row}" / f"row{row}_policy.npz"
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, metadata=json.dumps(metadata), **arrays)
    return path


class PolicyLocationTests(unittest.TestCase):
    def test_default_home_and_explicit_checkpoint_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            weights = write_test_policy(home, 9)
            with patch.dict(os.environ, {"ORCHSMART_MODEL_DIR": ""}), patch.object(Path, "home", return_value=home):
                expected = home / ".local" / "share" / "orchsmart" / "row9" / "row9_policy.npz"
                self.assertEqual(default_policy_path(9), expected)
                with self.assertRaisesRegex(FileNotFoundError, "Missing Row 9"):
                    load_policy(row_no=9)
                self.assertEqual(load_policy(weights, row_no=9).site_id, "example-row-9")
            with patch.dict(os.environ, {"ORCHSMART_MODEL_DIR": tmp}):
                self.assertEqual(default_policy_path(9), weights)
                self.assertEqual(load_policy(row_no=9).row_no, 9)
                with self.assertRaisesRegex(ValueError, "Expected a Row 1"):
                    load_policy(weights, row_no=1)
            with patch.dict(os.environ, {"ORCHSMART_ROW9_SITE_ID": "authorized-test-probe"}):
                with self.assertRaisesRegex(ValueError, "authorized-test-probe"):
                    load_policy(weights, row_no=9, public_example=True)
                bound = write_test_policy(home, 9)
                self.assertEqual(load_policy(bound, row_no=9).site_id, "authorized-test-probe")
                self.assertEqual(load_policy(bound, row_no=9, public_example=True).site_id, "example-row-9")
            with patch.dict(os.environ, {"ORCHSMART_ROW9_SITE_ID": ""}):
                with self.assertRaisesRegex(ValueError, "ORCHSMART_ROW9_SITE_ID"):
                    site_for_row(9, require_config=True)
                with self.assertRaisesRegex(ValueError, "Expected a Row 9"):
                    load_policy(bound, row_no=9)
                self.assertEqual(load_policy(bound, row_no=9, public_example=True).site_id, "example-row-9")

    def test_modified_weights_calibration_and_incorrect_probe_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for key, value, pattern in (("mad", 45, "Policy ID"), ("site_id", "example-row-1", "site example-row-9"),
                                        ("bias_1", [0.123], "Policy ID")):
                path = write_test_policy(tmp, 9)
                with np.load(path, allow_pickle=False) as original:
                    arrays = dict(original)
                if key == "bias_1":
                    arrays[key] = np.array(value)
                else:
                    metadata = json.loads(str(arrays["metadata"].item()))
                    metadata[key] = value
                    arrays["metadata"] = np.array(json.dumps(metadata))
                np.savez(path, **arrays)
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, pattern):
                    load_policy(path, row_no=9)

    def test_locally_installed_reference_checkpoint_replays(self):
        reference = {1: ("row1-drlic-ppo-fbbe7150486145059e23b03d", 156, 0.311184),
                     9: ("row9-drlic-ppo-c04ee5dbc1b25a618226c5cf", 0, 0.0)}
        for row, (policy_id, duration, proposed) in reference.items():
            with self.subTest(row=row):
                if not default_policy_path(row).is_file():
                    self.skipTest(f"External Row {row} checkpoint has not been installed")
                policy = load_policy(row_no=row, public_example=True)
                now = datetime.fromisoformat("2031-08-18T23:00:00-07:00")
                inputs = synthetic_snapshot(row, now, 0.75)
                result = decide(policy, now, inputs, public_example=True)
                self.assertTrue(0 <= result["ppo_depth_in"] <= policy.action_max)
                self.assertEqual(result["policy_id"], policy.policy_id)
                self.assertEqual(result["site_id"], site_for_row(row, public_example=True))
                if policy.policy_id == policy_id:
                    self.assertEqual(result["duration_mins"], duration)
                    self.assertAlmostEqual(result["ppo_depth_in"], proposed, places=5)


if __name__ == "__main__":
    unittest.main()
