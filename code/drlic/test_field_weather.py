from datetime import date, datetime, timedelta
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from field_weather import CIMIS_FIELDS, CIMIS_URL, PST, fetch_field_weather, forecast_eto


def hourly_record(end, air_temp):
    start = end - timedelta(hours=1)
    row = {"Date": start.date().isoformat(), "Hour": f"{start.hour + 1:02}00",
           "Scope": "hourly", "Station": "39", "Standard": "english"}
    readings = (0.01, 0.02, air_temp, 40.0, 120.0, 3.0)
    for (name, (_, unit)), reading in zip(CIMIS_FIELDS.items(), readings):
        row[name] = {"Value": str(reading), "Qc": " ", "Unit": f"({unit})"}
    return row


class FieldWeatherTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 7, 2, 22, 40, tzinfo=ZoneInfo("America/Los_Angeles"))
        self.last = datetime(2026, 7, 2, 21, tzinfo=PST)
        self.rows = [hourly_record(self.last - timedelta(hours=i), 80 - i) for i in range(25)]
        self.station = {"Data": {"Providers": [{"Type": "station", "Records": self.rows}]}}
        self.forecast = {
            "daily": {"time": ["2026-07-03"], "temperature_2m_mean": [75.0], "precipitation_sum": [12.7]},
            "daily_units": {"temperature_2m_mean": "°F", "precipitation_sum": "mm"},
        }

    @patch("requests.get")
    def test_operational_requests_and_unit_conversions(self, get):
        self.rows.append(hourly_record(self.last + timedelta(hours=1), 200))
        get.side_effect = [Mock(json=lambda: self.station), Mock(json=lambda: self.forecast)]
        current, tomorrow, meta = fetch_field_weather(self.now, "fixture", 10, 0.0023)
        self.assertEqual(len(current), 10)
        self.assertAlmostEqual(current["ETo (in)"], 0.24)
        self.assertAlmostEqual(current["Precip (in)"], 0.48)
        self.assertEqual(current["Min Air Temp (F)"], 57)
        self.assertEqual(current["Max Air Temp (F)"], 80)
        self.assertEqual(current["Avg Air Temp (F)"], 68.5)
        self.assertEqual(current["Sol Rad (Ly/day)"], 120)
        self.assertEqual(meta["observation_end"], self.last.isoformat())
        self.assertEqual(tomorrow["Precip (in)"], 0.5)
        self.assertAlmostEqual(tomorrow["ETo (in)"], forecast_eto(date(2026, 7, 3), 75, 10, 0.0023))
        station_request, meteo_request = get.call_args_list
        self.assertEqual(station_request.args[0], CIMIS_URL)
        self.assertEqual(station_request.kwargs["params"]["unitOfMeasure"], "E")
        self.assertEqual(station_request.kwargs["headers"]["Ocp-Apim-Subscription-Key"], "fixture")
        self.assertNotIn("appKey", station_request.kwargs["params"])
        self.assertEqual(meteo_request.kwargs["params"]["start_date"], "2026-07-03")

    @patch("requests.get")
    def test_latest_missing_and_internal_gap(self, get):
        self.rows[0]["HlyAirTmp"]["Qc"] = "M"
        get.side_effect = [Mock(json=lambda: self.station), Mock(json=lambda: self.forecast)]
        _, _, meta = fetch_field_weather(self.now, "fixture", 10, 0.0023)
        self.assertEqual(meta["observation_end"], (self.last - timedelta(hours=1)).isoformat())
        self.rows.pop(5)
        get.side_effect = [Mock(json=lambda: self.station)]
        with self.assertRaisesRegex(ValueError, "24 consecutive"):
            fetch_field_weather(self.now, "fixture", 10, 0.0023)

    @patch("requests.get")
    def test_stale_station_and_wrong_forecast_units(self, get):
        original = self.rows[:]
        del self.rows[:2]
        get.side_effect = [Mock(json=lambda: self.station)]
        with self.assertRaisesRegex(ValueError, "two hours"):
            fetch_field_weather(self.now, "fixture", 10, 0.0023)
        self.rows[:] = original
        self.forecast["daily_units"]["temperature_2m_mean"] = "°C"
        get.side_effect = [Mock(json=lambda: self.station), Mock(json=lambda: self.forecast)]
        with self.assertRaisesRegex(ValueError, "°F"):
            fetch_field_weather(self.now, "fixture", 10, 0.0023)

    def test_eq16_calibration_and_radiation(self):
        summer = date(2025, 6, 21)
        expected = 0.0023 * (41.7 * 0.408 / 25.4) * 4 * (20 + 17.8)
        self.assertAlmostEqual(forecast_eto(summer, 68, 16, 0.0023), expected, delta=0.002)
        self.assertLess(forecast_eto(date(2025, 12, 21), 68, 16, 0.0023), expected)
        self.assertEqual(forecast_eto(summer, -4, 16, 0.0023), 0)


if __name__ == "__main__":
    unittest.main()
