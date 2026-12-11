# OrchSmart hourly control for Rows 3 and 7

Figure 6 shows two GP+MPPI treatments. The row-labelled field exports identify them as `Almond_Row_3_Smart1.csv` and `Almond_Row_7_Smart2.csv`. Section 4.3 reports a 44-inch active root zone for both rows. At each hour boundary two independent invocations of `code/mppi/mppi.py` load their respective GP, probe and action history. Each saves a decision and dispatches only its own first action.

| Treatment | Row | Field probe variable | External checkpoint | Row valve in repository configuration |
| --- | --- | --- | --- | --- |
| Smart1 | 3 | `ORCHSMART_ROW3_SITE_ID` | `row3_model.npz` | `localhost:8003` |
| Smart2 | 7 | `ORCHSMART_ROW7_SITE_ID` | `row7_model.npz` | `localhost:8007` |

The shared AI main is at `localhost:8000`. The field host comes from the existing valve configuration. Each row can start, stop or skip irrigation independently while another row continues to use the main. Set `ORCHSMART_ROW3_SITE_ID` and `ORCHSMART_ROW7_SITE_ID` in the service credentials to the corresponding authorized AquaSpy collector IDs.

## External models and tests

Provide the two pre-trained inference checkpoints on the field host. The default paths for the hourly controllers are shown below.

```text
~/.local/share/orchsmart/row3/row3_model.npz
~/.local/share/orchsmart/row7/row7_model.npz
```

`ORCHSMART_MODEL_DIR` overrides the common parent directory. For example, with `ORCHSMART_MODEL_DIR=/srv/orchsmart`, Row 7 loads `/srv/orchsmart/row7/row7_model.npz`. For both hourly services, set the variable in the shared `~/.drlic/cred/credentials.sh` or in each systemd service environment. An explicit `--model` overrides the directory for that invocation. Loading validates the row, feature schema, integrity hash and uncertainty calibration.

Run the controller and valve tests from the repository root.

```sh
python -m unittest discover -s code/mppi -p 'test*.py'
python -m unittest discover -s code/valve_controller -p 'test*.py'
```

A saved decision records the exact checkpoint ID, seed, inputs, bounds and candidate minutes. To reproduce it after supplying a newer checkpoint, keep the earlier file under `rowN/models/<model_id>.npz` in the same external directory or provide that exact file with `--model`. Saved decisions from the previous three-level planner use their original candidates of 0, 30 and 60 minutes.

Paper §4.3 describes a weekly model update. The released controller performs inference with the externally supplied model for each row. Model preparation and replacement take place outside this repository. For continuous field operation, stage and validate a new file before atomically replacing the active checkpoint.

## Field assumptions

- At every simulated hour the field planner samples uniformly from **0, 15, 30, 45 and 60 minutes**. The GP receives each candidate as water depth in inches (minutes / 60 × the row’s application rate). Its four prior actions use the actual applied depths when available and simulated actions for later steps. At the end of planning, Eq. 9 weights candidate first actions. The field controller converts the resulting depth to minutes and rounds to the nearest whole minute, with half minutes rounded up. The ET fallback uses the same minute conversion.
- Model uncertainty means the latent GP posterior variance. Sensor noise is included in the fitted likelihood. A symmetric finite difference propagates delayed-state variance through the GP mean. The field controller supports up to four hours of probe delay, rounds partial hours up to a full GP step and records which weather source was used for each estimated step.
- CIMIS station 39 supplies observed ET and weather in fixed PST, with hours labelled by their end. Open-Meteo supplies forecasts. ET and rain are expressed in inches, radiation in Ly/day, temperature in °F and wind in mph at approximately 2 m. When the latest station observation is pending, the adapter can use public weather for state estimation. A fallback requiring water waits for measured ET rather than substituting forecast ET. Failed decisions can retry during the five-minute startup window. [Open-Meteo hourly variables](https://open-meteo.com/en/docs) · [CIMIS Web API](https://cimis.water.ca.gov/web-api/overview)
- To recalculate active depth with paired post-wetting measurements (Eqs. 12–13), supply `drying_window` in that row’s optional `site_settings/row3_root_zone` or `site_settings/row7_root_zone` document. Its fields are offset-qualified `start`, `end` and shallow-to-deep 12-element arrays `crop_start`, `crop_end`, `bare_start`, `bare_end`. Without paired observations each controller uses the reported 44-inch result. Each checkpoint must match its row’s selected depth.
- The release fixes **σₜₕ = 0.5** for both rows (§3.4 and Table 2). It retains first-step normalized variance ≤ 0.5, using the maximum training variance of that row's GP as the denominator. **p = 0.5** is the depletion fraction in Eq. 16. Each row derives FC and MAD from its own calibrated depth profile. The paper reports that FC was estimated from observations for each period (§5.1.3).
- For published reference runs, Figure 7(b) gives S1 **FC 46.71, MAD 32.70**, and Figure 8(b) gives S2 **FC 47.19, MAD 33.19**. These are the representative curves for the two periods. Use `--paper-period S1` or `S2` on a raw replay input to select one. For a field reference run, select `paper_period` in the intended row’s `site_settings/row3_root_zone` or `site_settings/row7_root_zone` document. In routine field control omit that setting to use the row’s actual Full Points. The decision stores the bounds and their source. Calendar date and row number do not select a period.

## Field deployment

Both hourly services use the existing `uca` environment, `COUCH_DB_USER`, `COUCH_DB_PASS` and `CIMIS_API_KEY` from `~/.drlic/cred/credentials.sh`. Confirm `site_settings/irrigation_settings.mppi_enabled` and `irrigation_rate`. Set `ai_follows_trad=false` in `site_settings/row_settings` for independent treatments. Check for outstanding jobs and retire any separate legacy Row 7 timer before switching. Each service supplies its own `--row`. Keep shared credentials free of row-specific `ROW_NO` and `AQUASPY_SITE_ID` overrides. On hosts upgrading from the weekly training deployment, retire the previously installed `row3-gp-refresh.timer` and `row7-gp-refresh.timer` when the external model workflow takes over. Install the hourly units from the repository root on the inference server.

```sh
cp code/mppi/systemd/{ai-irrigation-scheduler,row7-mppi}.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ai-irrigation-scheduler.timer row7-mppi.timer
systemctl --user list-timers ai-irrigation-scheduler.timer row7-mppi.timer
```

The hourly workers record confirmed opening and closing times. Each dispatches positive durations after planning and caps closure at the end of its control hour. The shared AI main stays open while any other row is active. Decisions use distinct UTC hour/row IDs, including zero actions. Hourly logs go to `~/logs/mppi/` and `~/logs/mppi_row7/` respectively.

Row 3 writes logs locally by default. Set `ORCHSMART_MPPI_LOG_REMOTE` in the service environment or sourced credentials file to enable rclone sync to a dedicated remote log directory. Sync mirrors the retained local logs, including removal of older entries.
