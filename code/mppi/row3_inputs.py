from datetime import datetime, timedelta, timezone
import os
from zoneinfo import ZoneInfo

import numpy as np


ORCHARD = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc
HOUR = timedelta(hours=1)
SITES = {3: "example-row-3", 7: "example-row-7"}
PAPER_DEPTH = 44
PAPER_DEPLETION_FRACTION = 0.5
PAPER_PERIOD_BOUNDS = {"S1": (46.71, 32.70), "S2": (47.19, 33.19)}


def site_for_row(row_no, *, public_example=False, require_config=False):
    if type(row_no) is not int or row_no not in SITES:
        raise ValueError("Field MPPI requires row 3 or 7")
    if public_example:
        return SITES[row_no]
    variable = f"ORCHSMART_ROW{row_no}_SITE_ID"
    configured = os.environ.get(variable, "").strip()
    if require_config and not configured:
        raise ValueError(f"Set {variable} to the authorized probe for this row")
    return configured or SITES[row_no]


def instant(value, legacy_format=None):
    if isinstance(value, datetime):
        stamp = value
    elif legacy_format:
        stamp = datetime.strptime(value, legacy_format)
    else:
        stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        if not legacy_format:
            raise ValueError("A timestamp needs a UTC offset")
        first = stamp.replace(tzinfo=ORCHARD, fold=0)
        later = stamp.replace(tzinfo=ORCHARD, fold=1)
        if first.utcoffset() != later.utcoffset():
            raise ValueError(f"Ambiguous or nonexistent orchard timestamp {value}")
        stamp = first
    return stamp.astimezone(UTC)


def probe_time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is not None:
        return instant(stamp)
    return instant(value, "%Y-%m-%d %H:%M:%S")


def profile(values, count):
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1 or len(arr) < count or not np.isfinite(arr[:count]).all():
        raise ValueError(f"Expected {count} finite depth readings in shallow-to-deep order")
    return arr[:count]


def root_depth(drying=None):
    if drying is None:
        return PAPER_DEPTH
    elapsed = (instant(drying["end"]) - instant(drying["start"])).total_seconds() / 3600
    if elapsed <= 0:
        raise ValueError("Drying calibration needs a positive interval")
    crop = (profile(drying["crop_start"], 12) - profile(drying["crop_end"], 12)) / elapsed
    bare = (profile(drying["bare_start"], 12) - profile(drying["bare_end"], 12)) / elapsed
    active = np.flatnonzero(crop > bare)
    if not len(active):
        raise ValueError("No root-active layer detected in paired drying profiles")
    return 4 * (int(active[-1]) + 1)


def thresholds(reading, depth, *, row_no=3, paper_period=None, public_example=False):
    site = site_for_row(row_no, public_example=public_example)
    if str(reading.get("site_id")) != site:
        raise ValueError(f"Row {row_no} requires AquaSpy site {site}")
    if depth not in range(4, 49, 4):
        raise ValueError("Invalid probe depth")
    count = depth // 4
    water = profile(reading["moisture_values"], count)
    if paper_period is not None:
        if paper_period not in PAPER_PERIOD_BOUNDS:
            raise ValueError("Expected S1 or S2 for the published reference bounds")
        fc, mad = PAPER_PERIOD_BOUNDS[paper_period]
        return float(water.mean()), fc, mad
    full = profile(reading["aquaspy_fc_values"], count)
    discriminant = 9.091**2 - 4 * 0.122 * (84.40 + full)
    if (discriminant < 0).any():
        raise ValueError("Full Point outside the probe calibration")
    fc_vwc = (9.091 - np.sqrt(discriminant)) / (2 * 0.122)
    if ((fc_vwc < 15) | (fc_vwc > 35)).any():
        raise ValueError("Full Point outside the site's physical VWC interval")
    wilt = -0.038 * fc_vwc**2 + 2.973 * fc_vwc - 25.07
    mad = full - PAPER_DEPLETION_FRACTION * (full - wilt)
    return float(water.mean()), float(full.mean()), float(mad.mean())


def executed_depths(records, first, end, rate, *, row_no=3):
    site_for_row(row_no)
    first, end = instant(first), instant(end)
    hours = (end - first) / HOUR
    if hours <= 0 or not hours.is_integer() or first.minute or first.second or first.microsecond:
        raise ValueError("History requires whole UTC hours")
    if not np.isfinite(rate) or rate <= 0:
        raise ValueError("Expected a positive calibrated irrigation rate (in/h)")
    depths = np.zeros(int(hours))
    last_end = first
    spans = []
    for doc in records:
        if str(doc.get("row_no")) != str(row_no) or doc.get("valve_type") != "AI":
            continue
        def actual(event, old_name):
            stamp = doc.get("actual_" + event + "_at")
            old = doc.get("actual_" + old_name + "_time")
            if stamp:
                return instant(stamp)
            if not old:
                return None
            local = datetime.strptime(old, "%Y-%m-%d-%H-%M-%S")
            if local.replace(fold=0).astimezone(UTC) != local.replace(fold=1).astimezone(UTC):
                raise ValueError("Ambiguous legacy host-local valve timestamp")
            return local.astimezone(UTC)
        start, stop = actual("start", "start"), actual("stop", "stop")
        if start is None:
            if doc.get("status") in {"VALVE_OPENING", "VALVE_ON_ACK", "VALVE_OPENED", "VALVE_OFF_NO_ACK"}:
                raise ValueError(f"Row {row_no} has an unresolved start time")
            continue
        if stop is None:
            if doc.get("status") != "VALVE_OPENED":
                raise ValueError(f"Row {row_no} has an unresolved close time")
            stop = end
        if stop < start:
            raise ValueError(f"Row {row_no} stop precedes its opening")
        if stop > first and start < end:
            plan_inputs = (doc.get("decision") or {}).get("inputs", {})
            run_rate = float(plan_inputs.get("irrigation_rate_in_per_hour", rate))
            if not np.isfinite(run_rate) or run_rate <= 0:
                raise ValueError(f"Invalid archived Row {row_no} irrigation rate")
            spans.append((max(start, first), min(stop, end), run_rate))
    for start, stop, run_rate in sorted(spans):
        if start < last_end:
            raise ValueError(f"Overlapping confirmed Row {row_no} valve intervals")
        last_end = stop
        while start < stop:
            index = int((start - first) // HOUR)
            boundary = min(stop, first + (index + 1) * HOUR)
            depths[index] += run_rate * (boundary - start) / HOUR
            start = boundary
    return depths.tolist()
