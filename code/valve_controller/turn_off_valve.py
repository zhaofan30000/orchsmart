from valve_controller import ValveController
import sys
from utils.db_utils import get_connected_server, get_db, save_doc
import argparse
from datetime import datetime
import time
from couchdb.http import ResourceConflict
from drlic_valves import close_field_row, valve_worker_lock, verify_row9_route
from scheduler import Scheduler
from schedule_irrigation import is_field_drlic, is_field_mppi, is_retired_request
from trad_valves import close_trad, is_trad_main


def remove_row_from_queue_with_retry(valve_queue_db, row_key, max_retries=5, backoff=0.2):
    for attempt in range(max_retries):
        try:
            valve_queue_doc = valve_queue_db.get("valve_queue") or {"_id": "valve_queue", "ai_queue": {}}

            ai_queue = valve_queue_doc.get("ai_queue", {})
            if row_key in ai_queue:
                del ai_queue[row_key]
            valve_queue_doc["ai_queue"] = ai_queue

            valve_queue_db.save(valve_queue_doc)
            return len(ai_queue)
        except ResourceConflict:
            time.sleep(backoff * (attempt + 1))
    return -1


def main():
    parser = argparse.ArgumentParser(description="Turns off the valve")
    parser.add_argument("--persist", type=str, help="Persist Data? Y/N")
    parser.add_argument("--request_key", type=str, help="Request Key", default="foo")
    parser.add_argument("--dbuser", type=str, help="Database User")
    parser.add_argument("--dbpass", type=str, help="Database Pass")
    parser.add_argument("--with_ai", type=str, help="AI Valve? Y/N", default="Y")
    args = parser.parse_args()

    controller = ValveController()
    acknowledged = False

    if args.persist == "Y":
        db_server = get_connected_server(args.dbuser, args.dbpass)
        irr_sched_db = get_db(server=db_server, db_name="irrigation_schedules")
        valve_queue_db = get_db(server=db_server, db_name="valve_queue")

        sched_doc = irr_sched_db.get(args.request_key)
        if sched_doc is None or is_trad_main(sched_doc):
            ok = close_trad(controller, irr_sched_db, valve_queue_db, args.request_key, sched_doc,
                            Scheduler().schedule_irrigation_off)
            return 0 if ok else 1
        if is_field_drlic(sched_doc) or is_field_mppi(sched_doc):
            ok = close_field_row(controller, irr_sched_db, valve_queue_db, args.request_key,
                                 Scheduler().schedule_irrigation_off)
            return 0 if ok else 1
        valve_type = sched_doc["valve_type"]
        row_no = sched_doc.get("row_no", -1)
        row_key = f"Row-{row_no}"

        if sched_doc.get("status") == "VALVE_CLOSED":
            return 0

        with_ai = (valve_type == "AI")

        if row_no != -1:
            if str(row_no) in {"1", "3", "7", "9"} and with_ai:
                queue = valve_queue_db.get("valve_queue") or {}
                owner = queue.get("ai_queue", {}).get(row_key, {}).get("_id")
                if owner and owner != args.request_key:
                    print(f"Ignored stale OFF for {args.request_key}; {row_key} belongs to {owner}")
                    return 0
                if (is_retired_request(sched_doc) and not owner and not sched_doc.get("actual_start_time")
                        and not sched_doc.get("actual_start_at") and
                        sched_doc.get("status") in ("REQUESTED", "SCHEDULED", "NO_IRRIGATION", "SUPERSEDED")):
                    print(f"Ignored OFF for retired {row_key} request which did not open the valve")
                    return 0
                if str(row_no) == "9":
                    verify_row9_route(controller, expected_port=sched_doc.get("execution_row_port"))
            acknowledged = controller.close_specific_valve(row_no=row_no)
            print(f"Valve OFF acknowledged for {row_key}? {acknowledged}")

            sched_doc = irr_sched_db[args.request_key]
            sched_doc["status"] = "VALVE_OFF_ACK"
            save_doc(irr_sched_db, sched_doc)

            status = controller.check_specific_valve_status(row_no=row_no) or {}

            normalized_status = {k.strip(): v for k, v in status.items()}

            valve_state_key = f"Row {row_no} Valve State"
            if normalized_status.get(valve_state_key) == "closed":
                print(f"The {row_key} {valve_type} valve is CLOSED now...")
                curr_timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
                sched_doc = irr_sched_db[args.request_key]
                sched_doc["status"] = "VALVE_CLOSED"
                sched_doc["actual_stop_time"] = curr_timestamp
                save_doc(irr_sched_db, sched_doc)
                remaining = remove_row_from_queue_with_retry(valve_queue_db, row_key)
                if remaining < 0:
                    print("[WARN] failed to update valve_queue (ResourceConflict after retries)")
                    return 1
            else:
                sched_doc["status"] = "VALVE_OFF_NO_ACK"
                save_doc(irr_sched_db, sched_doc)
                return 1

        if with_ai:
            vdoc = valve_queue_db.get("valve_queue") or {}
            ai_queue_len = len(vdoc.get("ai_queue", {}))

            if ai_queue_len > 0:
                print("Keeping AI main valve open for other currently running AI rows...")
                return 0

        acknowledged = controller.close(with_ai=with_ai)
        print(f"Valve OFF acknowledged? {acknowledged}")

        if acknowledged:
            sched_doc = irr_sched_db[args.request_key]
            sched_doc["status"] = "VALVE_OFF_ACK"
            save_doc(irr_sched_db, sched_doc)

            status = controller.check_status() or {}
            valve_state_key = "AI Valve State" if with_ai else "Trad Valve State"
            if status.get(valve_state_key) == "closed":
                print(f"The {valve_type} valve is CLOSED now...")
                curr_timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
                sched_doc = irr_sched_db[args.request_key]
                sched_doc["status"] = "VALVE_CLOSED"
                sched_doc["actual_stop_time"] = curr_timestamp
                save_doc(irr_sched_db, sched_doc)
        else:
            sched_doc = irr_sched_db[args.request_key]
            sched_doc["status"] = "VALVE_OFF_NO_ACK"
            save_doc(irr_sched_db, sched_doc)

    else:
        acknowledged = controller.close(with_ai=(args.with_ai == "Y"))
        if acknowledged:
            print(f"Valve OFF acknowledged? {acknowledged}")
            status = controller.check_status()
            if status.get("AI Valve State") == "closed":
                print("The AI valve is CLOSED now...")

    return 0 if acknowledged else 1


if __name__ == "__main__":
    with valve_worker_lock():
        sys.exit(main())
