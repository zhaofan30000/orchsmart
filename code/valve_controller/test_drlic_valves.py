from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drlic.field_controller import decide
from drlic.field_policy import load_policy
from drlic.field_schedule import drlic_schedule_id, enqueue_drlic_schedule
from drlic.test_field_policy import synthetic_snapshot, write_test_policy
from drlic_valves import close_drlic, open_drlic
from schedule_irrigation import dispatch_drlic, enqueue_mppi_schedule, enqueue_schedule


class Database:
    def __init__(self):
        self.docs = {}

    def get(self, key):
        return deepcopy(self.docs.get(key))

    def __getitem__(self, key):
        return deepcopy(self.docs[key])

    def save(self, doc):
        key = doc["_id"]
        revision = self.docs.get(key, {}).get("_rev")
        if doc.get("_rev") != revision:
            raise ValueError("revision conflict")
        doc["_rev"] = (revision or 0) + 1
        self.docs[key] = deepcopy(doc)


class DrlicValveTests(unittest.TestCase):
    def setUp(self):
        self.schedules = Database()
        self.queue = Database()
        self.controller = Mock()
        self.controller.row_valve_port.return_value = 29019
        self.controller.check_status.return_value = {"AI Valve State": "open"}
        self.controller.check_specific_valve_status.return_value = {" Row 1 Valve State": "open"}
        self.scheduler = Mock()
        self.scheduler.schedule_irrigation.return_value = True
        self.scheduler.schedule_irrigation_off.return_value = True
        self.start = datetime.fromisoformat("2026-11-01T01:00:00-07:00")
        self.duration = 90

    def test_policy_decision_reaches_its_own_valve(self):
        now = datetime.fromisoformat("2031-08-18T23:00:00-07:00")
        with tempfile.TemporaryDirectory() as tmp:
            policy = load_policy(write_test_policy(tmp, 1))
        decision = decide(policy, now, synthetic_snapshot(1, now, 0.75))
        start = datetime.fromisoformat(decision["scheduled_at"])
        close = datetime.fromisoformat(decision["planned_close_at"])
        self.assertEqual((start.isoformat(), close.isoformat()),
                         ("2031-08-19T01:00:00-07:00", "2031-08-19T01:30:00-07:00"))
        request = enqueue_drlic_schedule(self.schedules, start, decision["duration_mins"], 1,
                                         policy_id=decision["policy_id"], decision=decision)
        key = request["_id"]
        enqueue_schedule(self.scheduler, self.schedules[key], self.schedules)
        self.scheduler.schedule_irrigation.assert_called_once_with(start, 30, key)
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = start.astimezone(timezone.utc)
            self.assertEqual(self.worker("turn_on_valve.py", key, start), 0)
            self.scheduler.schedule_irrigation_off.assert_any_call(close, key)
            self.controller.check_specific_valve_status.return_value = {"Row 1 Valve State": "closed"}
            self.controller.check_status.return_value = {"AI Valve State": "closed"}
            clock.now.return_value = close.astimezone(timezone.utc)
            self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.open_specific_valve.assert_called_once_with(row_no=1)
        self.controller.close_specific_valve.assert_called_once_with(row_no=1)
        self.controller.close.assert_called_once_with(with_ai=True)
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")

    def plan(self, minutes):
        decision = {"scheduled_at": self.start.isoformat(), "duration_mins": minutes,
                    "source": "ppo", "row_no": 1, "policy_id": "checkpoint-one"}
        doc = enqueue_drlic_schedule(self.schedules, self.start, minutes, 1,
                                     policy_id="checkpoint-one", decision=decision)
        if doc["status"] == "REQUESTED":
            enqueue_schedule(self.scheduler, self.schedules[doc["_id"]], self.schedules)
        return doc["_id"]

    def test_two_policies_run_the_same_night_and_close_only_their_own_valve(self):
        now = self.start - timedelta(hours=2)
        decisions = {}
        with tempfile.TemporaryDirectory() as tmp:
            for row, moisture in ((1, 0.75), (9, 0.25)):
                policy = load_policy(write_test_policy(tmp, row), row_no=row)
                decisions[row] = decide(policy, now, synthetic_snapshot(row, now, moisture))
        start = datetime.fromisoformat(decisions[1]["scheduled_at"])
        plans = {}
        for row, decision in decisions.items():
            self.assertEqual(decision["scheduled_at"], start.isoformat())
            self.assertGreater(decision["duration_mins"], 0)
            doc = enqueue_drlic_schedule(self.schedules, start, decision["duration_mins"], row,
                                         policy_id=decision["policy_id"], decision=decision)
            plans[row] = doc["_id"]
            enqueue_schedule(self.scheduler, doc, self.schedules)
        self.assertNotEqual(decisions[1]["policy_id"], decisions[9]["policy_id"])
        self.assertLess(decisions[1]["duration_mins"], decisions[9]["duration_mins"])

        states = {1: "closed", 9: "closed"}
        def set_valve(row, state):
            states[row] = state
            return True
        self.controller.row_valve_port.return_value = 29019
        self.controller.check_specific_valve_status.side_effect = lambda row_no: {
            f"Row {row_no} Valve State": states[row_no]}
        self.controller.open_specific_valve.side_effect = lambda row_no: set_valve(row_no, "open")
        self.controller.close_specific_valve.side_effect = lambda row_no: set_valve(row_no, "closed")
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = start.astimezone(timezone.utc)
            for row, key in plans.items():
                self.assertEqual(self.worker("turn_on_valve.py", key, start), 0)
                self.scheduler.schedule_irrigation_off.assert_any_call(
                    datetime.fromisoformat(decisions[row]["planned_close_at"]), key)
            self.assertEqual(states, {1: "open", 9: "open"})
            clock.now.return_value = datetime.fromisoformat(decisions[1]["planned_close_at"])
            self.assertEqual(self.worker("turn_off_valve.py", plans[1]), 0)
            self.assertEqual(states, {1: "closed", 9: "open"})
            self.controller.close.assert_not_called()
            clock.now.return_value = datetime.fromisoformat(decisions[9]["planned_close_at"])
            self.controller.check_status.return_value = {"AI Valve State": "closed"}
            self.assertEqual(self.worker("turn_off_valve.py", plans[9]), 0)
        self.assertEqual(states, {1: "closed", 9: "closed"})
        self.controller.close.assert_called_once_with(with_ai=True)
        self.assertTrue(all(self.schedules[key]["status"] == "VALVE_CLOSED" for key in plans.values()))

    def run_on(self, key, when):
        return open_drlic(self.controller, self.schedules, self.queue, key, when,
                          self.scheduler.schedule_irrigation_off)

    def run_off(self, key):
        return close_drlic(self.controller, self.schedules, self.queue, key,
                           self.scheduler.schedule_irrigation_off)

    def worker(self, script, key, *args, **kwargs):
        dbs = {"irrigation_schedules": self.schedules, "valve_queue": self.queue}
        deps = {
            "valve_controller": SimpleNamespace(ValveController=lambda: self.controller),
            "scheduler": SimpleNamespace(Scheduler=lambda: self.scheduler),
            "utils.db_utils": SimpleNamespace(get_connected_server=lambda *_: dbs,
                                              get_db=lambda server, db_name: server[db_name],
                                              save_doc=lambda db, doc: db.save(doc)),
            "couchdb.http": SimpleNamespace(ResourceConflict=ValueError),
        }
        argv = [script, "--request_key", key, "--persist", "Y"]
        with patch.dict(sys.modules, deps), patch.object(sys, "argv", argv):
            main = runpy.run_path(str(Path(__file__).with_name(script)))["main"]
            return main(*args, **kwargs)

    def test_planned_positive_runs_once_closes_after_elapsed_duration_and_keeps_mppi(self):
        self.queue.save({"_id": "valve_queue", "ai_queue": {"Row-3": {"_id": "other", "duration_mins": 120}}})
        key = self.plan(self.duration)
        self.scheduler.schedule_irrigation.assert_called_once_with(self.start, self.duration, key)
        confirmed = datetime(2026, 11, 1, 8, 1, 12, tzinfo=timezone.utc)
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = confirmed
            self.assertEqual(self.worker("turn_on_valve.py", key, self.start + timedelta(seconds=30)), 0)
            self.assertEqual(self.worker("turn_on_valve.py", key, self.start + timedelta(seconds=45)), 0)
        self.controller.open.assert_called_once_with(with_ai=True)
        self.controller.open_specific_valve.assert_called_once_with(row_no=1)
        self.controller.set_max_run.assert_called_once_with(max_run_mins=180, with_ai=True)
        self.assertEqual(self.scheduler.schedule_irrigation_off.call_args_list, [
            call(confirmed + timedelta(minutes=150), key), call(confirmed + timedelta(minutes=90), key)])
        self.assertEqual(self.schedules[key]["status"], "VALVE_OPENED")
        self.controller.check_specific_valve_status.return_value = {" Row 1 Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=1)
        self.controller.close.assert_not_called()
        self.assertEqual(list(self.queue["valve_queue"]["ai_queue"]), ["Row-3"])
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")

    def test_hourly_mppi_request_reaches_both_real_worker_entry_points(self):
        doc = enqueue_mppi_schedule(self.schedules, self.start, 12, policy_id="hourly-GP",
                                    decision={"scheduled_at": self.start.isoformat()})
        key = doc["_id"]
        enqueue_schedule(self.scheduler, self.schedules[key], self.schedules, immediate=True)
        clock_time = self.start.astimezone(timezone.utc) + timedelta(minutes=2)
        self.controller.check_specific_valve_status.return_value = {" Row 3 Valve State": "open"}
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = clock_time
            self.assertEqual(self.worker("turn_on_valve.py", key, clock_time), 0)
        self.controller.open_specific_valve.assert_called_once_with(row_no=3)
        self.assertEqual(self.schedules[key]["stop_at"], (clock_time + timedelta(minutes=12)).isoformat())
        self.controller.check_specific_valve_status.return_value = {"Row 3 Valve State": "closed"}
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=3)
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")

    def test_row7_entry_points_close_the_last_owner_and_main_once(self):
        doc = enqueue_mppi_schedule(self.schedules, self.start, 24, policy_id="row7-hourly-GP",
                                    row_no=7, decision={"scheduled_at": self.start.isoformat(), "row_no": 7})
        key = doc["_id"]
        enqueue_schedule(self.scheduler, self.schedules[key], self.schedules, immediate=True)
        self.controller.check_specific_valve_status.return_value = {" Row 7 Valve State": "open"}
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.start.astimezone(timezone.utc)
            self.assertEqual(self.worker("turn_on_valve.py", key, self.start), 0)
            self.assertEqual(self.worker("turn_on_valve.py", key, self.start), 0)
        self.controller.open_specific_valve.assert_called_once_with(row_no=7)
        self.controller.check_specific_valve_status.return_value = {" Row 7 Valve State": "closed"}
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=7)
        self.controller.close.assert_called_once_with(with_ai=True)
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")
        self.assertFalse(self.queue["valve_queue"]["ai_queue"])

    def test_two_drlic_and_two_mppi_rows_have_independent_open_close_jobs(self):
        jobs = {}
        for row, minutes in ((1, 18), (9, 33), (3, 8), (7, 12)):
            policy_id = f"row{row}-test-policy"
            decision = {"row_no": row, "policy_id": policy_id, "scheduled_at": self.start.isoformat()}
            if row in (1, 9):
                job = enqueue_drlic_schedule(self.schedules, self.start, minutes, row,
                                             policy_id=policy_id, decision=decision)
                self.assertEqual(job["_id"], drlic_schedule_id(self.start.astimezone(timezone.utc), row))
            else:
                job = enqueue_mppi_schedule(self.schedules, self.start, minutes, row_no=row,
                                            policy_id=policy_id, decision=decision)
            enqueue_schedule(self.scheduler, job, self.schedules)
            jobs[row] = job["_id"]

        opened_rows = set()
        self.controller.open_specific_valve.side_effect = lambda row_no: opened_rows.add(row_no) or True
        self.controller.close_specific_valve.side_effect = lambda row_no: opened_rows.discard(row_no) or True
        self.controller.check_specific_valve_status.side_effect = lambda row_no: {
            f" Row {row_no} Valve State": "open" if row_no in opened_rows else "closed"}
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.start.astimezone(timezone.utc)
            for row in (3, 9, 1, 7):
                self.assertEqual(self.worker("turn_on_valve.py", jobs[row], self.start), 0)
            self.assertEqual(self.worker("turn_on_valve.py", jobs[9], self.start), 0)
            self.assertEqual(opened_rows, {1, 3, 7, 9})
            self.assertEqual(self.controller.open_specific_valve.call_count, 4)
            for row, minutes in ((3, 8), (7, 12), (1, 18), (9, 33)):
                stop = self.start.astimezone(timezone.utc) + timedelta(minutes=minutes)
                self.assertEqual(self.schedules[jobs[row]]["stop_at"], stop.isoformat())
                self.scheduler.schedule_irrigation_off.assert_any_call(stop, jobs[row])
                clock.now.return_value = stop
                if row == 9:
                    self.controller.check_status.return_value = {"AI Valve State": "closed"}
                self.assertEqual(self.worker("turn_off_valve.py", jobs[row]), 0)
                self.assertEqual(self.worker("turn_off_valve.py", jobs[row]), 0)
                if opened_rows:
                    self.controller.close.assert_not_called()
        self.assertEqual(self.controller.close_specific_valve.call_count, 4)
        self.controller.close.assert_called_once_with(with_ai=True)
        self.assertFalse(self.queue["valve_queue"]["ai_queue"])

    def test_zero_and_positive_drlic_rows_dispatch_independently_on_retry(self):
        from test_mppi_valves import Schedules
        db = Schedules()
        for i, zero_row in enumerate((1, 9)):
            day = self.start.astimezone(ZoneInfo("America/Los_Angeles")) + timedelta(days=i * 7)
            for row in (1, 9):
                minutes = 0 if row == zero_row else 25
                first = enqueue_drlic_schedule(db, day, minutes, row, policy_id=f"policy-{row}")
                replay = enqueue_drlic_schedule(db, day, minutes, row, policy_id=f"policy-{row}")
                self.assertEqual(first, replay)
                self.assertEqual(first["status"], "NO_IRRIGATION" if row == zero_row else "REQUESTED")
            when = day - timedelta(hours=1)
            self.assertEqual(dispatch_drlic(db, self.scheduler, when, row_no=zero_row), 0)
            positive_row = 9 if zero_row == 1 else 1
            self.assertEqual(dispatch_drlic(db, self.scheduler, when, row_no=positive_row), 1)
            self.assertEqual(dispatch_drlic(db, self.scheduler, when), 0)
        self.assertEqual(self.scheduler.schedule_irrigation.call_count, 2)

    def test_row9_wrong_policy_or_port_and_swapped_row_never_operate_a_valve(self):
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            enqueue_drlic_schedule(self.schedules, self.start, 13, 9, policy_id="row1-drlic-ppo-test")
        with self.assertRaisesRegex(ValueError, "disagrees"):
            enqueue_drlic_schedule(self.schedules, self.start, 13, 9, policy_id="row9-drlic-ppo-test",
                                   decision={"row_no": 1})
        doc = enqueue_drlic_schedule(self.schedules, self.start, 13, 9, policy_id="row9-drlic-ppo-test")
        enqueue_schedule(self.scheduler, doc, self.schedules)
        self.controller.row_valve_port.side_effect = ValueError("Set ROW9_VALVE_PORT")
        self.assertEqual(self.worker("turn_on_valve.py", doc["_id"], self.start), 1)
        self.assertEqual(self.controller.mock_calls, [call.row_valve_port(9)])
        self.scheduler.schedule_irrigation_off.assert_not_called()
        self.assertFalse(self.queue.docs)
        self.assertEqual(self.schedules[doc["_id"]]["status"], "VALVE_ON_NO_ACK")
        doc = self.schedules[doc["_id"]]
        doc.update(status="SCHEDULED", row_no=1)
        self.schedules.save(doc)
        self.controller.reset_mock()
        self.assertEqual(self.worker("turn_on_valve.py", doc["_id"], self.start), 1)
        self.assertFalse(self.controller.mock_calls)

    def test_utc_host_legacy_slot_is_reused_and_running_row1_can_still_close(self):
        class UTCHostTime(datetime):
            def astimezone(self, tz=None):
                return super().astimezone(timezone.utc if tz is None else tz)

        slot = UTCHostTime.fromisoformat("2026-11-01T01:00:00-07:00")
        naive_legacy_stamp = slot.astimezone().replace(tzinfo=None)
        utc_key = "2026-11-01-08-00-00-AI-R1"
        decision = {"row_no": 1, "scheduled_at": slot.isoformat(), "policy_id": "old-ppo"}
        self.assertEqual(drlic_schedule_id(slot, 1), utc_key)
        with patch("drlic.field_schedule.datetime", UTCHostTime):
            job = enqueue_drlic_schedule(self.schedules, naive_legacy_stamp, 15, 1, policy_id="old-ppo",
                                         decision=decision)
            self.assertEqual(job["_id"], utc_key)
            job["status"] = "VALVE_OPENED"
            self.schedules.save(job)
            retry = enqueue_drlic_schedule(self.schedules, slot, 15, 1, policy_id="old-ppo", decision=decision)
            self.assertEqual((len(self.schedules.docs), retry["status"]), (1, "VALVE_OPENED"))
        self.queue.save({"_id": "valve_queue", "ai_queue": {"Row-1": {"_id": utc_key, "duration_mins": 15}}})
        self.controller.check_specific_valve_status.return_value = {"Row 1 Valve State": "closed"}
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", utc_key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=1)
        self.assertEqual(self.schedules[utc_key]["status"], "VALVE_CLOSED")
        db = Database()
        job.update(_id="2026-11-01-01-00-00-AI-R1", requested_start_time="2026-11-01-01-00-00")
        del job["_rev"]
        db.save(job)
        retry = enqueue_drlic_schedule(db, slot, 15, 1, policy_id="old-ppo", decision=decision)
        self.assertEqual((len(db.docs), retry["_id"]), (1, job["_id"]))

    def test_row9_requires_endpoint_identity_and_keeps_original_port_for_close(self):
        job = enqueue_drlic_schedule(self.schedules, self.start, 15, 9, policy_id="row9-ppo")
        enqueue_schedule(self.scheduler, job, self.schedules)
        key = job["_id"]
        self.controller.check_specific_valve_status.return_value = {"Row 7 Valve State": "closed"}
        self.assertEqual(self.worker("turn_on_valve.py", key, self.start), 1)
        self.controller.open.assert_not_called()
        self.controller.open_specific_valve.assert_not_called()
        self.scheduler.schedule_irrigation_off.assert_not_called()

        later = self.start.astimezone(ZoneInfo("America/Los_Angeles")) + timedelta(days=1)
        job = enqueue_drlic_schedule(self.schedules, later, 15, 9, policy_id="row9-ppo")
        enqueue_schedule(self.scheduler, job, self.schedules)
        self.controller.check_specific_valve_status.side_effect = [
            {"Row 9 Valve State": "closed"}, {"Row 9 Valve State": "open"}]
        key = job["_id"]
        self.assertEqual(self.worker("turn_on_valve.py", key, later), 0)
        self.assertEqual(self.schedules[key]["execution_row_port"], 29019)
        self.controller.row_valve_port.return_value = 29020
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", key), 1)
        self.controller.close_specific_valve.assert_not_called()
        self.controller.close.assert_called_once_with(with_ai=True)
        self.assertEqual(self.schedules[key]["status"], "VALVE_OFF_NO_ACK")

    def test_retired_row9_sensor_job_yields_to_current_owner_and_finishes_its_own_off(self):
        key = "legacy-row9"
        old = {"_id": key, "valve_type": "AI", "row_no": 9, "planned_by": "sensor_based",
               "duration_mins": 11, "status": "SCHEDULED"}
        self.schedules.save(old)
        self.assertEqual(self.worker("turn_on_valve.py", key, self.start), 0)
        self.assertEqual(self.schedules[key]["status"], "SUPERSEDED")
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.assertFalse(self.controller.mock_calls)
        old = self.schedules[key]
        old.update(status="VALVE_OPENED", actual_start_time="2026-11-01-01-00-00")
        self.schedules.save(old)
        self.queue.save({"_id": "valve_queue", "ai_queue": {
            "Row-9": {"_id": "new-drlic", "duration_mins": 12}, "Row-7": {"_id": "mppi", "duration_mins": 15}}})
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.assertFalse(self.controller.mock_calls)
        q = self.queue["valve_queue"]
        q["ai_queue"]["Row-9"] = old
        self.queue.save(q)
        self.controller.check_specific_valve_status.side_effect = [
            {"Row 9 Valve State": "open"}, {"Row 9 Valve State": "closed"}]
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=9)
        self.controller.close.assert_not_called()
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")
        self.assertEqual(list(self.queue["valve_queue"]["ai_queue"]), ["Row-7"])

    def test_zero_and_missed_or_premature_job_have_no_hardware_effect(self):
        zero = self.plan(0)
        self.assertTrue(self.run_on(zero, self.start))
        self.assertTrue(self.run_off(zero))
        self.scheduler.schedule_irrigation.assert_not_called()
        self.schedules = Database()
        key = self.plan(10)
        self.assertFalse(self.run_on(key, self.start - timedelta(seconds=1)))
        self.assertEqual(self.schedules[key]["status"], "SCHEDULED")
        self.assertFalse(self.run_on(key, datetime.fromisoformat("2026-11-01T01:00:00-08:00")))
        self.assertEqual(self.schedules[key]["status"], "MISSED")
        self.assertEqual(self.controller.mock_calls, [])

    def test_off_registration_failure_rolls_back_exclusive_main_and_row(self):
        key = self.plan(15)
        self.scheduler.schedule_irrigation_off.side_effect = [True, False]
        self.controller.check_status.side_effect = [{"AI Valve State": "open"}, {"AI Valve State": "closed"}]
        self.controller.check_specific_valve_status.side_effect = [
            {"Row 1 Valve State": "open"}, {"Row 1 Valve State": "closed"}]
        self.assertFalse(self.run_on(key, self.start))
        self.controller.close_specific_valve.assert_called_once_with(row_no=1)
        self.controller.close.assert_called_once_with(with_ai=True)
        self.assertEqual(self.schedules[key]["status"], "VALVE_ON_NO_ACK")
        self.assertEqual(self.queue["valve_queue"]["ai_queue"], {})

    def test_failed_close_keeps_ownership_and_retries(self):
        key = self.plan(15)
        self.assertTrue(self.run_on(key, self.start))
        self.controller.close_specific_valve.return_value = False
        self.assertFalse(self.run_off(key))
        self.assertEqual(self.schedules[key]["status"], "VALVE_OFF_NO_ACK")
        self.assertIn("Row-1", self.queue["valve_queue"]["ai_queue"])
        self.controller.close_specific_valve.return_value = True
        self.controller.check_specific_valve_status.return_value = {"Row 1 Valve State": "closed"}
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.assertTrue(self.run_off(key))
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")
        self.assertEqual(self.controller.close.call_count, 2)

    def test_unknown_queue_never_closes_main(self):
        key = self.plan(15)
        self.assertTrue(self.run_on(key, self.start))
        with patch.object(self.queue, "get", side_effect=ConnectionError("database offline")):
            for _ in range(3):
                self.assertFalse(self.run_off(key))
        self.controller.close.assert_not_called()
        self.assertEqual(self.schedules[key]["off_retry_count"], 2)
        self.assertEqual(self.scheduler.schedule_irrigation_off.call_count, 4)

    def test_late_backup_without_ownership_leaves_new_request_alone(self):
        key = self.plan(15)
        self.assertTrue(self.run_on(key, self.start))
        queue = self.queue["valve_queue"]
        queue["ai_queue"]["Row-1"]["_id"] = "new-request"
        self.queue.save(queue)
        self.assertTrue(self.run_off(key))
        self.assertEqual(self.schedules[key]["status"], "SUPERSEDED")
        self.assertTrue(self.run_off(key))
        self.controller.close_specific_valve.assert_not_called()
        self.controller.close.assert_not_called()
        self.assertEqual(self.scheduler.schedule_irrigation_off.call_count, 2)

    def test_backup_covers_interrupted_open_and_is_mandatory(self):
        key = self.plan(15)
        self.scheduler.schedule_irrigation_off.return_value = False
        self.assertFalse(self.run_on(key, self.start))
        self.assertEqual(self.controller.mock_calls, [])
        self.schedules = Database()
        key = self.plan(15)
        self.scheduler.schedule_irrigation_off.return_value = True
        self.controller.open_specific_valve.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_on(key, self.start)
        self.assertIn("backup_off_at", self.schedules[key])
        self.assertEqual(self.schedules[key]["status"], "VALVE_OPENING")
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.controller.check_specific_valve_status.return_value = {"Row 1 Valve State": "closed"}
        self.assertTrue(self.run_off(key))
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")

    def test_retired_planner_cannot_open_but_its_owned_running_job_can_close(self):
        key = "old-row1"
        old = {"_id": key, "planned_by": "DRLIC", "row_no": 1, "valve_type": "AI",
               "duration_mins": 10, "status": "SCHEDULED"}
        self.schedules.save(old)
        self.assertEqual(self.worker("turn_on_valve.py", key, self.start), 0)
        self.assertEqual(self.schedules[key]["status"], "SUPERSEDED")
        self.assertEqual(self.controller.mock_calls, [])
        old = self.schedules[key]
        old.update(status="VALVE_OPENED", actual_start_time="2026-11-01-00-50-00")
        self.schedules.save(old)
        self.queue.save({"_id": "valve_queue", "ai_queue": {"Row-1": {"_id": "new", "duration_mins": 10}}})
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_not_called()
        queue = self.queue["valve_queue"]
        queue["ai_queue"]["Row-1"] = old
        self.queue.save(queue)
        self.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.controller.check_specific_valve_status.return_value = {"Row 1 Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=1)
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")

    def test_legacy_row3_jobs_cannot_overwrite_or_close_a_new_owner(self):
        key = "old-row3-slot"
        old = {"_id": key, "planned_by": "MPPI-Algorithm", "row_no": 3, "valve_type": "AI",
               "duration_mins": 10, "status": "SCHEDULED"}
        self.schedules.save(old)
        self.queue.save({"_id": "valve_queue", "ai_queue": {
            "Row-3": {"_id": "hourly-GP-owner", "duration_mins": 15},
            "Row-1": {"_id": "DRLIC-owner", "duration_mins": 12}}})
        self.assertEqual(self.worker("turn_on_valve.py", key, self.start), 0)
        self.assertEqual(self.schedules[key]["status"], "SUPERSEDED")
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.assertEqual(self.controller.mock_calls, [])
        self.assertEqual(self.queue["valve_queue"]["ai_queue"]["Row-3"]["_id"], "hourly-GP-owner")
        old = self.schedules[key]
        old.update(status="VALVE_OPENED", actual_start_time="2026-11-01-00-50-00")
        self.schedules.save(old)
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.assertEqual(self.controller.mock_calls, [])
        queue = self.queue["valve_queue"]
        queue["ai_queue"]["Row-3"] = old
        self.queue.save(queue)
        self.controller.check_specific_valve_status.return_value = {"Row 3 Valve State": "closed"}
        self.assertEqual(self.worker("turn_off_valve.py", key), 0)
        self.controller.close_specific_valve.assert_called_once_with(row_no=3)
        self.controller.close.assert_not_called()
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")
        self.assertEqual(list(self.queue["valve_queue"]["ai_queue"]), ["Row-1"])


if __name__ == "__main__":
    unittest.main()
