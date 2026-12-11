from aquaspy.aquaspy_client import AquaSpyClient
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from utils.db_utils import get_connected_server, get_db
import argparse
import os
import numpy as np


NO_OF_SENSORS = 12

def poly2(x, a, b, c):
    return a * x**2 + b * x + c

def calculate_fc_to_wp_aquaspy(aquaspy_fc):
    return calculate_wp_aquaspy(calculate_fc_vol_percent(aquaspy_fc))

def invert_quadratic(y_val, a, b, c):
    coeffs = [a, b, c - y_val]
    roots = np.roots(coeffs)
    for r in roots:
        if np.isreal(r) and 15 <= r <= 35:
            return np.real(r)
    return np.nan


def calculate_fc_vol_percent(aquaspy_fc):
    return np.round(invert_quadratic(aquaspy_fc, -0.122, 9.091, -84.40), 4)


def calculate_wp_aquaspy(fc_vol_percent):
    return np.round(poly2(fc_vol_percent, -0.038, 2.973, -25.07), 4)


def convert_to_vol_percent(aquaspy_moisture, aquaspy_fc, soil_wp):
    fc_vol_percent = calculate_fc_vol_percent(aquaspy_fc)
    aquaspy_wp = calculate_wp_aquaspy(fc_vol_percent)
    slope = (fc_vol_percent - soil_wp) / (aquaspy_fc - aquaspy_wp)
    intercept = fc_vol_percent - slope * aquaspy_fc
    return np.round(aquaspy_moisture * slope + intercept, 4)


def convert_ts(input_str):
    dt = datetime.strptime(input_str, "%m/%d/%Y %I:%M %p")
    return dt.strftime("%Y-%m-%d %H:%M:00")


def get_recent_15_min_time():
    now = datetime.now()
    minute_segment = (now.minute // 15) * 15
    rounded_time = now.replace(minute=minute_segment, second=0, microsecond=0)
    return rounded_time.strftime("%Y-%m-%d %H:%M:00")


def fetch_and_process(site_id, client, soil_wp, mad_percentage=0.5):
    try:
        sensors_response_data = client.fetch_sensors_data(site_id)
        data = sensors_response_data['Data']
        moisture_values = data['MoistureValues']
        timestamp = convert_ts(data['LastReportedTimestamp'])
        moisture_percent = np.round(data['MoisturePercentage'], 4)
        curr_field_season_id = data['CurrentFieldSeasonID']
        tech_data = client.fetch_tech_data(curr_field_season_id)
        sensors_data = tech_data['Data']['DeviceSensors']

        total_soil_moisture = 0
        aquaspy_fc_values = []
        vol_percent_values = []
        for i in range(0, 12):
            aquaspy_fc = float(sensors_data[i]['CalculatedFullPoint'])
            aquaspy_fc_values.append(aquaspy_fc)
            vol_percent = convert_to_vol_percent(moisture_values[i], aquaspy_fc, soil_wp)
            vol_percent_values.append(vol_percent)
            total_soil_moisture += vol_percent
        moisture_vol_percent = np.round(total_soil_moisture / (NO_OF_SENSORS * 100), 4)
        avg_moisture = np.round(sum(moisture_values) / len(moisture_values), 2)
        avg_fc_level = np.round(sum(aquaspy_fc_values) / len(aquaspy_fc_values), 2)
        wp_level = calculate_fc_to_wp_aquaspy(avg_fc_level)
        awc = avg_fc_level - wp_level
        mad_level = np.round(avg_fc_level - (mad_percentage * awc), 2)
        return {
            'site_id': site_id,
            'moisture_values': moisture_values,
            'avg_moisture': avg_moisture,
            'aquaspy_fc_values': aquaspy_fc_values,
            'avg_fc_level': avg_fc_level,
            'wp_level': wp_level,
            'awc': awc,
            'mad_level': mad_level,
            'vol_percent_values': vol_percent_values,
            'moisture_percent': moisture_percent,
            'moisture_vol_percent': moisture_vol_percent,
            'reporting_ts': timestamp,
            'curr_field_season_id': curr_field_season_id
        }
    except Exception as e:
        return {'site_id': site_id, 'error': str(e)}


def clean_numpy_types(obj):
    if isinstance(obj, dict):
        return {k: clean_numpy_types(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [clean_numpy_types(v) for v in obj]
    elif isinstance(obj, np.integer):
        return int(obj)
    elif isinstance(obj, np.floating):
        return float(obj)
    elif isinstance(obj, np.ndarray):
        return obj.tolist()
    else:
        return obj



if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Fetch aquaspy data')
    parser.parse_args()
    raw_sites = os.environ.get("AQUASPY_SITE_IDS", "")
    site_ids = list(dict.fromkeys(value.strip() for value in raw_sites.split(",")
                                  if value.strip()))
    if not site_ids or not all(value.isascii() and value.isdecimal() for value in site_ids):
        parser.error("AQUASPY_SITE_IDS must list comma-separated numeric site IDs")
    db_server = get_connected_server()
    aquaspy_db = get_db(server=db_server, db_name='aquaspy_data')
    site_settings = get_db(server=db_server, db_name='site_settings')
    soil_settings = site_settings['soil_settings']
    soil_wp = soil_settings['wp_vol_percent']
    mad_percentage = site_settings['crop_settings']['mad_percentage']

    db_key = get_recent_15_min_time()
    if db_key in aquaspy_db:
        exit(0)

    as_client = AquaSpyClient()

    results = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        future_to_site = {
            executor.submit(fetch_and_process, site_id, as_client, soil_wp, mad_percentage): site_id
            for site_id in site_ids
        }
        for future in as_completed(future_to_site):
            result = future.result()
            results.append(result)

    sites_data = {}
    for res in results:
        if 'error' in res:
            print(f"[ERROR] site_id {res['site_id']}: {res['error']}")
        else:
            sites_data[res['site_id']] = res

    aquaspy_db[db_key] = clean_numpy_types({
        'entry_ts': db_key,
        'sites_data': sites_data
    })
