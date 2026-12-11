import argparse
from dataclasses import asdict
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import sys

import numpy as np

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "mppi"

from .paper_planner import CANDIDATE_MINUTES, LEGACY_CANDIDATE_MINUTES, PAPER_THRESHOLD, plan
from .row3_field import forecast_hours, probe_readings, station_hours, valve_records
from .row3_inputs import (HOUR, ORCHARD, PAPER_DEPLETION_FRACTION, PAPER_PERIOD_BOUNDS, SITES, UTC, executed_depths,
                          instant, probe_time, root_depth, site_for_row, thresholds)
from .row3_model import load_model, load_model_by_id


MAX_DELAY = 4 * HOUR


def decide(model, inputs, seed, *, candidate_minutes=CANDIDATE_MINUTES, public_example=False):
    row_no = model.row_no
    site = site_for_row(row_no, public_example=public_example)
    if inputs.get("row_no", row_no) != row_no:
        raise ValueError("Input row and GP checkpoint disagree")
    slot = instant(inputs["scheduled_at"])
    if slot.minute or slot.second or slot.microsecond:
        raise ValueError("MPPI requires a whole-hour slot")
    probe = inputs["probe"]
    reported = probe_time(probe["reporting_ts"])
    lag = slot - reported
    if lag < timedelta(0) or lag > MAX_DELAY:
        raise ValueError(f"Row {row_no} probe timestamp outside the supported four-hour delay")
    drying = inputs.get("drying_window")
    if drying and instant(drying["end"]) > slot:
        raise ValueError("Drying calibration must precede the control cycle")
    depth = root_depth(drying)
    if depth != model.root_depth_inches:
        raise ValueError(f"Row {row_no} root zone changed; retrain its GP for the selected depths")
    period = inputs.get("paper_period")
    measured, fc, mad = thresholds(probe, depth, row_no=row_no, paper_period=period,
                                   public_example=public_example)
    state, variance = measured, 0.0
    steps = math.ceil(lag / HOUR)
    history = np.asarray(inputs["executed_depth_in"], dtype=float)
    past = np.asarray(inputs["delay_weather"], dtype=float).reshape(-1, 5)
    if (history.shape != (4 + steps,) or len(past) != steps or not np.isfinite(history).all()
            or np.any(history < 0) or not np.isfinite(past).all()):
        raise ValueError(f"Incomplete aligned weather or executed Row {row_no} action history")
    for i, weather in enumerate(past):
        x = np.array([state, *weather, *history[i:i + 5][::-1]])
        mean, cond = model.predict(x[None, :])
        if variance > 0:
            sides = np.tile(x, (2, 1))
            sides[:, 0] += np.sqrt(variance) * np.array([1.0, -1.0])
            side_mean, _ = model.predict(sides)
            variance = ((side_mean[0] - side_mean[1]) / 2) ** 2
        state, variance = float(mean[0]), float(cond[0] + variance)
    rate = float(inputs["irrigation_rate_in_per_hour"])
    result = plan(model, moisture=state, initial_variance=variance, weather=inputs["forecast"],
                  field_capacity=fc, mad=mad, action_history=history[-4:][::-1],
                  previous_et=inputs["previous_crop_et_in"], max_action=rate,
                  uncertainty_threshold=PAPER_THRESHOLD, rng=seed, candidate_minutes=candidate_minutes)
    minutes = min(60, math.floor(result.action * 60 / rate + 0.5))
    return {"row_no": row_no, "site_id": site, "policy_id": model.model_id, "seed": int(seed),
            "scheduled_at": slot.astimezone(ORCHARD).isoformat(), "root_depth_inches": depth,
            "root_depth_source": "paired_drying" if drying else f"paper_row{row_no}",
            "measured_moisture": measured, "estimated_moisture": state, "delay_steps": steps,
            "field_capacity": fc, "mad": mad, "depletion_fraction": PAPER_DEPLETION_FRACTION,
            "threshold_source": f"paper_{period}" if period else "probe_full_points",
            "candidate_minutes": list(candidate_minutes), "duration_mins": minutes,
            "scheduled_depth_in": minutes * rate / 60, "mppi": asdict(result), "inputs": inputs}


def live_inputs(server, slot, key, *, row_no=3):
    readings = probe_readings(server["aquaspy_data"], slot - MAX_DELAY, slot, row_no=row_no)
    if not readings:
        raise ValueError(f"No current Row {row_no} AquaSpy reading")
    stamp = max(readings)
    steps = math.ceil((slot - stamp) / HOUR)
    first = slot - steps * HOUR
    settings = server["site_settings"]
    rate = float(settings["irrigation_settings"]["irrigation_rate"])
    coeffs = settings["crop_settings"]["crop_coefficients"]
    if len(coeffs) != 12:
        raise ValueError("Expected 12 monthly crop coefficients")
    kc = float(coeffs[(slot - HOUR).astimezone(ORCHARD).month - 1])
    if not np.isfinite(kc) or kc < 0:
        raise ValueError("Invalid crop coefficient")
    past = station_hours(min(first, slot - HOUR), slot, key)
    forecasts = forecast_hours(first, hours=steps + 24)
    stamps = [first + i * HOUR for i in range(steps)]
    previous = past.get(slot - HOUR)
    records = valve_records(server["irrigation_schedules"], first - 4 * HOUR, slot, row_no=row_no)
    actions = executed_depths(records, first - 4 * HOUR, slot, rate, row_no=row_no)
    calibration = settings.get(f"row{row_no}_root_zone") or {}
    return {"row_no": row_no, "scheduled_at": slot.astimezone(ORCHARD).isoformat(), "probe": readings[stamp],
            "drying_window": calibration.get("drying_window"), "paper_period": calibration.get("paper_period"),
            "executed_depth_in": actions,
            "irrigation_rate_in_per_hour": rate, "previous_crop_et_in": None if previous is None else kc * previous[0],
            "delay_weather": [past.get(t, forecasts[i]) for i, t in enumerate(stamps)],
            "delay_weather_sources": ["CIMIS 39" if t in past else "Open-Meteo" for t in stamps],
            "forecast": forecasts[steps:]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Hourly OrchSmart field controller for independent Rows 3 and 7.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path, help="Offline JSON inputs or saved decision")
    mode.add_argument("--enqueue", action="store_true", help="Run the current hourly field cycle")
    parser.add_argument("--row", "--row-no", type=int, choices=tuple(SITES),
                        help="MPPI field row (default: ROW_NO or 3; replay uses its saved probe)")
    parser.add_argument("--model", type=Path, help="Explicit external GP checkpoint; overrides the row model directory")
    parser.add_argument("--paper-period", choices=tuple(PAPER_PERIOD_BOUNDS),
                        help="Use the published S1/S2 figure bounds when replaying raw inputs")
    parser.add_argument("--dbuser", default=os.getenv("COUCH_DB_USER"))
    parser.add_argument("--dbpass", default=os.getenv("COUCH_DB_PASS"))
    args = parser.parse_args(argv)
    if args.paper_period and not args.replay:
        parser.error("--paper-period is for replay; a field reference run uses the selected row's site settings")
    if args.replay:
        saved = json.loads(args.replay.read_text(encoding="utf-8"))
        saved = saved.get("decision", saved)
        probe_id = str(saved["inputs"]["probe"]["site_id"])
        public_example = probe_id in SITES.values()
        rows = [n for n in SITES if site_for_row(n, public_example=public_example) == probe_id]
        row_no = rows[0] if len(rows) == 1 else None
        if (row_no is None or args.row not in (None, row_no) or saved.get("row_no", row_no) != row_no
                or str(saved.get("site_id", probe_id)) != probe_id):
            parser.error("Replay row and saved probe must identify the same MPPI treatment")
        model = (load_model_by_id(saved["policy_id"], row_no=row_no) if "policy_id" in saved and not args.model
                 else load_model(args.model, row_no=row_no))
        if saved.get("policy_id", model.model_id) != model.model_id:
            parser.error(f"Select the matching Row {row_no} checkpoint with --model")
        inputs = saved["inputs"]
        if args.paper_period:
            if "policy_id" in saved and inputs.get("paper_period") != args.paper_period:
                parser.error("A saved field decision must replay with its recorded moisture bounds")
            inputs = {**inputs, "paper_period": args.paper_period}
        grid = (saved.get("candidate_minutes", LEGACY_CANDIDATE_MINUTES)
                if "policy_id" in saved else CANDIDATE_MINUTES)
        decision = decide(model, inputs, saved["seed"], candidate_minutes=grid, public_example=public_example)
        print(json.dumps(decision, allow_nan=False))
        return 0

    from valve_controller.schedule_irrigation import Scheduler, dispatch_mppi, enqueue_mppi_schedule, mppi_schedule_id
    from valve_controller.utils.db_utils import get_connected_server
    selection = str(args.row) if args.row is not None else os.getenv("ROW_NO", "3")
    if selection not in {"3", "7"} or os.getenv("ROW_NO", selection) != selection:
        parser.error("Select one MPPI row (3 or 7); ROW_NO and --row must agree")
    row_no = int(selection)
    site = site_for_row(row_no, require_config=True)
    if os.getenv("AQUASPY_SITE_ID", site) != site:
        parser.error(f"Row {row_no} requires AquaSpy site {site}")
    if not args.dbuser or not args.dbpass:
        parser.error("Missing CouchDB credentials")
    server = get_connected_server(args.dbuser, args.dbpass)
    if not server["site_settings"]["irrigation_settings"]["mppi_enabled"]:
        print(f"Row {row_no} MPPI disabled")
        return 0
    now = datetime.now(UTC)
    slot = now.replace(minute=0, second=0, microsecond=0)
    if now - slot >= timedelta(minutes=5):
        parser.error("The current hourly MPPI startup window has elapsed")
    schedules = server["irrigation_schedules"]
    key = mppi_schedule_id(slot, row_no)
    doc = schedules.get(key)
    if doc is None:
        model = load_model(args.model, row_no=row_no)
        inputs = live_inputs(server, slot, os.getenv("CIMIS_API_KEY"), row_no=row_no)
        seed = int(slot.timestamp()) if row_no == 3 else int(slot.timestamp()) + row_no
        decision = decide(model, inputs, seed)
        if datetime.now(UTC) - slot >= timedelta(minutes=5):
            raise RuntimeError("Planning exceeded the current hour's startup window")
        doc = enqueue_mppi_schedule(schedules, slot, decision["duration_mins"], row_no=row_no,
                                    policy_id=model.model_id, decision=decision)
    if doc["status"] == "REQUESTED":
        dispatch_mppi(schedules, Scheduler(), datetime.now(UTC), row_no=row_no)
        doc = schedules[key]
    print(json.dumps({"schedule": key, "status": doc["status"], "decision": doc["decision"]}, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
