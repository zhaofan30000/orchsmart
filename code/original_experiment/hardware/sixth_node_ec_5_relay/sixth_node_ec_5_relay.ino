#include <WiFi.h>
#include "orchsmart_secrets.h"
#include <PubSubClient.h>
#include "time.h"
#define maxRecords 5



const char* ntpServer = "pool.ntp.org";
const long  gmtOffset_sec = -28800;
const int   daylightOffset_sec = 3600;
RTC_DATA_ATTR int recordCounter = 0;


RTC_DATA_ATTR uint32_t Records[maxRecords];

IPAddress ip( 192, 168, 0, 180 );
IPAddress gateway( 192, 168, 0, 1 );
IPAddress subnet( 255, 255, 255, 0 );
IPAddress dns(192,168,0,1);



const char* ssid = ORCHSMART_WIFI_SSID;
const char* password =  ORCHSMART_WIFI_PASSWORD;
const char* mqtt_server = ORCHSMART_MQTT_HOST;
const int mqttPort = 1883;
const char* mqttUser = "";
const char* mqttPassword = "";

WiFiClient espClient;
PubSubClient client(espClient);

const char* ec5_raw_reading_moisture1_topic = "home/node6/ec5_moisture1";
const char* ec5_raw_reading_moisture2_topic = "home/node6/ec5_moisture2";

const char* battery1_topic = "home/node6/battery1";

const char* ec5_vwc_moisture1_topic_calibrated = "home/node6/ec5_moisture1_vwc";
const char* ec5_vwc_moisture2_topic_calibrated = "home/node6/ec5_moisture2_vwc";



float batteryLevel = 0;
int batteryPin = 33;

int inputPin1 = 34;
int inputPin2 = 35;


const int relay1 = 26;
const int relay2 = 27;


long now = millis();
long lastMeasure = 0;
char data[80];

#define uS_TO_S_FACTOR 1000000
#define TIME_TO_SLEEP  10

RTC_DATA_ATTR int bootCount = 0;

void print_wakeup_reason(){
  esp_sleep_wakeup_cause_t wakeup_reason;

  wakeup_reason = esp_sleep_get_wakeup_cause();

  switch(wakeup_reason)
  {
    case ESP_SLEEP_WAKEUP_EXT0 : Serial.println("Wakeup caused by external signal using RTC_IO"); break;
    case ESP_SLEEP_WAKEUP_EXT1 : Serial.println("Wakeup caused by external signal using RTC_CNTL"); break;
    case ESP_SLEEP_WAKEUP_TIMER : Serial.println("Wakeup caused by timer"); break;
    case ESP_SLEEP_WAKEUP_TOUCHPAD : Serial.println("Wakeup caused by touchpad"); break;
    case ESP_SLEEP_WAKEUP_ULP : Serial.println("Wakeup caused by ULP program"); break;
    default : Serial.printf("Wakeup was not caused by deep sleep: %d\n",wakeup_reason); break;
  }
}

int printLocalTime(){
  struct tm timeinfo;
  if(!getLocalTime(&timeinfo)){
    Serial.println("Failed to obtain time");
    return 0;
  }

  char timeStringBuff[50];
  strftime(timeStringBuff, sizeof(timeStringBuff), "%S", &timeinfo);
  int x = atoi(timeStringBuff);
  Serial.println(x);

  return x;
}


void setup_wifi() {
  delay(10);
  Serial.println();
  Serial.print("Connecting to ");
  Serial.println(ssid);
  WiFi.begin(ssid, password);
  Serial.println("");
  Serial.print("WiFi connected - ESP IP address: ");
  Serial.println(WiFi.localIP());
}

void callback(String topic, byte* message, unsigned int length) {
  Serial.print("Message arrived on topic: ");
  Serial.print(topic);
  Serial.print(". Message: ");
  String messageTemp;
  
  for (int i = 0; i < length; i++) {
    Serial.print((char)message[i]);
    messageTemp += (char)message[i];
  }
  Serial.println();


  if(topic=="esp32/6"){
      Serial.print("Changing GPIO 4 to ");
      if(messageTemp == "1"){
          digitalWrite(relay2, HIGH);
          delay(100); 
          digitalWrite(relay2, LOW);
        
      }
      else if(messageTemp == "0"){
          digitalWrite(relay1, HIGH);
          delay(100); 
          digitalWrite(relay1, LOW);
      }
  }

  Serial.println();
}
void setup() {
  pinMode(relay1, OUTPUT);
  pinMode(relay2, OUTPUT);
  
  Serial.begin(115200);

  setup_wifi();

int retries = 0;
int wifiStatus = WiFi.status();
while( wifiStatus != WL_CONNECTED ) {
  retries++;
  if( retries == 100 ) {
    WiFi.disconnect();
    delay( 10 );
    WiFi.reconnect();
    delay( 10 );
    Serial.print("reconnecting . . .");
    WiFi.begin( ssid, password );
    delay( 10 );

    WiFi.disconnect( true );
    delay( 1 );
    WiFi.mode( WIFI_OFF );
    esp_sleep_enable_timer_wakeup(5 * uS_TO_S_FACTOR);
    esp_deep_sleep_start();
    
  }
  if( retries == 600 ) {
    WiFi.disconnect( true );
    delay( 1 );
    WiFi.mode( WIFI_OFF );
    esp_sleep_enable_timer_wakeup(5 * uS_TO_S_FACTOR);
    esp_deep_sleep_start();
    return;
  }
  delay( 50 );
  wifiStatus = WiFi.status();
}

  
  client.setServer(mqtt_server, 1883);
  client.setCallback(callback);


  delay(1000);
  configTime(gmtOffset_sec, daylightOffset_sec, ntpServer);
  int second = printLocalTime();
  Serial.println(second);
  client.connect("ESP32Client6");
  
  float currentReading = 0;
  float currentReading2 = 0;
  
   for(int i=0;i<10; i++)
  {
    currentReading = currentReading + analogRead(inputPin1);
    currentReading2 = currentReading2 + analogRead(inputPin2);
    batteryLevel = batteryLevel + map(analogRead(batteryPin), 0.0f, 4095.0f, 0, 100);
 
 }

  float currentReading_average = currentReading/10;
  float currentReading2_average = currentReading2/10;

  float currentReading_ec5_VWC_1 = currentReading_average*(9.92*pow(10, -4)) - 0.45;
  float currentReading_ec5_VWC_2 = currentReading2_average*(9.92*pow(10, -4)) - 0.45;





  client.publish(ec5_raw_reading_moisture1_topic, String(currentReading_average).c_str());
  client.publish(ec5_vwc_moisture1_topic_calibrated, String(currentReading_ec5_VWC_1).c_str());

  client.publish(ec5_raw_reading_moisture2_topic, String(currentReading2_average).c_str());
  client.publish(ec5_vwc_moisture2_topic_calibrated, String(currentReading_ec5_VWC_2).c_str());
  
  client.publish(battery1_topic, String(batteryLevel/10).c_str()); 
  client.subscribe("esp32/6");


 
  Serial.print("average Moisture1: ");
  Serial.println(currentReading_average);

  Serial.print("average Moisture2: ");
  Serial.println(currentReading2_average);

  Serial.print("Moisture1 voltage calibrated: ");
  Serial.println(currentReading_ec5_VWC_1);
  Serial.print("Moisture2 voltage calibrated: ");
  Serial.println(currentReading_ec5_VWC_2);


  Serial.print("battery life: ");
  Serial.println(batteryLevel/10);


    
  ++bootCount;
  Serial.println("Boot number: " + String(bootCount));

  print_wakeup_reason();


  if (!client.connected()) {
  reconnect();
  }
  for(int i=0;i<5; i++)
  {
    client.loop();
    delay(100);
  }

  esp_sleep_enable_timer_wakeup(30 * uS_TO_S_FACTOR);
  Serial.println("Setup ESP32 to sleep for every " + String(30) +
  " Seconds");

  esp_sleep_pd_config(ESP_PD_DOMAIN_RTC_PERIPH, ESP_PD_OPTION_OFF);
  Serial.println("Configured all RTC Peripherals to be powered down in sleep");

  Serial.println("Going to sleep now");

  delay(1000);
  Serial.flush(); 
  esp_deep_sleep_start();
  Serial.println("This will never be printed");     
      
    

}


void reconnect() {
  while (!client.connected()) {
    Serial.print("Attempting MQTT connection...");

    if (client.connect("ESP32Client6")) {
      Serial.println("connected");  
      client.subscribe("esp32/6");
    } else {
      Serial.print("failed, rc=");
      Serial.print(client.state());
      Serial.println(" try again in 5 seconds");
      delay(5000);
    }
  }
}

void loop() {
  

    
}
