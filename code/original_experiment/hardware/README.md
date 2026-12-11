# EC-5 sensor and relay firmware

The original DRLIC field hardware used six ESP32 sensor and relay nodes. Each sketch samples two EC-5 inputs and battery voltage, publishes readings on its node-specific MQTT topics, and listens for relay messages. The six sketch folders correspond to node numbers in the original experiment.

Install ESP32 board support and the Arduino PubSubClient library. Copy [orchsmart_secrets.h.example](orchsmart_secrets.h.example) to `orchsmart_secrets.h` inside the sketch folder you are building. Set the local Wi-Fi SSID and password and the MQTT broker host. These sketches use the original MQTT connection on port 1883. Open the matching `.ino` file in Arduino IDE and select the ESP32 board for your node.

The firmware comes from the original Deep Reinforcement Learning for Irrigation Control experiment. Its project documentation identifies Mozilla Public License 2.0 as the license for that code.
