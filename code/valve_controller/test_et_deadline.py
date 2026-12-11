from datetime import date, datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from et_slots import et_request, et_slot
import test_et_valves


class DeadlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("et_deadline_hardware", Path(__file__).with_name("valve_controller.py"))
        cls.transport = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"utils.common_utils": SimpleNamespace(load_env_file=Mock())}):
            spec.loader.exec_module(cls.transport)

    def setUp(self):
        self.day = date(2027, 7, 12)
        self.slot = et_slot(self.day).astimezone(timezone.utc)
        self.deadline = self.slot + timedelta(minutes=1)
        self.now = self.slot + timedelta(seconds=50)
        self.case = test_et_valves.EtValveTests()
        self.case.setUp()
        self.hardware = object.__new__(self.transport.ValveController)
        self.hardware.valve_state_url = "http://field.invalid/valve_state"

    def job(self, valve="TRAD"):
        doc = et_request(self.day, valve, 15)
        doc["status"] = "SCHEDULED"
        self.case.schedules.save(doc)
        return doc["_id"]

    def run_on(self, key):
        with patch("trad_valves.datetime", wraps=datetime) as clock:
            clock.now.side_effect = lambda *_: self.now
            return self.case.worker("turn_on_valve.py", key, self.slot, et_clock=lambda: self.now)

    def test_backup_or_owner_write_crosses_midnight_minute(self):
        for stage in ("backup", "owner"):
            with self.subTest(stage=stage):
                self.setUp()
                key = self.job()
                def schedule_off(at, key):
                    if stage == "backup":
                        self.now = self.deadline
                    return self.case.accept_off(at, key)
                def save_owner(doc):
                    if stage == "owner" and doc.get("active"):
                        self.now = self.deadline
                    return save(doc)
                save = self.case.queue.save
                self.case.scheduler.schedule_irrigation_off.side_effect = schedule_off
                with patch.object(self.case.queue, "save", side_effect=save_owner):
                    self.assertEqual(self.run_on(key), 0)
                self.case.controller.open.assert_not_called()
                self.assertEqual(self.case.schedules[key]["status"], "MISSED")
                self.assertFalse(self.case.queue["trad_main"]["active"])
                self.assertEqual(self.case.run_queued_off(0), 0)
                self.case.controller.close.assert_not_called()
                self.assertEqual(self.case.schedules[key]["status"], "MISSED")

    def test_http_request_cutoff_before_first_send(self):
        with patch.object(self.transport, "datetime", wraps=datetime) as clock, \
                patch.object(self.transport.requests, "get") as get:
            clock.now.return_value = self.deadline
            self.assertIsNone(self.hardware.open(deadline=self.deadline))
            get.assert_not_called()

    def test_retries_that_fit_before_deadline_can_succeed(self):
        def sleep(seconds):
            self.now += timedelta(seconds=seconds)
        with patch.object(self.transport, "datetime", wraps=datetime) as clock, \
                patch.object(self.transport, "sleep", side_effect=sleep), \
                patch.object(self.transport.requests, "get", side_effect=[
                    Mock(status_code=503), Mock(status_code=200)]) as get:
            clock.now.side_effect = lambda *_: self.now
            self.assertTrue(self.hardware.open(deadline=self.deadline))
        self.assertEqual(get.call_count, 2)
        self.assertTrue(all(c.kwargs["allow_redirects"] is False for c in get.call_args_list))

    def test_retry_waking_at_deadline_never_sends_another_on(self):
        def delayed_wakeup(seconds):
            self.now = self.deadline
        with patch.object(self.transport, "datetime", wraps=datetime) as clock, \
                patch.object(self.transport, "sleep", side_effect=delayed_wakeup), \
                patch.object(self.transport.requests, "get", return_value=Mock(status_code=503)) as get:
            clock.now.side_effect = lambda *_: self.now
            self.assertIs(self.hardware.open(deadline=self.deadline), False)
        get.assert_called_once()

    def test_lost_ack_at_deadline_stops_retries_and_immediately_closes_trad(self):
        key = self.job()
        def lose_ack(*args, **kwargs):
            self.case.trad_open = True
            self.now = self.deadline
            raise self.transport.requests.exceptions.ReadTimeout("test acknowledgement lost")
        self.case.controller.open.side_effect = self.hardware.open
        with patch.object(self.transport, "datetime", wraps=datetime) as clock, \
                patch.object(self.transport.requests, "get", side_effect=lose_ack) as get:
            clock.now.side_effect = lambda *_: self.now
            self.assertEqual(self.run_on(key), 1)
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["params"], {"valve_state": "TRADON"})
        self.case.controller.close.assert_called_once_with(with_ai=False)
        self.assertFalse(self.case.trad_open)
        self.assertEqual(self.case.schedules[key]["status"], "VALVE_CLOSED")
        self.assertNotIn("actual_start_at", self.case.schedules[key])

    def test_mirror_watchdog_spans_deadline_without_any_on(self):
        key = self.job("AI")
        def set_max_run(**kwargs):
            self.now = self.deadline
            return True
        self.case.controller.set_max_run.side_effect = set_max_run
        self.assertEqual(self.run_on(key), 0)
        self.case.controller.open.assert_not_called()
        self.case.controller.close.assert_not_called()
        self.assertEqual(self.case.schedules[key]["status"], "MISSED")

    def test_mirror_lost_ack_preserves_a_running_ai_row(self):
        key = self.job("AI")
        self.case.controller.open.side_effect = None
        self.case.controller.open.return_value = False
        self.assertEqual(self.run_on(key), 1)
        self.case.controller.open.assert_called_once_with(with_ai=True, deadline=self.deadline)
        self.case.controller.close.assert_not_called()
        self.assertEqual(self.case.schedules[key]["status"], "VALVE_ON_NO_ACK")

    def test_mirror_lost_ack_closes_an_unshared_ai_main(self):
        key = self.job("AI")
        queue = self.case.queue["valve_queue"]
        queue["ai_queue"].clear()
        self.case.queue.save(queue)
        self.case.controller.open.side_effect = None
        self.case.controller.open.return_value = False
        self.case.controller.close.side_effect = None
        self.case.controller.check_status.side_effect = None
        self.case.controller.check_status.return_value = {"AI Valve State": "closed"}
        self.assertEqual(self.run_on(key), 1)
        self.case.controller.close.assert_called_once_with(with_ai=True)
        self.case.controller.check_status.assert_called_once_with()
