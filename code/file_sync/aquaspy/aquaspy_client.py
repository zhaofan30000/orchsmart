import os
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from .singleton_meta import SingletonMeta
import xml.etree.ElementTree as ET
import json


class AquaSpyClient(metaclass=SingletonMeta):

    def __init__(self):
        base_url = os.environ.get("AQUASPY_BASE_URL", "https://agspy.aquaspy.com/Proxies").rstrip("/")
        self.site_api_data_endpoint = f"{base_url}/SiteService.asmx/GetSiteApiData"
        self.site_tech_data_endpoint = f"{base_url}/TechnicalService.asmx/GetFieldSeasonTechnicalEditingData"


    def fetch_sensors_data(self, site_id):
        session = requests.Session()
        retry = Retry(total=5, backoff_factor=2,
                      status_forcelist=[500, 502, 503, 504]
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

        try:
            url = f"{self.site_api_data_endpoint}?siteID={site_id}"
            response = session.get(url, timeout=50)
            if response.status_code == 200:
                print("Response received!")
                return self._get_json(response.text)
            else:
                print(f"Request failed with status code: {response.status_code}")
        except requests.exceptions.RequestException as e:
            print(f"An error occurred: {e}")
            return {}

    def _get_json(self, xml_response):
        root = ET.fromstring(xml_response)

        json_str = root.text

        return json.loads(json_str)


    def fetch_tech_data(self, field_season_id):
        session = requests.Session()
        retry = Retry(total=5, backoff_factor=2,
                      status_forcelist=[500, 502, 503, 504]
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

        try:
            url = f"{self.site_tech_data_endpoint}"
            payload = {"fieldSeasonID": field_season_id}
            headers = {"Content-Type": "application/json"}

            response = session.post(url, json=payload, headers=headers, timeout=50)
            print(response)

            if response.status_code == 200:
                raw_data = response.json()
                print("Response received!")
                outer = raw_data["d"]

                parsed = json.loads(outer)

                return parsed
            else:
                print(f"Request failed with status code: {response.status_code}")
        except requests.exceptions.RequestException as e:
            print(f"An error occurred: {e}")
            return {}
