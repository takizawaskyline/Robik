#include "lighting.h"
#include "config.h"
#include "settings.h"
#define FASTLED_INTERNAL
#include <FastLED.h>
#include <math.h>
#include <strings.h>

namespace {

CRGB leds[NUM_LEDS];
CRGB bufA[NUM_LEDS];
CRGB bufB[NUM_LEDS];

uint32_t animMs = 0;
float animFrac = 0;

LightEffect curFx = LightEffect::AMBIENT;
LightEffect prevFx = LightEffect::AMBIENT;
bool transActive = false;
uint32_t transStart = 0;

float dispR = 0, dispG = 0, dispB = 0;  // плавно «едущий» цвет
float dispBright = 0;                   // плавная яркость

const char* const NAMES[] = {"ambient", "rainbow", "breathing", "aurora", "ocean", "sunset", "static", "night", "off"};

const CRGBPalette16 palAurora(CRGB(0, 255, 110), CRGB(0, 190, 170), CRGB(30, 90, 255), CRGB(140, 50, 220));
const CRGBPalette16 palOcean(CRGB(0, 40, 120), CRGB(0, 110, 170), CRGB(0, 190, 190), CRGB(10, 60, 140));
const CRGBPalette16 palSunset(CRGB(255, 60, 0), CRGB(255, 130, 10), CRGB(255, 50, 90), CRGB(140, 30, 120));

// Эффекты не знают о количестве светодиодов: работают с нормированной позицией.
inline uint16_t noiseX(uint16_t i, uint16_t span) { return (uint32_t)i * span / NUM_LEDS; }
inline uint8_t posX(uint16_t i) { return NUM_LEDS > 1 ? (uint32_t)i * 255 / (NUM_LEDS - 1) : 0; }
inline CRGB userColor() { return CRGB((uint8_t)lroundf(dispR), (uint8_t)lroundf(dispG), (uint8_t)lroundf(dispB)); }

float speedFactor(uint8_t speed) {
  // 0..100 -> 0.15x .. 3x (экспоненциально)
  return 0.15f * powf(20.0f, speed / 100.0f);
}

void render(LightEffect fx, CRGB* out) {
  switch (fx) {
    case LightEffect::AMBIENT:
      for (uint16_t i = 0; i < NUM_LEDS; i++) {
        uint8_t n  = inoise8(noiseX(i, 600), animMs / 30);
        uint8_t n2 = inoise8(noiseX(i, 600) + 9000, animMs / 45 + 5000);
        uint8_t hue = (uint8_t)(animMs / 180) + (int)(n - 128) / 2;
        out[i] = CHSV(hue, 170 + n2 / 4, 190 + n2 / 4);
      }
      break;

    case LightEffect::RAINBOW:
      for (uint16_t i = 0; i < NUM_LEDS; i++)
        out[i] = CHSV((uint8_t)(animMs / 25) + posX(i), 240, 255);
      break;

    case LightEffect::BREATHING: {
      float ph = (animMs % 5000) / 5000.0f;
      float s = (1.0f - cosf(ph * 2.0f * (float)PI)) * 0.5f;
      uint8_t v = (uint8_t)(255.0f * (0.04f + 0.96f * s * s));
      CRGB c = userColor();
      c.nscale8_video(v);
      fill_solid(out, NUM_LEDS, c);
      break;
    }

    case LightEffect::AURORA:
      for (uint16_t i = 0; i < NUM_LEDS; i++) {
        uint8_t idx = inoise8(noiseX(i, 900), animMs / 18);
        uint8_t n   = inoise8(noiseX(i, 900) + 5000, animMs / 12 + 3000);
        int b = ((int)n - 70) * 2;
        if (b < 40) b = 40;
        if (b > 255) b = 255;
        out[i] = ColorFromPalette(palAurora, (uint8_t)(idx + animMs / 120), (uint8_t)b, LINEARBLEND);
      }
      break;

    case LightEffect::OCEAN:
      for (uint16_t i = 0; i < NUM_LEDS; i++) {
        uint8_t idx = inoise8(noiseX(i, 800), animMs / 40);
        uint8_t wave = sin8((uint8_t)(animMs / 10) + posX(i) * 2);
        uint8_t bri = 150 + (uint16_t)wave * 105 / 255;
        out[i] = ColorFromPalette(palOcean, idx, bri, LINEARBLEND);
      }
      break;

    case LightEffect::SUNSET:
      for (uint16_t i = 0; i < NUM_LEDS; i++) {
        uint8_t idx = (uint8_t)(animMs / 70) + posX(i) / 2;
        out[i] = ColorFromPalette(palSunset, idx, 255, LINEARBLEND);
      }
      break;

    case LightEffect::STATIC_COLOR:
      fill_solid(out, NUM_LEDS, userColor());
      break;

    case LightEffect::NIGHT:
      // очень тусклый тёплый свет (дополнительно умножается на общую яркость)
      fill_solid(out, NUM_LEDS, CRGB(40, 12, 2));
      break;

    case LightEffect::OFF:
    default:
      fill_solid(out, NUM_LEDS, CRGB::Black);
      break;
  }
}

void lightTask(void*) {
  uint32_t lastMs = millis();
  TickType_t tick = xTaskGetTickCount();

  for (;;) {
    uint32_t now = millis();
    uint32_t dt = now - lastMs;
    lastMs = now;

    DeviceSettings& s = Settings::get();

    // смена эффекта -> плавный переход
    LightEffect want = (s.effect < (uint8_t)LightEffect::COUNT) ? (LightEffect)s.effect : LightEffect::AMBIENT;
    if (want != curFx) {
      prevFx = curFx;
      curFx = want;
      transActive = true;
      transStart = now;
    }

    // плавное изменение цвета и яркости
    dispR += (s.r - dispR) * 0.07f;
    dispG += (s.g - dispG) * 0.07f;
    dispB += (s.b - dispB) * 0.07f;
    float tb = (float)s.brightness * LED_MAX_BRIGHTNESS / 255.0f;
    dispBright += (tb - dispBright) * 0.08f;

    // время анимации с учётом скорости
    animFrac += dt * speedFactor(s.speed);
    uint32_t inc = (uint32_t)animFrac;
    animMs += inc;
    animFrac -= inc;

    bool blended = false;
    if (transActive) {
      float a = (now - transStart) / (float)LED_TRANSITION_MS;
      if (a >= 1.0f) {
        transActive = false;
      } else {
        float e = a * a * (3.0f - 2.0f * a);
        uint8_t amt = (uint8_t)(e * 255.0f);
        render(prevFx, bufB);
        render(curFx, bufA);
        for (uint16_t i = 0; i < NUM_LEDS; i++) leds[i] = blend(bufB[i], bufA[i], amt);
        blended = true;
      }
    }
    if (!blended) render(curFx, leds);

    FastLED.setBrightness((uint8_t)lroundf(dispBright));
    FastLED.show();

    vTaskDelayUntil(&tick, pdMS_TO_TICKS(1000 / LED_FPS));
  }
}

}  // namespace

namespace Lighting {

void begin() {
  DeviceSettings& s = Settings::get();
  dispR = s.r; dispG = s.g; dispB = s.b;
  dispBright = 0;  // плавное появление при старте
  curFx = prevFx = (s.effect < (uint8_t)LightEffect::COUNT) ? (LightEffect)s.effect : LightEffect::AMBIENT;

  FastLED.addLeds<WS2812B, PIN_LED_DATA, GRB>(leds, NUM_LEDS);
  FastLED.setMaxPowerInVoltsAndMilliamps(5, LED_MAX_MILLIAMPS);
  FastLED.setDither(DISABLE_DITHER);   // временное дизеринг даёт мерцание на низкой яркости
  FastLED.setCorrection(TypicalLEDStrip);
  FastLED.clear(true);

  xTaskCreatePinnedToCore(lightTask, "light", 4096, nullptr, 2, nullptr, 1);
}

void setEffect(LightEffect e) {
  Settings::get().effect = (uint8_t)e;
  Settings::markDirty();
}

bool setEffectByName(const char* name) {
  if (!name) return false;
  for (uint8_t i = 0; i < (uint8_t)LightEffect::COUNT; i++) {
    if (strcasecmp(name, NAMES[i]) == 0) { setEffect((LightEffect)i); return true; }
  }
  if (strcasecmp(name, "static_color") == 0) { setEffect(LightEffect::STATIC_COLOR); return true; }
  return false;
}

void nextEffect() {
  uint8_t e = (Settings::get().effect + 1) % (uint8_t)LightEffect::COUNT;
  setEffect((LightEffect)e);
}

const char* effectName(LightEffect e) {
  return (uint8_t)e < (uint8_t)LightEffect::COUNT ? NAMES[(uint8_t)e] : "?";
}

void setBrightnessPercent(int p) {
  p = constrain(p, 0, 100);
  Settings::get().brightness = (uint8_t)(p * 255 / 100);
  Settings::markDirty();
}

void adjustBrightnessPercent(int d) {
  int p = Settings::get().brightness * 100 / 255;
  setBrightnessPercent(p + d);
}

void setSpeedPercent(int p) {
  Settings::get().speed = (uint8_t)constrain(p, 0, 100);
  Settings::markDirty();
}

void adjustSpeedPercent(int d) {
  setSpeedPercent((int)Settings::get().speed + d);
}

void setColor(uint8_t r, uint8_t g, uint8_t b) {
  DeviceSettings& s = Settings::get();
  s.r = r; s.g = g; s.b = b;
  Settings::markDirty();
}

}  // namespace Lighting
