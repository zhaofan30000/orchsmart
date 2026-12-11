import os
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, patch

from schedule_irrigation import dispatch_drlic, enqueue_schedule, process_schedules
from scheduler import Scheduler


def field_request(stamp):
    return {"_id": "row1-job", "status": "REQUESTED", "planned_by": "DRLIC",
            "policy_id": "test-policy", "duration_mins": 25,
            "requested_start_time": "2027-02-01-09-00-00", "decision": {"scheduled_at": stamp}}


class DispatchTests(unittest.TestCase):
    def test_night_before_request_survives_et_failure_and_host_timezone_difference(self):
        request = field_request("2027-02-01T01:00:00-08:00")
        db, scheduler = Mock(), Mock()
        db.find.side_effect = [[request], []]
        now = datetime.fromisoformat("2027-02-01T07:20:00+00:00")

        def unavailable():
            self.assertEqual(request["status"], "SCHEDULED")
            raise RuntimeError("ET service offline")

        with self.assertRaisesRegex(RuntimeError, "ET service offline"):
            process_schedules(db, scheduler, unavailable, now=now)
        selector = db.find.call_args_list[0].args[0]["selector"]
        self.assertEqual(selector["decision.scheduled_at"], {"$gte": "2027-01-31", "$lt": "2027-02-02"})
        stamp, duration, key = scheduler.schedule_irrigation.call_args.args
        self.assertEqual(stamp.astimezone(timezone.utc), datetime(2027, 2, 1, 9, tzinfo=timezone.utc))
        self.assertEqual((duration, key), (25, "row1-job"))
        db.save.assert_called_once_with(request)

    def test_unchanged_legacy_request_and_failed_submission(self):
        request = {"_id": "ordinary", "planned_by": "trad-derived", "duration_mins": 18,
                   "requested_start_time": "2027-02-01-01-00-00", "status": "REQUESTED"}
        scheduler, db = Mock(), Mock()
        scheduler.schedule_irrigation.return_value = False
        enqueue_schedule(scheduler, request, db)
        scheduler.schedule_irrigation.assert_called_once_with(datetime(2027, 2, 1, 1), 18, "ordinary")
        db.save.assert_not_called()
        self.assertEqual(request["status"], "REQUESTED")

    def test_due_trad_worker_claim_is_preserved_on_dispatch_conflict(self):
        doc = {"_id": "slot-TRAD", "valve_type": "TRAD", "duration_mins": 18, "status": "REQUESTED",
               "requested_start_time": "2027-02-01-00-30-00"}
        scheduler, db = Mock(), Mock()
        db.save.side_effect = RuntimeError("revision conflict")
        db.get.return_value = {**doc, "status": "VALVE_OPENING", "backup_off_at": "2027-02-01T08:49:00+00:00"}
        self.assertTrue(enqueue_schedule(scheduler, doc, db))
        db.save.assert_called_once()

    def test_only_drlic_automates_row_one_and_ad_hoc_remains_available(self):
        scheduler, db = Mock(), Mock()
        base = {"_id": "slot", "row_no": 1, "valve_type": "AI", "duration_mins": 12,
                "status": "REQUESTED", "requested_start_time": "2027-02-01-01-00-00"}
        for planner in ("DRLIC", "sensor_based", "trad-derived", "MPPI-Algorithm"):
            doc = dict(base, planned_by=planner)
            enqueue_schedule(scheduler, doc, db)
            self.assertEqual(doc["status"], "SUPERSEDED")
        scheduler.schedule_irrigation.assert_not_called()
        for row in (3, 7):
            legacy = dict(base, row_no=row, planned_by="MPPI-Algorithm", status="SCHEDULED")
            enqueue_schedule(scheduler, legacy, db)
            self.assertEqual(legacy["status"], "SUPERSEDED")
        for row, planner in ((1, "adhoc"), (3, "adhoc"), (7, "adhoc")):
            doc = dict(base, row_no=row, planned_by=planner)
            enqueue_schedule(scheduler, doc, db)
            self.assertEqual(doc["status"], "SCHEDULED")
        self.assertEqual(scheduler.schedule_irrigation.call_count, 3)

    def test_repeated_local_hour_and_past_or_unqualified_stamps(self):
        db, scheduler = Mock(), Mock()
        db.find.return_value = [field_request("2026-11-01T01:00:00-07:00"),
                                field_request("2026-11-01T01:00:00-08:00"),
                                field_request("2026-11-01T01:00:00")]
        dispatch_drlic(db, scheduler, datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc))
        self.assertEqual(scheduler.schedule_irrigation.call_count, 1)
        selected = scheduler.schedule_irrigation.call_args.args[0]
        self.assertEqual(selected.astimezone(timezone.utc).hour, 9)

    @patch("scheduler.os.path.isfile", return_value=True)
    @patch("scheduler.subprocess.run")
    def test_absolute_at_start_and_elapsed_close_crossing_clock_change(self, run, _isfile):
        run.return_value.returncode = 0
        start = datetime.fromisoformat("2026-11-01T01:00:00-07:00")
        with patch.dict(os.environ, {"TZ": "America/New_York"}):
            self.assertTrue(Scheduler().schedule_irrigation(start, 60, "DRLIC R1"))
            confirmed = start.astimezone(timezone.utc) + timedelta(seconds=20)
            self.assertTrue(Scheduler().schedule_irrigation_off(confirmed + timedelta(hours=1), "DRLIC R1"))
        opening, closing = run.call_args_list
        self.assertEqual(opening.args[0], ["at", "-t", "202611010800"])
        self.assertEqual(closing.args[0], ["at", "-t", "202611010901"])
        self.assertEqual(opening.kwargs["env"]["TZ"], "UTC0")
        self.assertIn("export TZ=America/New_York\n", opening.kwargs["input"])
        self.assertIn("--request_key 'DRLIC R1'", opening.kwargs["input"])

    @patch("scheduler.os.path.isfile", return_value=True)
    @patch("scheduler.subprocess.run")
    def test_close_is_on_the_following_calendar_date(self, run, _isfile):
        start = datetime(2027, 1, 31, 23, 55, tzinfo=timezone.utc)
        Scheduler().schedule_irrigation_off(start + timedelta(minutes=20), "row1")
        self.assertEqual(run.call_args.args[0], ["at", "-t", "202702010015"])


if __name__ == "__main__":
    unittest.main()
