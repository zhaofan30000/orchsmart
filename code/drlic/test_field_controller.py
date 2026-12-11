import io
import json
import math
import runpy
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from drlic import field_controller, field_weather
from drlic.field_policy import load_policy
from drlic.field_schedule import drlic_schedule_id, enqueue_drlic_schedule
from drlic.test_field_policy import synthetic_snapshot, write_test_policy


class LocalSchedules(dict):

    def save(self, document):
        key = document["_id"]
        if key in self:
            raise RuntimeError("document already exists")
        self[key] = dict(document)
        if self.lose_response:
            raise ConnectionError("write response lost")

    def __init__(self, *, lose_response=False):
        super().__init__()
        self.lose_response = lose_response


class FieldControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        for row in (1, 9):
            write_test_policy(directory.name, row)
        models = patch.dict("os.environ", {"ORCHSMART_MODEL_DIR": directory.name})
        models.start()
        cls.addClassCleanup(models.stop)
        cls.policy = load_policy()
        cls.now = datetime(2025, 6, 1, 6, 0, tzinfo=timezone.utc)

    def snapshot(self, moisture_fraction):
        return synthetic_snapshot(1, self.now, moisture_fraction)

    def queue(self, schedules, decision):
        slot = datetime.fromisoformat(decision["scheduled_at"])
        return enqueue_drlic_schedule(schedules, slot, decision["duration_mins"], row_no=decision["row_no"],
                                      policy_id=decision["policy_id"], decision=decision)

    def test_dry_prediction_uses_observed_crop_et_and_local_scheduling_day(self):
        result = field_controller.decide(self.policy, self.now, self.snapshot(0.25))
        self.assertEqual(result["source"], "et_safety")
        self.assertLess(result["ppo_predicted_next_ms_percent"], self.policy.mad)
        self.assertEqual(result["scheduled_at"], "2025-06-01T01:00:00-07:00")
        expected = 0.19 * self.policy.crop_coefficients[4]
        self.assertAlmostEqual(result["selected_depth_in"], expected)
        self.assertAlmostEqual(result["forecast_crop_et_in"], 0.24 * self.policy.crop_coefficients[5])
        self.assertEqual(result["duration_mins"], math.floor(expected * 60 / 0.12 + 0.5))
        self.assertAlmostEqual(result["scheduled_depth_in"], result["duration_mins"] * 0.12 / 60)

    def test_ppo_can_recover_from_below_mad_and_can_request_zero(self):
        with patch.object(self.policy, "propose", return_value=self.policy.action_max):
            recovered = field_controller.decide(self.policy, self.now, self.snapshot(0.48))
        self.assertLess(recovered["moisture_ms_percent"], self.policy.mad)
        self.assertGreaterEqual(recovered["ppo_predicted_next_ms_percent"], self.policy.mad)
        self.assertEqual(recovered["source"], "ppo")
        self.assertEqual(recovered["selected_depth_in"], recovered["ppo_depth_in"])
        self.assertGreater(recovered["duration_mins"], 0)
        with patch.object(self.policy, "propose", return_value=0.0):
            wet = field_controller.decide(self.policy, self.now, self.snapshot(1.04))
        self.assertEqual(wet["source"], "ppo")
        self.assertEqual(wet["duration_mins"], 0)
        self.assertEqual(self.queue(LocalSchedules(), wet)["status"], "NO_IRRIGATION")

    def test_half_minute_rounds_up_before_the_safety_prediction(self):
        snapshot = self.snapshot(0.6)
        snapshot["irrigation_rate_in_per_hour"] = 0.12
        crop_et = 0.24 * self.policy.crop_coefficients[5]
        c1, c2, c3, bias = self.policy.coefficients
        moisture = (self.policy.mad - c2 * 0.1255 - c3 * crop_et - bias) / c1
        snapshot["sites_data"]["example-row-1"]["moisture_percent"] = moisture / 100
        with patch.object(self.policy, "propose", return_value=0.125):
            result = field_controller.decide(self.policy, self.now, snapshot)
        self.assertLess(self.policy.predict_next(moisture, 0.125, 0, crop_et), self.policy.mad)
        self.assertEqual(result["source"], "ppo")
        self.assertEqual(result["duration_mins"], 63)
        self.assertAlmostEqual(result["scheduled_depth_in"], 0.126)
        self.assertAlmostEqual(result["ppo_predicted_next_ms_percent"],
                               self.policy.predict_next(moisture, 0.126, 0, crop_et))

    def test_schedule_retries_preserve_original_decision_and_worker_state(self):
        schedules = LocalSchedules(lose_response=True)
        result = field_controller.decide(self.policy, self.now, self.snapshot(0.25))
        first = self.queue(schedules, result)
        self.assertEqual(first["status"], "REQUESTED")
        self.assertEqual(first["_id"], drlic_schedule_id(datetime.fromisoformat(result["scheduled_at"]), 1))
        self.assertEqual(first["row_no"], 1)
        self.assertEqual(first["decision"], result)
        schedules[first["_id"]]["status"] = "SCHEDULED"
        retry = self.queue(schedules, result)
        self.assertEqual(retry["status"], "SCHEDULED")
        self.assertEqual(len(schedules), 1)
        conflicting = {**result, "duration_mins": result["duration_mins"] + 1}
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            self.queue(schedules, conflicting)
        self.assertEqual(schedules[first["_id"]]["duration_mins"], result["duration_mins"])

    def test_other_rows_are_rejected_before_any_write(self):
        db = LocalSchedules()
        with self.assertRaisesRegex(ValueError, "Row 1"):
            enqueue_drlic_schedule(db, self.now, 10, row_no=3, policy_id=self.policy.policy_id)
        self.assertFalse(db)

    def test_both_rows_replay_without_field_connections(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(field_controller, "live_snapshot", side_effect=AssertionError("live read")), \
                patch.object(field_controller, "enqueue_drlic_schedule", side_effect=AssertionError("write")):
            for row, minutes in ((1, 30), (9, 0)):
                inputs = synthetic_snapshot(row, self.now, 0.75)
                policy = load_policy(row_no=row)
                expected = field_controller.decide(policy, self.now, inputs)
                replay = Path(tmp) / "decision.json"
                replay.write_text(json.dumps({"decision": expected}), encoding="utf-8")
                output = io.StringIO()
                with self.subTest(row=row), redirect_stdout(output):
                    self.assertEqual(field_controller.main(["--replay", str(replay)]), 0)
                    self.assertEqual(json.loads(output.getvalue()), expected)
                    self.assertEqual(expected["duration_mins"], minutes)
                other = 9 if row == 1 else 1
                with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()):
                    field_controller.main(["--replay", str(replay), "--row", str(other)])

    def test_live_snapshot_uses_station_39_forecast_calibration_and_only_row1(self):
        current = self.snapshot(0.68)
        doc = {"_id": "2025-05-31 22:15:00", "sites_data": {
            **current["sites_data"], "example-row-3": {"moisture_percent": 0.2},
        }}
        aquaspy = Mock()
        aquaspy.view.return_value = [SimpleNamespace(doc=doc)]
        server = {"aquaspy_data": aquaspy,
                  "site_settings": {"irrigation_settings": {"irrigation_rate": 0.0715}}}
        provenance = {"station": "CIMIS Parlier 39", "forecast_date": "2025-06-01"}
        weather = current["current_weather"], current["forecast_weather"], provenance
        with patch.object(field_weather, "fetch_field_weather", return_value=weather) as fetch:
            snapshot = field_controller.live_snapshot(server, self.now, "test-station-key", self.policy)
        fetch.assert_called_once_with(self.now, "test-station-key",
                                      self.policy.annual_range_c, self.policy.et_coefficient)
        aquaspy.view.assert_called_once_with("_all_docs", startkey="9", endkey="0",
                                             descending=True, limit=9, include_docs=True)
        self.assertEqual(set(snapshot["sites_data"]), {"example-row-1"})
        self.assertEqual(snapshot["aquaspy_document"], doc["_id"])
        self.assertEqual(snapshot["weather_source"], provenance)
        self.assertEqual(snapshot["current_weather"], current["current_weather"])
        self.assertEqual(snapshot["forecast_weather"], current["forecast_weather"])
        self.assertEqual(snapshot["irrigation_rate_in_per_hour"], 0.0715)
        decision = field_controller.decide(self.policy, self.now, snapshot)
        self.assertEqual(decision["moisture_ms_percent"], 68.0)
        self.assertEqual(decision["policy_id"], self.policy.policy_id)
        self.assertTrue(0 <= decision["ppo_depth_in"] <= self.policy.action_max)

    def test_live_snapshot_stops_before_weather_when_row1_missing(self):
        aquaspy = Mock()
        with patch.object(field_weather, "fetch_field_weather", side_effect=AssertionError("Unexpected weather request")):
            for docs in [[], [SimpleNamespace(doc={"sites_data": {"example-row-3": {"moisture_percent": 0.2}}})]]:
                with self.subTest(docs=docs), self.assertRaises(ValueError):
                    aquaspy.view.return_value = docs
                    field_controller.live_snapshot({"aquaspy_data": aquaspy}, self.now, "test-key", self.policy)

    def test_row9_reads_its_latest_probe_even_if_only_row1_reported_in_the_last_poll(self):
        policy = load_policy(row_no=9)
        current = self.snapshot(0.68)
        peer = {"_id": "new", "sites_data": current["sites_data"]}
        own = {"_id": "prior", "sites_data": {"example-row-9": {
            "site_id": "example-row-9", "reporting_ts": "2025-05-31 22:15:00", "moisture_percent": 0.71}}}
        aquaspy = Mock()
        aquaspy.view.return_value = [SimpleNamespace(doc=d) for d in (peer, own)]
        server = {"aquaspy_data": aquaspy, "site_settings": {"irrigation_settings": {"irrigation_rate": 0.0715}}}
        with patch.object(field_weather, "fetch_field_weather", return_value=(
                current["current_weather"], current["forecast_weather"], {})) as weather:
            snapshot = field_controller.live_snapshot(server, self.now, "test-key", policy)
            self.assertEqual((snapshot["aquaspy_document"], set(snapshot["sites_data"])), ("prior", {"example-row-9"}))
            self.assertEqual(field_controller.decide(policy, self.now, snapshot)["moisture_ms_percent"], 71)
            with self.assertRaises(ValueError):
                field_controller.decide(self.policy, self.now, snapshot)
            aquaspy.view.return_value = [SimpleNamespace(doc=peer)]
            with self.assertRaisesRegex(ValueError, "example-row-9"):
                field_controller.live_snapshot(server, self.now, "test-key", policy)
            self.assertEqual(weather.call_count, 1)

    def test_field_entry_routes_replay_to_daily_policy(self):
        entry = Path(__file__).with_name("field_controller.py")
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            replay = Path(tmp) / "snapshot.json"
            replay.write_text(json.dumps({"observation_time": self.now.isoformat(),
                                          "inputs": self.snapshot(0.75)}), encoding="utf-8")
            with patch.object(sys, "argv", [str(entry), "--replay", str(replay)]), \
                    patch.object(field_controller, "live_snapshot", side_effect=AssertionError("live read")), \
                    patch.object(field_controller, "enqueue_drlic_schedule", side_effect=AssertionError("write")), \
                    redirect_stdout(output), self.assertRaises(SystemExit) as stopped:
                runpy.run_path(str(entry), run_name="__main__")
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(json.loads(output.getvalue())["policy_id"], self.policy.policy_id)

    def test_one_next_day_slot_over_year_end_and_clock_changes(self):
        for evening, expected in (
            (date(2025, 12, 31), "2026-01-01T01:00:00-08:00"),
            (date(2025, 3, 8), "2025-03-09T01:00:00-08:00"),
            (date(2025, 11, 1), "2025-11-02T01:00:00-07:00"),
        ):
            with self.subTest(evening=evening):
                self.assertEqual(field_controller.irrigation_slot(evening).isoformat(), expected)

    def test_timer_cli_reserves_each_row_once_and_skips_overnight_replanning(self):
        schedules = LocalSchedules()
        connector = ModuleType("valve_controller.utils.db_utils")
        connector.get_connected_server = Mock(return_value={"irrigation_schedules": schedules})
        def inputs_for_row(_server, _now, _key, policy):
            snapshot = self.snapshot(0.25)
            reading = snapshot["sites_data"].pop("example-row-1")
            snapshot.update(row_no=policy.row_no, sites_data={policy.site_id: reading})
            return snapshot

        def run(row):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(field_controller.main(["--enqueue", "--row", str(row)]), 0)
            return json.loads(output.getvalue())

        with patch.dict(sys.modules, {"valve_controller.utils.db_utils": connector}), \
                patch.dict("os.environ", {"COUCH_DB_USER": "field", "COUCH_DB_PASS": "fixture",
                                          "CIMIS_API_KEY": "fixture", "ORCHSMART_ROW1_SITE_ID": "example-row-1",
                                          "ORCHSMART_ROW9_SITE_ID": "example-row-9"}), \
                patch.object(field_controller, "datetime", wraps=datetime) as clock, \
                patch.object(field_controller, "live_snapshot", side_effect=inputs_for_row) as read:
            clock.now.return_value = self.now.astimezone(field_controller.ORCHARD_TZ)
            for row, site in ((1, "example-row-1"), (9, "example-row-9")):
                record = run(row)
                stored = schedules[record["schedule"]]["decision"]
                self.assertEqual((stored["row_no"], stored["site_id"], stored["scheduled_at"]),
                                 (row, site, "2025-06-01T01:00:00-07:00"))
                self.assertEqual(run(row), record)
            self.assertEqual(len({v["policy_id"] for v in schedules.values()}), 2)
            clock.now.return_value = datetime.fromisoformat("2025-06-01T01:00:00-07:00")
            for row in (1, 9):
                with self.assertRaises(SystemExit), patch("sys.stderr", new=io.StringIO()):
                    run(row)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(len(schedules), 2)
