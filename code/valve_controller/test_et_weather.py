from datetime import date, datetime, timedelta
import unittest
from unittest.mock import Mock, call, patch
from zoneinfo import ZoneInfo

import requests

from et_weather import ETDataPending, PST, weekly_et


class WeeklyETTests(unittest.TestCase):
    monday = date(2025, 5, 5)

    def setUp(self):
        self.settings = {"crop_settings": {"crop_coefficients": [1, 1, 1, .75, 1.2] + [1] * 7}}
        self.hours, self.days = [], []
        for index in range(7):
            stamp = self.monday - timedelta(days=7 - index)
            base = {"Date": stamp.isoformat(), "Station": "39"}
            self.days.append({**base, "Scope": " Daily ", "DayEto": {"Value": ".2", "Unit": "(in)"}})
            for hour in range(1, 25):
                self.hours.append({**base, "Scope": "Hourly", "Hour": f"{hour:02d}00",
                                   "HlyEto": {"Value": ".01", "Unit": "(in)", "Qc": " "}})
        patcher = patch("et_weather.requests.get", side_effect=self.response)
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    def response(self, url, *, params, timeout):
        self.assertTrue(url.startswith("https://"))
        self.assertEqual((params["targets"], params["startDate"]), ("39", "2025-04-28"))
        self.assertIn(params["endDate"], ("2025-05-03", "2025-05-04"))
        self.assertEqual(params["unitOfMeasure"], "E")
        records = {"hly-eto": self.hours, "day-eto": self.days}[params["dataItems"]]
        reply = Mock()
        reply.json.return_value = {"Data": {"Providers": [{"Type": " Station ", "Records": records}]}}
        return reply

    def budget(self, **kwargs):
        return weekly_et(self.settings, self.monday, api_key="test-key", **kwargs)

    def test_final_uses_168_unique_hours_prior_mondays_kc_and_independent_daily_diagnostic(self):
        self.hours.extend([self.hours[0], dict(self.hours[0], Station="40")])
        details = {}
        water, stamp, count = self.budget(diagnostics=details)
        self.assertAlmostEqual(water, 168 * .01 * .75)
        self.assertEqual(stamp, datetime(2025, 5, 5, tzinfo=PST))
        self.assertEqual(count, 168)
        self.assertEqual((details["source"], details["hourly_count"], details["daily_count"]), ("hourly", 168, 7))
        self.assertAlmostEqual(details["daily_crop_et_inches"], 7 * .2 * .75)

    def test_sunday_preplan_uses_only_published_hours_ending_by_aware_cutoff(self):
        cutoff = datetime(2025, 5, 4, 23, 25, tzinfo=ZoneInfo("America/Los_Angeles"))
        self.hours[-3]["HlyEto"]["Value"] = None
        water, stamp, count = self.budget(as_of=cutoff)
        self.assertEqual(count, 144 + 21)
        self.assertEqual(stamp, datetime(2025, 5, 4, 21, tzinfo=PST))
        self.assertAlmostEqual(water, .75 * .01 * count)
        self.assertEqual(self.get.call_count, 1)
        with self.assertRaisesRegex(ValueError, "time zone"):
            self.budget(as_of=cutoff.replace(tzinfo=None))

    def test_provisional_requires_complete_prior_days_and_an_observed_sunday_hour(self):
        cutoff = datetime(2025, 5, 4, 23, tzinfo=PST)
        self.hours[0]["HlyEto"]["Qc"] = "M"
        self.days[0]["DayEto"]["Value"] = None
        with self.assertRaises(ETDataPending):
            self.budget(as_of=cutoff)
        self.hours[0]["HlyEto"]["Qc"] = " "
        del self.hours[144:]
        with self.assertRaises(ETDataPending):
            self.budget(as_of=cutoff)

    def test_provisional_replaces_incomplete_days_without_counting_their_hours_or_future_sunday_et(self):
        self.hours[0]["HlyEto"]["Value"] = None
        self.hours[143]["HlyEto"]["Value"] = None
        self.days[0]["DayEto"]["Value"] = ".50"
        self.days[5]["DayEto"]["Value"] = "0"
        self.days[6]["DayEto"]["Value"] = "9"
        cutoff = datetime(2025, 5, 4, 23, 25, tzinfo=ZoneInfo("America/Los_Angeles"))
        details = {}
        water, through, count = self.budget(as_of=cutoff, diagnostics=details)
        self.assertAlmostEqual(water, (.50 + 4 * .24 + .00 + 22 * .01) * .75)
        self.assertEqual(count, 4 * 24 + 2 + 22)
        self.assertEqual(through, datetime(2025, 5, 4, 22, tzinfo=PST))
        self.assertEqual(details["source"], "hourly_daily")
        self.assertEqual(details["substituted_dates"], ["2025-04-28", "2025-05-03"])
        self.assertEqual(self.get.call_count, 2)
        query = self.get.call_args.kwargs["params"]
        self.assertEqual((query["dataItems"], query["endDate"]), ("day-eto", "2025-05-03"))

    def test_final_falls_back_to_seven_daily_observations_without_mixing_in_partial_hours(self):
        self.hours.append(dict(self.hours[-1], HlyEto={"Value": "1", "Unit": "(in)"}))
        details = {}
        water, stamp, count = self.budget(diagnostics=details)
        self.assertEqual(count, 7)
        self.assertEqual(stamp, datetime(2025, 5, 5, tzinfo=PST))
        self.assertAlmostEqual(water, 7 * .2 * .75)
        self.assertEqual((details["source"], details["hourly_count"]), ("daily", 167))
        self.days[-1]["DayEto"]["Value"] = None
        with self.assertRaisesRegex(ETDataPending, "167 hours and 6 days"):
            self.budget()

    def test_all_zero_reports_are_a_valid_week_unavailable_reports_are_not(self):
        for row in self.hours:
            row["HlyEto"]["Value"] = "0"
        self.days.clear()
        self.assertEqual(self.budget()[::2], (0.0, 168))
        self.get.side_effect = requests.ConnectionError("transport failure with test-key")
        with self.assertRaises(ETDataPending) as error:
            self.budget()
        self.assertNotIn("test-key", str(error.exception))

    def test_missing_daily_diagnostic_cannot_block_a_complete_hourly_budget(self):
        def no_daily(url, *, params, timeout):
            if params["dataItems"] == "day-eto":
                raise requests.Timeout("test-key")
            return self.response(url, params=params, timeout=timeout)
        self.get.side_effect = no_daily
        details = {}
        self.assertEqual(self.budget(diagnostics=details)[2], 168)
        self.assertIsNone(details["daily_crop_et_inches"])

    def test_transport_and_http_failures_honor_attempt_count_and_backoff(self):
        failures = [requests.ConnectionError("test-key"), requests.HTTPError("temporary error")]

        def recover(url, *, params, timeout):
            if failures:
                failure = failures.pop(0)
                if isinstance(failure, requests.ConnectionError):
                    raise failure
                response = Mock()
                response.raise_for_status.side_effect = failure
                return response
            return self.response(url, params=params, timeout=timeout)

        self.get.side_effect = recover
        with patch("et_weather.sleep") as sleep:
            self.assertEqual(self.budget(max_retries=3, backoff_factor=.25)[2], 168)
        self.assertEqual(self.get.call_count, 4)
        self.assertEqual(sleep.call_args_list, [call(.25), call(.5)])

    def test_complete_response_with_missing_observations_is_not_retried(self):
        self.hours.pop()
        self.days.pop()
        with patch("et_weather.sleep") as sleep, self.assertRaises(ETDataPending):
            self.budget(max_retries=4, backoff_factor=2)
        self.assertEqual(self.get.call_count, 2)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
