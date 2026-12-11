import argparse
from datetime import date, datetime, time, timedelta
import json
import math
import os
from pathlib import Path
import sys

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "drlic"

from .field_observation import DRLIC_SITES, ORCHARD_TZ, build_field_observation, read_row_moisture, site_for_row
from .field_policy import load_policy
from .field_schedule import enqueue_drlic_schedule, find_drlic_schedule


def irrigation_slot(planning_day: date) -> datetime:
    return datetime.combine(planning_day + timedelta(days=1), time(1), tzinfo=ORCHARD_TZ)


def decide(policy, now, snapshot, *, public_example=False):
    irrigation_rate = float(snapshot["irrigation_rate_in_per_hour"])
    if not math.isfinite(irrigation_rate) or irrigation_rate <= 0:
        raise ValueError("irrigation_rate_in_per_hour must be finite and positive")
    row_no = policy.row_no
    if snapshot.get("row_no", row_no) != row_no or policy.site_id != site_for_row(row_no, public_example=public_example):
        raise ValueError("DRLIC input, policy row, and assigned probe must agree")
    moisture = read_row_moisture(snapshot, row_no=row_no, now=now, max_age=timedelta(hours=2),
                                 public_example=public_example)
    current, forecast = snapshot["current_weather"], snapshot["forecast_weather"]
    day = now.astimezone(ORCHARD_TZ).date()
    observation = build_field_observation(day, current, forecast, moisture)
    proposed = float(policy.propose(observation))
    if not math.isfinite(proposed) or not 0 <= proposed <= policy.action_max:
        raise ValueError("PPO returned a depth outside the trained action range")

    def minutes(depth):
        return math.floor(depth * 60 / irrigation_rate + 0.5)

    tomorrow = day + timedelta(days=1)
    expected_et = float(forecast["ETo (in)"]) * policy.crop_coefficients[tomorrow.month - 1]
    proposed_minutes = minutes(proposed)
    predicted = float(policy.predict_next(
        moisture, proposed_minutes * irrigation_rate / 60,
        float(forecast["Precip (in)"]), expected_et,
    ))
    if not math.isfinite(predicted):
        raise ValueError("Invalid next-day moisture prediction")
    use_et = predicted < policy.mad
    previous_et = float(current["ETo (in)"]) * policy.crop_coefficients[day.month - 1]
    depth = previous_et if use_et else proposed
    duration = minutes(depth)
    start = irrigation_slot(day)
    next_start = irrigation_slot(tomorrow)
    if duration * 60 > next_start.timestamp() - start.timestamp():
        raise ValueError("Irrigation duration exceeds one daily control cycle; check the configured rate")
    return {
        "source": "et_safety" if use_et else "ppo",
        "policy_id": policy.policy_id,
        "row_no": row_no,
        "site_id": policy.site_id,
        "scheduled_at": start.isoformat(),
        "planned_close_at": (datetime.fromtimestamp(start.timestamp() + 60 * duration, ORCHARD_TZ).isoformat()
                             if duration else None),
        "observation_time": now.isoformat(),
        "moisture_ms_percent": moisture,
        "mad_ms_percent": float(policy.mad),
        "field_capacity_ms_percent": float(policy.field_capacity),
        "ppo_depth_in": proposed,
        "ppo_predicted_next_ms_percent": predicted,
        "preceding_crop_et_in": float(previous_et),
        "forecast_crop_et_in": float(expected_et),
        "selected_depth_in": float(depth),
        "duration_mins": duration,
        "scheduled_depth_in": duration * irrigation_rate / 60,
        "inputs": snapshot,
    }


def live_snapshot(server, now, cimis_key, policy):
    from .field_weather import fetch_field_weather

    site_id = policy.site_id
    recent = server["aquaspy_data"].view(
        "_all_docs", startkey="9", endkey="0", descending=True, limit=9, include_docs=True,
    )
    doc = next((item.doc for item in recent if site_id in item.doc.get("sites_data", {})), None)
    if doc is None:
        raise ValueError(f"No field observations for Row {policy.row_no} at site {site_id}")
    read_row_moisture(doc, row_no=policy.row_no, now=now, max_age=timedelta(hours=2))
    reading = doc["sites_data"][site_id]
    current, forecast, provenance = fetch_field_weather(
        now, cimis_key, policy.annual_range_c, policy.et_coefficient,
    )
    return {
        "row_no": policy.row_no, "sites_data": {site_id: {
            "site_id": site_id, "reporting_ts": reading["reporting_ts"],
            "moisture_percent": reading["moisture_percent"],
        }},
        "aquaspy_document": doc["_id"],
        "current_weather": current, "forecast_weather": forecast,
        "weather_source": provenance,
        "irrigation_rate_in_per_hour": server["site_settings"]["irrigation_settings"]["irrigation_rate"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Plan a daily DRLIC irrigation for one of the independent Kearney rows.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path, help="Saved input JSON. Replay is offline and read-only.")
    mode.add_argument("--enqueue", action="store_true", help="Submit tomorrow's 01:00 Pacific irrigation request")
    parser.add_argument("--policy", type=Path,
                        help="Use this PPO checkpoint instead of the selected row's external default")
    parser.add_argument("--row", "--row_no", "--row-no", type=int, choices=tuple(DRLIC_SITES),
                        help="DRLIC row (default 1; replay detects the saved row)")
    parser.add_argument("--dbuser", default=os.environ.get("COUCH_DB_USER"))
    parser.add_argument("--dbpass", default=os.environ.get("COUCH_DB_PASS"))
    args = parser.parse_args(argv)
    public_example = False
    if args.replay:
        saved = json.loads(args.replay.read_text(encoding="utf-8"))
        saved = saved.get("decision", saved)
        snapshot = saved["inputs"]
        row_no = saved.get("row_no", snapshot.get("row_no"))
        if row_no is None:
            candidates = [r for r, alias in DRLIC_SITES.items()
                          if {alias, site_for_row(r)}.intersection(snapshot.get("sites_data", {}))]
            if args.row in candidates:
                row_no = args.row
            elif len(candidates) == 1:
                row_no = candidates[0]
        if row_no not in DRLIC_SITES or args.row not in (None, row_no):
            parser.error("Saved decision must identify the selected DRLIC row and probe")
        public_example = set(snapshot.get("sites_data", {})) == {DRLIC_SITES[row_no]}
        site = site_for_row(row_no, public_example=public_example)
        if saved.get("site_id", site) != site:
            parser.error("Saved decision does not match the selected probe")
        policy = load_policy(args.policy, row_no=row_no, public_example=public_example)
        if "policy_id" in saved and saved["policy_id"] != policy.policy_id:
            parser.error(f"Replay requires checkpoint {saved['policy_id']}; select it using --policy")
        now = datetime.fromisoformat(saved["observation_time"])
        if now.utcoffset() is None:
            parser.error("Replay observation_time must have a UTC offset")
    else:
        row_no = args.row if args.row is not None else 1
        now = datetime.now(ORCHARD_TZ)
        if args.enqueue and now.hour != 23:
            parser.error("The daily DRLIC planning window is 23:00–23:59 Pacific, for 01:00 the following day")
        if not args.dbuser or not args.dbpass:
            parser.error("Live input requires COUCH_DB_USER and COUCH_DB_PASS")
        site_for_row(row_no, require_config=True)
        from valve_controller.utils.db_utils import get_connected_server

        server = get_connected_server(args.dbuser, args.dbpass)
        if args.enqueue:
            slot = irrigation_slot(now.date())
            existing = find_drlic_schedule(server["irrigation_schedules"], slot, row_no)
            if existing is not None:
                saved = existing.get("decision", {})
                if (existing.get("planned_by") != "DRLIC" or existing.get("row_no") != row_no
                        or saved.get("row_no") != row_no or saved.get("site_id") != site_for_row(row_no)
                        or saved.get("scheduled_at") != slot.isoformat()
                        or not existing.get("policy_id") or existing["policy_id"] != saved.get("policy_id")):
                    raise ValueError(f"Conflicting existing reservation {existing['_id']}")
                print(json.dumps({"schedule": existing["_id"], "status": existing["status"], "decision": saved}))
                return 0
        if not os.environ.get("CIMIS_API_KEY"):
            parser.error("Fetching field weather requires CIMIS_API_KEY")
        policy = load_policy(args.policy, row_no=row_no)
        snapshot = live_snapshot(server, now, os.environ["CIMIS_API_KEY"], policy)

    decision = decide(policy, now, snapshot, public_example=public_example)
    if args.enqueue:
        slot = datetime.fromisoformat(decision["scheduled_at"])
        doc = enqueue_drlic_schedule(
            server["irrigation_schedules"], slot, decision["duration_mins"], row_no=row_no,
            policy_id=policy.policy_id, decision=decision,
        )
        print(json.dumps({"schedule": doc["_id"], "status": doc["status"], "decision": doc["decision"]}))
    else:
        print(json.dumps(decision, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
