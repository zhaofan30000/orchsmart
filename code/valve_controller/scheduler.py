if __package__:
    from .singleton_meta import SingletonMeta
else:
    from singleton_meta import SingletonMeta
from datetime import datetime, timedelta, timezone
import os
import shlex
import subprocess

home_dir = os.path.expanduser("~")

DEFAULT_IRRIGATION_LOG_PATH = f"{home_dir}/logs/irrigation.log"
DEFAULT_IRRIGATION_ON_SCRIPT = f"{home_dir}/scripts/irrigation_on.sh"
DEFAULT_IRRIGATION_OFF_SCRIPT = f"{home_dir}/scripts/irrigation_off.sh"

IRRIGATION_LOG_PATH = os.environ.get("IRR_LOG_PATH", DEFAULT_IRRIGATION_LOG_PATH)
IRRIGATION_ON_SCRIPT = os.environ.get("IRR_ON_SCRIPT", DEFAULT_IRRIGATION_ON_SCRIPT)
IRRIGATION_OFF_SCRIPT = os.environ.get("IRR_OFF_SCRIPT", DEFAULT_IRRIGATION_OFF_SCRIPT)


class Scheduler(metaclass=SingletonMeta):

    def schedule_irrigation(self, start_time: datetime, duration_mins: int, request_key=None):
        if duration_mins <= 0:
            raise ValueError("Invalid duration_mins! Can't be <= 0.")
        return self._submit(IRRIGATION_ON_SCRIPT, start_time, request_key)

    def schedule_irrigation_now(self, duration_mins: int, request_key):
        if duration_mins <= 0:
            raise ValueError("Immediate irrigation requires a positive duration")
        return self._submit(IRRIGATION_ON_SCRIPT, None, request_key)

    def schedule_irrigation_off(self, stop_time: datetime, request_key=None):
        if stop_time.utcoffset() is not None and (stop_time.second or stop_time.microsecond):
            stop_time = stop_time.astimezone(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
        return self._submit(IRRIGATION_OFF_SCRIPT, stop_time, request_key)

    @staticmethod
    def _submit(script, when, request_key):
        if not os.path.isfile(script):
            print(f"Error: Script not found at {script}")
            return False
        at_args = (["at", "now"] if when is None else
                   ["at", "-t", when.astimezone(timezone.utc).strftime("%Y%m%d%H%M")])
        arguments = [script]
        if request_key:
            arguments.extend(["--request_key", request_key])
        original_tz = os.environ.get("TZ")
        restore_zone = "unset TZ" if original_tz is None else f"export TZ={shlex.quote(original_tz)}"
        job = f"{restore_zone}\n{shlex.join(arguments)} >> {shlex.quote(IRRIGATION_LOG_PATH)} 2>&1\n"
        try:
            result = subprocess.run(at_args,
                                    input=job, text=True, env={**os.environ, "TZ": "UTC0"})
        except OSError as error:
            print(f"Could not submit valve job to at: {error}")
            return False
        return result.returncode == 0
