from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

from drlic_valves import close_field_row, open_field_row
from schedule_irrigation import dispatch_mppi, enqueue_mppi_schedule, mppi_schedule_id
from scheduler import Scheduler
from test_drlic_valves import Database


class Schedules(Database):
    def find(self, query):
        selector = query["selector"]
        return [self[key] for key, doc in self.docs.items()
                if doc.get("status") == selector["status"] and doc.get("policy_id")
                and ("row_no" not in selector or doc["row_no"] == selector["row_no"])
                and doc["planned_by"] in selector["planned_by"]["$in"]]


class FieldTests(unittest.TestCase):
    def setUp(self):
        self.slot = datetime(2026, 11, 1, 8, tzinfo=timezone.utc)
        self.schedules, self.queue = Schedules(), Database()
        self.hardware, self.scheduler = Mock(), Mock()
        self.main_open = True
        self.open_rows = {1}
        self.hardware.open_specific_valve.side_effect = lambda row_no: (self.open_rows.add(row_no) or True)
        self.hardware.close_specific_valve.side_effect = lambda row_no: (self.open_rows.discard(row_no) or True)
        self.hardware.check_status.side_effect = lambda: {"AI Valve State": "open" if self.main_open else "closed"}
        self.hardware.check_specific_valve_status.side_effect = lambda row_no: {
            f"Row {row_no} Valve State": "open" if row_no in self.open_rows else "closed"}
        self.queue.save({"_id": "valve_queue", "ai_queue": {"Row-1": {"_id": "DRLIC-owner", "duration_mins": 90}}})
        self.scheduler.schedule_irrigation_now.return_value = True
        self.scheduler.schedule_irrigation_off.return_value = True

    def plan(self, hour, minutes, source="mppi", row=3):
        return enqueue_mppi_schedule(self.schedules, hour, minutes, row_no=row, policy_id=f"GP-test-{row}",
                                     decision={"source": source, "scheduled_at": hour.isoformat(), "row_no": row})

    def test_two_independent_actions_share_main_with_drlic(self):
        row3 = self.plan(self.slot, 10)["_id"]
        row7 = self.plan(self.slot, 42, row=7)["_id"]
        self.assertEqual(row3, mppi_schedule_id(self.slot, 3))
        self.assertEqual(row7, mppi_schedule_id(self.slot, 7))
        self.assertNotEqual(row3, row7)
        now = self.slot + timedelta(seconds=25)
        for row in (7, 3):
            self.assertEqual(dispatch_mppi(self.schedules, self.scheduler, now, row_no=row), 1)
        self.assertEqual(self.scheduler.schedule_irrigation_now.call_args_list, [call(42, row7), call(10, row3)])
        self.assertTrue(self.start(row7, now))
        self.assertTrue(self.start(row3, now))
        self.assertEqual(self.open_rows, {1, 3, 7})
        self.assertEqual(self.schedules[row3]["stop_at"], (now + timedelta(minutes=10)).isoformat())
        self.assertEqual(self.schedules[row7]["stop_at"], (now + timedelta(minutes=42)).isoformat())
        self.assertTrue(self.stop(row3))
        self.assertTrue(self.stop(row3))
        self.assertEqual(self.open_rows, {1, 7})
        self.assertEqual(self.queue["valve_queue"]["ai_queue"]["Row-7"]["_id"], row7)
        self.assertTrue(self.stop(row7))
        self.assertEqual(self.open_rows, {1})
        self.hardware.close.assert_not_called()

    def test_failed_row3_submission_leaves_other_row_dispatchable(self):
        row3 = self.plan(self.slot, 9)["_id"]
        row7 = self.plan(self.slot, 17, row=7)["_id"]
        self.scheduler.schedule_irrigation_now.side_effect = lambda minutes, key: key != row3
        with self.assertRaisesRegex(RuntimeError, row3):
            dispatch_mppi(self.schedules, self.scheduler, self.slot, row_no=3)
        self.assertEqual(dispatch_mppi(self.schedules, self.scheduler, self.slot, row_no=7), 1)
        self.assertEqual(self.schedules[row3]["status"], "REQUESTED")
        self.assertEqual(self.schedules[row7]["status"], "SCHEDULED")

    def test_failed_row7_open_keeps_both_other_valves_and_main_running(self):
        row3 = self.plan(self.slot, 15)["_id"]
        row7 = self.plan(self.slot, 11, row=7)["_id"]
        self.assertTrue(self.start(row3, self.slot))
        self.hardware.open_specific_valve.side_effect = None
        self.hardware.open_specific_valve.return_value = False
        self.assertFalse(self.start(row7, self.slot))
        self.assertEqual(self.schedules[row7]["status"], "VALVE_ON_NO_ACK")
        self.assertNotIn("actual_start_at", self.schedules[row7])
        self.assertEqual(self.schedules[row3]["status"], "VALVE_OPENED")
        self.assertEqual(self.open_rows, {1, 3})
        self.assertEqual(set(self.queue["valve_queue"]["ai_queue"]), {"Row-1", "Row-3"})
        self.hardware.close.assert_not_called()

    def test_mismatched_policy_or_row_cannot_operate_either_valve(self):
        with self.assertRaisesRegex(ValueError, "disagree"):
            enqueue_mppi_schedule(self.schedules, self.slot, 18, row_no=7, policy_id="row3-gp-actual",
                                  decision={"row_no": 7, "policy_id": "row3-gp-actual"})
        with self.assertRaisesRegex(ValueError, "disagree"):
            enqueue_mppi_schedule(self.schedules, self.slot, 18, row_no=7, policy_id="row7-gp",
                                  decision={"row_no": 3, "policy_id": "row3-gp"})
        row7 = self.plan(self.slot, 18, row=7)
        row7["row_no"] = 3
        self.schedules.save(row7)
        self.assertFalse(self.start(row7["_id"], self.slot))
        self.assertEqual(self.hardware.mock_calls, [])
        with self.assertRaisesRegex(ValueError, "disagree"):
            enqueue_mppi_schedule(self.schedules, self.slot, 18, row_no=7, policy_id="row7-gp",
                                  decision={"row_no": 7, "policy_id": "different-gp"})

    def test_stale_row7_off_and_zero_next_row7_leave_row3_alone(self):
        row3 = self.plan(self.slot, 60)["_id"]
        row7 = self.plan(self.slot, 60, row=7)["_id"]
        self.assertTrue(self.start(row3, self.slot))
        self.assertTrue(self.start(row7, self.slot))
        later = self.slot + timedelta(hours=1)
        next7 = self.plan(later, 20, row=7)["_id"]
        self.assertTrue(self.start(next7, later))
        self.assertTrue(self.stop(row7))
        self.assertEqual(self.open_rows, {1, 3, 7})
        self.assertEqual(self.queue["valve_queue"]["ai_queue"]["Row-7"]["_id"], next7)
        self.assertTrue(self.stop(next7))
        zero = self.plan(later + timedelta(hours=1), 0, row=7)["_id"]
        self.assertTrue(self.start(zero, later + timedelta(hours=1)))
        self.assertEqual(self.open_rows, {1, 3})
        self.hardware.close.assert_not_called()

    def test_legacy_row7_occupied_slot_reserves_only_row7(self):
        stamp = self.slot.astimezone().strftime("%Y-%m-%d-%H-%M-%S")
        old = {"_id": stamp + "-AI-R7", "row_no": 7, "status": "SCHEDULED",
               "planned_by": "MPPI-Algorithm", "valve_type": "AI"}
        self.schedules.save(old)
        self.plan(self.slot, 18, row=7)
        self.assertEqual(self.schedules[old["_id"]]["status"], "SUPERSEDED")
        old = self.schedules[old["_id"]]
        old.update(status="VALVE_OPENED", actual_start_at=self.slot.isoformat())
        self.schedules.save(old)
        with self.assertRaisesRegex(ValueError, "existing Row 7"):
            self.plan(self.slot, 18, row=7)
        self.assertEqual(self.plan(self.slot, 22)["row_no"], 3)

    def start(self, key, now):
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            return open_field_row(self.hardware, self.schedules, self.queue, key, now,
                                  self.scheduler.schedule_irrigation_off)

    def stop(self, key):
        return close_field_row(self.hardware, self.schedules, self.queue, key,
                               self.scheduler.schedule_irrigation_off)

    def test_loaded_row3_checkpoint_through_shared_valves(self):
        from mppi.mppi import decide
        from mppi.row3_model import load_model
        from mppi.test_inference_model import synthetic_inputs, write_test_model

        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.npz"
            write_test_model(path, 3)
            decision = decide(load_model(path), synthetic_inputs(3, self.slot), seed=7)
        minutes = decision["duration_mins"]
        self.assertGreater(minutes, 0)
        self.assertLess(minutes, 60)
        slot = datetime.fromisoformat(decision["scheduled_at"])
        doc = enqueue_mppi_schedule(self.schedules, slot, decision["duration_mins"],
                                    policy_id=decision["policy_id"], decision=decision)
        key = doc["_id"]
        self.assertEqual(dispatch_mppi(self.schedules, self.scheduler, slot), 1)
        self.scheduler.schedule_irrigation_now.assert_called_once_with(minutes, key)
        self.assertTrue(self.start(key, slot))
        deadline = slot.astimezone(timezone.utc) + timedelta(minutes=minutes)
        self.scheduler.schedule_irrigation_off.assert_any_call(deadline, key)
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = deadline
            self.assertTrue(self.stop(key))
        self.assertEqual(self.schedules[key]["actual_stop_at"], deadline.isoformat())
        self.hardware.open_specific_valve.assert_called_once_with(row_no=3)
        self.hardware.close_specific_valve.assert_called_once_with(row_no=3)
        self.assertEqual(self.open_rows, {1})
        self.hardware.close.assert_not_called()

    def test_immediate_dispatch_racing_a_worker_keeps_the_open_status(self):
        key = self.plan(self.slot, 18)["_id"]
        now = self.slot + timedelta(minutes=2, seconds=21)
        self.scheduler.schedule_irrigation_now.side_effect = lambda minutes, slot_key: self.start(slot_key, now)
        self.assertEqual(dispatch_mppi(self.schedules, self.scheduler, now), 1)
        self.scheduler.schedule_irrigation_now.assert_called_once_with(18, key)
        self.scheduler.schedule_irrigation.assert_not_called()
        self.assertEqual(self.schedules[key]["status"], "VALVE_OPENED")
        self.assertEqual(self.schedules[key]["actual_start_at"], now.isoformat())
        self.assertEqual(self.schedules[key]["stop_at"], (now + timedelta(minutes=18)).isoformat())
        self.assertTrue(self.start(key, now))
        self.hardware.open_specific_valve.assert_called_once_with(row_no=3)
        self.assertTrue(self.stop(key))
        self.assertIn("actual_stop_at", self.schedules[key])
        self.hardware.close.assert_not_called()
        self.assertEqual(self.open_rows, {1})

    def test_worker_handles_scheduled_revision_while_claiming_requested(self):
        key = self.plan(self.slot, 5)["_id"]
        save = self.schedules.save
        def run_dispatcher_first(doc):
            if doc["status"] == "VALVE_OPENING" and self.schedules[key]["status"] == "REQUESTED":
                scheduled = self.schedules[key]
                scheduled["status"] = "SCHEDULED"
                save(scheduled)
            save(doc)
        with patch.object(self.schedules, "save", side_effect=run_dispatcher_first):
            self.assertTrue(self.start(key, self.slot))
        self.hardware.open_specific_valve.assert_called_once_with(row_no=3)

    def test_consecutive_hours_and_out_of_order_previous_off(self):
        first, second = self.slot, self.slot + timedelta(hours=1)
        key = self.plan(first, 60)["_id"]
        next_key = self.plan(second, 7)["_id"]
        self.assertNotEqual(key, next_key)
        self.assertNotEqual(self.schedules[key]["decision"]["scheduled_at"][-6:],
                            self.schedules[next_key]["decision"]["scheduled_at"][-6:])
        self.assertTrue(self.start(key, first + timedelta(minutes=2)))
        self.assertEqual(self.schedules[key]["stop_at"], second.isoformat())
        self.assertEqual(self.schedules[key]["backup_off_at"], (second + timedelta(minutes=1)).isoformat())
        self.assertTrue(self.start(next_key, second + timedelta(seconds=20)))
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")
        self.assertEqual(self.queue["valve_queue"]["ai_queue"]["Row-3"]["_id"], next_key)
        self.assertTrue(self.stop(key))
        self.assertEqual(self.open_rows, {1, 3})
        self.assertTrue(self.stop(next_key))
        self.assertEqual(self.open_rows, {1})
        self.hardware.close.assert_not_called()

    def test_zero_stale_wrong_row_and_duplicate_do_not_open(self):
        key = self.plan(self.slot, 0)["_id"]
        self.assertEqual(self.plan(self.slot, 0, "replay")["decision"]["source"], "mppi")
        self.assertEqual(dispatch_mppi(self.schedules, self.scheduler, self.slot), 0)
        self.assertTrue(self.start(key, self.slot))
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            self.plan(self.slot, 1)
        next_slot = self.slot + timedelta(hours=1)
        changed = self.plan(next_slot, 60)
        changed["row_no"] = 1
        self.schedules.save(changed)
        self.assertFalse(self.start(changed["_id"], next_slot))
        stale = self.plan(next_slot + timedelta(hours=1), 20)
        late = next_slot + timedelta(hours=1, minutes=5)
        self.assertEqual(dispatch_mppi(self.schedules, self.scheduler, late), 0)
        self.assertEqual(self.schedules[stale["_id"]]["status"], "MISSED")
        self.assertFalse(self.start(stale["_id"], late))
        self.hardware.open.assert_not_called()

    @patch("scheduler.subprocess.run")
    @patch("scheduler.os.path.isfile", return_value=True)
    def test_at_now_submits_without_a_past_wall_clock_timestamp(self, _, run):
        run.return_value.returncode = 0
        self.assertTrue(Scheduler().schedule_irrigation_now(17, "hourly-slot"))
        self.assertEqual(run.call_args.args[0], ["at", "now"])
        self.assertIn("hourly-slot", run.call_args.kwargs["input"])

    def test_legacy_conflict_and_failed_at_submission(self):
        stamp = self.slot.astimezone().strftime("%Y-%m-%d-%H-%M-%S")
        old = {"_id": stamp + "-AI", "row_no": 3, "status": "VALVE_OPENED",
               "planned_by": "MPPI-Algorithm", "valve_type": "AI", "actual_start_at": self.slot.isoformat()}
        self.schedules.save(old)
        with self.assertRaisesRegex(ValueError, "existing Row 3"):
            self.plan(self.slot, 6)
        key = self.plan(self.slot + timedelta(hours=2), 6)["_id"]
        self.scheduler.schedule_irrigation_now.return_value = False
        with self.assertRaisesRegex(RuntimeError, "Failed to submit"):
            dispatch_mppi(self.schedules, self.scheduler, self.slot + timedelta(hours=2, minutes=1))
        self.assertEqual(self.schedules[key]["status"], "REQUESTED")

    def test_writer_supersedes_only_an_unused_legacy_reservation(self):
        old_id = self.slot.astimezone().strftime("%Y-%m-%d-%H-%M-%S") + "-AI"
        old = {"_id": old_id, "row_no": 3, "valve_type": "AI", "planned_by": "MPPI-Algorithm",
               "status": "SCHEDULED", "duration_mins": 54}
        self.schedules.save(old)
        new = self.plan(self.slot, 12)
        self.assertEqual(self.schedules[old_id]["status"], "SUPERSEDED")
        self.assertEqual(self.plan(self.slot, 12)["_id"], new["_id"])
        old = self.schedules[old_id]
        old.update(status="SCHEDULED", actual_start_time="2026-11-01-01-00-00")
        self.schedules.save(old)
        with self.assertRaisesRegex(ValueError, "occupies"):
            self.plan(self.slot, 12)

    def test_concurrent_old_job_start_wins_the_reservation(self):
        old_id = self.slot.astimezone().strftime("%Y-%m-%d-%H-%M-%S") + "-AI"
        old = {"_id": old_id, "row_no": 3, "valve_type": "AI", "planned_by": "MPPI-Algorithm",
               "status": "SCHEDULED", "duration_mins": 54}
        self.schedules.save(old)
        save = self.schedules.save
        def old_worker_claims(doc):
            if doc["status"] == "SUPERSEDED":
                running = self.schedules[old_id]
                running["status"] = "VALVE_ON_ACK"
                save(running)
            save(doc)
        with patch.object(self.schedules, "save", side_effect=old_worker_claims):
            with self.assertRaisesRegex(ValueError, "occupies"):
                self.plan(self.slot, 12)
        self.assertEqual(self.schedules[old_id]["status"], "VALVE_ON_ACK")
        self.assertEqual(len(self.schedules.docs), 1)

    def test_worker_that_arrives_early_but_acquires_lock_late_never_starts(self):
        key = self.plan(self.slot, 15)["_id"]
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.slot + timedelta(minutes=5, seconds=5)
            ok = open_field_row(self.hardware, self.schedules, self.queue, key,
                                self.slot + timedelta(seconds=20), self.scheduler.schedule_irrigation_off)
        self.assertFalse(ok)
        self.assertEqual(self.schedules[key]["status"], "MISSED")
        self.assertEqual(self.hardware.mock_calls, [])
        self.scheduler.schedule_irrigation_off.assert_not_called()

    def test_slow_main_ack_prevents_a_late_row_open(self):
        key = self.plan(self.slot, 15)["_id"]
        with patch("drlic_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = self.slot + timedelta(minutes=4, seconds=52)
            def slow_ack():
                clock.now.return_value = self.slot + timedelta(minutes=5)
                return {"AI Valve State": "open"}
            self.hardware.check_status.side_effect = slow_ack
            self.assertFalse(open_field_row(self.hardware, self.schedules, self.queue, key,
                                            self.slot, self.scheduler.schedule_irrigation_off))
        self.hardware.open_specific_valve.assert_not_called()
        self.hardware.close.assert_not_called()
        self.assertEqual(self.schedules[key]["status"], "VALVE_ON_NO_ACK")
        self.assertEqual(list(self.queue["valve_queue"]["ai_queue"]), ["Row-1"])


if __name__ == "__main__":
    unittest.main()
