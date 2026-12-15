#pragma once
#include "types.h"

// Применяет к устройству команды, которые прислал сервер (их формирует LLM из фразы пользователя).
// Формат JSON:
// { "emotion": "happy|surprised|calm",
//   "light": { "effect": "aurora", "on": true, "color": "#0000ff" | [r,g,b],
//              "brightness": 0..100, "brightness_delta": -100..100,
//              "speed": 0..100, "speed_delta": -100..100 },
//   "volume": 0..100, "volume_delta": -100..100, "conversation": true|false }
namespace VoiceCommands {
bool apply(const char* json, Mood& emotion, bool& hasEmotion);
}
