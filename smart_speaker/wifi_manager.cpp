#include "wifi_manager.h"
#include "config.h"
#include <WiFi.h>

namespace {
uint32_t lastAttempt = 0;
bool wasConnected = false;
}

namespace WifiManager {

void begin() {
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(DEVICE_NAME);
  WiFi.setSleep(false);          // без энергосбережения Wi-Fi — меньше задержек и дропов аудио
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  lastAttempt = millis();
  Serial.printf("[wifi] connecting to %s\n", WIFI_SSID);
}

void loop() {
  if (WiFi.status() == WL_CONNECTED) {
    if (!wasConnected) {
      wasConnected = true;
      Serial.printf("[wifi] connected, IP %s, RSSI %d\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    }
    return;
  }
  if (wasConnected) {
    wasConnected = false;
    Serial.println("[wifi] connection lost");
  }
  // если автопереподключение не помогло — перезапускаем попытку сами
  if (millis() - lastAttempt > 15000) {
    lastAttempt = millis();
    Serial.println("[wifi] retry");
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASS);
  }
}

bool connected() { return WiFi.status() == WL_CONNECTED; }

}  // namespace WifiManager
