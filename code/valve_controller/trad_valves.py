from datetime import datetime, timedelta, timezone
import math


OWNER_ID = "trad_main"
LOCAL_TIME = "%Y-%m-%d-%H-%M-%S"


def is_trad_main(doc):
    return doc.get("valve_type") == "TRAD" and doc.get("row_no") in (None, -1, "-1")


def _record(schedules, doc, status, **fields):
    if doc is not None:
        doc.update(status=status, **fields)
        schedules.save(doc)


def _record_closed(schedules, doc, stopped):
    _record(schedules, doc, "VALVE_CLOSED", actual_stop_at=stopped.isoformat(),
            actual_stop_time=stopped.astimezone().strftime(LOCAL_TIME))


def _release(schedules, owners, owner, doc):
    stopped = datetime.now(timezone.utc)
    owner.update(active=False, actual_stop_at=stopped.isoformat())
    owners.save(owner)
    _record_closed(schedules, doc, stopped)


def _claim(owners, previous, key, **fields):
    owner = {"_id": OWNER_ID, "request_key": key, "active": True, **fields}
    if previous is not None:
        owner["_rev"] = previous["_rev"]
    owners.save(owner)
    return owner


def _close(controller, schedules, owners, owner, doc, schedule_off, *, opening_error=None):
    key = owner["request_key"]
    try:
        try:
            controller.close(with_ai=False)
        except Exception as exc:
            print(f"{key}: TRAD close command returned an error: {exc}")
        if (controller.check_status() or {}).get("Trad Valve State") != "closed":
            raise RuntimeError("Could not confirm that the TRAD valve closed")
    except Exception as exc:
        error = f"{opening_error}; {exc}" if opening_error else str(exc)
        print(f"{key}: {error}")
        attempts = owner.get("off_retry_count", 0)
        if attempts < 2:
            owner["off_retry_count"] = attempts + 1
            try:
                if not schedule_off(datetime.now(timezone.utc) + timedelta(minutes=1), key):
                    raise RuntimeError("OFF retry was not accepted")
            except Exception as retry_error:
                error += f"; {retry_error}"
        owner.update(active=True, execution_error=error)
        owners.save(owner)
        _record(schedules, doc, "VALVE_OFF_NO_ACK", execution_error=error)
        return False

    _release(schedules, owners, owner, doc)
    return True


def open_trad(controller, schedules, owners, doc, schedule_off, *, deadline=None):
    key = doc["_id"]
    if doc["status"] not in ("SCHEDULED", "REQUESTED"):
        return doc["status"] in ("VALVE_OPENED", "VALVE_CLOSED", "NO_IRRIGATION") and not doc.get("startup_error")
    duration = doc.get("duration_mins")
    try:
        if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("Invalid TRAD irrigation duration")
        owner = owners.get(OWNER_ID)
        if owner and owner["request_key"] == key:
            raise RuntimeError("This TRAD slot was already claimed")
        state = controller.check_status() or {}
        if state.get("Trad Valve State") != "closed":
            raise RuntimeError("TRAD must be confirmed closed before a new run")
        if owner and owner["active"]:
            _release(schedules, owners, owner, schedules.get(owner["request_key"]))
        max_run = math.ceil(duration)
        if not controller.set_max_run(max_run_mins=max_run, with_ai=False):
            raise RuntimeError("The TRAD device did not accept the maximum run time")
        if "TRAD max run minutes" in state:
            readback = controller.check_status() or {}
            if float(readback.get("TRAD max run minutes", -1)) != max_run:
                raise RuntimeError("The TRAD device reported a different maximum run time")
        backup = datetime.now(timezone.utc) + timedelta(minutes=duration + 1)
        if not schedule_off(backup, key):
            raise RuntimeError("Could not register the backup TRAD OFF job")
    except Exception as exc:
        print(f"{key}: {exc}")
        _record(schedules, doc, "VALVE_ON_NO_ACK", execution_error=str(exc))
        return False

    was_requested = doc["status"] == "REQUESTED"
    try:
        _record(schedules, doc, "VALVE_OPENING", backup_off_at=backup.isoformat())
    except Exception:
        latest = schedules.get(key)
        if not (was_requested and latest and latest["status"] == "SCHEDULED" and is_trad_main(latest)
                and latest["duration_mins"] == duration and latest.get("planned_by") == doc.get("planned_by")):
            raise
        doc = latest
        _record(schedules, doc, "VALVE_OPENING", backup_off_at=backup.isoformat())
    try:
        owner = _claim(owners, owner, key, backup_off_at=backup.isoformat())
    except Exception as exc:
        print(f"{key}: could not reserve the TRAD main: {exc}")
        _record(schedules, doc, "VALVE_ON_NO_ACK", execution_error=str(exc))
        return False
    try:
        if deadline is None:
            acknowledged = controller.open(with_ai=False)
        else:
            acknowledged = (controller.open(with_ai=False, deadline=deadline)
                            if datetime.now(timezone.utc) < deadline else None)
            if acknowledged is None:
                owner.update(active=False, never_started=True)
                owners.save(owner)
                _record(schedules, doc, "MISSED")
                return True
        if not acknowledged or (controller.check_status() or {}).get("Trad Valve State") != "open":
            raise RuntimeError("Could not confirm that the TRAD valve opened")
        opened = datetime.now(timezone.utc)
        stop = opened + timedelta(minutes=duration)
        doc.update(actual_start_at=opened.isoformat(), actual_start_time=opened.astimezone().strftime(LOCAL_TIME),
                   stop_at=stop.isoformat())
        if not schedule_off(stop, key):
            raise RuntimeError("Could not register the timed TRAD OFF job")
        _record(schedules, doc, "VALVE_OPENED")
    except Exception as exc:
        if owner.get("never_started"):
            raise
        print(f"{key}: closing TRAD after unsuccessful startup: {exc}")
        doc["startup_error"] = doc["execution_error"] = str(exc)
        _close(controller, schedules, owners, owner, doc, schedule_off, opening_error=exc)
        return False
    return True


def close_trad(controller, schedules, owners, key, doc, schedule_off):
    owner = owners.get(OWNER_ID)
    if owner and owner["request_key"] == key:
        if owner["active"]:
            return _close(controller, schedules, owners, owner, doc, schedule_off)
        if owner.get("never_started"):
            if doc is not None and doc.get("status") != "MISSED":
                _record(schedules, doc, "MISSED")
            return True
        if doc is not None and doc.get("status") != "VALVE_CLOSED":
            stop = datetime.fromisoformat(owner["actual_stop_at"])
            _record_closed(schedules, doc, stop)
        return True
    if owner and owner["active"]:
        print(f"{key}: ignoring old OFF; {owner['request_key']} owns TRAD")
        return True
    if doc is None:
        return False
    if doc.get("backup_off_at") or doc["status"] not in (
            "VALVE_OPENED", "VALVE_ON_ACK", "VALVE_OFF_ACK", "VALVE_OFF_NO_ACK"):
        return True
    owner = _claim(owners, owner, key)
    return _close(controller, schedules, owners, owner, doc, schedule_off)
