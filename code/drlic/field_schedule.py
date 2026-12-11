from datetime import datetime, timezone
from zoneinfo import ZoneInfo


DRLIC_ROWS = (1, 9)
ORCHARD = ZoneInfo("America/Los_Angeles")


def drlic_schedule_ids(start_time, row_no):
    if type(row_no) is not int or row_no not in DRLIC_ROWS:
        raise ValueError("DRLIC supports Row 1 and Row 9")
    if start_time.utcoffset() is None:
        raise ValueError("DRLIC scheduled_at must include a UTC offset")
    local = start_time.astimezone(ORCHARD)
    if local.fold or local.hour != 1 or local.minute or local.second or local.microsecond:
        raise ValueError("Expected the first 01:00 orchard slot for DRLIC")
    stamps = (start_time.astimezone(), local, start_time.astimezone(timezone.utc))
    return tuple(dict.fromkeys(f"{stamp:%Y-%m-%d-%H-%M-%S}-AI-R{row_no}" for stamp in stamps))


def drlic_schedule_id(start_time, row_no):
    return drlic_schedule_ids(start_time, row_no)[0]


def find_drlic_schedule(schedules_db, start_time, row_no):
    for key in drlic_schedule_ids(start_time, row_no):
        existing = schedules_db.get(key)
        if existing is not None:
            return existing
    return None


def drlic_policy_matches_row(policy_id, row_no):
    if not isinstance(policy_id, str) or not policy_id.strip():
        return False
    return all(not policy_id.startswith(f"row{row}-drlic-ppo-") or row == row_no for row in DRLIC_ROWS)


def enqueue_drlic_schedule(schedules_db, start_time: datetime, duration_mins: int,
                           row_no: int, *, policy_id: str, decision=None):
    if type(duration_mins) is not int or duration_mins < 0:
        raise ValueError("duration_mins must be a nonnegative integer")
    if decision is not None and not isinstance(decision, dict):
        raise ValueError("decision metadata must be a dictionary")
    decision = dict(decision or {})
    if start_time.utcoffset() is None:
        if "scheduled_at" in decision:
            reported = datetime.fromisoformat(decision["scheduled_at"])
            if reported.utcoffset() is None or start_time not in (
                    reported.astimezone().replace(tzinfo=None), reported.astimezone(ORCHARD).replace(tzinfo=None)):
                raise ValueError("DRLIC decision and naive scheduled slot disagree")
            start_time = reported
        else:
            start_time = start_time.astimezone()
    doc_id = drlic_schedule_id(start_time, row_no)
    if not drlic_policy_matches_row(policy_id, row_no):
        raise ValueError(f"policy_id must identify the checkpoint that produced the Row {row_no} action")
    start = start_time.astimezone(ORCHARD)
    if (decision.get("row_no", row_no) != row_no or decision.get("policy_id", policy_id) != policy_id
            or decision.get("duration_mins", duration_mins) != duration_mins):
        raise ValueError(f"DRLIC decision disagrees with the Row {row_no} action or policy")
    if "scheduled_at" in decision:
        reported = datetime.fromisoformat(decision["scheduled_at"])
        if reported.utcoffset() is None or reported.astimezone(timezone.utc) != start.astimezone(timezone.utc):
            raise ValueError("DRLIC decision and scheduled slot disagree")
    decision.update(row_no=row_no, policy_id=policy_id, scheduled_at=start.isoformat())
    timestamp = start_time.astimezone().strftime("%Y-%m-%d-%H-%M-%S")
    plan = {
        "requested_start_time": timestamp,
        "valve_type": "AI",
        "row_no": row_no,
        "planned_by": "DRLIC",
        "policy_id": policy_id,
        "duration_mins": duration_mins,
    }

    request = {
        "_id": doc_id,
        **plan,
        "decision": decision,
        "status": "REQUESTED" if duration_mins else "NO_IRRIGATION",
    }

    existing = find_drlic_schedule(schedules_db, start_time, row_no)
    if existing is None:
        try:
            schedules_db.save(request)
            return request
        except Exception:
            existing = schedules_db.get(doc_id)
            if existing is None:
                raise
    if any(existing.get(key) != value for key, value in plan.items() if key != "requested_start_time"):
        raise ValueError(f"Conflicting irrigation request for row {row_no} at {timestamp} ({doc_id})")
    return existing
