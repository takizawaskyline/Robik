#pragma once
#include <stdint.h>

enum class Mood : uint8_t {
  CALM,       // спокойное состояние (с автономным морганием/взглядом/эмоциями)
  HAPPY,      // радость
  SURPRISED,  // удивление
  THINKING,   // размышление
  LISTENING,  // прослушивание
  TALKING,    // разговор (рот синхронизирован с уровнем звука)
  SLEEP,      // сон
  OFFLINE     // нет связи с сервером
};

enum class LightEffect : uint8_t {
  AMBIENT = 0,
  RAINBOW,
  BREATHING,
  AURORA,
  OCEAN,
  SUNSET,
  STATIC_COLOR,
  NIGHT,
  OFF,
  COUNT
};

enum class State : uint8_t { CONNECTING, IDLE, LISTENING, THINKING, SPEAKING, SLEEPING, FAULT };
