# Daily DRLIC control for Rows 1 and 9

Each former sensor-based row has a separate PPO policy and water-balance model. At **23:00 Pacific** each policy uses its own probe to select a depth and records its decision for **01:00 the following local calendar day**. A positive decision opens only that row's downstream valve for the selected duration. On the autumn clock change, the first 01:00 is the irrigation slot.

| Physical row | Field probe variable | Checkpoint under the external model directory | Downstream valve on the field host |
| --- | --- | --- | --- |
| 1 | `ORCHSMART_ROW1_SITE_ID` | `row1/row1_policy.npz` | Port 8001 |
| 9 | `ORCHSMART_ROW9_SITE_ID` | `row9/row9_policy.npz` | Port 8009 (optional override via `ROW9_VALVE_PORT`) |

Configure `ORCHSMART_ROW1_SITE_ID` and `ORCHSMART_ROW9_SITE_ID` in the field service credentials, using the corresponding authorized AquaSpy collector IDs. A checkpoint that records its training site must match the configured probe.

## Models and tests

The controller reads externally supplied PPO checkpoints. By default the model directory is `~/.local/share/orchsmart` under the account running the controller. Set `ORCHSMART_MODEL_DIR` to a different parent directory with the same row subdirectories, or pass a single checkpoint with `--policy /path/to/file.npz`. Each replay validates the row, site, observation fields and checkpoint identity. A saved decision also requires the matching policy ID.

Run the controller and valve tests from the repository root. On systems without an IANA time zone database, install the Python package `tzdata`.

```sh
python -m unittest discover -s code/drlic -p "test_field*.py" -v
python -m unittest discover -s code/valve_controller -p "test*.py" -v
```

Live decision records include the row, site, checkpoint ID, inputs, PPO proposal, predicted moisture, selected depth and whole-minute duration. Save the decision as JSON to replay it. The offline tests exercise the inference and valve paths with temporary test fixtures and verify installed reference checkpoints when available.

## Decision and calibration

1. Build the 14-element state from the local month, ten weather measurements, two next-day forecasts and the selected row's AquaSpy MS reading. The collector stores a fraction, and the policy uses MS percent. A missing site or a reading more than two hours old prevents that row from scheduling.
2. Evaluate the deterministic PPO actor and convert its proposed depth to the nearest whole minute at the site's configured irrigation rate in inches/hour.
3. Predict next-day moisture with Eq. 15, using the executable water depth, forecast precipitation and forecast crop ET. If the prediction is below the trained MAD threshold, replace the PPO action with the preceding observed crop ET loss. Store the selected minutes and the offset-qualified opening time in the shared CouchDB schedule. Zero minutes produce an audit record and no valve job.
4. The worker uses the existing valve API to open the shared AI main and the downstream valve identified by the decision. It measures the duration from the confirmed opening and closes the valve for that row. The shared main stays open until the last active AI row finishes. The three ET rows use the TRAD main.

The field weather adapter aggregates 24 completed hourly observations from Parlier CIMIS station 39. Tomorrow's local temperature and rain forecast come from Open-Meteo. Eq. 16 uses the fitted reference ET coefficient, extraterrestrial radiation, temperature and the training-period mean daily temperature range. The monthly almond coefficient converts reference ET to crop ET. These are the weather service specifications used by the adapter. [CIMIS](https://cimis.water.ca.gov/web-api/overview) · [Open-Meteo](https://open-meteo.com/en/docs)

The reference checkpoints are retrained Kearney baselines. Both use the orchard's configured MAD of 50 and field capacity of 80 on the AquaSpy MS scale. Row 1's water-input coefficient was estimated from rainfall. Row 9's calibration used 21 irrigated days and six later days for validation. Its dry-soil and zero-irrigation responses involve extrapolation. The external files record their calibration and simulated evaluations.

## Field service

The two planning timers are `drlic-field.timer` for Row 1 and `drlic-row9.timer` for Row 9. Each invokes `python -m drlic.field_controller --row N --enqueue` in its own service. The launcher reads `COUCH_DB_USER`, `COUCH_DB_PASS` and `CIMIS_API_KEY` from the server's existing `~/.drlic/cred/credentials.sh`. DRLIC and MPPI share the AquaSpy collection, irrigation queue and valve API. The weather and database adapters use `requests` and `CouchDB`.

Row 9 uses port 8009 on the configured field host by default. An explicit `ROW9_VALVE_PORT` in `~/valves.prod.env` takes precedence. The worker checks that the endpoint reports Row 9 before opening the shared main for a positive Row 9 request. [Valve configuration](../valve_controller/README.md#usage)

On the field server, retire the former sensor-based timers for these two rows and any separate Row 1 TRAD-follow task. For independent treatments, set `ai_follows_trad` to `false` in the `site_settings/row_settings` document. The weekly ET planner uses the TRAD main. Verify that any open irrigation has ended and inspect outstanding `at` jobs before handover. From the repository root on the field server, install both units.

```sh
cp code/drlic/systemd/drlic-field/{drlic-field,drlic-row9}.{timer,service} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now drlic-field.timer drlic-row9.timer
systemctl --user list-timers drlic-field.timer drlic-row9.timer irrigation-scheduler.timer
```

Verify that both timers next fire at 23:00 Pacific and that the shared irrigation scheduler is active. A failed planner retries independently every ten minutes, up to five starts within the hour. Each row gets one saved decision for its 01:00 slot. A retry reuses that decision, including zero-water decisions. Pending automatic requests from the retired planners are marked `SUPERSEDED`. The row, policy ID and saved decision identify runs of these controllers.
