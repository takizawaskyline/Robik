#pragma once
#include "types.h"

// Анимированное OLED-лицо. Работает в собственной FreeRTOS-задаче (~30 к/с)
// и не зависит от сети, звука и основного цикла.
namespace Face {
void begin();
void setMood(Mood m);          // желаемое состояние
void setTalkEmotion(Mood m);   // форма глаз во время разговора: CALM / HAPPY / SURPRISED
void setLevel(float level01);  // громкость (микрофон при LISTENING, динамик при TALKING), 0..1
void setOnline(bool online);   // иконка «нет связи»
}
