from datetime import date, datetime, time, timedelta, timezone
import math
import os
from time import sleep

import requests


CIMIS_URL = "https://et.water.ca.gov/api/data"
PST = timezone(timedelta(hours=-8), "PST")
DAY = timedelta(days=1)


class ETDataPending(RuntimeError):
    pass


def _observations(api_key, start, end, cutoff, *, hourly, max_retries, backoff_factor):
    field, scope = ("HlyEto", "hourly") if hourly else ("DayEto", "daily")
    params = {"appKey": api_key, "targets": "39", "startDate": start.isoformat(),
              "endDate": end.isoformat(), "dataItems": "hly-eto" if hourly else "day-eto",
              "unitOfMeasure": "E", "outputFormat": "json"}
    for attempt in range(1, max_retries + 1):
        try:
            response = requests.get(CIMIS_URL, params=params, timeout=20)
            response.raise_for_status()
            break
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError):
            if attempt == max_retries:
                return {}
            sleep(backoff_factor * attempt)
        except requests.RequestException:
            return {}
    try:
        providers = response.json()["Data"]["Providers"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return {}

    values = {}
    if not isinstance(providers, list):
        return values
    for provider in providers:
        if not isinstance(provider, dict) or str(provider.get("Type", "")).strip().lower() != "station":
            continue
        records = provider.get("Records")
        if not isinstance(records, list):
            continue
        for row in records:
            if (not isinstance(row, dict) or str(row.get("Station", "")).strip() != "39"
                    or str(row.get("Scope", "")).strip().lower() != scope):
                continue
            try:
                day = date.fromisoformat(row["Date"])
                if not start <= day <= end:
                    continue
                ending = datetime.combine(day, time.min, PST)
                if hourly:
                    hour, minute = divmod(int(str(row["Hour"])), 100)
                    if minute or not 1 <= hour <= 24:
                        continue
                    ending += timedelta(hours=hour)
                else:
                    ending += DAY
                if ending > cutoff:
                    continue
                item = row[field]
                if (str(item.get("Unit", "")).strip().strip("()").lower() != "in"
                        or str(item.get("Qc", "")).strip().upper() in {"I", "M", "S", "N"}):
                    continue
                value = float(item["Value"])
            except (KeyError, AttributeError, ValueError, TypeError):
                continue
            if math.isfinite(value) and value >= 0:
                if ending in values and values[ending] != value:
                    values[ending] = None
                else:
                    values[ending] = value
    return {stamp: value for stamp, value in values.items() if value is not None}


def weekly_et(settings_db, monday, *, api_key=None, as_of=None, diagnostics=None,
              max_retries=1, backoff_factor=5):
    if type(monday) is not date or monday.weekday() != 0:
        raise ValueError("Expected the date of the target irrigation Monday")
    if as_of is not None and (not isinstance(as_of, datetime) or as_of.utcoffset() is None):
        raise ValueError("ET observation cutoff must include a time zone")
    if type(max_retries) is not int or max_retries < 1 or not math.isfinite(backoff_factor) or backoff_factor < 0:
        raise ValueError("Expected a positive CIMIS attempt count and nonnegative backoff")
    api_key = api_key or os.getenv("CIMIS_API_KEY")
    if not api_key:
        raise ValueError("A CIMIS API key is required for observed ET")
    start, end = monday - 7 * DAY, monday - DAY
    kc = float(settings_db["crop_settings"]["crop_coefficients"][start.month - 1])
    if not math.isfinite(kc) or kc < 0:
        raise ValueError("Expected a finite nonnegative crop coefficient")
    now = datetime.now(PST)
    cutoff = min(as_of.astimezone(PST), now) if as_of is not None else now
    sunday_start = datetime.combine(end, time.min, PST)
    if as_of is None and cutoff < sunday_start + DAY:
        raise ETDataPending("Previous CIMIS station week has not finished")
    if as_of is not None and cutoff < sunday_start + timedelta(hours=1):
        raise ETDataPending("No completed Sunday station hour yet")

    retry = {"max_retries": max_retries, "backoff_factor": backoff_factor}
    hours = _observations(api_key, start, end, cutoff, hourly=True, **retry)
    days = {}
    substituted_dates = []
    if as_of is not None:
        if not any(stamp > sunday_start for stamp in hours):
            raise ETDataPending("Need at least one published Sunday hour")
        chosen, source = hours, "hourly"
        if sum(stamp <= sunday_start for stamp in hours) < 144:
            days = _observations(api_key, start, end - DAY, cutoff, hourly=False, **retry)
            chosen = hours.copy()
            for index in range(6):
                day = start + index * DAY
                day_end = datetime.combine(day + DAY, time.min, PST)
                day_hours = [stamp for stamp in hours if day_end - DAY < stamp <= day_end]
                if len(day_hours) == 24:
                    continue
                if day_end not in days:
                    raise ETDataPending(f"No complete hourly or daily ET for {day}")
                for stamp in day_hours:
                    del chosen[stamp]
                chosen[day_end] = days[day_end]
                substituted_dates.append(day.isoformat())
            source = "hourly_daily"
    else:
        days = _observations(api_key, start, end, cutoff, hourly=False, **retry)
        if len(hours) == 168:
            chosen, source = hours, "hourly"
        elif len(days) == 7:
            chosen, source = days, "daily"
        else:
            raise ETDataPending(f"Previous week needs 168 station hours or 7 days; received {len(hours)} hours and {len(days)} days")
    if diagnostics is not None:
        diagnostics.update(source=source, hourly_count=len(hours), daily_count=len(days),
                           daily_crop_et_inches=math.fsum(days.values()) * kc if len(days) == 7 else None,
                           substituted_dates=substituted_dates)
    return math.fsum(chosen.values()) * kc, max(chosen), len(chosen)
