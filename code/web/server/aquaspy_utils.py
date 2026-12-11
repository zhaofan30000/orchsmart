import os


def public_moisture(doc):
    readings = doc.get("sites_data", {})
    rows = {}
    for row in (1, 2, 3, 5, 7, 8, 9):
        site = os.environ.get(f"ORCHSMART_ROW{row}_SITE_ID")
        if site and site in readings:
            rows[f"Row {row}"] = {"moisture_percent": readings[site].get("moisture_percent")}
    return {"entry_ts": doc["entry_ts"], "sites_data": rows}


def fetch_n_days_sm(aquaspy_db, site_settings_db, start_date, end_date):
    query = {
        "selector": {"entry_ts": {"$gte": start_date, "$lte": end_date}},
        "sort": [{"entry_ts": "asc"}],
        "limit": 50000,
    }
    return [public_moisture(doc) for doc in aquaspy_db.find(query)]
