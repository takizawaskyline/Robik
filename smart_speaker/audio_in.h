#pragma once
#include <Arduino.h>

// Микрофон INMP441 на I2S0 (RX), 16 кГц, 16 бит моно.
namespace AudioIn {
bool begin();
void start();   // сбросить буферы и начать запись
void stop();
size_t read(int16_t* dst, size_t maxSamples);  // неблокирующее чтение; возвращает число отсчётов
float level();  // сглаженная громкость 0..1
}
