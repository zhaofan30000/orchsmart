from datetime import timedelta
import unittest

import test_et_valves as et_fixture


class TradRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.field = et_fixture.EtValveTests()
        self.field.setUp()
        self.addCleanup(self.field.tearDown)

    def test_backup_closes_after_open_schedule_disappears(self):
        field = self.field
        self.assertEqual(field.turn_on(), 0)
        self.assertTrue(field.trad_open)
        del field.schedules.docs[field.key]

        self.assertEqual(field.run_queued_off(0), 0)
        self.assertFalse(field.trad_open)
        self.assertEqual(field.events[-1], "read_closed")
        self.assertEqual(field.run_queued_off(1), 0)
        field.controller.close.assert_called_once_with(with_ai=False)

    def test_stale_backup_leaves_later_manual_trad_request_running(self):
        field = self.field
        self.assertEqual(field.turn_on(), 0)
        self.assertEqual(field.run_queued_off(1), 0)
        old_key = field.key
        del field.schedules.docs[old_key]

        next_start = field.start + timedelta(minutes=18)
        stamp = next_start.astimezone().strftime("%Y-%m-%d-%H-%M-%S")
        new_key = f"{stamp}-TRAD"
        field.schedules.save({"_id": new_key, "requested_start_time": stamp, "valve_type": "TRAD",
                              "planned_by": "operator", "status": "SCHEDULED", "duration_mins": 25})
        self.assertEqual(field.worker("turn_on_valve.py", new_key, next_start), 0)
        self.assertEqual(field.run_queued_off(0), 0)
        self.assertTrue(field.trad_open)
        self.assertEqual(field.schedules[new_key]["status"], "VALVE_OPENED")
        field.controller.close.assert_called_once_with(with_ai=False)
        self.assertEqual(field.worker("turn_off_valve.py", new_key), 0)
        self.assertFalse(field.trad_open)

    def test_backup_recovers_if_on_worker_exits_after_device_opens(self):
        field = self.field

        def open_then_exit(with_ai):
            field.open_valve(with_ai)
            raise SystemExit("worker interrupted before recording OPENED")

        field.controller.open.side_effect = open_then_exit
        with self.assertRaises(SystemExit):
            field.turn_on()
        self.assertTrue(field.trad_open)
        self.assertEqual(len(field.accepted_off), 1)
        self.assertLess(field.events.index("queued_off"), field.events.index("open"))
        self.assertEqual(field.run_queued_off(0), 0)
        self.assertFalse(field.trad_open)
        self.assertEqual(field.schedules[field.key]["status"], "VALVE_CLOSED")
        self.assertEqual(field.turn_on(), 0)
        field.controller.open.assert_called_once_with(with_ai=False)

    def test_recreated_schedule_cannot_reopen_a_completed_request_key(self):
        field = self.field
        scheduled = field.schedules[field.key]
        self.assertEqual(field.turn_on(), 0)
        self.assertEqual(field.run_queued_off(1), 0)
        del field.schedules.docs[field.key]
        scheduled.pop("_rev")
        field.schedules.save(scheduled)

        field.turn_on()
        self.assertFalse(field.trad_open)
        field.controller.open.assert_called_once_with(with_ai=False)


if __name__ == "__main__":
    unittest.main()
