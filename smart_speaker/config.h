#pragma once
#include <Arduino.h>
#include "secrets.h"

// ======================= Режим сборки =======================
// Обычная работа: ничего не раскомментировано.
// Для проверки железа по этапам раскомментируйте РОВНО ОДНУ строку:
// #define TEST_FACE     // этап 1: показ выражений лица
// #define TEST_LED      // этап 2: показ эффектов подсветки
// #define TEST_AUDIO    // этап 3: сигнал -> запись 3 с -> воспроизведение

// ======================= GPIO =======================
constexpr int PIN_OLED_SDA  = 21;
constexpr int PIN_OLED_SCL  = 22;

constexpr int PIN_MIC_SCK   = 26;   // INMP441 SCK (BCLK)
constexpr int PIN_MIC_WS    = 27;   // INMP441 WS (LRCLK)
constexpr int PIN_MIC_SD    = 34;   // INMP441 SD (GPIO34 — только вход, это ок)

constexpr int PIN_AMP_BCLK  = 14;   // MAX98357A BCLK
constexpr int PIN_AMP_LRC   = 13;   // MAX98357A LRC
constexpr int PIN_AMP_DIN   = 25;   // MAX98357A DIN

constexpr int PIN_LED_DATA  = 18;   // WS2812B DIN (через 74AHCT125 и резистор 330 Ом)
constexpr int PIN_BUTTON    = 32;   // кнопка на GND (внутренняя подтяжка)

// ======================= OLED =======================
// 0 = SSD1306 (обычно 0.96"), 1 = SH1106 (если картинка смещена/«шумит» по краям)
#define OLED_SH1106 0

// ======================= Подсветка =======================
// ЕДИНСТВЕННАЯ настройка количества светодиодов. Эффекты от неё не зависят.
constexpr uint16_t NUM_LEDS            = 30;
constexpr uint16_t LED_MAX_MILLIAMPS   = 1500;  // лимит тока ленты (блок питания должен тянуть больше)
constexpr uint8_t  LED_MAX_BRIGHTNESS  = 160;   // потолок яркости (0..255) — экономия питания
constexpr uint8_t  LED_FPS             = 60;
constexpr uint16_t LED_TRANSITION_MS   = 900;   // длительность плавного перехода между эффектами

// ======================= Аудио =======================
constexpr uint32_t AUDIO_SAMPLE_RATE   = 16000; // и запись, и воспроизведение
constexpr int      MIC_SHIFT           = 14;    // 32 бит -> 16 бит; 16 = без усиления, 14 = +12 дБ
constexpr size_t   MIC_CHUNK_SAMPLES   = 320;   // 20 мс
constexpr size_t   AUDIO_BUF_BYTES     = 32768; // буфер воспроизведения (~1 с)
constexpr size_t   AUDIO_PREBUFFER     = 6400;  // начинать играть после 200 мс данных

// ======================= Слово активации =======================
// Распознаёт сервер (Vosk): в режиме ожидания колонка стримит звук на ПК, в интернет он не уходит.
constexpr bool     WAKE_WORD_ENABLED   = true;  // false = только кнопка
constexpr uint32_t WAKE_REARM_MS       = 700;   // пауза после ответа, чтобы колонка не услышала своё эхо
constexpr size_t   WS_SEND_SAMPLES     = 1600;  // звук уходит на сервер пачками по 100 мс (меньше нагрузка на память и Wi-Fi)

// ======================= Поведение =======================
constexpr uint32_t LISTEN_MAX_MS       = 25000;
constexpr uint32_t THINK_TIMEOUT_MS    = 60000;
constexpr uint32_t SPEAK_TIMEOUT_MS    = 90000;
constexpr uint32_t SLEEP_AFTER_MS      = 120000; // лицо засыпает после бездействия
constexpr uint32_t BUTTON_LONG_MS      = 1200;   // долгое нажатие = смена эффекта подсветки
constexpr uint32_t LOW_HEAP_WARN       = 30000;
constexpr uint32_t LOW_HEAP_RESTART    = 12000;
