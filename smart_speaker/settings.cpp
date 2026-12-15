#include "settings.h"
#include "types.h"
#include <Preferences.h>

namespace {
Preferences prefs;
DeviceSettings s;
volatile bool dirty = false;
volatile uint32_t lastChange = 0;
}

namespace Settings {

void begin() {
  prefs.begin("speaker", false);
  s.effect       = prefs.getUChar("fx", s.effect);
  s.brightness   = prefs.getUChar("br", s.brightness);
  s.speed        = prefs.getUChar("sp", s.speed);
  s.r            = prefs.getUChar("r", s.r);
  s.g            = prefs.getUChar("g", s.g);
  s.b            = prefs.getUChar("b", s.b);
  s.volume       = prefs.getUChar("vol", s.volume);
  s.conversation = prefs.getBool("conv", s.conversation);

  if (s.effect >= (uint8_t)LightEffect::COUNT) s.effect = 0;
  if (s.speed > 100) s.speed = 100;
  if (s.volume > 100) s.volume = 100;
}

DeviceSettings& get() { return s; }

void markDirty() {
  lastChange = millis();
  dirty = true;
}

void saveNow() {
  dirty = false;
  prefs.putUChar("fx", s.effect);
  prefs.putUChar("br", s.brightness);
  prefs.putUChar("sp", s.speed);
  prefs.putUChar("r", s.r);
  prefs.putUChar("g", s.g);
  prefs.putUChar("b", s.b);
  prefs.putUChar("vol", s.volume);
  prefs.putBool("conv", s.conversation);
}

void loop() {
  if (dirty && millis() - lastChange > 3000) saveNow();
}

}  // namespace Settings
