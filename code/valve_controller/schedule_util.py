from datetime import datetime, timedelta
import math
import os

if __package__:
    from .et_slots import (ORCHARD, et_slot, et_schedule_id, et_request, is_et_request,
                           is_legacy_et_request, legacy_et_keys, manual_et_slot, retire_legacy_et)
    from .et_weather import ETDataPending, weekly_et
    from .utils.db_utils import get_db
else:
    from et_slots import (ORCHARD, et_slot, et_schedule_id, et_request, is_et_request,
                          is_legacy_et_request, legacy_et_keys, manual_et_slot, retire_legacy_et)
    from et_weather import ETDataPending, weekly_et
    from utils.db_utils import get_db


def _monday(day):
    return day - timedelta(days=day.weekday())


def get_upcoming_mondays(n_weeks=5, *, now=None):
    monday = _monday((now or datetime.now(ORCHARD)).astimezone(ORCHARD).date())
    return [monday + timedelta(weeks=i) for i in range(n_weeks)]


def add_new_weekly_schedules(db_server, *, now=None):
    weeks = get_db(server=db_server, db_name="weekly_irr_settings")
    for monday in get_upcoming_mondays(now=now):
        key = monday.isoformat()
        if key not in weeks:
            weeks[key] = {"start_date": key, "end_date": (monday + timedelta(days=6)).isoformat(),
                          "et_irr_days": [True] * 7}


def _write_slot(schedules, day, valve, minutes, **metadata):
    key = et_schedule_id(day, valve)
    old = schedules.get(key)
    for attempt in range(2):
        if old is not None and not is_et_request(old):
            raise ValueError(f"Unexpected document in reserved ET slot {key}")
        if minutes is None:
            if not old or old["status"] not in ("REQUESTED", "SCHEDULED", "NO_IRRIGATION"):
                return
            doc = {**old, "status": "SUPERSEDED"}
        else:
            if old and old["status"] not in ("REQUESTED", "SUPERSEDED", "NO_IRRIGATION"):
                return
            doc = {**et_request(day, valve, minutes), **metadata}
            if old and all(old.get(k) == v for k, v in doc.items()):
                return
            if old:
                doc["_rev"] = old["_rev"]
        try:
            schedules.save(doc)
            return
        except Exception:
            latest = schedules.get(key)
            if attempt or not latest or (old and latest["_rev"] == old["_rev"]):
                raise
            old = latest


def _minutes(doc):
    value = doc.get("duration_mins")
    return math.ceil(value) if type(value) in (int, float) and value > 0 else 0


def _occupied(schedules, day, valve):
    reserved = []
    for key in legacy_et_keys(day, valve):
        old = schedules.get(key)
        if old and is_legacy_et_request(old) and not retire_legacy_et(schedules, old):
            old = schedules.get(key)
            if old and (old.get("backup_off_at") or old.get("actual_start_at") or old.get("actual_start_time") or
                        old["status"] in ("VALVE_OPENING", "VALVE_ON_ACK", "VALVE_OPENED",
                                          "VALVE_OFF_ACK", "VALVE_OFF_NO_ACK", "VALVE_CLOSED")):
                reserved.append(_minutes(old))
    manual = manual_et_slot(schedules, et_slot(day), valve)
    if manual:
        reserved.append(_minutes(manual))
    return sum(reserved) if reserved else None


def _mirror(schedules, day, minutes, follows):
    occupied = _occupied(schedules, day, "AI")
    _write_slot(schedules, day, "AI", minutes if follows and occupied is None else None)


def _distribute(schedules, monday, week, now, follows):
    balance = week["total_irr_required_mins"]
    amounts = [0] * 7
    available = []
    for index, enabled in enumerate(week["et_irr_days"]):
        day = monday + timedelta(days=index)
        occupied = _occupied(schedules, day, "TRAD")
        doc = schedules.get(et_schedule_id(day, "TRAD"))
        if occupied is not None or not enabled:
            _write_slot(schedules, day, "TRAD", None)
            _mirror(schedules, day, None, follows)
            doc = schedules.get(et_schedule_id(day, "TRAD"))
        if occupied is not None:
            amounts[index] += occupied
        if doc and (doc["status"] in ("SCHEDULED", "VALVE_OPENING", "VALVE_OPENED", "VALVE_ON_ACK",
                                      "VALVE_CLOSED", "VALVE_OFF_ACK", "VALVE_OFF_NO_ACK")
                    or doc.get("actual_start_at") or doc.get("actual_start_time")):
            amounts[index] += _minutes(doc)
            if enabled and occupied is None and et_slot(day) >= now:
                _mirror(schedules, day, _minutes(doc), follows)
        elif occupied is None and enabled and et_slot(day) > now:
            available.append((index, day))
        elif doc and doc["status"] == "REQUESTED" and et_slot(day) < now:
            schedules.save({**doc, "status": "MISSED"})
        balance -= amounts[index]
    balance = max(0, balance)
    if available:
        base, extra = divmod(int(balance), len(available))
        for pos, (index, day) in enumerate(available):
            amounts[index] = base + int(pos < extra)
            _write_slot(schedules, day, "TRAD", amounts[index])
            _mirror(schedules, day, amounts[index], follows)
    week.update(et_irr_amounts=amounts, irr_balance_mins=balance)


def _weather(settings, monday, **kwargs):
    return weekly_et(settings, monday, api_key=os.environ.get("CIMIS_API_KEY"), **kwargs)


def _final_week(weeks, schedules, settings, monday, now, follows, rate):
    week = weeks[monday.isoformat()]
    original = dict(week)
    if "total_irr_required_mins" not in week:
        diagnostics = {}
        depth, through, count = _weather(settings, monday, diagnostics=diagnostics)
        week.update(total_irr_required_in=depth, total_irr_required_mins=math.ceil(depth * 60 / rate),
                    et_observations_through=through.isoformat(), et_observation_count=count,
                    et_budget_source=diagnostics["source"],
                    last_weeks_et_loss_hourly_based=depth if diagnostics["source"] == "hourly" else None,
                    last_weeks_et_loss_daily_based=diagnostics["daily_crop_et_inches"])
    _distribute(schedules, monday, week, now, follows)
    if week != original:
        weeks.save(week)


def _preview_monday(weeks, schedules, settings, monday, now, follows, rate):
    week = weeks[monday.isoformat()]
    if "total_irr_required_mins" in week:
        _final_week(weeks, schedules, settings, monday, now, follows, rate)
        return
    occupied = _occupied(schedules, monday, "TRAD")
    if occupied is not None or not week["et_irr_days"][0]:
        _write_slot(schedules, monday, "TRAD", None)
        _mirror(schedules, monday, None, follows)
        return
    current = schedules.get(et_schedule_id(monday, "TRAD"))
    if current and current["status"] != "SUPERSEDED":
        _mirror(schedules, monday, _minutes(current), follows)
        return
    diagnostics = {}
    depth, through, count = _weather(settings, monday, as_of=now, diagnostics=diagnostics)
    minutes = math.ceil(depth * 60 / rate / sum(week["et_irr_days"]))
    _write_slot(schedules, monday, "TRAD", minutes, et_budget_source=f"provisional_{diagnostics['source']}",
                et_observations_through=through.isoformat(), et_observation_count=count,
                et_daily_substitutions=diagnostics.get("substituted_dates", []))
    _mirror(schedules, monday, minutes, follows)


def update_curr_week_et_schedule(db_server, *, now=None):
    now = now or datetime.now(ORCHARD)
    if now.utcoffset() is None:
        raise ValueError("ET planning requires an offset-qualified time")
    now = now.astimezone(ORCHARD)
    monday = _monday(now.date())
    weeks = get_db(server=db_server, db_name="weekly_irr_settings")
    settings = get_db(server=db_server, db_name="site_settings")
    schedules = get_db(server=db_server, db_name="irrigation_schedules")
    rate = float(settings["irrigation_settings"]["irrigation_rate"])
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("ET irrigation rate must be finite and positive")
    follows = settings["row_settings"]["ai_follows_trad"]
    next_monday = monday + timedelta(weeks=1)
    if et_slot(next_monday) - now <= timedelta(hours=2):
        try:
            _preview_monday(weeks, schedules, settings, next_monday, now, follows, rate)
        except ETDataPending as exc:
            print(f"Waiting for Sunday observations to plan {next_monday}: {exc}")
    try:
        _final_week(weeks, schedules, settings, monday, now, follows, rate)
    except ETDataPending as exc:
        print(f"Waiting for a complete ET budget for {monday}: {exc}")


def fetch_last_weeks_et_loss_hourly(site_settings_db, max_retries=3, backoff_factor=5):
    monday = _monday(datetime.now(ORCHARD).date())
    diagnostics = {}
    depth, _, _ = _weather(site_settings_db, monday, diagnostics=diagnostics,
                           max_retries=max_retries, backoff_factor=backoff_factor)
    if diagnostics["source"] != "hourly":
        raise ETDataPending("The previous week's hourly ETo observations are not complete")
    return depth


def fetch_last_weeks_et_loss(site_settings_db, max_retries=3, backoff_factor=5):
    monday = _monday(datetime.now(ORCHARD).date())
    diagnostics = {}
    _weather(site_settings_db, monday, diagnostics=diagnostics,
             max_retries=max_retries, backoff_factor=backoff_factor)
    value = diagnostics["daily_crop_et_inches"]
    if value is None:
        raise ETDataPending("The seven daily ETo observations are not complete")
    return value
