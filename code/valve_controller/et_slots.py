from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


ORCHARD = ZoneInfo("America/Los_Angeles")
LOCAL_STAMP = "%Y-%m-%d-%H-%M-%S"
ET_KIND = "weekly_et"
PENDING = ("REQUESTED", "SCHEDULED")


def et_slot(day):
    if type(day) is not date:
        raise ValueError("ET irrigation day must be an orchard calendar date")
    return datetime.combine(day, time.min, tzinfo=ORCHARD)


def et_schedule_id(day, valve_type):
    if valve_type not in ("TRAD", "AI"):
        raise ValueError("Expected TRAD or AI for the ET schedule")
    return f"{et_slot(day):{LOCAL_STAMP}}-ET-{valve_type}"


def et_request(day, valve_type, duration_mins):
    if type(duration_mins) is not int or duration_mins < 0:
        raise ValueError("ET duration must be a nonnegative integer")
    slot = et_slot(day)
    return {
        "_id": et_schedule_id(day, valve_type), "schedule_kind": ET_KIND, "planned_by": "system",
        "valve_type": valve_type, "scheduled_at": slot.isoformat(),
        "requested_start_time": slot.astimezone().strftime(LOCAL_STAMP),
        "duration_mins": duration_mins, "status": "REQUESTED" if duration_mins else "NO_IRRIGATION",
    }


def has_et_marker(doc):
    return (doc.get("schedule_kind") == ET_KIND or
            str(doc.get("_id", "")).endswith(("-ET-TRAD", "-ET-AI")))


def et_requested_instant(doc):
    if (doc.get("schedule_kind") != ET_KIND or doc.get("planned_by") != "system" or
            doc.get("row_no") not in (None, -1, "-1")):
        raise ValueError("Invalid automatic ET request provenance")
    stamp = datetime.fromisoformat(doc["scheduled_at"])
    if stamp.utcoffset() is None:
        raise ValueError("Automatic ET scheduled_at must include its UTC offset")
    day = stamp.astimezone(ORCHARD).date()
    slot = et_slot(day)
    if (doc["_id"] != et_schedule_id(day, doc.get("valve_type")) or
            stamp.astimezone(timezone.utc) != slot.astimezone(timezone.utc)):
        raise ValueError("Automatic ET request does not identify the orchard midnight slot")
    return slot


def is_et_request(doc):
    if not has_et_marker(doc):
        return False
    try:
        et_requested_instant(doc)
    except (TypeError, ValueError, KeyError):
        return False
    return True


def legacy_et_keys(day, valve_type):
    old = et_slot(day) + timedelta(minutes=30)
    if valve_type not in ("TRAD", "AI"):
        raise ValueError("Expected TRAD or AI for the ET schedule")
    return tuple(dict.fromkeys(f"{stamp:{LOCAL_STAMP}}-{valve_type}" for stamp in (old, old.astimezone())))


def manual_et_slot(schedules, slot, valve_type):
    stamp = slot.astimezone().strftime(LOCAL_STAMP)
    doc = schedules.get(f"{stamp}-{valve_type}")
    if (doc and doc.get("valve_type") == valve_type and doc.get("row_no") in (None, -1, "-1")
            and doc.get("requested_start_time") == stamp and not is_legacy_et_request(doc)
            and (doc.get("status") in (*PENDING, "VALVE_OPENING", "VALVE_ON_ACK", "VALVE_OPENED",
                                       "VALVE_OFF_ACK", "VALVE_OFF_NO_ACK", "VALVE_CLOSED")
                 or doc.get("actual_start_at") or doc.get("actual_start_time"))):
        return doc
    return None


def is_legacy_et_request(doc):
    valve = doc.get("valve_type")
    stamp = doc.get("requested_start_time")
    if (valve not in ("TRAD", "AI") or doc.get("planned_by") != "system" or
            doc.get("schedule_kind") is not None or doc.get("row_no") not in (None, -1, "-1") or
            not isinstance(stamp, str) or doc.get("_id") != f"{stamp}-{valve}"):
        return False
    try:
        local = datetime.strptime(stamp, LOCAL_STAMP)
    except ValueError:
        return False
    return time(0, 30) in (local.time(), local.astimezone(ORCHARD).time())


def retire_legacy_et(schedules, doc):
    for _ in range(2):
        if not is_legacy_et_request(doc) or any(doc.get(k) for k in
                ("actual_start_at", "actual_start_time", "actual_stop_at", "actual_stop_time", "backup_off_at")):
            return False
        if doc.get("status") == "SUPERSEDED":
            return True
        if doc.get("status") not in PENDING:
            return False
        try:
            schedules.save({**doc, "status": "SUPERSEDED"})
            return True
        except Exception:
            current = schedules.get(doc["_id"])
            if current is None or current.get("_rev") == doc.get("_rev"):
                raise
            doc = current
    return False
