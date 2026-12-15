#pragma once
#include <Arduino.h>
#include "types.h"

// Декоративная RGB-подсветка корпуса (WS2812B). Своя задача, не зависит от остального.
// Все функции потокобезопасны: они лишь меняют настройки, а задача плавно к ним приходит.
namespace Lighting {
void begin();
void setEffect(LightEffect e);
bool setEffectByName(const char* name);   // "ambient", "rainbow", "breathing", "aurora", "ocean", "sunset", "static", "night", "off"
void nextEffect();
const char* effectName(LightEffect e);
void setBrightnessPercent(int percent);
void adjustBrightnessPercent(int delta);
void setSpeedPercent(int percent);
void adjustSpeedPercent(int delta);
void setColor(uint8_t r, uint8_t g, uint8_t b);
}
