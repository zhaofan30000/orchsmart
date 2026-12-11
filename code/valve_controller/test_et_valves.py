from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

import test_drlic_valves as field_tests


class EtValveTests(unittest.TestCase):
    worker = field_tests.DrlicValveTests.worker

    def setUp(self):
        self.schedules = field_tests.Database()
        self.queue = field_tests.Database()
        self.ai_queue = {"Row-3": {"_id": "active-ai-owner", "duration_mins": 30}}
        self.queue.save({"_id": "valve_queue", "ai_queue": self.ai_queue})
        self.start = datetime.now(timezone.utc).replace(microsecond=0)
        stamp = self.start.astimezone().strftime("%Y-%m-%d-%H-%M-%S")
        self.key = f"{stamp}-TRAD"
        self.schedules.save({"_id": self.key, "valve_type": "TRAD", "planned_by": "system",
                             "requested_start_time": stamp, "status": "SCHEDULED", "duration_mins": 18})
        self.trad_open = False
        self.stuck_open = False
        self.events = []
        self.controller = Mock()
        self.controller.open.side_effect = self.open_valve
        self.controller.close.side_effect = self.close_valve
        self.controller.check_status.side_effect = self.read_status
        self.controller.set_max_run.return_value = True
        self.scheduler = Mock()
        self.accepted_off = []
        self.scheduler.schedule_irrigation_off.side_effect = self.accept_off

    def tearDown(self):
        self.assertEqual(self.queue["valve_queue"]["ai_queue"], self.ai_queue)
        self.controller.open_specific_valve.assert_not_called()
        self.controller.close_specific_valve.assert_not_called()
        for invocation in self.controller.set_max_run.call_args_list:
            self.assertFalse(invocation.kwargs.get("with_ai", False))

    def open_valve(self, with_ai=False, *, deadline=None):
        self.assertFalse(with_ai)
        self.events.append("open")
        self.trad_open = True
        return True

    def close_valve(self, with_ai=False):
        self.assertFalse(with_ai)
        self.events.append("close")
        if not self.stuck_open:
            self.trad_open = False
        return True

    def read_status(self):
        state = "open" if self.trad_open else "closed"
        self.events.append(f"read_{state}")
        return {"Trad Valve State": state, "AI Valve State": "open"}

    def accept_off(self, at, key):
        self.events.append("queued_off")
        self.accepted_off.append((at, key))
        return True

    def turn_on(self):
        return self.worker("turn_on_valve.py", self.key, self.start)

    def run_queued_off(self, job_index):
        _, key = self.accepted_off[job_index]
        return self.worker("turn_off_valve.py", key)

    def test_rejected_backup_prevents_opening(self):
        self.scheduler.schedule_irrigation_off.side_effect = None
        self.scheduler.schedule_irrigation_off.return_value = False
        self.assertEqual(self.turn_on(), 1)
        self.assertFalse(self.trad_open)
        self.controller.open.assert_not_called()

    def test_backup_submission_exception_prevents_opening(self):
        self.scheduler.schedule_irrigation_off.side_effect = OSError("OFF scheduler unavailable")
        self.assertEqual(self.turn_on(), 1)
        self.assertFalse(self.trad_open)
        self.controller.open.assert_not_called()

    def test_open_legacy_trad_valve_cannot_be_taken_over_by_a_new_job(self):
        self.trad_open = True
        self.assertEqual(self.turn_on(), 1)
        self.assertTrue(self.trad_open)
        self.controller.open.assert_not_called()
        self.controller.close.assert_not_called()

    def test_rejected_hardware_watchdog_prevents_opening(self):
        self.controller.set_max_run.return_value = False
        self.assertEqual(self.turn_on(), 1)
        self.assertFalse(self.trad_open)
        self.controller.open.assert_not_called()

    def test_incorrect_reported_device_limit_prevents_opening(self):
        self.controller.check_status.side_effect = lambda: {**self.read_status(), "TRAD max run minutes": 300}
        self.assertEqual(self.turn_on(), 1)
        self.controller.set_max_run.assert_called_once_with(max_run_mins=18, with_ai=False)
        self.controller.open.assert_not_called()

    def test_dispatcher_writes_scheduled_before_worker_claim(self):
        doc = self.schedules[self.key]
        doc["status"] = "REQUESTED"
        self.schedules.save(doc)
        save = self.schedules.save
        def dispatch_during_claim(record):
            if record["status"] == "VALVE_OPENING" and self.schedules[self.key]["status"] == "REQUESTED":
                queued = self.schedules[self.key]
                queued["status"] = "SCHEDULED"
                save(queued)
            save(record)
        with patch.object(self.schedules, "save", side_effect=dispatch_during_claim):
            self.assertEqual(self.turn_on(), 0)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_OPENED")
        self.controller.open.assert_called_once_with(with_ai=False)

    def reject_timed_off(self, error=None):
        def submit(at, key):
            if self.accepted_off and self.trad_open:
                if error:
                    raise error
                return False
            return self.accept_off(at, key)
        self.scheduler.schedule_irrigation_off.side_effect = submit

    def verify_failed_timed_off(self):
        self.assertEqual(self.turn_on(), 1)
        self.assertFalse(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_CLOSED")
        self.assertLess(self.events.index("queued_off"), self.events.index("open"))
        self.assertLess(self.events.index("open"), self.events.index("close"))
        self.assertIn("read_closed", self.events[self.events.index("close") + 1:])
        self.assertEqual(self.run_queued_off(0), 0)
        self.assertEqual(self.controller.close.call_count, 1)

    def test_timed_off_rejection_closes_and_verifies_before_on_returns_failure(self):
        self.reject_timed_off()
        self.verify_failed_timed_off()

    def test_timed_off_exception_closes_and_verifies_before_on_returns_failure(self):
        self.reject_timed_off(OSError("OFF submission unavailable"))
        self.verify_failed_timed_off()

    def test_original_backup_recovers_when_timed_off_and_immediate_close_both_fail(self):
        self.reject_timed_off()
        self.stuck_open = True
        self.assertEqual(self.turn_on(), 1)
        self.assertTrue(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_OFF_NO_ACK")
        self.stuck_open = False
        self.assertEqual(self.run_queued_off(0), 0)
        self.assertFalse(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_CLOSED")

    def test_acknowledged_close_that_reads_open_is_recoverable_by_original_backup(self):
        self.assertEqual(self.turn_on(), 0)
        self.assertEqual(len(self.accepted_off), 2)
        backup, timed = self.accepted_off
        self.assertGreater(backup[0], timed[0])
        self.stuck_open = True
        self.assertEqual(self.run_queued_off(1), 1)
        self.assertTrue(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_OFF_NO_ACK")
        self.stuck_open = False
        self.assertEqual(self.run_queued_off(0), 0)
        self.assertFalse(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_CLOSED")

    def test_duplicate_workers_do_not_reopen_or_reclose_a_completed_job(self):
        self.assertEqual(self.turn_on(), 0)
        self.assertTrue(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_OPENED")
        self.assertEqual(self.turn_on(), 0)
        self.assertEqual(self.run_queued_off(1), 0)
        self.assertEqual(self.run_queued_off(0), 0)
        self.assertEqual(self.turn_on(), 0)
        self.assertFalse(self.trad_open)
        self.assertEqual(self.controller.set_max_run.call_count, 1)
        self.assertEqual(self.controller.open.call_count, 1)
        self.assertEqual(self.controller.close.call_count, 1)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_CLOSED")

    def test_legacy_open_request_can_close_without_new_execution_metadata(self):
        doc = self.schedules[self.key]
        doc.update(status="VALVE_OPENED", actual_start_time=doc["requested_start_time"])
        self.schedules.save(doc)
        self.trad_open = True
        self.assertEqual(self.worker("turn_off_valve.py", self.key), 0)
        self.assertFalse(self.trad_open)
        self.assertEqual(self.schedules[self.key]["status"], "VALVE_CLOSED")


if __name__ == "__main__":
    unittest.main()
