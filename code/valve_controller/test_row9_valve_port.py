import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class Row9PortTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("field_valve_hardware", Path(__file__).with_name("valve_controller.py"))
        cls.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"utils.common_utils": SimpleNamespace(load_env_file=Mock())}):
            spec.loader.exec_module(cls.module)

    def setUp(self):
        self.hardware = object.__new__(self.module.ValveController)
        self.hardware.host = "field.invalid"
        self.hardware.port = 8120

    def test_invalid_and_conflicting_ports_leave_other_rows_usable(self):
        for value in ("", "-1", "0", "65536", "abc", "8120", "8001", "08003", "8007"):
            with self.subTest(value=value), patch.dict(os.environ, {"ROW9_VALVE_PORT": value}):
                with self.assertRaisesRegex(ValueError, "ROW9_VALVE_PORT"):
                    self.hardware.row_valve_port(9)
                self.assertEqual([self.hardware.row_valve_port(row) for row in (1, 3, 7)], [8001, 8003, 8007])

    def test_default_port_cannot_collide_with_the_main_valve(self):
        self.hardware.port = 8009
        with patch.dict(os.environ):
            os.environ.pop("ROW9_VALVE_PORT", None)
            with self.assertRaisesRegex(ValueError, "conflict"):
                self.hardware.row_valve_port(9)

    def test_all_three_apis_use_the_default_or_overridden_row9_port(self):
        res = Mock(status_code=200, headers={"Content-Type": "application/json"})
        res.json.return_value = {"Row 9 Valve State": "closed"}
        for setting, port in ((None, 8009), ("29019", 29019)):
            with self.subTest(setting=setting), patch.dict(os.environ), \
                    patch.object(self.module, "_send_get_request", return_value=res) as send:
                if setting is None:
                    os.environ.pop("ROW9_VALVE_PORT", None)
                else:
                    os.environ["ROW9_VALVE_PORT"] = setting
                self.assertTrue(self.hardware.open_specific_valve(9))
                self.assertTrue(self.hardware.close_specific_valve(9))
                self.assertEqual(self.hardware.check_specific_valve_status(9), {"Row 9 Valve State": "closed"})
                on, off, status = send.call_args_list
                base = f"http://field.invalid:{port}"
                self.assertEqual(on.args, (f"{base}/valve_state", {"valve_state": "ON"}))
                self.assertEqual(off.args, (f"{base}/valve_state", {"valve_state": "OFF"}))
                self.assertEqual(status.args, (f"{base}/status", {}))
