import argparse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

if __package__:
    from .et_slots import ET_KIND, et_requested_instant, has_et_marker, is_legacy_et_request, retire_legacy_et
    from .scheduler import Scheduler
    from .trad_valves import is_trad_main
else:
    from et_slots import ET_KIND, et_requested_instant, has_et_marker, is_legacy_et_request, retire_legacy_et
    from scheduler import Scheduler
    from trad_valves import is_trad_main


ORCHARD_TZ = ZoneInfo("America/Los_Angeles")
LOCAL_TIME_FORMAT = "%Y-%m-%d-%H-%M-%S"
LOOKAHEAD = timedelta(hours=2)
MPPI_START_WINDOW = timedelta(minutes=5)
MPPI_ROWS = (3, 7)


def is_field_drlic(doc):
    return doc.get("planned_by") == "DRLIC" and bool(doc.get("policy_id"))


def is_field_mppi(doc):
    return doc.get("planned_by") == "MPPI-Algorithm" and bool(doc.get("policy_id"))


def mppi_policy_matches_row(policy_id, row):
    if not isinstance(policy_id, str) or not policy_id.strip():
        return False
    for model_row in MPPI_ROWS:
        if policy_id.startswith(f"row{model_row}-gp-"):
            return model_row == row
    return True


def mppi_schedule_id(slot, row_no=3):
    if type(row_no) is not int or row_no not in MPPI_ROWS:
        raise ValueError("MPPI row_no must be 3 or 7")
    if slot.utcoffset() is None:
        raise ValueError("MPPI scheduled_at must include a UTC offset")
    instant = slot.astimezone(timezone.utc)
    if instant.minute or instant.second or instant.microsecond:
        raise ValueError("MPPI actions must start on the hour")
    return f"{instant.strftime(LOCAL_TIME_FORMAT)}Z-MPPI-R{row_no}"


def enqueue_mppi_schedule(schedules, scheduled_at, duration_mins, *, policy_id, decision, row_no=3):
    doc_id = mppi_schedule_id(scheduled_at, row_no)
    start = scheduled_at.astimezone(ORCHARD_TZ)
    if type(duration_mins) is not int or not 0 <= duration_mins <= 60:
        raise ValueError("MPPI duration_mins must be an integer from 0 to 60")
    if not isinstance(policy_id, str) or not policy_id.strip() or not isinstance(decision, dict):
        raise ValueError("MPPI requires a policy_id and decision metadata")
    if (decision.get("row_no", row_no) != row_no or decision.get("duration_mins", duration_mins) != duration_mins
            or decision.get("policy_id", policy_id) != policy_id or not mppi_policy_matches_row(policy_id, row_no)):
        raise ValueError(f"MPPI decision and Row {row_no} action or policy disagree")
    if "scheduled_at" in decision:
        reported = datetime.fromisoformat(decision["scheduled_at"])
        if reported.utcoffset() is None or reported.astimezone(timezone.utc) != start.astimezone(timezone.utc):
            raise ValueError("MPPI decision and scheduled hour disagree")
    host_stamp = start.astimezone().strftime(LOCAL_TIME_FORMAT)
    legacy_keys = [f"{host_stamp}-AI", f"{host_stamp}-AI-R{row_no}"]
    for legacy_key in legacy_keys:
        legacy = schedules.get(legacy_key)
        if legacy and str(legacy.get("row_no")) == str(row_no) and not supersede_unstarted_request(schedules, legacy):
            raise ValueError(f"An existing Row {row_no} schedule occupies {host_stamp}")
    plan = {"_id": doc_id, "valve_type": "AI", "row_no": row_no, "planned_by": "MPPI-Algorithm",
            "policy_id": policy_id, "duration_mins": duration_mins}
    request = {**plan, "requested_start_time": host_stamp,
               "decision": {**decision, "scheduled_at": start.isoformat(), "row_no": row_no, "policy_id": policy_id},
               "status": "REQUESTED" if duration_mins else "NO_IRRIGATION"}
    try:
        schedules.save(request)
        return request
    except Exception:
        existing = schedules.get(doc_id)
        if existing is None:
            raise
    if any(existing.get(k) != v for k, v in plan.items()):
        raise ValueError(f"Conflicting Row {row_no} action for {start.isoformat()}")
    return existing


def _is_retired_drlic_row_request(doc):
    if doc.get("valve_type") != "AI" or str(doc.get("row_no")) not in {"1", "9"} or is_field_drlic(doc):
        return False
    planner = str(doc.get("planned_by", "")).lower().replace("_", "-")
    return planner.startswith("sensor-based") or planner in {"drlic", "trad-derived", "mppi-algorithm"}


def is_retired_row1_request(doc):
    return str(doc.get("row_no")) == "1" and _is_retired_drlic_row_request(doc)


def is_retired_request(doc):
    legacy_mppi = (doc.get("valve_type") == "AI" and str(doc.get("row_no")) in {"3", "7"}
                   and doc.get("planned_by") == "MPPI-Algorithm" and not doc.get("policy_id"))
    return legacy_mppi or _is_retired_drlic_row_request(doc)


def supersede_unstarted_request(schedules, doc):
    for _ in range(2):
        if not is_retired_request(doc) or any(doc.get(k) for k in
                ("actual_start_at", "actual_start_time", "actual_stop_at", "actual_stop_time")):
            return False
        if doc.get("status") == "SUPERSEDED":
            return True
        if doc.get("status") not in ("REQUESTED", "SCHEDULED"):
            return False
        previous_revision = doc.get("_rev")
        doc["status"] = "SUPERSEDED"
        try:
            schedules.save(doc)
            return True
        except Exception:
            latest = schedules.get(doc["_id"])
            if not latest or latest.get("_rev") == previous_revision:
                raise
            doc = latest
    return False


def requested_instant(doc):
    if has_et_marker(doc):
        return et_requested_instant(doc)
    if is_field_drlic(doc) or is_field_mppi(doc):
        stamp = datetime.fromisoformat(doc["decision"]["scheduled_at"])
        if stamp.utcoffset() is None:
            raise ValueError("scheduled_at must have a UTC offset")
        return stamp
    return datetime.strptime(doc["requested_start_time"], LOCAL_TIME_FORMAT)


def enqueue_schedule(scheduler, request_doc, irr_req_db, *, immediate=False):
    if is_legacy_et_request(request_doc):
        retire_legacy_et(irr_req_db, request_doc)
        return
    if is_retired_request(request_doc):
        supersede_unstarted_request(irr_req_db, request_doc)
        return
    if request_doc.get("status") != "REQUESTED":
        return
    start_time = requested_instant(request_doc)
    duration = request_doc["duration_mins"]
    key = request_doc["_id"]
    submitted = (scheduler.schedule_irrigation_now(duration, key) if immediate
                 else scheduler.schedule_irrigation(start_time, duration, key))
    if not submitted:
        return False
    request_doc["status"] = "SCHEDULED"
    try:
        irr_req_db.save(request_doc)
    except Exception:
        existing = irr_req_db.get(key)
        if (has_et_marker(request_doc) and existing and existing.get("status") != "REQUESTED" and
                existing.get("scheduled_at") == request_doc.get("scheduled_at")):
            return True
        if (is_trad_main(request_doc) and existing and is_trad_main(existing) and existing.get("backup_off_at")
                and existing.get("duration_mins") == duration and existing.get("status") != "REQUESTED"):
            return True
        if not (is_field_mppi(request_doc) and existing and existing.get("status") != "REQUESTED"
                and existing.get("policy_id") == request_doc["policy_id"]):
            raise
    return True


def _dispatch_field(schedules, scheduler, now, planners, *, row_no=None):
    now = now.astimezone(timezone.utc)
    end = now + LOOKAHEAD
    lower_date = now.astimezone(ORCHARD_TZ).date()
    upper_date = end.astimezone(ORCHARD_TZ).date() + timedelta(days=1)
    selector = {
        "status": "REQUESTED", "planned_by": {"$in": planners}, "policy_id": {"$exists": True},
        "decision.scheduled_at": {"$gte": lower_date.isoformat(), "$lt": upper_date.isoformat()},
    }
    if row_no is not None:
        selector["row_no"] = row_no
    candidates = schedules.find({"selector": selector, "limit": 50})
    submitted = 0
    for doc in candidates:
        try:
            target = requested_instant(doc).astimezone(timezone.utc)
        except (KeyError, ValueError, TypeError) as error:
            print(f"Invalid field start time in {doc['_id']}: {error}")
            continue
        immediate = is_field_mppi(doc) and target <= now
        if immediate and now - target >= MPPI_START_WINDOW:
            doc["status"] = "MISSED"
            schedules.save(doc)
        elif immediate or now <= target <= end:
            try:
                if enqueue_schedule(scheduler, doc, schedules, immediate=immediate):
                    submitted += 1
                else:
                    planner = "MPPI" if is_field_mppi(doc) else "DRLIC"
                    raise RuntimeError(f"Failed to submit {planner} job {doc['_id']}")
            except Exception as error:
                if row_no is not None:
                    raise
                print(f"Failed to dispatch {doc['_id']}: {error}")
    return submitted


def dispatch_drlic(schedules, scheduler, now, *, row_no=None):
    if row_no is not None and (type(row_no) is not int or row_no not in (1, 9)):
        raise ValueError("DRLIC row_no must be 1 or 9")
    return _dispatch_field(schedules, scheduler, now, ["DRLIC"], row_no=row_no)


def dispatch_mppi(schedules, scheduler, now, *, row_no=3):
    if type(row_no) is not int or row_no not in MPPI_ROWS:
        raise ValueError("MPPI row_no must be 3 or 7")
    return _dispatch_field(schedules, scheduler, now, ["MPPI-Algorithm"], row_no=row_no)


def dispatch_legacy(schedules, scheduler, now):
    instant = now.astimezone(timezone.utc)
    end = instant + LOOKAHEAD
    lower = now.astimezone().strftime(LOCAL_TIME_FORMAT)
    upper = end.astimezone().strftime(LOCAL_TIME_FORMAT)
    orchard_dates = {"$gte": instant.astimezone(ORCHARD_TZ).date().isoformat(),
                     "$lt": (end.astimezone(ORCHARD_TZ).date() + timedelta(days=1)).isoformat()}
    docs = schedules.find({"selector": {"$or": [
        {"schedule_kind": ET_KIND, "status": "REQUESTED", "scheduled_at": orchard_dates},
        {"requested_start_time": {"$gte": lower, "$lte": upper}, "$or": [
            {"status": "REQUESTED"},
            {"status": "SCHEDULED", "valve_type": {"$in": ["AI", "TRAD"]}, "planned_by": "system"},
            {"status": "SCHEDULED", "valve_type": "AI", "row_no": {"$in": [3, "3", 7, "7"]},
             "planned_by": "MPPI-Algorithm"}]},
    ]}, "limit": 50})
    for doc in sorted(docs, key=lambda item: item["_id"]):
        if has_et_marker(doc):
            try:
                target = et_requested_instant(doc).astimezone(timezone.utc)
            except (KeyError, ValueError, TypeError) as error:
                print(f"Invalid automatic ET request {doc['_id']}: {error}")
                continue
            if not instant <= target <= end:
                continue
        if not (is_field_drlic(doc) or is_field_mppi(doc)):
            enqueue_schedule(scheduler, doc, schedules)


def process_schedules(schedules, scheduler, maintain_weekly, *, now=None):
    _dispatch_field(schedules, scheduler, now or datetime.now(timezone.utc), ["DRLIC", "MPPI-Algorithm"])
    try:
        maintain_weekly()
    finally:
        dispatch_legacy(schedules, scheduler, now or datetime.now(timezone.utc))


def main():
    from schedule_util import add_new_weekly_schedules, update_curr_week_et_schedule
    from utils.db_utils import get_connected_server, get_db

    parser = argparse.ArgumentParser(description="Dispatch queued valve requests and maintain the traditional weekly ET schedules.")
    parser.add_argument("--dbuser", type=str, help="Database User")
    parser.add_argument("--dbpass", type=str, help="Database Pass")
    args = parser.parse_args()
    server = get_connected_server(args.dbuser, args.dbpass)
    schedules = get_db(server=server, db_name="irrigation_schedules")

    def maintain_weekly():
        add_new_weekly_schedules(server)
        update_curr_week_et_schedule(server)

    process_schedules(schedules, Scheduler(), maintain_weekly)


if __name__ == "__main__":
    main()
