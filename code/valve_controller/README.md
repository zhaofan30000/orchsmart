# Valve Controller module

## Dependencies

```commandline
python -m pip install -r requirements.txt  # from the repository root
```
## Usage
Ensure correct `host` and `port` values are set in the `~/valves.prod.env` file:
```
HOST=localhost
PORT=8000
```

The downstream valves for Rows 1, 3, 7 and 9 default to ports 8001, 8003,
8007 and 8009 respectively on `HOST`. To override the Row 9 port, set
`ROW9_VALVE_PORT` in `~/valves.prod.env` to a port distinct from the other rows and `PORT`.
A positive Row 9 request checks that the configured endpoint reports
`Row 9 Valve State` before opening the AI main valve. The worker records the
port with the request and checks it again when closing the row.

### Timed ET irrigation on the TRAD main

Rows 2, 5 and 8 share the weekly ET schedule. A positive allocation on an
enabled day starts at **00:00 America/Los_Angeles**. The scheduler queues the
job in advance using its absolute UTC instant. An unstarted automatic 00:30
job from the previous scheduler is superseded. An existing run keeps its OFF
job. A manual main-valve booking for the same instant takes priority.

The scheduler prepares Monday's slot in the two hours before midnight on
Sunday. If the final budget is pending, it sizes Monday's allocation from
published station 39 ET for that week through the latest available Sunday hour.
A station daily total can supply an already completed day with missing hourly
readings. The request records the observation cutoff and source. Once a
complete week of observations is available, the scheduler deducts Monday's
committed minutes and divides the remaining whole minutes among the enabled
days still ahead. With insufficient observations or a missed midnight, it
leaves that slot unwatered.

The weekly ET schedule and timed TRAD requests from the dashboard use the same
main valve. Before opening, the worker confirms the valve is closed, sets the
device's maximum run time to the requested duration rounded up to whole minutes,
and checks its readback on devices that expose it. The worker registers a backup
OFF and persists the request ID in the `trad_main` document in `valve_queue`.
The backup is due one minute after the planned duration measured from arming.

After confirming the opening, the worker registers the regular OFF for the
requested duration after confirmation. If this submission fails, it immediately
sends OFF, checks `Trad Valve State` and exits with a failure. A confirmed
rollback is recorded as `VALVE_CLOSED` with the startup error. If closing
cannot be confirmed, the worker records `VALVE_OFF_NO_ACK`, keeps the request
as owner and attempts up to two additional OFF submissions at one-minute
intervals. A late OFF checks the owner ID before operating the valve.

Set `COUCH_DB_USER`, `COUCH_DB_PASS`, and `CIMIS_API_KEY` in `~/.drlic/cred/credentials.sh`. The default CouchDB URL is `http://localhost:5984/`. Use `COUCH_DB_URL` for a different endpoint.

```python
from valve_controller import ValveController


controller = ValveController()
print(f"Did valve open? {controller.open()}")
print(f"Did valve close? {controller.close()}")

print()
print(f"Did valve open? {controller.open(with_ai=True)}")
print(f"Did valve close? {controller.close()}")
```
