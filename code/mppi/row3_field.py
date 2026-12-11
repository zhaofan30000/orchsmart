from datetime import datetime, time, timedelta, timezone

import numpy as np
import requests

from .row3_inputs import HOUR, UTC, instant, probe_time, site_for_row


CIMIS = "https://et.water.ca.gov/StationWeb/GetDataByStationNumber"
FORECAST = "https://api.open-meteo.com/v1/forecast"
PST = timezone(-8 * HOUR)
FIELDS = (("HlyAsceEto", "hly-asce-eto", "in"), ("HlyPrecip", "hly-precip", "in"),
          ("HlySolRad", "hly-sol-rad", "ly/day"), ("HlyAirTmp", "hly-air-tmp", "f"),
          ("HlyWindSpd", "hly-wind-spd", "mph"))


def station_hours(start, end, key, *, get=requests.get):
    if not key:
        raise ValueError("CIMIS_API_KEY is required for observed weather")
    start, end = instant(start), instant(end)
    out = {}
    day = start.astimezone(PST).date()
    last = (end - timedelta(microseconds=1)).astimezone(PST).date()
    while day <= last:
        stop = min(last, day + timedelta(days=4))
        response = get(CIMIS, headers={"Ocp-Apim-Subscription-Key": key, "Accept": "application/json"},
                       params={"stationNbrs": "39", "isHourly": "true", "unitOfMeasure": "E",
                               "startDate": day.isoformat(), "endDate": stop.isoformat(),
                               "dataItems": ",".join(field[1] for field in FIELDS)},
                       timeout=20, allow_redirects=False)
        response.raise_for_status()
        for provider in response.json()["Data"]["Providers"]:
            if str(provider["Type"]).lower() != "station":
                continue
            for row in provider["Records"]:
                if str(row["Station"]) != "39" or str(row["Scope"]).lower() != "hourly":
                    continue
                hour, minute = divmod(int(row["Hour"]), 100)
                if minute or not 1 <= hour <= 24:
                    raise ValueError("Invalid CIMIS hour ending")
                midnight = datetime.combine(datetime.fromisoformat(row["Date"]).date(), time.min, PST)
                stamp = (midnight + (hour - 1) * HOUR).astimezone(UTC)
                if not start <= stamp < end:
                    continue
                values = []
                for name, _, unit in FIELDS:
                    item = row.get(name) or {}
                    if item.get("Value") in (None, "") or str(item.get("Qc", "")).strip() in {"I", "M", "S", "N"}:
                        break
                    if str(item.get("Unit", "")).strip("() ").lower().replace("°", "") != unit:
                        raise ValueError(f"Unexpected CIMIS unit for {name}")
                    values.append(float(item["Value"]))
                if len(values) == 5 and np.isfinite(values).all() and min(values[i] for i in (0, 1, 2, 4)) >= 0:
                    if stamp in out:
                        raise ValueError("Duplicate station hour")
                    out[stamp] = values
        day = stop + timedelta(days=1)
    return out


def forecast_hours(start, hours=24, *, get=requests.get):
    start = instant(start)
    fields = ("et0_fao_evapotranspiration", "precipitation", "shortwave_radiation",
              "temperature_2m", "wind_speed_10m")
    response = get(FORECAST, params={"latitude": 36.5978, "longitude": -119.512,
                   "timezone": "GMT", "timeformat": "unixtime", "hourly": ",".join(fields),
                   "start_date": start.date().isoformat(), "end_date": (start + hours * HOUR).date().isoformat(),
                   "precipitation_unit": "mm", "temperature_unit": "fahrenheit", "wind_speed_unit": "mph"},
                   timeout=20)
    response.raise_for_status()
    payload = response.json()
    units = [payload["hourly_units"][name] for name in fields]
    if units[:4] != ["mm", "mm", "W/m²", "°F"] or units[4] not in {"mp/h", "mph"}:
        raise ValueError("Unexpected Open-Meteo hourly units")
    data = payload["hourly"]
    by_time = {int(t): i for i, t in enumerate(data["time"])}
    weather = []
    for offset in range(hours):
        i = by_time[int((start + (offset + 1) * HOUR).timestamp())]
        et, rain, rad, temp, wind = [float(data[name][i]) for name in fields]
        if not np.isfinite([et, rain, rad, temp, wind]).all() or min(et, rain, rad, wind) < 0:
            raise ValueError("Missing or invalid hourly forecast")
        weather.append([et / 25.4, rain / 25.4, rad * 86400 / 41840, temp, wind * 0.748])
    return weather


def valve_records(db, start, end, *, row_no=3):
    fmt = "%Y-%m-%d-%H-%M-%S"
    site_for_row(row_no)
    selector = {"valve_type": "AI", "row_no": {"$in": [row_no, str(row_no)]}, "requested_start_time": {
        "$gte": (start - timedelta(days=1)).astimezone().strftime(fmt),
        "$lte": (end + HOUR).astimezone().strftime(fmt)}}
    offset = 0
    while True:
        batch = list(db.find({"selector": selector, "limit": 500, "skip": offset}))
        yield from batch
        if len(batch) < 500:
            return
        offset += len(batch)


def probe_readings(db, start, end, *, row_no=3):
    site = site_for_row(row_no)
    fmt = "%Y-%m-%d %H:%M:%S"
    rows = db.view("_all_docs", startkey=(start - 2 * HOUR).astimezone().strftime(fmt),
                   endkey=(end + 2 * HOUR).astimezone().strftime(fmt), include_docs=True)
    result = {}
    for item in rows:
        row = item.doc.get("sites_data", {}).get(site)
        if row is None or "reporting_ts" not in row:
            continue
        if str(row.get("site_id")) != site:
            raise ValueError(f"Inconsistent AquaSpy site for Row {row_no}")
        stamp = probe_time(row["reporting_ts"])
        if start <= stamp <= end:
            result[stamp] = row
    return result
