import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from configparser import RawConfigParser
from pathlib import Path


SYSTEMD = Path(__file__).with_name("systemd")


class LaunchTests(unittest.TestCase):
    @staticmethod
    def unit(name):
        parser = RawConfigParser()
        parser.read(SYSTEMD / name)
        return parser

    def test_same_hour_independent_services(self):
        for name, row in (("ai-irrigation-scheduler", 3), ("row7-mppi", 7)):
            self.assertEqual(self.unit(name + ".timer")["Timer"]["OnCalendar"], "*-*-* *:00:00 UTC")
            service = self.unit(name + ".service")["Service"]
            self.assertTrue(service["ExecStart"].endswith(f"ai_irrigation_scheduler.sh {row}"))
            self.assertEqual(service["RestartPreventExitStatus"], "74")
        self.assertEqual(self.unit("ai-irrigation-scheduler.timer")["Unit"]["Wants"], "row7-mppi.timer")

    def test_shell_launchers_keep_logs_apart_and_only_row3_uses_configured_remote(self):
        bash = shutil.which("bash")
        if not bash and os.name == "nt":
            candidate = Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe"
            bash = str(candidate) if candidate.exists() else None
        if not bash:
            self.skipTest("requires Bash for offline service launcher simulation")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            conda = root / "miniconda3/etc/profile.d/conda.sh"
            conda.parent.mkdir(parents=True)
            conda.write_bytes(b"conda(){ :; }\npython(){ printenv ORCHSMART_MODEL_DIR && echo \"$@\"; }\nfind(){ :; }\n"
                              b"rclone(){ echo \"$@\" >> \"$HOME/mock_transfers\"; return 1; }\n")
            credentials = root / ".drlic/cred/credentials.sh"
            credentials.parent.mkdir(parents=True)
            credentials.write_bytes(b"ORCHSMART_MODEL_DIR=/private/test-weights\nORCHSMART_MPPI_LOG_REMOTE=fixture:logs\n")
            launcher = SYSTEMD / "ai_irrigation_scheduler.sh"
            env = {k: v for k, v in os.environ.items() if k not in ("ORCHSMART_MODEL_DIR", "ORCHSMART_MPPI_LOG_REMOTE")}
            env["HOME"] = root.as_posix()
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = {row: pool.submit(subprocess.run, [bash, "--noprofile", "--norc", launcher.as_posix(), str(row)],
                                         env=env, capture_output=True, text=True) for row in (3, 7)}
                for row, code in ((3, 74), (7, 0)):
                    result = jobs[row].result()
                    self.assertEqual(result.returncode, code, result.stderr)
            for row, name in ((3, "mppi"), (7, "mppi_row7")):
                logs = list((root / "logs" / name).glob("*/ai_irr_log.txt"))
                self.assertEqual(len(logs), 1)
                output = logs[0].read_text()
                self.assertIn("/private/test-weights", output)
                self.assertIn(f"--row {row} --enqueue", output)
            transfers = (root / "mock_transfers").read_text().splitlines()
            self.assertEqual(len(transfers), 1)
            self.assertTrue(transfers[0].endswith(" fixture:logs"))
            credentials.write_bytes(b"ORCHSMART_MODEL_DIR=/private/test-weights\n")
            local_only = subprocess.run([bash, "--noprofile", "--norc", launcher.as_posix(), "3"],
                                        env=env, capture_output=True, text=True)
            self.assertEqual(local_only.returncode, 0, local_only.stderr)
            self.assertEqual((root / "mock_transfers").read_text().splitlines(), transfers)


if __name__ == "__main__":
    unittest.main()
