#include "voice_commands.h"
#include "settings.h"
#include "lighting.h"
#include <ArduinoJson.h>
#include <string.h>
#include <stdlib.h>

namespace {

bool parseHex(const char* s, uint8_t& r, uint8_t& g, uint8_t& b) {
  if (!s) return false;
  if (*s == '#') s++;
  if (strlen(s) != 6) return false;
  char* end = nullptr;
  unsigned long v = strtoul(s, &end, 16);
  if (!end || *end) return false;
  r = (v >> 16) & 0xFF;
  g = (v >> 8) & 0xFF;
  b = v & 0xFF;
  return true;
}

}  // namespace

namespace VoiceCommands {

bool apply(const char* json, Mood& emotion, bool& hasEmotion) {
  hasEmotion = false;
  JsonDocument doc;
  if (deserializeJson(doc, json)) {
    Serial.println("[cmd] bad json");
    return false;
  }
  DeviceSettings& s = Settings::get();

  const char* em = doc["emotion"] | "";
  if (!strcmp(em, "happy"))          { emotion = Mood::HAPPY;     hasEmotion = true; }
  else if (!strcmp(em, "surprised")) { emotion = Mood::SURPRISED; hasEmotion = true; }
  else if (!strcmp(em, "calm"))      { emotion = Mood::CALM;      hasEmotion = true; }

  JsonObject light = doc["light"];
  if (!light.isNull()) {
    // цвет
    bool colorSet = false;
    uint8_t r = 0, g = 0, b = 0;
    JsonVariant col = light["color"];
    if (col.is<const char*>()) {
      colorSet = parseHex(col.as<const char*>(), r, g, b);
    } else if (col.is<JsonArray>() && col.size() == 3) {
      JsonArray a = col.as<JsonArray>();
      r = constrain((int)(a[0] | 0), 0, 255);
      g = constrain((int)(a[1] | 0), 0, 255);
      b = constrain((int)(a[2] | 0), 0, 255);
      colorSet = true;
    }
    if (colorSet) Lighting::setColor(r, g, b);

    // эффект / вкл / выкл
    const char* fx = light["effect"].as<const char*>();
    if (fx) {
      if (!Lighting::setEffectByName(fx)) Serial.printf("[cmd] unknown effect '%s'\n", fx);
    } else if (light["on"].is<bool>()) {
      bool on = light["on"];
      if (!on) Lighting::setEffect(LightEffect::OFF);
      else if (s.effect == (uint8_t)LightEffect::OFF) Lighting::setEffect(LightEffect::AMBIENT);
    } else if (colorSet && s.effect != (uint8_t)LightEffect::BREATHING) {
      Lighting::setEffect(LightEffect::STATIC_COLOR);   // «сделай подсветку синей»
    }

    if (light["brightness"].is<int>()) Lighting::setBrightnessPercent(light["brightness"]);
    if (light["brightness_delta"].is<int>()) Lighting::adjustBrightnessPercent(light["brightness_delta"]);
    if (light["speed"].is<int>()) Lighting::setSpeedPercent(light["speed"]);
    if (light["speed_delta"].is<int>()) Lighting::adjustSpeedPercent(light["speed_delta"]);
  }

  if (doc["volume"].is<int>()) {
    s.volume = constrain((int)doc["volume"], 0, 100);
    Settings::markDirty();
  }
  if (doc["volume_delta"].is<int>()) {
    s.volume = constrain((int)s.volume + (int)doc["volume_delta"], 0, 100);
    Settings::markDirty();
  }
  if (doc["conversation"].is<bool>()) {
    s.conversation = doc["conversation"];
    Settings::markDirty();
  }
  return true;
}

}  // namespace VoiceCommands
