from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
if __package__:
    from .schedule_irrigation import is_field_drlic, is_field_mppi, mppi_policy_matches_row, mppi_schedule_id, MPPI_START_WINDOW
else:
    import sys
    code_root = str(Path(__file__).resolve().parents[1])
    if code_root not in sys.path:
        sys.path.append(code_root)
    from schedule_irrigation import is_field_drlic, is_field_mppi, mppi_policy_matches_row, mppi_schedule_id, MPPI_START_WINDOW
from drlic.field_schedule import drlic_policy_matches_row, drlic_schedule_ids


LOCAL_TIME = "%Y-%m-%d-%H-%M-%S"
WATCHDOG_MARGIN_MINS = 60


@contextmanager
def valve_worker_lock():
    import fcntl

    with (Path.home() / ".irrigation-valve-worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _queue(db):
    doc = db.get("valve_queue")
    return doc if doc is not None else {"_id": "valve_queue", "ai_queue": {}}


def shared_max_run(queue_db, duration):
    active = _queue(queue_db).get("ai_queue", {}).values()
    return max([duration] + [int(job["duration_mins"]) for job in active]) + WATCHDOG_MARGIN_MINS


def _field_row(doc):
    row = doc.get("row_no")
    if type(row) is not int or doc.get("valve_type") != "AI":
        raise ValueError("Field request has an invalid policy, row or valve")
    if is_field_mppi(doc):
        decision = doc["decision"]
        expected_key = mppi_schedule_id(datetime.fromisoformat(decision["scheduled_at"]), row)
        if (doc["_id"] != expected_key or decision.get("row_no", row) != row
                or decision.get("policy_id", doc["policy_id"]) != doc["policy_id"]
                or not mppi_policy_matches_row(doc["policy_id"], row)):
            raise ValueError("MPPI request row, slot or policy disagrees with its decision")
    elif is_field_drlic(doc):
        decision = doc["decision"]
        expected_keys = drlic_schedule_ids(datetime.fromisoformat(decision["scheduled_at"]), row)
        if (doc["_id"] not in expected_keys or decision.get("row_no", row) != row
                or decision.get("policy_id", doc["policy_id"]) != doc["policy_id"]
                or not drlic_policy_matches_row(doc["policy_id"], row)):
            raise ValueError("DRLIC request row, slot or policy disagrees with its decision")
    else:
        raise ValueError("Field request has an invalid policy, row or valve")
    return row


def _row_state(controller, row):
    status = controller.check_specific_valve_status(row_no=row) or {}
    return next((v for k, v in status.items() if k.strip() == f"Row {row} Valve State"), None)


def verify_row9_route(controller, expected_port=None):
    port = controller.row_valve_port(9)
    if expected_port is not None and port != expected_port:
        raise ValueError("ROW9_VALVE_PORT changed after the valve was reserved")
    if _row_state(controller, 9) not in ("closed", "open"):
        raise ValueError("Configured Row 9 endpoint did not report a Row 9 Valve State")
    return port


def _finish(schedules, doc, status, error=None):
    doc["status"] = status
    if error:
        doc["execution_error"] = str(error)
        print(f"{doc['_id']}: {error}")
    schedules.save(doc)
    return not error


def close_field_row(controller, schedules, queue_db, key, schedule_off, *, opening_error=None):
    doc = schedules[key]
    if doc["status"] in ("VALVE_CLOSED", "NO_IRRIGATION", "VALVE_ON_NO_ACK", "SUPERSEDED"):
        return True
    if doc["status"] not in ("VALVE_OPENED", "VALVE_OPENING", "VALVE_OFF_NO_ACK"):
        return False
    row = _field_row(doc)
    row_key = f"Row-{row}"
    try:
        queue = _queue(queue_db)
        rows = queue.get("ai_queue", {})
        owner = rows.get(row_key, {}).get("_id")
        if owner != key:
            if doc.get("actual_stop_time"):
                return _finish(schedules, doc, "VALVE_CLOSED")
            if owner:
                print(f"{key}: ignoring stale OFF because {owner} owns {row_key}")
                return _finish(schedules, doc, "SUPERSEDED")
            raise RuntimeError(f"{row_key} ownership is missing from the queue")
        row_error = None
        try:
            if row == 9:
                verify_row9_route(controller, expected_port=doc.get("execution_row_port"))
            row_closed = controller.close_specific_valve(row_no=row) and _row_state(controller, row) == "closed"
        except Exception as exc:
            if row != 9:
                raise
            row_closed, row_error = False, exc
        if row_closed and not doc.get("actual_stop_at"):
            stopped = datetime.now(timezone.utc)
            doc["actual_stop_time"] = stopped.astimezone().strftime(LOCAL_TIME)
            doc["actual_stop_at"] = stopped.isoformat()
            schedules.save(doc)
        if len(rows) == 1:
            if not controller.close(with_ai=True) or (controller.check_status() or {}).get("AI Valve State") != "closed":
                raise RuntimeError("Could not confirm that the AI main valve closed")
        if not row_closed:
            if row_error is not None:
                raise row_error
            raise RuntimeError(f"Could not confirm that the {row_key} valve closed")
        del rows[row_key]
        queue_db.save(queue)
    except Exception as exc:
        attempts = doc.get("off_retry_count", 0)
        if attempts < 2:
            doc["off_retry_count"] = attempts + 1
            _finish(schedules, doc, "VALVE_OFF_NO_ACK", exc)
            if not schedule_off(datetime.now(timezone.utc) + timedelta(minutes=1), key):
                print(f"{key}: could not queue OFF retry {attempts + 1}")
        else:
            _finish(schedules, doc, "VALVE_OFF_NO_ACK", exc)
        return False

    return _finish(schedules, doc, "VALVE_ON_NO_ACK" if opening_error else "VALVE_CLOSED", opening_error)


def open_field_row(controller, schedules, queue_db, key, dispatched_at, schedule_off):
    doc = schedules[key]
    mppi = is_field_mppi(doc)
    if doc["status"] != "SCHEDULED" and not (mppi and doc["status"] == "REQUESTED"):
        print(f"{key}: ignoring ON for status {doc['status']}")
        return doc["status"] in ("VALVE_OPENED", "VALVE_CLOSED", "NO_IRRIGATION")
    duration = doc.get("duration_mins")
    if type(duration) is not int or duration <= 0 or (mppi and duration > 60):
        return _finish(schedules, doc, "VALVE_ON_NO_ACK", "Invalid field irrigation duration")
    try:
        row = _field_row(doc)
        start = datetime.fromisoformat(doc["decision"]["scheduled_at"])
        if start.utcoffset() is None:
            raise ValueError("Field scheduled_at needs a UTC offset")
        orchard_start = start.astimezone(ZoneInfo("America/Los_Angeles"))
        if orchard_start.minute or orchard_start.second or orchard_start.microsecond:
            raise ValueError("Expected a whole-hour field slot")
        if not mppi and (orchard_start.fold or orchard_start.hour != 1):
            raise ValueError("Expected the first 01:00 orchard slot")
    except (TypeError, ValueError, KeyError) as exc:
        return _finish(schedules, doc, "VALVE_ON_NO_ACK", exc)
    elapsed = dispatched_at.astimezone(timezone.utc) - start.astimezone(timezone.utc)
    if elapsed < timedelta(0):
        print(f"{key}: ignoring early ON")
        return False
    if elapsed >= (MPPI_START_WINDOW if mppi else timedelta(minutes=1)):
        return _finish(schedules, doc, "MISSED", "The reserved irrigation start window elapsed")
    mppi_deadline = start.astimezone(timezone.utc) + MPPI_START_WINDOW
    if mppi and datetime.now(timezone.utc) >= mppi_deadline:
        return _finish(schedules, doc, "MISSED", "The MPPI start window ended while waiting for the worker")
    if row == 9:
        try:
            doc["execution_row_port"] = verify_row9_route(controller)
        except Exception as exc:
            return _finish(schedules, doc, "VALVE_ON_NO_ACK", exc)

    queue = _queue(queue_db)
    rows = queue.setdefault("ai_queue", {})
    row_key = f"Row-{row}"
    if row_key in rows and mppi:
        old_key = rows[row_key].get("_id")
        prior = schedules.get(old_key) if old_key else None
        if prior and is_field_mppi(prior) and prior.get("row_no") == row:
            old_start = datetime.fromisoformat(prior["decision"]["scheduled_at"])
            if (old_start.utcoffset() is not None and
                    old_start.astimezone(timezone.utc) + timedelta(hours=1) <= start.astimezone(timezone.utc)):
                if not close_field_row(controller, schedules, queue_db, old_key, schedule_off):
                    return _finish(schedules, doc, "VALVE_ON_NO_ACK", "Prior MPPI action could not be closed")
                queue = _queue(queue_db)
                rows = queue.setdefault("ai_queue", {})
    if row_key in rows:
        return _finish(schedules, doc, "VALVE_ON_NO_ACK", f"{row_key} already has an active request")
    max_run = shared_max_run(queue_db, duration)
    backup = (start.astimezone(timezone.utc) + timedelta(hours=1, minutes=1) if mppi else
              datetime.now(timezone.utc) + timedelta(minutes=duration + WATCHDOG_MARGIN_MINS))
    try:
        backed_up = schedule_off(backup, key)
    except Exception as exc:
        return _finish(schedules, doc, "VALVE_ON_NO_ACK", exc)
    if not backed_up:
        return _finish(schedules, doc, "VALVE_ON_NO_ACK", "Could not register the backup OFF job")
    def claim(request):
        request.update(backup_off_at=backup.isoformat(), status="VALVE_OPENING")
        schedules.save(request)

    was_requested = doc["status"] == "REQUESTED"
    try:
        claim(doc)
    except Exception:
        latest = schedules[key]
        if not (mppi and was_requested and latest.get("status") == "SCHEDULED"
                and latest.get("policy_id") == doc["policy_id"] and latest.get("decision") == doc["decision"]
                and latest.get("duration_mins") == duration and _field_row(latest) == row):
            raise
        doc = latest
        claim(doc)
    rows[row_key] = {"_id": key, "duration_mins": duration}
    queue_db.save(queue)
    try:
        if mppi and datetime.now(timezone.utc) >= mppi_deadline:
            del rows[row_key]
            queue_db.save(queue)
            return _finish(schedules, doc, "MISSED", "The MPPI start window ended before actuation")
        if not controller.set_max_run(max_run_mins=max_run, with_ai=True):
            raise RuntimeError("Could not set the AI main valve maximum run time")
        if mppi and datetime.now(timezone.utc) >= mppi_deadline:
            raise RuntimeError("The MPPI start window ended before opening the AI main valve")
        if not controller.open(with_ai=True) or (controller.check_status() or {}).get("AI Valve State") != "open":
            raise RuntimeError("Could not confirm that the AI main valve opened")
        if mppi and datetime.now(timezone.utc) >= mppi_deadline:
            raise RuntimeError(f"The MPPI start window ended before opening the {row_key} valve")
        if not controller.open_specific_valve(row_no=row) or _row_state(controller, row) != "open":
            raise RuntimeError(f"Could not confirm that the {row_key} valve opened")

        opened = datetime.now(timezone.utc)
        stop = opened + timedelta(minutes=duration)
        if mppi:
            stop = min(stop, start.astimezone(timezone.utc) + timedelta(hours=1))
            if stop <= opened:
                raise RuntimeError("MPPI control hour elapsed before open confirmation")
        doc["actual_start_at"] = opened.isoformat()
        doc["actual_start_time"] = opened.astimezone().strftime(LOCAL_TIME)
        doc["stop_at"] = stop.isoformat()
        schedules.save(doc)
        if not schedule_off(stop, key):
            raise RuntimeError("Could not register the timed OFF job")
        return _finish(schedules, doc, "VALVE_OPENED")
    except Exception as exc:
        print(f"{key}: ending unsuccessful ON ({exc})")
        return close_field_row(controller, schedules, queue_db, key, schedule_off, opening_error=exc)


open_drlic = open_field_row
close_drlic = close_field_row
