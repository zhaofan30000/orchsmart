# ESP32 flow-status demonstration

The sketch exposes `/check-flow` and LED controls. The flow computation uses a fixed demonstration value of 99. The page displays the result and retries while a reading is pending.

Install ESP32 board support for Arduino. Copy [orchsmart_secrets.h.example](orchsmart_secrets.h.example) to `orchsmart_secrets.h` beside `Kearney.ino` and set the device Wi-Fi credentials. Arduino IDE uses a sketch folder named `Kearney` containing `Kearney.ino` and the local header. Serve [index.html](index.html) from a web server that forwards the same-origin `/check-flow` path to that board.
