import os
import requests
from singleton_meta import SingletonMeta
from time import sleep
from datetime import datetime, timezone

from utils.common_utils import load_env_file

ROOT_URL = "http://{}:{}"
VALVE_STATE_ENDPOINT = "valve_state"
STATUS_ENDPOINT = "status"
HOME_DIR = os.path.expanduser("~")
ENV_FILE = f'{HOME_DIR}/valves.prod.env'
error_statuses = [403, 429, 500, 502, 503, 504]
_NOT_SENT = object()

ROWS_PORTS = {
    'Row-1': '8001',
    'Row-3': '8003',
    'Row-7': '8007',
    'Row-9': '8009',
}


def _is_json_response(response):
    return 'application/json' in response.headers.get('Content-Type', '')


def _backoff_delay(backoff_factor, attempts):
    delay = backoff_factor * (2 ** (attempts - 1))
    return delay


def _send_get_request(url, params, timeout=12, retries=5, backoff_factor=2, *, deadline=None):
    last_response = None
    for attempt in range(1, retries + 1):
        options = {}
        if deadline is not None:
            remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                return _NOT_SENT if attempt == 1 else last_response
            options["allow_redirects"] = False
            timeout = min(timeout, remaining)
        try:
            response = requests.get(url, params=params, timeout=timeout, **options)
            if response.status_code in error_statuses:
                last_response = response
                delay = _backoff_delay(backoff_factor, attempt)
                if deadline is not None and delay >= (deadline - datetime.now(timezone.utc)).total_seconds():
                    break
                print(f"Will retry in {delay} seconds.")
                sleep(delay)
            else:
                return response
        except requests.exceptions.ConnectionError as e:
            print(f"Connection error occurred.", e)
            print(f"Attempt no. {attempt} at", datetime.now())
        except requests.exceptions.RequestException as e:
            print(f"An error occurred", e)
            print(f"Attempt no. {attempt} at", datetime.now())
    return last_response


class ValveController(metaclass=SingletonMeta):
    def __init__(self):
        self.with_ai = False
        load_env_file(ENV_FILE)
        host = os.getenv('HOST')
        self.host = host
        self.port = int(os.getenv('PORT'))
        self.root_url = ROOT_URL.format(host, self.port)
        self.valve_state_url = '{}/{}'.format(self.root_url, VALVE_STATE_ENDPOINT)
        self.status_url = '{}/{}'.format(self.root_url, STATUS_ENDPOINT)

    def row_valve_port(self, row_no):
        key = f'Row-{row_no}'
        if key not in ROWS_PORTS:
            raise ValueError(f"No valve port mapping for {key}")
        if key != 'Row-9':
            return int(ROWS_PORTS[key])
        value = os.environ.get("ROW9_VALVE_PORT", ROWS_PORTS[key]).strip()
        if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= 65535:
            raise ValueError("ROW9_VALVE_PORT must be a port number from 1 to 65535")
        port = int(value)
        if port == self.port or any(port == int(p) for row, p in ROWS_PORTS.items() if row != key):
            raise ValueError("ROW9_VALVE_PORT conflicts with the main or another assigned row port")
        return port

    def set_max_run(self, max_run_mins: int, with_ai=False):
        max_run_url = '{}/{}'.format(self.root_url, 'ai_max_run' if with_ai else 'trad_max_run')
        params = {'max_run': max_run_mins}
        response = _send_get_request(max_run_url, params, timeout=20)
        if response and response.status_code == 200:
            print("The max run time has been set for the valve.")
            return True
        return False


    def open_specific_valve(self, row_no):

        key = f'Row-{row_no}'
        row_port = self.row_valve_port(row_no)
        row_valve_state_url = f'http://{self.host}:{row_port}/{VALVE_STATE_ENDPOINT}'

        params = {'valve_state': 'ON'}
        response = _send_get_request(row_valve_state_url, params, timeout=2, retries=75, backoff_factor=0)
        if response and response.status_code == 200:
            print(f"The {key} Valve has been requested to turn on.")
            return True
        return False

    def open(self, with_ai=False, *, deadline=None):
        self.with_ai = with_ai
        params = {'valve_state': 'AION' if with_ai else 'TRADON'}
        options = {"deadline": deadline} if deadline is not None else {}
        response = _send_get_request(self.valve_state_url, params, timeout=20, **options)
        if response is _NOT_SENT:
            return None
        if response and response.status_code == 200:
            print("The Valve has been requested to turn on.")
            return True
        return False

    def close(self, with_ai=False):
        params = {'valve_state': 'AIOFF' if with_ai else 'TRADOFF'}
        response = _send_get_request(self.valve_state_url, params, timeout=20)
        if response and response.status_code == 200:
            print("The Valve has been requested to turn off.")
            return True
        return False

    def close_specific_valve(self, row_no=1):
        key = f'Row-{row_no}'
        row_port = self.row_valve_port(row_no)
        row_valve_state_url = f'http://{self.host}:{row_port}/{VALVE_STATE_ENDPOINT}'

        params = {'valve_state': 'OFF'}
        response = _send_get_request(row_valve_state_url, params, timeout=2, retries=75, backoff_factor=0)
        if response and response.status_code == 200:
            print(f"The {key} Valve has been requested to turn off.")
            return True
        return False

    def check_status(self):
        print('Fetching the valve status...(25s)')
        response = _send_get_request(self.status_url, {}, timeout=25)
        if response.status_code == 200 and _is_json_response(response):
            res_json = response.json()
            print(res_json)
            return res_json
        return None


    def check_specific_valve_status(self, row_no=1):
        key = f'Row-{row_no}'
        row_port = self.row_valve_port(row_no)
        print('Fetching the valve status...(25s)')
        row_valve_status_url = f'http://{self.host}:{row_port}/{STATUS_ENDPOINT}'
        response = _send_get_request(row_valve_status_url, {}, timeout=2, retries=75, backoff_factor=0)
        if response.status_code == 200 and _is_json_response(response):
            res_json = response.json()
            print(res_json)
            return res_json
        return None
