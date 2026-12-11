import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mppi import mppi as controller
from mppi.mppi import decide
from mppi.row3_field import forecast_hours, probe_readings, station_hours, valve_records
from mppi.row3_inputs import HOUR, executed_depths, root_depth, thresholds
from mppi.row3_model import field_model_path, load_model, load_model_by_id
from mppi.test_inference_model import synthetic_inputs, write_test_model
from valve_controller.schedule_irrigation import dispatch_mppi, enqueue_mppi_schedule


class FieldDataTests(unittest.TestCase):
    def setUp(self):
        self.slot = datetime(2030, 6, 5, 12, tzinfo=timezone.utc)
        self.inputs = synthetic_inputs(3, self.slot)
        self.seed = int(self.slot.timestamp())
        self.probe = self.inputs["probe"]

    def use_test_models(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {"ORCHSMART_MODEL_DIR": directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        for row in (3, 7):
            write_test_model(field_model_path(row), row)

    def test_calibrated_layers_and_paired_depletion(self):
        drying = {"start": self.slot.isoformat(), "end": (self.slot + HOUR).isoformat(),
                  "crop_start": [46] * 12, "crop_end": [45] * 10 + [43, 46],
                  "bare_start": [46] * 12, "bare_end": [45] * 12}
        self.assertEqual(root_depth(drying), 44)
        moisture, fc, mad = thresholds(self.probe, 44)
        self.assertAlmostEqual(moisture, np.mean(self.probe["moisture_values"][:11]))
        self.assertNotEqual(moisture, np.mean(self.probe["moisture_values"]))
        self.assertAlmostEqual(fc, 46.3)
        self.assertAlmostEqual(mad, 32.345346, places=5)
        with self.assertRaisesRegex(ValueError, "site example-row-3"):
            thresholds(dict(self.probe, site_id="example-row-1"), 44)

    def test_both_rows_can_use_either_periods_published_reference_bounds(self):
        for row, site in [(3, "example-row-3"), (7, "example-row-7")]:
            probe = {"site_id": site, "moisture_values": [40] * 12}
            for period, fc, mad in [("S1", 46.71, 32.70), ("S2", 47.19, 33.19)]:
                self.assertEqual(thresholds(probe, 44, row_no=row, paper_period=period),
                                 (40.0, fc, mad))

    def test_row7_uses_its_own_probe_thresholds_and_executed_actions(self):
        site7 = dict(self.probe, site_id="example-row-7", aquaspy_fc_values=[42.0] * 11 + [53.0])
        collector = Mock()
        collector.view.return_value = [SimpleNamespace(doc={"sites_data": {"example-row-3": self.probe, "example-row-7": site7}})]
        readings = probe_readings(collector, self.slot-HOUR, self.slot, row_no=7)
        self.assertEqual(list(readings.values()), [site7])
        water, fc, mad = thresholds(site7, 44, row_no=7)
        self.assertEqual(fc, 42.0)
        self.assertAlmostEqual(water, np.mean(site7["moisture_values"][:11]))
        self.assertLess(mad, thresholds(self.probe, 44, row_no=3)[2])
        collector.view.return_value = [SimpleNamespace(doc={"sites_data": {"example-row-3": self.probe}})]
        self.assertFalse(probe_readings(collector, self.slot-HOUR, self.slot, row_no=7))
        with patch.dict(os.environ, {"ORCHSMART_ROW7_SITE_ID": "probe-seven", "ORCHSMART_ROW3_SITE_ID": ""}):
            assigned = dict(site7, site_id="probe-seven")
            collector.view.return_value = [SimpleNamespace(doc={"sites_data": {"probe-seven": assigned}})]
            self.assertEqual(list(probe_readings(collector, self.slot-HOUR, self.slot, row_no=7).values()), [assigned])
            self.assertFalse(probe_readings(collector, self.slot-HOUR, self.slot, row_no=3))
            with self.assertRaisesRegex(ValueError, "ORCHSMART_ROW3_SITE_ID"):
                controller.site_for_row(3, require_config=True)
            with self.assertRaisesRegex(ValueError, "probe-seven"):
                thresholds(site7, 44, row_no=7)
            self.assertEqual(thresholds(site7, 44, row_no=7, public_example=True)[1], 42)
        doc = {"valve_type": "AI", "status": "VALVE_CLOSED", "actual_start_at": self.slot.isoformat()}
        docs = [dict(doc, row_no=i, actual_stop_at=(self.slot + timedelta(minutes=m)).isoformat())
                for i, m in [(3, 15), (7, 30)]]
        collector.find.return_value = docs
        actual = list(valve_records(collector, self.slot, self.slot+HOUR, row_no=7))
        self.assertEqual(collector.find.call_args.args[0]["selector"]["row_no"]["$in"], [7, "7"])
        self.assertEqual(executed_depths(actual, self.slot, self.slot+HOUR, 0.08, row_no=7), [0.04])

    def test_utc_elapsed_water_across_hour_and_independent_of_other_rows(self):
        start = self.slot + timedelta(minutes=45)
        record = {"row_no": 3, "valve_type": "AI", "status": "VALVE_CLOSED", "duration_mins": 60,
                  "actual_start_at": start.isoformat(), "actual_stop_at": (start + HOUR / 2).isoformat()}
        others = [dict(record, row_no=1), dict(record, valve_type="TRAD")]
        self.assertEqual(executed_depths([record, *others], self.slot, self.slot + 2 * HOUR, 0.08),
                         [0.02, 0.02])
        stored = dict(record, decision={"inputs": {"irrigation_rate_in_per_hour": 0.04}})
        self.assertEqual(executed_depths([stored], self.slot, self.slot + 2 * HOUR, 0.08), [0.01, 0.01])
        with self.assertRaisesRegex(ValueError, "unresolved close"):
            executed_depths([dict(record, actual_stop_at=None)], self.slot, self.slot + HOUR, 0.08)

    def test_station_hour_ending_midnight_maps_to_previous_interval(self):
        stamp = datetime(2025, 5, 12, 7, tzinfo=timezone.utc)
        values = {"HlyAsceEto": ["in", 0.02], "HlyPrecip": ["in", 0], "HlySolRad": ["Ly/day", 44],
                  "HlyAirTmp": ["F", 65], "HlyWindSpd": ["mph", 8]}
        row = {"Station": "39", "Scope": "Hourly", "Date": "2025-05-11", "Hour": "2400",
               **{k: {"Value": str(v), "Unit": u} for k, (u, v) in values.items()}}
        get = Mock()
        get.return_value.json.return_value = {"Data": {"Providers": [{"Type": "station", "Records": [row]}]}}
        self.assertEqual(station_hours(stamp, stamp + HOUR, "fixture", get=get)[stamp], [.02, 0, 44, 65, 8])

    def test_forecast_matches_hour_ending_and_gp_units(self):
        fields = ("et0_fao_evapotranspiration", "precipitation", "shortwave_radiation",
                  "temperature_2m", "wind_speed_10m")
        data = {"time": [int((self.slot + i * HOUR).timestamp()) for i in range(25)]}
        data.update({k: [0] + [v] * 24 for k, v in zip(fields, [2.54, 25.4, 100, 68, 10])})
        get = Mock()
        get.return_value.json.return_value = {"hourly": data, "hourly_units":
            dict(zip(fields, ["mm", "mm", "W/m²", "°F", "mp/h"]))}
        forecast = forecast_hours(self.slot, get=get)
        np.testing.assert_allclose(forecast[0], [0.1, 1, 100 * 86400 / 41840, 68, 7.48])
        self.assertEqual(len(forecast), 24)

    def test_missing_station_hour_never_becomes_observed_fallback_et(self):
        server = {"aquaspy_data": object(), "irrigation_schedules": object(), "site_settings": {
            "crop_settings": {"crop_coefficients": [0.9] * 12}, "irrigation_settings": {"irrigation_rate": .07}}}
        delayed = self.slot - timedelta(minutes=15)
        forecast = [[0.01, 0, 100, 61, 4]] * 25
        with patch.object(controller, "probe_readings", return_value={delayed: self.probe}), \
                patch.object(controller, "station_hours", return_value={}), \
                patch.object(controller, "forecast_hours", return_value=forecast), \
                patch.object(controller, "valve_records", return_value=[]):
            snapshot = controller.live_inputs(server, self.slot, "fixture-key")
        self.assertIsNone(snapshot["previous_crop_et_in"])
        self.assertEqual(snapshot["delay_weather_sources"], ["Open-Meteo"])
        self.assertEqual(snapshot["forecast"], forecast[1:])
        self.assertEqual(snapshot["executed_depth_in"], [0] * 5)

    def test_recorded_state_and_action_depend_only_on_row3(self):
        self.use_test_models()
        data = self.inputs
        model = load_model()
        result = decide(model, data, self.seed)
        self.assertEqual((result["row_no"], result["root_depth_inches"], result["delay_steps"]), (3, 44, 1))
        self.assertEqual((result["mppi"]["total_paths"], result["duration_mins"]), (2000, 21))
        self.assertFalse(result["mppi"]["fallback"])
        self.assertGreater(result["mppi"]["initial_variance"], 0)
        self.assertNotEqual(result["estimated_moisture"], result["measured_moisture"])
        stale = dict(data["probe"], reporting_ts=(self.slot - 5 * HOUR).isoformat())
        with self.assertRaisesRegex(ValueError, "four-hour"):
            decide(model, dict(data, probe=stale), self.seed)

    def test_new_and_archived_candidate_minutes_replay_for_each_row(self):
        self.use_test_models()
        def replay(path, *options):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(controller.main(["--replay", str(path), *options]), 0)
            return json.loads(output.getvalue())

        with TemporaryDirectory() as directory:
            saved = Path(directory) / "decision.json"
            for row, new_paths, new_minutes, old_paths, old_minutes in [
                    (3, 2000, 21, 2000, 20), (7, 0, 0, 0, 0)]:
                with self.subTest(row=row):
                    raw = Path(directory) / "request.json"
                    raw.write_text(json.dumps({"inputs": synthetic_inputs(row, self.slot), "seed": self.seed}),
                                   encoding="utf-8")
                    current = replay(raw)
                    self.assertEqual(current["row_no"], row)
                    self.assertEqual(current["candidate_minutes"], [0, 15, 30, 45, 60])
                    self.assertEqual((current["mppi"]["valid_paths"], current["duration_mins"]),
                                     (new_paths, new_minutes))
                    active = field_model_path(row)
                    archive = active.parent / "models" / f"{current['policy_id']}.npz"
                    archive.parent.mkdir()
                    shutil.copyfile(active, archive)
                    write_test_model(active, row, mean=42)
                    self.assertEqual(replay(raw, "--model", str(archive)), current)
                    saved.write_text(json.dumps({"decision": current}), encoding="utf-8")
                    self.assertEqual(replay(saved), current)

                    legacy = {key: current[key] for key in ("row_no", "policy_id", "seed", "inputs")}
                    legacy["duration_mins"] = old_minutes
                    saved.write_text(json.dumps({"decision": legacy}), encoding="utf-8")
                    historical = replay(saved)
                    self.assertEqual(historical["candidate_minutes"], [0, 30, 60])
                    self.assertEqual((historical["mppi"]["valid_paths"], historical["duration_mins"]),
                                     (old_paths, old_minutes))

    def test_external_models_handle_the_same_synthetic_weather_independently(self):
        reference = {3: ("row3-gp-a664c3a26d9082d25eefe402", True, 0),
                     7: ("row7-gp-c314c44197d6bb0c205e29e2", False, 20)}
        for row, (model_id, fallback, minutes) in reference.items():
            with self.subTest(row=row):
                try:
                    model = load_model_by_id(model_id, row_no=row)
                except FileNotFoundError:
                    self.skipTest(f"External reference checkpoint {model_id} is unavailable")
                decision = decide(model, synthetic_inputs(row, self.slot), self.seed)
                self.assertEqual((decision["row_no"], decision["policy_id"]), (row, model_id))
                self.assertEqual((decision["mppi"]["fallback"], decision["duration_mins"]), (fallback, minutes))
                if fallback:
                    self.assertEqual(decision["mppi"]["valid_paths"], 0)
                    self.assertGreaterEqual(decision["estimated_moisture"], decision["mad"])
                else:
                    self.assertGreater(decision["mppi"]["valid_paths"], 0)
                    self.assertLess(decision["mppi"]["valid_paths"], decision["mppi"]["total_paths"])

    def test_weighted_depth_executes_to_nearest_minute_between_candidate_levels(self):
        model = SimpleNamespace(row_no=3, model_id="fixture", root_depth_inches=44, max_training_variance=1,
                                predict=lambda x: (x[:, 0], np.zeros(len(x))))
        inputs = self.inputs
        result = decide(model, inputs, self.seed)
        rate = inputs["irrigation_rate_in_per_hour"]
        self.assertFalse(result["mppi"]["fallback"])
        draws = np.random.default_rng(self.seed).choice([0, 15, 30, 45, 60], size=(2000, 24))
        factors = np.where(np.asarray(inputs["forecast"])[:, 0] > 0, 0.8, 0.1)
        scores = -50 * rate / 60 * (draws @ (factors * 0.95 ** np.arange(24)))
        weights = np.exp((scores - scores.max()) / 0.3)
        mean_minutes = np.average(draws[:, 0], weights=weights)
        self.assertAlmostEqual(result["mppi"]["action"] * 60 / rate, mean_minutes)
        self.assertEqual(result["duration_mins"], int(mean_minutes + 0.5))
        self.assertNotIn(result["duration_mins"], result["candidate_minutes"])
        self.assertAlmostEqual(result["scheduled_depth_in"], rate * result["duration_mins"] / 60)
        schedules, scheduler = Mock(), Mock()
        schedules.get.return_value = None
        request = enqueue_mppi_schedule(schedules, self.slot, result["duration_mins"],
                                        row_no=3, policy_id=result["policy_id"], decision=result)
        schedules.find.return_value = [request]
        dispatch_mppi(schedules, scheduler, self.slot, row_no=3)
        scheduler.schedule_irrigation_now.assert_called_once_with(result["duration_mins"], request["_id"])

    def test_hourly_entries_submit_independent_model_decisions_once_per_row(self):
        self.use_test_models()
        docs = {}
        schedules = Mock()
        schedules.get.side_effect = docs.get
        schedules.save.side_effect = lambda doc: docs.update({doc["_id"]: doc})
        schedules.find.side_effect = lambda query: [d for d in docs.values() if d["status"] == "REQUESTED"
                                                    and d["row_no"] == query["selector"]["row_no"]]
        class Database:
            get, save, find = schedules.get, schedules.save, schedules.find
            def __getitem__(self, key):
                return docs[key]
        server = {"site_settings": {"irrigation_settings": {"mppi_enabled": True}},
                  "irrigation_schedules": Database()}
        connection = SimpleNamespace(get_connected_server=lambda *_: server)
        inputs = {row: synthetic_inputs(row, self.slot) for row in (3, 7)}
        with patch.dict(os.environ, {"ORCHSMART_ROW3_SITE_ID": "example-row-3",
                                     "ORCHSMART_ROW7_SITE_ID": "example-row-7"}), \
                patch.dict(sys.modules, {"valve_controller.utils.db_utils": connection}), \
                patch("valve_controller.schedule_irrigation.Scheduler") as scheduler, \
                patch.object(controller, "live_inputs", side_effect=lambda *args,row_no: inputs[row_no]) as read, \
                patch.object(controller, "datetime", wraps=datetime) as clock, redirect_stdout(io.StringIO()):
            clock.now.return_value = self.slot
            for row in [7, 3, 3, 7]:
                self.assertEqual(controller.main(["--enqueue", "--row", str(row),
                                                  "--dbuser", "mock", "--dbpass", "fixture"]), 0)
        self.assertEqual(read.call_count, 2)
        scheduler.return_value.schedule_irrigation_now.assert_called_once()
        by_row = {d["row_no"]: d for d in docs.values()}
        self.assertEqual(set(by_row), {3, 7})
        self.assertEqual([(by_row[n]["duration_mins"], by_row[n]["status"]) for n in (3, 7)],
                         [(21, "SCHEDULED"), (0, "NO_IRRIGATION")])
        for row in (3, 7):
            decision = by_row[row]["decision"]
            self.assertTrue(decision["policy_id"].startswith(f"row{row}-gp-"))
            self.assertEqual(decision["candidate_minutes"], [0, 15, 30, 45, 60])
            self.assertEqual(decision["mppi"]["uncertainty_threshold"], 0.5)
            self.assertEqual(decision["depletion_fraction"], 0.5)


if __name__ == "__main__":
    unittest.main()
