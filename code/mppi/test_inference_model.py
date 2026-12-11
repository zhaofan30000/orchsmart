from datetime import timedelta
import json
import math
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mppi import row3_model


def synthetic_inputs(row, slot):
    weather = []
    for hour in range(24):
        daylight = 6 <= hour < 18
        weather.append([0.004 if daylight else 0.0, 0.0,
                        240.0 if daylight else 0.0, 72.0 if daylight else 58.0, 3.0])
    return {
        "row_no": row,
        "scheduled_at": slot.isoformat(),
        "probe": {"site_id": f"example-row-{row}", "reporting_ts": (slot - timedelta(minutes=20)).isoformat(),
                  "moisture_values": [36 + row / 2 + 0.2 * layer for layer in range(12)],
                  "aquaspy_fc_values": [46.3] * 12},
        "executed_depth_in": [0.0, 0.03, 0.0, 0.01, 0.0],
        "delay_weather": [[0.0, 0.0, 0.0, 57.0, 2.0]],
        "previous_crop_et_in": 0.02, "irrigation_rate_in_per_hour": 0.12,
        "forecast": weather,
    }


def write_test_model(path, row, *, mean=40):
    width = len(row3_model.FEATURE_NAMES)
    metadata = dict(row_no=row, format=row3_model.model_format(row), features=row3_model.FEATURE_NAMES,
                    root_depth_inches=44, signal_variance=1.0, noise_variance=.25, y_scale=1.0,
                    max_training_variance=1.0 if row == 3 else .1, calibrated_threshold=.5)
    arrays = dict(x_center=np.zeros(width), x_scale=np.full(width, 1e7), length_scales=np.ones(width),
                  train_locations=np.zeros((1, width)), cholesky=np.array([[math.sqrt(1.25)]]),
                  alpha=np.array([float(mean)]))
    metadata["model_id"] = row3_model._model_id(metadata, arrays)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, metadata=json.dumps(metadata), **arrays)
    return metadata["model_id"]


class InferenceModelTests(unittest.TestCase):
    def test_posterior_at_support_and_at_one_length_scale(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.npz"
            write_test_model(path, 3)
            model = row3_model.load_model(path)
        inputs = np.zeros((2, len(row3_model.FEATURE_NAMES)))
        inputs[1, 6] = 1e7
        kernel = np.array([1.0, math.exp(-.5)])
        mean, variance = model.predict(inputs)
        np.testing.assert_allclose(mean, 40 * kernel)
        np.testing.assert_allclose(variance, 1 - kernel**2 / 1.25)
        np.testing.assert_allclose(model.predict_observation(inputs)[1], variance + .25)

    def test_active_archived_explicit_missing_and_mismatched_checkpoints(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"ORCHSMART_MODEL_DIR": folder}):
            active = Path(folder) / "row3/row3_model.npz"
            self.assertEqual(row3_model.field_model_path(3), active)
            with self.assertRaises(FileNotFoundError):
                row3_model.load_model()
            old_id = write_test_model(active, 3, mean=30)
            archive = active.parent / "models" / f"{old_id}.npz"
            archive.parent.mkdir()
            shutil.copyfile(active, archive)
            current_id = write_test_model(active, 3)
            self.assertEqual(row3_model.load_model().model_id, current_id)
            self.assertEqual(row3_model.load_model_by_id(current_id).model_id, current_id)
            self.assertEqual(row3_model.load_model_by_id(old_id).model_id, old_id)
            self.assertEqual(row3_model.load_model(archive).model_id, old_id)
            with self.assertRaises(ValueError):
                row3_model.load_model(archive, row_no=7)
            with self.assertRaises(ValueError):
                row3_model.load_model_by_id("../unsafe")
            shutil.copyfile(active, archive)
            with self.assertRaisesRegex(ValueError, "Incorrect model"):
                row3_model.load_model_by_id(old_id)

    def test_tampered_parameters_fail_identity_check(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.npz"
            write_test_model(path, 7)
            with np.load(path, allow_pickle=False) as source:
                contents = dict(source)
            contents["alpha"] += 1
            np.savez(path, **contents)
            with self.assertRaisesRegex(ValueError, "model ID"):
                row3_model.load_model(path, row_no=7)
