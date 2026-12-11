import hashlib
import json
import os
from pathlib import Path

import numpy as np

if __package__:
    from .field_observation import OBSERVATION_FIELDS, site_for_row
else:
    from field_observation import OBSERVATION_FIELDS, site_for_row


def default_policy_path(row_no):
    site_for_row(row_no)
    configured = os.environ.get("ORCHSMART_MODEL_DIR")
    root = Path(configured).expanduser() if configured else Path.home() / ".local" / "share" / "orchsmart"
    return root / f"row{row_no}" / f"row{row_no}_policy.npz"


def policy_format(row_no):
    site_for_row(row_no)
    return f"drlic-row{row_no}-ppo-v1"


def compute_policy_id(metadata, arrays):
    fields = ("format", "row", "observation_fields", "hidden_sizes", "field_capacity", "mad",
              "action_max", "coefficients", "crop_coefficients", "annual_range_c", "et_coefficient")
    if metadata["row"] != 1:
        fields += ("site_id",)
    calibration = {key: metadata[key] for key in fields}
    digest = hashlib.sha256(json.dumps(calibration, sort_keys=True, separators=(",", ":"),
                                      allow_nan=False).encode("utf-8"))
    keys = ["center", "scale"]
    for index in range(len(metadata["hidden_sizes"]) + 1):
        keys.extend((f"weight_{index}", f"bias_{index}"))
    for key in keys:
        array = np.ascontiguousarray(arrays[key])
        digest.update(json.dumps([key, array.shape, array.dtype.str]).encode("utf-8"))
        digest.update(array.tobytes())
    return f"row{metadata['row']}-drlic-ppo-{digest.hexdigest()[:24]}"


class FieldPolicy:
    def __init__(self, archive, *, row_no=1, public_example=False):
        self.metadata = json.loads(str(archive["metadata"].item()))
        self.row_no = row_no
        self.site_id = site_for_row(row_no, public_example=public_example)
        configured_site = site_for_row(row_no)
        trained_site = self.metadata.get("site_id", configured_site if row_no == 1 else None)
        # An anonymized replay has a row label only. A configured field probe must match the model.
        check_site = not public_example or bool(os.environ.get(f"ORCHSMART_ROW{row_no}_SITE_ID", "").strip())
        if (self.metadata["format"] != policy_format(row_no) or self.metadata["row"] != row_no
                or not isinstance(trained_site, str) or not trained_site
                or (check_site and trained_site != configured_site)):
            raise ValueError(f"Expected a Row {row_no}, site {configured_site} DRLIC PPO checkpoint")
        if tuple(self.metadata["observation_fields"]) != tuple(OBSERVATION_FIELDS):
            raise ValueError("Checkpoint and current observation fields differ")
        self.policy_id = self.metadata["policy_id"]
        if self.policy_id != compute_policy_id(self.metadata, archive):
            raise ValueError("Policy ID does not match its weights and field calibration")
        self.field_capacity = float(self.metadata["field_capacity"])
        self.mad = float(self.metadata["mad"])
        self.action_max = float(self.metadata["action_max"])
        self.annual_range_c = float(self.metadata["annual_range_c"])
        self.et_coefficient = float(self.metadata["et_coefficient"])
        if not np.isfinite([self.annual_range_c, self.et_coefficient]).all() or min(self.annual_range_c, self.et_coefficient) <= 0:
            raise ValueError("Invalid Eq. 16 calibration")
        self.coefficients = tuple(float(c) for c in self.metadata["coefficients"])
        self.crop_coefficients = tuple(float(kc) for kc in self.metadata["crop_coefficients"][1:])
        if (len(self.crop_coefficients) != 12 or not np.isfinite(self.crop_coefficients).all()
                or min(self.crop_coefficients) < 0):
            raise ValueError("Invalid monthly crop coefficients")
        calibration = (self.mad, self.field_capacity, self.action_max, *self.coefficients)
        if (not np.isfinite(calibration).all() or len(self.coefficients) != 4
                or self.field_capacity <= self.mad or self.action_max <= 0):
            raise ValueError("Invalid policy calibration")

        width = len(OBSERVATION_FIELDS)
        self.center = self._read_array(archive, "center", (width,))
        self.scale = self._read_array(archive, "scale", (width,))
        if np.any(self.scale <= 0):
            raise ValueError("Invalid observation scale")
        self.layers = []
        for index, output_size in enumerate([*self.metadata["hidden_sizes"], 1]):
            weights = self._read_array(archive, f"weight_{index}", (output_size, width))
            bias = self._read_array(archive, f"bias_{index}", (output_size,))
            self.layers.append((weights, bias))
            width = output_size

    @staticmethod
    def _read_array(archive, key, shape):
        array = archive[key]
        if array.shape != shape or not np.isfinite(array).all():
            raise ValueError(f"Invalid checkpoint array {key}")
        return array

    def propose(self, observation):
        features = np.asarray(observation, dtype=np.float32)
        if features.shape != self.center.shape or not np.isfinite(features).all():
            raise ValueError("Invalid DRLIC observation")
        features = (features - self.center) / self.scale
        for weights, bias in self.layers[:-1]:
            features = np.tanh(weights @ features + bias)
        weights, bias = self.layers[-1]
        mean = (weights @ features + bias).item()
        return float(np.clip((mean + 1.0) / 2.0, 0.0, 1.0) * self.action_max)

    def predict_next(self, moisture, depth, rain, crop_et):
        if not np.isfinite((moisture, depth, rain, crop_et)).all() or min(depth, rain, crop_et) < 0:
            raise ValueError("Invalid daily water balance inputs")
        c1, c2, c3, bias = self.coefficients
        return float(c1 * moisture + c2 * (depth + rain) + c3 * crop_et + bias)


def load_policy(path=None, *, row_no=1, public_example=False):
    site_for_row(row_no)
    path = default_policy_path(row_no) if path is None else Path(path).expanduser()
    try:
        archive = np.load(path, allow_pickle=False)
    except FileNotFoundError as error:
        raise FileNotFoundError(f"Missing Row {row_no} DRLIC checkpoint at {path}. "
                                "Supply the external checkpoint with --policy or set ORCHSMART_MODEL_DIR.") from error
    with archive:
        return FieldPolicy(archive, row_no=row_no, public_example=public_example)
