from typing import Union
from aquaspy_utils import fetch_n_days_sm
from fastapi.responses import StreamingResponse
import pandas as pd
import io
from pathlib import Path
import subprocess

from datetime import datetime, date, timedelta
import argparse
from db_utils import get_connected_server, get_db, save_doc
import os

from fastapi import FastAPI, HTTPException
import re
app = FastAPI()
db_user = os.environ["COUCH_DB_USER"]
db_pass = os.environ["COUCH_DB_PASS"]
db_server = get_connected_server(db_user, db_pass)
aquaspy_db = get_db(server=db_server, db_name='aquaspy_data')
site_settings_db = get_db(server=db_server, db_name='site_settings')

valves = Path(__file__).resolve().parents[2] / "valve_controller"
IRRIGATION_OFF_SCRIPT = valves / "irrigation_off.sh"
IRRIGATION_SCHEDULER_SCRIPT = valves / "irrigation_scheduler" / "irrigation_scheduler.sh"


@app.get("/")
def read_root():
    return {"Hello": "World"}


@app.post("/run-schedule-script")
def run_schedule_script():
    ret = subprocess.run(["/bin/bash", str(IRRIGATION_SCHEDULER_SCRIPT)], check=False).returncode
    return {
        "status": "SCHEDULED" if ret == 0 else "FAILED"
    }

@app.get("/is-mppi-enabled")
def get_mppi_enabled():
    site_settings_db = get_db(server=db_server, db_name='site_settings')
    mppi_enabled = site_settings_db['irrigation_settings']['mppi_enabled']
    return {'mppi_enabled': mppi_enabled}

@app.post("/set-mppi-enabled")
async def set_mppi_enabled(payload: dict):
    mppi_enabled = payload.get("mppi_enabled", False)
    site_settings_db = get_db(server=db_server, db_name='site_settings')
    doc = site_settings_db['irrigation_settings']
    doc['mppi_enabled'] = mppi_enabled
    save_doc(site_settings_db, doc)



@app.post("/stop-valve")
def stop_valve(request_key: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", request_key):
        raise HTTPException(status_code=400, detail="Invalid schedule key")
    ret = subprocess.run(["/bin/bash", str(IRRIGATION_OFF_SCRIPT), "--request_key", request_key], check=False).returncode
    return {
        "request_key": request_key,
        "status": "VALVE_CLOSED" if ret == 0 else "VALVE_OPENED"
    }


@app.get("/curr-irrigations")
def curr_irrigations():
    irr_sched_db = get_db(server=db_server, db_name='irrigation_schedules')
    query = {
        "selector": {
            'status': 'VALVE_OPENED'
        },
        "fields": ["_id", "requested_start_time", "duration_mins", "valve_type", "row_no", "planned_by", "status", "actual_start_time"],
        "limit": 2
    }
    results = irr_sched_db.find(query)
    response = {}
    for doc in results:
        response[doc['valve_type']] = doc
    return response


@app.get("/soil-moisture-data")
def soil_moisture_data(start_date: str, end_date: str):
    results = fetch_n_days_sm(aquaspy_db, site_settings_db, start_date, end_date)
    return results


@app.get("/items/{item_id}")
def read_item(item_id: int, q: Union[str, None] = None):
    return {"item_id": item_id, "q": q}


@app.get("/download-past-irrigations")
def download_past_irrigationscsv():
    irr_sched_db = get_db(server=db_server, db_name='irrigation_schedules')
    filter_date = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    filter = {
        'selector': {
            'requested_start_time': {
                 '$lt': filter_date
            }
        },
        'limit': 50000,
        'sort': [{'requested_start_time': 'asc'}]
    }

    results = irr_sched_db.find(filter)
    docs = list(results)
    df = pd.DataFrame(docs)
    df = df.reindex(columns=['requested_start_time', 'valve_type', 'planned_by', 'duration_mins', 'status', 'actual_start_time',
             'actual_stop_time'])
    buffer = io.StringIO()
    df.to_csv(buffer, index=False)
    buffer.seek(0)

    return StreamingResponse(
        buffer,
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=past-irrigations.csv"
        }
    )

