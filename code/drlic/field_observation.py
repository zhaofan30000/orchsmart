from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from math import isfinite
import os
from zoneinfo import ZoneInfo

import numpy as np


DRLIC_SITES = {1: "example-row-1", 9: "example-row-9"}
ORCHARD_TZ = ZoneInfo("America/Los_Angeles")
FORECAST_WEATHER_FIELDS = ("ETo (in)", "Precip (in)")
_NONNEGATIVE_WEATHER_FIELDS = (*FORECAST_WEATHER_FIELDS, "Sol Rad (Ly/day)", "Avg Wind Speed (mph)")
CURRENT_WEATHER_FIELDS = (
    *FORECAST_WEATHER_FIELDS,
    "Max Air Temp (F)",
    "Avg Air Temp (F)",
    "Min Air Temp (F)",
    "Max Rel Hum (%)",
    "Avg Rel Hum (%)",
    "Min Rel Hum (%)",
    "Sol Rad (Ly/day)",
    "Avg Wind Speed (mph)",
)
OBSERVATION_FIELDS = (
    "Month",
    *("Current " + field for field in CURRENT_WEATHER_FIELDS),
    *("Forecast " + field for field in FORECAST_WEATHER_FIELDS),
    "AquaSpy MS",
)


def _number(value, field):
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{field} must be a finite number")
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not isfinite(number) or abs(number) > float(np.finfo(np.float32).max):
        raise ValueError(f"{field} cannot be represented as a finite float32")
    return number


def _weather_values(record, fields):
    values = []
    for field in fields:
        value = _number(record.get(field), field)
        if field in _NONNEGATIVE_WEATHER_FIELDS and value < 0:
            raise ValueError(f"{field} must be nonnegative")
        if "Rel Hum" in field and not 0 <= value <= 100:
            raise ValueError(f"{field} must be between 0 and 100")
        values.append(value)
    return values


def build_field_observation(observation_date: date, current_weather: Mapping,
                            forecast_weather: Mapping, soil_moisture: float) -> np.ndarray:
    if not isinstance(observation_date, date):
        raise ValueError("observation_date must be the orchard's local decision date")
    if isinstance(observation_date, datetime) and observation_date.utcoffset() is not None:
        observation_date = observation_date.astimezone(ORCHARD_TZ).date()
    current = _weather_values(current_weather, CURRENT_WEATHER_FIELDS)
    forecast = _weather_values(forecast_weather, FORECAST_WEATHER_FIELDS)
    moisture = _number(soil_moisture, "AquaSpy MS")
    if moisture < 0:
        raise ValueError("AquaSpy MS must be nonnegative")
    return np.array([observation_date.month, *current, *forecast, moisture], dtype=np.float32)


def site_for_row(row_no, *, public_example=False, require_config=False):
    if type(row_no) is not int or row_no not in DRLIC_SITES:
        raise ValueError("DRLIC controls Rows 1 and 9")
    if public_example:
        return DRLIC_SITES[row_no]
    variable = f"ORCHSMART_ROW{row_no}_SITE_ID"
    configured = os.environ.get(variable, "").strip()
    if require_config and not configured:
        raise ValueError(f"Set {variable} to the authorized probe for this row")
    return configured or DRLIC_SITES[row_no]


def read_row_moisture(document: Mapping, *, row_no: int, now: datetime, max_age: timedelta,
                      public_example=False) -> float:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must include a time zone")
    if max_age < timedelta(0):
        raise ValueError("max_age must be nonnegative")
    site_id = site_for_row(row_no, public_example=public_example)
    sites = document.get("sites_data")
    row = sites.get(site_id) if isinstance(sites, Mapping) else None
    if not isinstance(row, Mapping) or str(row.get("site_id", site_id)) != site_id:
        raise ValueError(f"Missing or inconsistent AquaSpy site {site_id} for Row {row_no}")
    try:
        reported_at = datetime.fromisoformat(row["reporting_ts"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Row {row_no} requires a valid reporting_ts") from exc
    if reported_at.tzinfo is None:
        reported_at = reported_at.replace(tzinfo=ORCHARD_TZ)
    age = now.astimezone(timezone.utc) - reported_at.astimezone(timezone.utc)
    if age < timedelta(0) or age > max_age:
        raise ValueError(f"Row {row_no} moisture timestamp is outside the allowed interval (age={age})")
    fraction = _number(row.get("moisture_percent"), f"Row {row_no} moisture_percent")
    if fraction < 0:
        raise ValueError(f"Row {row_no} moisture_percent must be nonnegative")
    return 100.0 * fraction


def read_row1_moisture(document: Mapping, *, now: datetime, max_age: timedelta) -> float:
    return read_row_moisture(document, row_no=1, now=now, max_age=max_age)
