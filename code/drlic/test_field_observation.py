import unittest
from datetime import date, datetime, timedelta, timezone

import numpy as np

from field_observation import (
    CURRENT_WEATHER_FIELDS,
    OBSERVATION_FIELDS,
    build_field_observation,
    read_row1_moisture,
)


class FieldObservationTests(unittest.TestCase):
    def test_model_input_order_and_units(self):
        current = {
            "Min Rel Hum (%)": 30, "Max Rel Hum (%)": 80, "Avg Rel Hum (%)": 55,
            "Max Air Temp (F)": 90, "Min Air Temp (F)": 60, "Avg Air Temp (F)": 75,
            "Avg Wind Speed (mph)": 3, "Sol Rad (Ly/day)": 470,
            "Precip (in)": 0, "ETo (in)": 0.18,
        }
        forecast = {"Precip (in)": 0.04, "ETo (in)": 0.13}
        obs = build_field_observation(date(2025, 8, 31), current, forecast, 109.4)
        expected = [8, 0.18, 0, 90, 75, 60, 80, 55, 30, 470, 3, 0.13, 0.04, 109.4]
        np.testing.assert_array_equal(obs, np.array(expected, dtype=np.float32))
        self.assertEqual(obs.dtype, np.float32)
        self.assertEqual(len(set(OBSERVATION_FIELDS)), len(expected))

    def test_missing_forecast_cannot_silently_become_zero(self):
        current = dict.fromkeys(CURRENT_WEATHER_FIELDS, 1)
        with self.assertRaisesRegex(ValueError, "Precip"):
            build_field_observation(date(2026, 6, 1), current, {"ETo (in)": 0.2}, 65)

    def test_invalid_measurements(self):
        current = dict.fromkeys(CURRENT_WEATHER_FIELDS, 1.0)
        forecast = {"ETo (in)": 0.2, "Precip (in)": 0.0}
        for field, value in [("Min Rel Hum (%)", 110), ("Sol Rad (Ly/day)", -1),
                             ("Avg Air Temp (F)", np.nan)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                build_field_observation(date(2026, 6, 1), {**current, field: value}, forecast, 50)
        with self.assertRaisesRegex(ValueError, "AquaSpy MS"):
            build_field_observation(date(2026, 6, 1), current, forecast, -0.5)

    def test_vendor_fraction_and_freshness_use_row_reporting_time(self):
        now = datetime(2026, 6, 2, 6, 0, tzinfo=timezone.utc)
        row = {"site_id": "example-row-1", "reporting_ts": "2026-06-01 22:45:00",
               "moisture_percent": 1.09, "avg_moisture": 45.0}
        document = {"sites_data": {"example-row-1": row, "example-row-3": {"moisture_percent": 0.8}}}
        self.assertAlmostEqual(read_row1_moisture(document, now=now, max_age=timedelta(minutes=15)), 109)
        for stamp in ["2026-06-01 22:44:59", "2026-06-02T06:00:01+00:00"]:
            with self.subTest(stamp=stamp):
                row["reporting_ts"] = stamp
                with self.assertRaisesRegex(ValueError, "interval"):
                    read_row1_moisture(document, now=now, max_age=timedelta(minutes=15))
        del document["sites_data"]["example-row-1"]
        with self.assertRaisesRegex(ValueError, "example-row-1"):
            read_row1_moisture(document, now=now, max_age=timedelta(hours=1))

    def test_site_identity_moisture_and_clock_are_required(self):
        now = datetime(2026, 6, 2, 6, 0, tzinfo=timezone.utc)
        row = {"reporting_ts": "2026-06-02T05:59:00+00:00", "moisture_percent": 0.68}
        for invalid in [{"site_id": "example-row-3"}, {"reporting_ts": None}, {"moisture_percent": -0.1},
                        {"moisture_percent": np.inf}, {"moisture_percent": None, "avg_moisture": 68}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                read_row1_moisture({"sites_data": {"example-row-1": {**row, **invalid}}},
                                   now=now, max_age=timedelta(hours=1))
        with self.assertRaisesRegex(ValueError, "time zone"):
            read_row1_moisture({"sites_data": {"example-row-1": row}},
                               now=now.replace(tzinfo=None), max_age=timedelta(hours=1))
