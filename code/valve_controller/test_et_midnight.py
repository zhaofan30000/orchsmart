from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import os
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from schedule_irrigation import process_schedules
from scheduler import Scheduler
import test_et_valves as valve_tests

with patch.dict(sys.modules, {"utils.db_utils": SimpleNamespace(
        get_db=lambda server, db_name: server[db_name], save_doc=lambda db, doc: db.save(doc),
        get_connected_server=None)}):
    import schedule_util


ORCHARD = ZoneInfo("America/Los_Angeles")
WALL_FORMAT = "%Y-%m-%d-%H-%M-%S"


class Database:
    def __init__(self):
        self.docs = {}

    def __contains__(self, key):
        return key in self.docs

    def __getitem__(self, key):
        return deepcopy(self.docs[key])

    def get(self, key):
        return deepcopy(self.docs.get(key))

    def __setitem__(self, key, value):
        self.save({**value, "_id": key})

    def save(self, value):
        key = value["_id"]
        current = self.docs.get(key, {}).get("_rev")
        if value.get("_rev") != current:
            raise ValueError(f"Revision conflict for {key}")
        value["_rev"] = (current or 0) + 1
        self.docs[key] = deepcopy(value)

    def __delitem__(self, key):
        del self.docs[key]

    def find(self, query):
        return [self[key] for key in self.docs if self.matches(self[key], query["selector"])][:query.get("limit")]

    @classmethod
    def matches(cls, doc, selector):
        for field, condition in selector.items():
            if field == "$or":
                if not any(cls.matches(doc, option) for option in condition):
                    return False
                continue
            value = doc
            for part in field.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if not isinstance(condition, dict):
                if value != condition:
                    return False
            else:
                for operator, target in condition.items():
                    if operator == "$exists":
                        if (value is not None) != target:
                            return False
                    elif value is None:
                        return False
                    elif operator == "$in":
                        if value not in target:
                            return False
                    elif operator == "$gte":
                        if value < target:
                            return False
                    elif operator == "$lte":
                        if value > target:
                            return False
                    elif operator == "$lt":
                        if value >= target:
                            return False
                    else:
                        raise AssertionError(f"Unhandled test selector {operator}")
        return True


class WeeklyEtTests(unittest.TestCase):
    def setUp(self):
        self.weeks, self.schedules = Database(), Database()
        self.server = {"weekly_irr_settings": self.weeks, "irrigation_schedules": self.schedules,
                       "site_settings": {"row_settings": {"ai_follows_trad": False},
                                         "irrigation_settings": {"irrigation_rate": 0.06},
                                         "crop_settings": {"crop_coefficients": [1.0] * 12}}}
        weather = patch.object(schedule_util, "weekly_et")
        self.weather = weather.start()
        self.addCleanup(weather.stop)
        self.weather.return_value = (0.14, datetime(2026, 12, 31, tzinfo=timezone.utc), 168)
        env = patch.dict(os.environ, {"CIMIS_API_KEY": "offline-test"})
        env.start()
        self.addCleanup(env.stop)

    def week(self, monday, enabled=None, minutes=140):
        key = monday.isoformat()
        doc = {"start_date": key, "end_date": (monday + timedelta(days=6)).isoformat(),
               "et_irr_days": enabled or [True] * 7}
        if minutes is not None:
            doc.update(irr_balance_mins=minutes, total_irr_required_mins=minutes,
                       et_irr_amounts=[minutes // 7] * 7)
        self.weeks[key] = doc

    def maintain(self, now):
        schedule_util.update_curr_week_et_schedule(self.server, now=now)

    def key(self, day):
        return f"{day.isoformat()}-00-00-00-ET-TRAD"

    def day_doc(self, day):
        return self.schedules[self.key(day)]

    def test_winter_and_summer_night_before_submit_one_absolute_midnight_job(self):
        for day, offset in [(date(2027, 1, 13), "-08:00"), (date(2027, 7, 14), "-07:00")]:
            with self.subTest(day=day):
                midnight = datetime.combine(day, datetime.min.time(), ORCHARD)
                now = (midnight - timedelta(minutes=35)).astimezone(timezone.utc)
                self.week(day - timedelta(days=day.weekday()))
                with patch("scheduler.os.path.isfile", return_value=True), patch("scheduler.subprocess.run") as at:
                    at.return_value.returncode = 0
                    for clock in (now, now + timedelta(minutes=5)):
                        process_schedules(self.schedules, Scheduler(), lambda: self.maintain(clock), now=clock)
                doc = self.day_doc(day)
                self.assertEqual((doc["status"], doc["schedule_kind"]), ("SCHEDULED", "weekly_et"))
                self.assertEqual(doc["scheduled_at"], day.isoformat() + "T00:00:00" + offset)
                self.assertEqual(doc["requested_start_time"], midnight.astimezone().strftime(WALL_FORMAT))
                at.assert_called_once()
                self.assertEqual(at.call_args.args[0], ["at", "-t", midnight.astimezone(timezone.utc).strftime("%Y%m%d%H%M")])
                self.assertIn(self.key(day), at.call_args.kwargs["input"])

    def test_sunday_evening_prequeues_monday_across_dst_and_utc_date_change(self):
        monday = date(2027, 11, 8)
        self.week(monday - timedelta(days=7))
        self.week(monday)
        now = datetime.fromisoformat("2027-11-08T07:30:00+00:00")
        with patch("scheduler.os.path.isfile", return_value=True), patch("scheduler.subprocess.run") as at:
            at.return_value.returncode = 0
            process_schedules(self.schedules, Scheduler(), lambda: self.maintain(now), now=now)
            after = now + timedelta(minutes=35)
            process_schedules(self.schedules, Scheduler(), lambda: self.maintain(after), now=after)
        at.assert_called_once()
        self.assertEqual(at.call_args.args[0], ["at", "-t", "202711080800"])
        doc = self.day_doc(monday)
        self.assertEqual(doc["scheduled_at"], "2027-11-08T00:00:00-08:00")
        self.assertEqual(doc["status"], "SCHEDULED")
        self.assertGreater(doc["duration_mins"], 0)

    def test_provisional_monday_is_debited_once_when_complete_week_arrives(self):
        monday = date(2027, 7, 12)
        wed = monday + timedelta(days=2)
        self.week(monday - timedelta(days=7))
        self.week(monday, enabled=[True, False, True, False, False, False, False], minutes=None)
        self.server["site_settings"]["irrigation_settings"]["irrigation_rate"] = 0.125
        before_window = datetime(2027, 7, 11, 21, 55, tzinfo=ORCHARD)
        night = before_window + timedelta(minutes=15)
        complete = datetime(2027, 7, 12, 7, tzinfo=ORCHARD)
        def preview_weather(settings, week, *, api_key, as_of, diagnostics):
            self.assertEqual((week, as_of), (monday, night))
            diagnostics.update(source="hourly", hourly_count=160, daily_count=0)
            return 0.125, night - timedelta(hours=1), 160
        self.weather.side_effect = preview_weather
        self.maintain(before_window)
        self.assertNotIn(self.key(monday), self.schedules)
        with patch("scheduler.os.path.isfile", return_value=True), patch("scheduler.subprocess.run") as at:
            at.return_value.returncode = 0
            process_schedules(self.schedules, Scheduler(), lambda: self.maintain(night), now=night)
        provisional = self.day_doc(monday)
        self.assertEqual((provisional["duration_mins"], provisional["status"]), (30, "SCHEDULED"))
        self.assertIsNotNone(self.weather.call_args.kwargs["as_of"])
        def final_weather(settings, week, *, api_key, diagnostics):
            self.assertEqual(week, monday)
            diagnostics.update(source="hourly", daily_crop_et_inches=0.375, hourly_count=168, daily_count=7)
            return 0.375, datetime(2027, 7, 12, tzinfo=ORCHARD), 168
        self.weather.side_effect = final_weather
        self.maintain(complete)
        self.maintain(complete + timedelta(minutes=10))
        self.assertEqual(self.day_doc(monday), provisional)
        self.assertEqual(self.day_doc(wed)["duration_mins"], 150)
        for weekday in (1, 3, 4, 5, 6):
            self.assertNotIn(self.key(monday + timedelta(days=weekday)), self.schedules)

    def test_disabled_monday_is_not_prequeued_even_when_week_has_water_remaining(self):
        monday = date(2027, 7, 12)
        self.week(monday - timedelta(days=7))
        self.week(monday, enabled=[False, True, True, True, True, True, True], minutes=None)
        night = datetime(2027, 7, 11, 23, 0, tzinfo=ORCHARD)
        self.weather.return_value = (0.125, night - timedelta(hours=1), 164)
        self.maintain(night)
        self.assertNotIn(self.key(monday), self.schedules)

    def test_pending_half_hour_schedule_moves_to_midnight_and_can_be_disabled_after_submission(self):
        monday = date(2027, 7, 12)
        self.week(monday)
        tuesday = monday + timedelta(days=1)
        old_stamp = tuesday.isoformat() + "-00-30-00"
        old_key = old_stamp + "-TRAD"
        self.schedules[old_key] = {"requested_start_time": old_stamp, "valve_type": "TRAD",
                                   "planned_by": "system", "status": "SCHEDULED", "duration_mins": 20}
        night = datetime.combine(monday, datetime.min.time(), ORCHARD) + timedelta(hours=23)
        with patch("scheduler.os.path.isfile", return_value=True), patch("scheduler.subprocess.run") as at:
            at.return_value.returncode = 0
            process_schedules(self.schedules, Scheduler(), lambda: self.maintain(night), now=night)
            self.assertEqual(self.schedules[old_key]["status"], "SUPERSEDED")
            self.assertEqual(self.day_doc(tuesday)["status"], "SCHEDULED")
            week = self.weeks[monday.isoformat()]
            week["et_irr_days"][1] = False
            self.weeks.save(week)
            self.maintain(night + timedelta(minutes=15))
            self.assertEqual(self.day_doc(tuesday)["status"], "SUPERSEDED")
            at.assert_called_once()

    def test_manual_and_completed_legacy_jobs_survive_while_disabled_dates_stay_empty(self):
        monday = date(2027, 7, 12)
        self.week(monday, enabled=[True, True, False, True, True, True, True])
        now = datetime(2027, 7, 13, 20, tzinfo=ORCHARD)
        executed_stamp = monday.strftime("%Y-%m-%d") + "-00-30-00"
        executed = executed_stamp + "-TRAD"
        self.schedules[executed] = {"requested_start_time": executed_stamp, "planned_by": "system",
                                    "valve_type": "TRAD", "duration_mins": 30, "status": "VALVE_CLOSED",
                                    "actual_start_time": executed_stamp}
        manual_day = monday + timedelta(days=3)
        manual_stamp = datetime.combine(manual_day, datetime.min.time(), ORCHARD).astimezone().strftime(WALL_FORMAT)
        manual = manual_stamp + "-TRAD"
        self.schedules[manual] = {"requested_start_time": manual_stamp, "planned_by": "adhoc",
                                  "valve_type": "TRAD", "duration_mins": 4, "status": "REQUESTED"}
        original = {key: self.schedules[key] for key in (executed, manual)}
        self.maintain(now)
        self.maintain(now + timedelta(minutes=5))
        for key, expected in original.items():
            self.assertEqual(self.schedules[key], expected)
        self.assertNotIn(self.key(monday), self.schedules)
        self.assertNotIn(self.key(monday + timedelta(days=2)), self.schedules)
        self.assertNotIn(self.key(manual_day), self.schedules)
        remaining = [self.day_doc(monday + timedelta(days=i))["duration_mins"] for i in (4, 5, 6)]
        self.assertEqual(sum(remaining), 140 - 30 - 4)

    def test_dispatched_midnight_worker_opens_and_closes_but_late_and_legacy_jobs_do_not_open(self):
        monday = date(2027, 7, 12)
        self.week(monday)
        day = monday + timedelta(days=2)
        midnight = datetime.combine(day, datetime.min.time(), ORCHARD)
        night = midnight - timedelta(minutes=40)
        field = valve_tests.EtValveTests()
        field.setUp()
        field.schedules = self.schedules
        self.addCleanup(field.tearDown)
        process_schedules(self.schedules, field.scheduler, lambda: self.maintain(night), now=night)
        key = self.key(day)
        field.scheduler.schedule_irrigation.assert_called_once_with(midnight, self.day_doc(day)["duration_mins"], key)
        with patch("trad_valves.datetime", wraps=datetime) as clock:
            clock.now.return_value = midnight.astimezone(timezone.utc)
            self.assertEqual(field.worker("turn_on_valve.py", key, midnight), 0)
            self.assertTrue(field.trad_open)
            self.assertEqual(self.schedules[key]["status"], "VALVE_OPENED")
            clock.now.return_value += timedelta(minutes=self.schedules[key]["duration_mins"])
            self.assertEqual(field.worker("turn_off_valve.py", key), 0)
        self.assertFalse(field.trad_open)
        self.assertEqual(self.schedules[key]["status"], "VALVE_CLOSED")

        next_midnight = midnight + timedelta(days=1)
        next_night = next_midnight - timedelta(minutes=20)
        process_schedules(self.schedules, field.scheduler, lambda: self.maintain(next_night), now=next_night)
        next_key = self.key(next_midnight.date())
        self.assertEqual(self.schedules[next_key]["status"], "SCHEDULED")
        self.assertEqual(field.worker("turn_on_valve.py", next_key, next_midnight + timedelta(minutes=1)), 0)
        self.assertEqual(self.schedules[next_key]["status"], "MISSED")
        old_time = next_midnight + timedelta(minutes=30)
        stamp = old_time.strftime(WALL_FORMAT)
        old_key = stamp + "-TRAD"
        self.schedules[old_key] = {"status": "SCHEDULED", "valve_type": "TRAD", "planned_by": "system",
                                   "duration_mins": 20, "requested_start_time": stamp}
        self.assertEqual(field.worker("turn_on_valve.py", old_key, old_time), 0)
        self.assertEqual(self.schedules[old_key]["status"], "SUPERSEDED")
        self.assertFalse(field.trad_open)
        self.assertEqual(field.controller.open.call_count, 1)


if __name__ == "__main__":
    unittest.main()
