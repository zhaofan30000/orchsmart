import hashlib
import json
import os
import re
from pathlib import Path

import numpy as np
from scipy.linalg import solve_triangular
from scipy.spatial.distance import cdist

if __package__:
    from .row3_inputs import SITES as ROW_SITES
else:
    from row3_inputs import SITES as ROW_SITES


WEATHER_FIELDS = ("eto_in", "precip_in", "solar_ly_day", "temp_f", "wind_mph")
FEATURE_NAMES = ("moisture", *WEATHER_FIELDS, "irrigation_in",
                 "lag1_in", "lag2_in", "lag3_in", "lag4_in")
ARRAY_NAMES = ("x_center", "x_scale", "length_scales", "train_locations", "cholesky", "alpha")


def _check_row(row_no):
    if type(row_no) is not int or row_no not in ROW_SITES:
        raise ValueError("OrchSmart requires Row 3 or Row 7")


def model_format(row_no):
    _check_row(row_no)
    return f"orchsmart-row{row_no}-ard-gp-v1"


def field_model_path(row_no):
    _check_row(row_no)
    root = os.getenv("ORCHSMART_MODEL_DIR")
    base = Path(root).expanduser() if root else Path.home() / ".local/share/orchsmart"
    return base / f"row{row_no}" / f"row{row_no}_model.npz"


def _model_id(metadata, arrays):
    information = {k: v for k, v in metadata.items() if k != "model_id"}
    digest = hashlib.sha256(json.dumps(information, sort_keys=True, allow_nan=False).encode())
    for name in ARRAY_NAMES:
        digest.update(np.asarray(arrays[name], dtype="<f8").tobytes())
    return f"row{metadata['row_no']}-gp-" + digest.hexdigest()[:24]


class RowGP:
    def __init__(self, metadata, arrays, *, row_no=3):
        if metadata["row_no"] != row_no or metadata["format"] != model_format(row_no):
            raise ValueError(f"Expected an independent Row {row_no} GP checkpoint")
        if tuple(metadata["features"]) != FEATURE_NAMES or metadata["root_depth_inches"] not in range(4, 49, 4):
            raise ValueError(f"Invalid Row {row_no} feature or root-zone calibration")
        self.metadata = metadata
        self.row_no = row_no
        self.root_depth_inches = metadata["root_depth_inches"]
        self.signal_variance = float(metadata["signal_variance"])
        self.noise_variance = float(metadata["noise_variance"])
        self.y_scale = float(metadata["y_scale"])
        if not all(np.isfinite(v) and v > 0 for v in
                   (self.signal_variance, self.noise_variance, self.y_scale)):
            raise ValueError("Invalid GP scale or variance")
        for name in ARRAY_NAMES:
            value = np.asarray(arrays[name], dtype=np.float64)
            if not np.all(np.isfinite(value)):
                raise ValueError(f"Nonfinite GP checkpoint array {name}")
            setattr(self, name, value)
        n = len(self.alpha)
        d = len(FEATURE_NAMES)
        if (self.alpha.shape != (n,) or not n or self.cholesky.shape != (n, n)
                or self.train_locations.shape != (n, d)
                or any(a.shape != (d,) for a in (self.x_center, self.x_scale, self.length_scales))
                or np.any(self.x_scale <= 0) or np.any(self.length_scales <= 0)
                or np.any(self.cholesky.diagonal() <= 0)):
            raise ValueError("Invalid GP checkpoint dimensions or scales")

    @property
    def model_id(self):
        return self.metadata["model_id"]

    @property
    def max_training_variance(self):
        return self.metadata["max_training_variance"]

    @property
    def calibrated_threshold(self):
        return self.metadata["calibrated_threshold"]

    def predict(self, features):
        x = np.atleast_2d(np.asarray(features, dtype=np.float64))
        if x.ndim != 2 or x.shape[1] != len(FEATURE_NAMES) or not np.all(np.isfinite(x)):
            raise ValueError("Expected finite rows in the GP feature order")
        means = np.empty(len(x))
        variances = np.empty(len(x))
        for start in range(0, len(x), 1024):
            part = slice(start, start + 1024)
            q = (x[part] - self.x_center) / self.x_scale / self.length_scales
            distances = cdist(q, self.train_locations, metric="sqeuclidean")
            kernel = self.signal_variance * np.exp(-0.5 * distances)
            means[part] = (kernel @ self.alpha) * self.y_scale
            projected = solve_triangular(self.cholesky, kernel.T, lower=True, check_finite=False)
            latent = self.signal_variance - np.einsum("ij,ij->j", projected, projected)
            variances[part] = np.maximum(0.0, latent) * self.y_scale**2
        return means, variances

    def predict_observation(self, features):
        means, latent = self.predict(features)
        return means, latent + self.noise_variance * self.y_scale**2


def load_model(path=None, *, row_no=3):
    _check_row(row_no)
    path = field_model_path(row_no) if path is None else Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Missing Row {row_no} GP checkpoint at {path}. Supply --model or set ORCHSMART_MODEL_DIR.")
    with np.load(path, allow_pickle=False) as archive:
        metadata = json.loads(archive["metadata"].item())
        arrays = {name: archive[name] for name in ARRAY_NAMES}
    if metadata.get("model_id") != _model_id(metadata, arrays):
        raise ValueError("GP checkpoint does not match its model ID")
    model = RowGP(metadata, arrays, row_no=row_no)
    if not np.isfinite(model.max_training_variance) or model.max_training_variance <= 0:
        raise ValueError("Missing or invalid training variance for uncertainty normalization")
    if not 0 <= model.calibrated_threshold <= 1:
        raise ValueError("Invalid held-out uncertainty threshold")
    return model


def load_model_by_id(model_id, *, row_no=3, field_path=None):
    _check_row(row_no)
    if not isinstance(model_id, str) or not re.fullmatch(rf"row{row_no}-gp-[0-9a-f]{{24}}", model_id):
        raise ValueError(f"Invalid Row {row_no} model ID")
    current = Path(field_path) if field_path is not None else field_model_path(row_no)
    archive = current.parent / "models" / f"{model_id}.npz"
    for path in (archive, current):
        if path.is_file():
            model = load_model(path, row_no=row_no)
            if model.model_id == model_id:
                return model
            if path == archive:
                raise ValueError(f"Incorrect model stored at {archive}")
    raise FileNotFoundError(f"Row {row_no} checkpoint {model_id} is unavailable in {current.parent}")
