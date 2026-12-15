#pragma once
#include <Arduino.h>

// Воспроизведение через MAX98357A на I2S1 (TX). Вход — PCM 16 бит, 16 кГц, моно.
// Данные кладутся в кольцевой буфер (FreeRTOS StreamBuffer), играет отдельная задача.
namespace AudioOut {

enum class Chime : uint8_t { READY, ERROR };

bool begin();
void beginStream();                       // начать новый поток (прерывает предыдущий)
size_t push(const uint8_t* data, size_t len);                        // неблокирующая отправка (безопасно из сетевого колбэка)
size_t pushBlocking(const uint8_t* data, size_t len, uint32_t timeoutMs);
void endStream();                         // данных больше не будет; доиграть и закончить
void flush();                             // немедленно прервать воспроизведение
bool isBusy();                            // поток открыт или ещё доигрывает
float level();                            // громкость выходного сигнала 0..1 (для рта)
void chime(Chime c);                      // короткий сигнал (готово / ошибка)
}
