#pragma once
#include <Arduino.h>

// Настройки, которые переживают перезагрузку (хранятся в NVS).
struct DeviceSettings {
  uint8_t effect = 0;        // LightEffect, по умолчанию AMBIENT
  uint8_t brightness = 150;  // 0..255 (пользовательская шкала; потолок задаёт LED_MAX_BRIGHTNESS)
  uint8_t speed = 60;        // 0..100
  uint8_t r = 0, g = 140, b = 255;  // выбранный цвет
  uint8_t volume = 60;       // 0..100
  bool conversation = true;  // продолжать диалог без повторной активации
};

namespace Settings {
void begin();
DeviceSettings& get();
void markDirty();   // запросить сохранение (с задержкой 3 с, чтобы не изнашивать flash)
void loop();        // вызывать из основного цикла
void saveNow();
}
