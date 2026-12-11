#include <WiFi.h>
#include "orchsmart_secrets.h"
#include <WebServer.h>
#include "time.h"

const char* ssid = ORCHSMART_WIFI_SSID;
const char* password = ORCHSMART_WIFI_PASSWORD;




const char* ntpServer = "pool.ntp.org";
const long gmtOffset_sec = -28800;
const int daylightOffset_sec = 3600;


WebServer server(80);
uint8_t led_pin = 2;
bool led_status = LOW;

bool is_flow_available = false;
bool is_flow_computation_running = false;
int flow_rate = -1;
unsigned long flow_recording_time;
uint8_t expiry_period_seconds = 60;
int expiry_period_millis = expiry_period_seconds * 1000;

uint8_t computation_period_seconds = 10;
int computation_period_millis = computation_period_seconds * 1000;

time_t flow_data_expiry_epoch_time;

void initiate_flow_computation() {
  Serial.println("Initiating flow computation...");
  is_flow_available = false;
  is_flow_computation_running = true;
  delay(computation_period_millis);
  flow_rate = 99;
  Serial.println("FLOW is: " + String(flow_rate));
  flow_recording_time = millis();
  Serial.println("Flow computation is complete.");
  Serial.println("flow_recording_time " + String(flow_recording_time));
  time_t curr_epoch_time = time(NULL);
  flow_data_expiry_epoch_time = curr_epoch_time + expiry_period_seconds;

  is_flow_computation_running = false;
  is_flow_available = true;
}

void handle_check_flow() {
  unsigned long current_time = millis();
  if (is_flow_available && (current_time < (flow_recording_time + expiry_period_millis))) {
    server.send(200, "application/json", "{\"flow_status\": " + String(flow_rate) + ","
    "\"flow_data_expiry_epoch_time\": " + String(flow_data_expiry_epoch_time)
    + "}");
  } else {
    flow_rate = -1;
    server.send(200, "application/json", "{\"flow_status\": " + String(flow_rate) + "," +
      "\"retry_delay_seconds\": " + String(computation_period_seconds) + "}");
    if (!is_flow_computation_running) {
      initiate_flow_computation();
    }
  }
}

void setup() {
  Serial.begin(115200);
  while(!Serial){delay(100);}
  pinMode(led_pin, OUTPUT);

  WiFi.begin(ssid, password);
  while (WiFi.status() != WL_CONNECTED) {
    delay(1000);
    Serial.print(".");
  }
  Serial.println("\nWiFi connected..!");
  Serial.print("Got IP: ");
  Serial.println(WiFi.localIP());

  configTime(gmtOffset_sec, daylightOffset_sec, ntpServer);

  struct tm timeinfo;
  if (!getLocalTime(&timeinfo)) {
    Serial.println("Failed to obtain time");
    return;
  }

  time_t epochTime = time(NULL);
  Serial.print("Server starting Epoch Time: ");
  Serial.println(epochTime);


  server.enableCORS();
  server.on("/", handle_root);
  server.on("/check-flow", handle_check_flow);
  server.on("/led-on", handle_led_on);
  server.on("/led-off", handle_led_off);
  server.onNotFound(handle_not_found);

  server.begin();
  Serial.println("HTTP server started");
}

void loop() {
  server.handleClient();
  if(led_status) {
    digitalWrite(led_pin, HIGH);
  } else {
    digitalWrite(led_pin, LOW);
  }
}


void handle_root() {
  led_status = LOW;
  Serial.println("LED Status: OFF");
  server.send(200, "application/json", "{\"led_status\" : \"OFF\"}");
}

void handle_not_found(){
  server.send(404, "text/plain", "Not found");
}

void handle_led_on() {
  led_status = HIGH;
  Serial.println("LED Status: ON");
  server.send(200, "application/json", "{\"led_status\" : \"ON\"}");
}

void handle_led_off() {
  led_status = LOW;
  Serial.println("LED Status: OFF");
  server.send(200, "application/json", "{\"led_status\" : \"OFF\"}");
}





