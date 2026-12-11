from concurrent.futures import ThreadPoolExecutor
from configparser import RawConfigParser
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


UNITS = Path(__file__).resolve().parent / "systemd" / "drlic-field"


class DailyFieldServiceTests(unittest.TestCase):
    def test_separate_23_pacific_timers_route_to_their_own_row(self):
        for name, row in (("drlic-field", 1), ("drlic-row9", 9)):
            timer = RawConfigParser()
            timer.read(UNITS / f"{name}.timer")
            service = RawConfigParser()
            service.read(UNITS / f"{name}.service")
            self.assertEqual(timer["Timer"]["OnCalendar"], "*-*-* 23:00:00 America/Los_Angeles")
            self.assertTrue(service["Service"]["ExecStart"].endswith(f"/drlic_field.sh {row}"))
            self.assertEqual(service["Service"]["Restart"], "on-failure")
            self.assertEqual(service["Service"]["RestartSec"], "10min")
            self.assertNotIn("Requires", timer["Unit"])
            if row == 1:
                self.assertEqual(timer["Unit"]["Wants"], "drlic-row9.timer")

    def test_one_controller_can_fail_while_the_other_submits_its_decision(self):
        bash = shutil.which("bash")
        if not bash and os.name == "nt":
            candidate = Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe"
            bash = str(candidate) if candidate.is_file() else None
        if not bash:
            self.skipTest("requires Bash for offline service launch")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "code/OrchSmart/code").mkdir(parents=True)
            conda = home / "miniconda3/etc/profile.d/conda.sh"
            conda.parent.mkdir(parents=True)
            conda.write_bytes(b'conda(){ :; }\nexport PATH="$HOME/fixture_bin:$PATH"\n')
            creds = home / ".drlic/cred/credentials.sh"
            creds.parent.mkdir(parents=True)
            creds.write_bytes(b"")
            fixture = home / "fixture_bin/python"
            fixture.parent.mkdir()
            fixture.write_bytes(b'#!/usr/bin/env bash\necho "$@"\n[[ "$4" == 1 ]] || exit 42\n')
            fixture.chmod(0o755)
            env = {**os.environ, "HOME": home.as_posix()}
            script = str(UNITS / "drlic_field.sh")
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = {row: pool.submit(subprocess.run, [bash, "--noprofile", "--norc", script, str(row)],
                                         env=env, capture_output=True, text=True) for row in (1, 9)}
                for row, expected_code in ((1, 0), (9, 42)):
                    result = jobs[row].result()
                    self.assertEqual(result.returncode, expected_code, result.stderr)
                    self.assertEqual(result.stdout.strip(), f"-m drlic.field_controller --row {row} --enqueue")
            invalid = subprocess.run([bash, script, "4"], env=env, capture_output=True, text=True)
            self.assertEqual(invalid.returncode, 64)


if __name__ == "__main__":
    unittest.main()
