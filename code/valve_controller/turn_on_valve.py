from valve_controller import ValveController
from scheduler import Scheduler
from utils.db_utils import get_connected_server, get_db, save_doc
import sys
import argparse
from datetime import datetime, timedelta, timezone
import time
from couchdb.http import ResourceConflict
from et_slots import (PENDING, et_requested_instant, has_et_marker, is_legacy_et_request, manual_et_slot,
                      retire_legacy_et)
from drlic_valves import open_field_row, shared_max_run, valve_worker_lock, verify_row9_route
from schedule_irrigation import is_field_drlic, is_field_mppi, is_retired_request, supersede_unstarted_request
from trad_valves import is_trad_main, open_trad


def schedule_closing(curr_time, duration_mins, request_key):
    scheduler = Scheduler()
    stop_time = curr_time + timedelta(minutes=duration_mins)
    scheduler.schedule_irrigation_off(stop_time, request_key)


def upsert_valve_queue_with_retry(valve_queue_db, row_key, sched_doc, max_retries=5, backoff=0.2):
    for attempt in range(max_retries):
        try:
            valve_queue_doc = valve_queue_db.get("valve_queue") or {"_id": "valve_queue", "ai_queue": {}}

            ai_queue = valve_queue_doc.get("ai_queue", {})
            ai_queue[row_key] = sched_doc
            valve_queue_doc["ai_queue"] = ai_queue

            valve_queue_db.save(valve_queue_doc)
            return True
        except ResourceConflict:
            time.sleep(backoff * (attempt + 1))
    return False


def prepare_et_on(schedules, doc, dispatched_at):
    for _ in range(2):
        if (doc.get("status") not in PENDING or any(doc.get(k) for k in
                ("actual_start_time", "actual_start_at", "actual_stop_time", "actual_stop_at", "backup_off_at"))):
            return None
        target = et_requested_instant(doc).astimezone(timezone.utc)
        duration = doc.get("duration_mins")
        if type(duration) is not int or duration < 0:
            raise ValueError("Invalid automatic ET duration")
        elapsed = dispatched_at.astimezone(timezone.utc) - target
        if elapsed < timedelta(0):
            return None
        if not duration:
            status = "NO_IRRIGATION"
        elif elapsed >= timedelta(minutes=1):
            status = "MISSED"
        elif manual_et_slot(schedules, target, doc["valve_type"]):
            status = "SUPERSEDED"
        elif doc["valve_type"] == "TRAD":
            return doc
        else:
            status = "VALVE_OPENING"
        try:
            schedules.save({**doc, "status": status})
        except Exception:
            current = schedules.get(doc["_id"])
            if current is None or current.get("_rev") == doc.get("_rev"):
                raise
            doc = current
            continue
        return schedules[doc["_id"]] if status == "VALVE_OPENING" else None
    raise RuntimeError(f"Automatic ET request {doc['_id']} changed during admission")


def open_et_mirror(controller, schedules, queue, doc, deadline, clock, schedule_off):
    key, duration = doc["_id"], doc["duration_mins"]
    max_run = shared_max_run(queue, duration)
    if not controller.set_max_run(max_run_mins=max_run, with_ai=True):
        schedules.save({**doc, "status": "VALVE_ON_NO_ACK", "execution_error": "Could not set AI max run"})
        return False
    unsent = False
    try:
        acknowledged = controller.open(with_ai=True, deadline=deadline) if clock() < deadline else None
        if acknowledged is None:
            unsent = True
            schedules.save({**doc, "status": "MISSED"})
            return True
        if not acknowledged or (controller.check_status() or {}).get("AI Valve State") != "open":
            raise RuntimeError("Could not confirm that the ET AI main opened")
        opened = clock()
        doc.update(actual_start_at=opened.isoformat(), actual_start_time=opened.astimezone().strftime("%Y-%m-%d-%H-%M-%S"))
        if not schedule_off(opened + timedelta(minutes=duration), key):
            raise RuntimeError("Could not register the ET AI main OFF job")
        doc["status"] = "VALVE_OPENED"
        schedules.save(doc)
        return True
    except Exception as exc:
        if unsent:
            raise
        doc.update(status="VALVE_ON_NO_ACK", execution_error=str(exc))
        try:
            if not (queue.get("valve_queue") or {}).get("ai_queue"):
                controller.close(with_ai=True)
                if (controller.check_status() or {}).get("AI Valve State") != "closed":
                    raise RuntimeError("Could not confirm that the ET AI main closed")
        except Exception as close_error:
            doc.update(status="VALVE_OFF_NO_ACK", execution_error=f"{exc}; {close_error}")
            try:
                if not schedule_off(clock() + timedelta(minutes=1), key):
                    raise RuntimeError("ET AI OFF retry was not accepted")
            except Exception as retry_error:
                doc["execution_error"] += f"; {retry_error}"
        schedules.save(doc)
        return False


def main(dispatched_at, *, et_clock=None):
    parser = argparse.ArgumentParser(description="Turns on the valve")
    parser.add_argument("--persist", type=str, help="Persist Data? Y/N")
    parser.add_argument("--request_key", type=str, help="Request Key")
    parser.add_argument("--dbuser", type=str, help="Database User")
    parser.add_argument("--dbpass", type=str, help="Database Pass")
    args = parser.parse_args()

    controller = ValveController()
    acknowledged = False

    if args.persist == "Y":
        db_server = get_connected_server(args.dbuser, args.dbpass)
        irr_sched_db = get_db(server=db_server, db_name="irrigation_schedules")
        valve_queue_db = get_db(server=db_server, db_name="valve_queue")

        sched_doc = irr_sched_db[args.request_key]
        if is_legacy_et_request(sched_doc):
            retire_legacy_et(irr_sched_db, sched_doc)
            return 0
        if has_et_marker(sched_doc):
            sched_doc = prepare_et_on(irr_sched_db, sched_doc, et_clock() if et_clock else dispatched_at)
            if sched_doc is None:
                return 0
            deadline = et_requested_instant(sched_doc).astimezone(timezone.utc) + timedelta(minutes=1)
            schedule_off = Scheduler().schedule_irrigation_off
            if is_trad_main(sched_doc):
                ok = open_trad(controller, irr_sched_db, valve_queue_db, sched_doc, schedule_off, deadline=deadline)
            else:
                clock = et_clock or (lambda: datetime.now(timezone.utc))
                ok = open_et_mirror(controller, irr_sched_db, valve_queue_db, sched_doc, deadline, clock, schedule_off)
            return 0 if ok else 1
        if is_trad_main(sched_doc):
            ok = open_trad(controller, irr_sched_db, valve_queue_db, sched_doc, Scheduler().schedule_irrigation_off)
            return 0 if ok else 1
        if is_retired_request(sched_doc):
            supersede_unstarted_request(irr_sched_db, sched_doc)
            print(f"Ignored retired Row {sched_doc['row_no']} ON request {args.request_key}")
            return 0
        if is_field_drlic(sched_doc) or is_field_mppi(sched_doc):
            ok = open_field_row(controller, irr_sched_db, valve_queue_db, args.request_key,
                                dispatched_at, Scheduler().schedule_irrigation_off)
            return 0 if ok else 1
        valve_type = sched_doc["valve_type"]
        duration_mins = sched_doc["duration_mins"]

        row_no = sched_doc.get("row_no", -1)
        row_key = f"Row-{row_no}"
        with_ai = (valve_type == "AI")
        if with_ai and str(row_no) in {"1", "3", "7", "9"}:
            queue = valve_queue_db.get("valve_queue") or {}
            if queue.get("ai_queue", {}).get(row_key, {}).get("_id") not in (None, args.request_key):
                print(f"Ignored ON for {args.request_key}; another job owns {row_key}")
                return 1
            if str(row_no) == "9":
                sched_doc["execution_row_port"] = verify_row9_route(controller)
        max_run_mins = shared_max_run(valve_queue_db, duration_mins) if with_ai else duration_mins + 60

        controller.set_max_run(max_run_mins=max_run_mins, with_ai=with_ai)
        acknowledged = controller.open(with_ai=with_ai)
        print(f"Valve ON acknowledged? {acknowledged}")

        if acknowledged:
            sched_doc["status"] = "VALVE_ON_ACK"
            save_doc(irr_sched_db, sched_doc)

            status = controller.check_status()
            valve_state_key = "AI Valve State" if with_ai else "Trad Valve State"

            if status.get(valve_state_key) == "open":
                if row_no != -1:
                    if with_ai and not upsert_valve_queue_with_retry(valve_queue_db, row_key, sched_doc):
                        raise RuntimeError(f"Could not reserve {row_key} before opening its valve")
                    second_acknowledged = controller.open_specific_valve(row_no=row_no)
                    second_status = controller.check_specific_valve_status(row_no=row_no) or {}

                    normalized_second_status = {k.strip(): v for k, v in second_status.items()}

                    row_state_key = f"Row {row_no} Valve State"
                    if normalized_second_status.get(row_state_key) == "open":
                        print(f"The {row_key} {valve_type} valve is OPEN now...")

                        curr_time = datetime.now()
                        curr_timestamp = curr_time.strftime("%Y-%m-%d-%H-%M-%S")
                        sched_doc = irr_sched_db[args.request_key]
                        sched_doc["status"] = "VALVE_OPENED"
                        sched_doc["actual_start_time"] = curr_timestamp
                        save_doc(irr_sched_db, sched_doc)

                        schedule_closing(curr_time, duration_mins, args.request_key)
                        if not upsert_valve_queue_with_retry(valve_queue_db, row_key, sched_doc):
                            print(f"[WARN] {row_key} is open; could not refresh its queue record")
                    else:
                        sched_doc = irr_sched_db[args.request_key]
                        sched_doc["status"] = "VALVE_ON_NO_ACK"
                        save_doc(irr_sched_db, sched_doc)
                        schedule_closing(datetime.now(), 1, args.request_key)
                        return 1
                else:
                    print(f"The {valve_type} valve is OPEN now...")
                    curr_time = datetime.now()
                    curr_timestamp = curr_time.strftime("%Y-%m-%d-%H-%M-%S")
                    sched_doc = irr_sched_db[args.request_key]
                    sched_doc["status"] = "VALVE_OPENED"
                    sched_doc["actual_start_time"] = curr_timestamp
                    save_doc(irr_sched_db, sched_doc)
                    schedule_closing(curr_time, duration_mins, args.request_key)
            else:
                sched_doc = irr_sched_db[args.request_key]
                sched_doc["status"] = "VALVE_ON_NO_ACK"
                save_doc(irr_sched_db, sched_doc)
        else:
            sched_doc["status"] = "VALVE_ON_NO_ACK"
            save_doc(irr_sched_db, sched_doc)

    else:
        acknowledged = controller.open(with_ai=True)
        duration_mins = 1
        if acknowledged:
            print(f"Valve ON acknowledged? {acknowledged}")
            status = controller.check_status()
            if status.get("AI Valve State") == "open":
                print("The AI valve is OPEN now...")
                curr_time = datetime.now()
                schedule_closing(curr_time, duration_mins, args.request_key)

    return 0 if acknowledged else 1


if __name__ == "__main__":
    dispatched_at = datetime.now(timezone.utc)
    with valve_worker_lock():
        sys.exit(main(dispatched_at, et_clock=lambda: datetime.now(timezone.utc)))
