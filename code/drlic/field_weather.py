from datetime import date, datetime, time, timedelta, timezone
from math import acos, cos, fsum, isfinite, pi, radians, sin, sqrt, tan
from statistics import mean
from zoneinfo import ZoneInfo


CIMIS_URL = "https://et.water.ca.gov/StationWeb/GetDataByStationNumber"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
LATITUDE, LONGITUDE = 36.5975, -119.5041
PST = timezone(timedelta(hours=-8))
HOUR = timedelta(hours=1)
CIMIS_FIELDS = {
    "HlyAsceEto": ("hly-asce-eto", "in"),
    "HlyPrecip": ("hly-precip", "in"),
    "HlyAirTmp": ("hly-air-tmp", "f"),
    "HlyRelHum": ("hly-rel-hum", "%"),
    "HlySolRad": ("hly-sol-rad", "ly/day"),
    "HlyWindSpd": ("hly-wind-spd", "mph"),
}


def forecast_eto(day: date, mean_temp_f: float, annual_range_c: float, et_coefficient: float) -> float:
    if not all(isfinite(x) for x in (mean_temp_f, annual_range_c, et_coefficient)):
        raise ValueError("ET inputs must be finite")
    if annual_range_c <= 0 or et_coefficient <= 0:
        raise ValueError("ET calibration range and coefficient must be positive")
    phase = 2 * pi * day.timetuple().tm_yday / 365
    inverse_distance = 1 + 0.033 * cos(phase)
    declination = 0.409 * sin(phase - 1.39)
    latitude = radians(LATITUDE)
    sunset = acos(-tan(latitude) * tan(declination))
    solar_integral = (sunset * sin(latitude) * sin(declination)
                      + cos(latitude) * cos(declination) * sin(sunset))
    radiation_mj = (24 * 60 / pi) * 0.0820 * inverse_distance * solar_integral
    water_depth_in = radiation_mj * 0.408 / 25.4
    mean_temp_c = (mean_temp_f - 32.0) * 5.0 / 9.0
    return max(0.0, et_coefficient * water_depth_in * sqrt(annual_range_c) * (mean_temp_c + 17.8))


def _hourly_values(record):
    values = {}
    for field, (_, unit) in CIMIS_FIELDS.items():
        item = record.get(field) or {}
        if item.get("Value") in (None, "") or str(item.get("Qc", "")).strip() in {"I", "M", "S", "N"}:
            return None
        reported_unit = str(item.get("Unit", "")).strip("() ").lower().replace("°", "")
        if reported_unit != unit:
            raise ValueError(f"Unexpected CIMIS unit for {field}: {reported_unit!r}")
        value = float(item["Value"])
        if not isfinite(value) or (field != "HlyAirTmp" and value < 0):
            return None
        if field == "HlyRelHum" and value > 100:
            return None
        values[field] = value
    return values


def _observations(payload, now):
    hourly = {}
    for provider in payload["Data"]["Providers"]:
        if str(provider["Type"]).lower() != "station":
            continue
        for record in provider["Records"]:
            if int(record["Station"]) != 39 or str(record.get("Scope", "")).lower() != "hourly":
                continue
            hour, extra_minutes = divmod(int(record["Hour"]), 100)
            if extra_minutes or not 1 <= hour <= 24:
                raise ValueError(f"Invalid CIMIS hour ending {record['Hour']!r}")
            midnight = datetime.combine(date.fromisoformat(record["Date"]), time.min, tzinfo=PST)
            end = midnight + hour * HOUR
            if end > now or now - end > 25 * HOUR:
                continue
            if end in hourly:
                raise ValueError(f"Duplicate CIMIS record for {end.isoformat()}")
            hourly[end] = _hourly_values(record)

    recent = [end for end in hourly if now - end <= 2 * HOUR]
    for end in sorted(recent, reverse=True):
        rows = [hourly.get(end - offset * HOUR) for offset in range(24)]
        if all(rows):
            break
    else:
        raise ValueError("CIMIS station 39 needs 24 consecutive complete hours ending within the last two hours")

    temps = [row["HlyAirTmp"] for row in rows]
    humidity = [row["HlyRelHum"] for row in rows]
    current = {
        "ETo (in)": fsum(row["HlyAsceEto"] for row in rows),
        "Precip (in)": fsum(row["HlyPrecip"] for row in rows),
        "Max Air Temp (F)": max(temps),
        "Avg Air Temp (F)": mean(temps),
        "Min Air Temp (F)": min(temps),
        "Max Rel Hum (%)": max(humidity),
        "Avg Rel Hum (%)": mean(humidity),
        "Min Rel Hum (%)": min(humidity),
        "Sol Rad (Ly/day)": mean(row["HlySolRad"] for row in rows),
        "Avg Wind Speed (mph)": mean(row["HlyWindSpd"] for row in rows),
    }
    return current, end


def _forecast(payload, day, annual_range_c, et_coefficient):
    daily = payload["daily"]
    if daily["time"] != [day.isoformat()]:
        raise ValueError(f"Forecast must contain the local orchard day {day}")
    for column, unit in (("temperature_2m_mean", "°F"), ("precipitation_sum", "mm")):
        if payload["daily_units"][column] != unit:
            raise ValueError(f"Expected {unit} for {column}")
        values = daily[column]
        if len(values) != 1 or values[0] is None or not isfinite(values[0]):
            raise ValueError(f"Missing or invalid daily forecast for {column}")
    if daily["precipitation_sum"][0] < 0:
        raise ValueError("Forecast precipitation must be nonnegative")
    mean_temp_f = daily["temperature_2m_mean"][0]
    forecast = {
        "ETo (in)": forecast_eto(day, mean_temp_f, annual_range_c, et_coefficient),
        "Precip (in)": daily["precipitation_sum"][0] / 25.4,
    }
    return forecast, mean_temp_f


def fetch_field_weather(now, cimis_key, annual_range_c, et_coefficient):
    import requests

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Weather acquisition requires a timezone-aware decision time")
    if not cimis_key or not cimis_key.strip():
        raise ValueError("A CIMIS subscription key is required")
    station_time = now.astimezone(PST)
    station = requests.get(CIMIS_URL, headers={"Ocp-Apim-Subscription-Key": cimis_key,
                                               "Accept": "application/json"}, params={
        "stationNbrs": "39", "isHourly": "true", "unitOfMeasure": "E",
        "startDate": (station_time.date() - timedelta(days=2)).isoformat(),
        "endDate": station_time.date().isoformat(),
        "dataItems": ",".join(code for code, _ in CIMIS_FIELDS.values()),
    }, timeout=30, allow_redirects=False)
    station.raise_for_status()
    current, end = _observations(station.json(), station_time)

    orchard_zone = ZoneInfo("America/Los_Angeles")
    next_day = now.astimezone(orchard_zone).date() + timedelta(days=1)
    predicted = requests.get(FORECAST_URL, params={
        "latitude": LATITUDE, "longitude": LONGITUDE, "timezone": orchard_zone.key,
        "start_date": next_day.isoformat(), "end_date": next_day.isoformat(),
        "daily": "temperature_2m_mean,precipitation_sum",
        "temperature_unit": "fahrenheit", "precipitation_unit": "mm",
    }, timeout=30)
    predicted.raise_for_status()
    forecast, mean_temp_f = _forecast(predicted.json(), next_day, annual_range_c, et_coefficient)
    metadata = {
        "station": "CIMIS Parlier 39", "observed_eto_method": "ASCE grass reference ET",
        "observation_start": (end - 24 * HOUR).isoformat(), "observation_end": end.isoformat(),
        "forecast_source": "Open-Meteo", "forecast_method": "IPSN Eq. 16 fitted to station reference ET",
        "forecast_mean_temp_f": mean_temp_f, "annual_range_c": annual_range_c,
        "et_coefficient": et_coefficient,
        "forecast_date": next_day.isoformat(), "forecast_timezone": orchard_zone.key,
        "forecast_latitude": LATITUDE, "forecast_longitude": LONGITUDE,
        "requested_at": now.isoformat(),
    }
    return current, forecast, metadata
