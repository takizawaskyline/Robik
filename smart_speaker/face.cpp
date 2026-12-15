#include "face.h"
#include "config.h"
#include <U8g2lib.h>
#include <Wire.h>
#include <math.h>

#if OLED_SH1106
static U8G2_SH1106_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE);
#else
static U8G2_SSD1306_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE);
#endif

namespace {

struct Eye {
  float w, h;     // размер
  float ox, oy;   // смещение
  float lid;      // доля верхнего века (0..1)
  float tilt;     // наклон века: >0 «сердитый», <0 «грустный»
  float happy;    // 0..1 — «улыбающиеся» глаза (нижнее веко поднято дугой)
};

constexpr int EYE_CY = 25;
constexpr int EYE_LX = 36;
constexpr int EYE_RX = 92;

volatile Mood g_mood = Mood::CALM;
volatile Mood g_talk = Mood::CALM;
volatile float g_level = 0;
volatile bool g_online = false;

Eye cur[2], tgt[2];
float gazeX = 0, gazeY = 0, gazeTX = 0, gazeTY = 0;
float levelSm = 0, mouthOpen = 0;

uint32_t nextGaze = 0, nextBlink = 0, blinkStart = 0;
uint32_t nextIdleExpr = 0, idleExprEnd = 0;
bool blinking = false, doubleBlink = false;
Mood idleExpr = Mood::CALM;

void setBoth(float w, float h, float oy = 0, float lid = 0, float tilt = 0, float happy = 0) {
  for (int i = 0; i < 2; i++) tgt[i] = {w, h, 0, oy, lid, tilt, happy};
}

void computeTargets(Mood m, Mood talk) {
  switch (m) {
    case Mood::CALM:      setBoth(30, 32); break;
    case Mood::HAPPY:     setBoth(30, 28, -1, 0, 0, 1.0f); break;
    case Mood::SURPRISED: setBoth(34, 40, -2); break;
    case Mood::LISTENING: setBoth(32, 36, -1); break;
    case Mood::THINKING:
      setBoth(30, 30, -3);
      tgt[0].w = 24; tgt[0].h = 22; tgt[0].lid = 0.12f; tgt[0].tilt = 0.5f;  // левый глаз прищурен
      tgt[1].w = 32; tgt[1].h = 34;
      break;
    case Mood::TALKING:
      if (talk == Mood::HAPPY)          setBoth(30, 28, -1, 0, 0, 0.8f);
      else if (talk == Mood::SURPRISED) setBoth(32, 36, -1);
      else                              setBoth(30, 30);
      break;
    case Mood::SLEEP:   setBoth(30, 3, 6); break;
    case Mood::OFFLINE: setBoth(28, 28, 2, 0.10f, -0.7f); break;
  }
}

inline void approach(float& c, float t, float k) { c += (t - c) * k; }

void drawEye(int idx, int cx, float blinkF) {
  const Eye& e = cur[idx];
  int w = (int)lroundf(e.w);
  int h = (int)lroundf(fmaxf(2.0f, e.h * blinkF));
  int x = cx + (int)lroundf(e.ox + gazeX) - w / 2;
  int y = EYE_CY + (int)lroundf(e.oy + gazeY) - h / 2;
  int r = min(9, min(w, h) / 2);

  u8g2.setDrawColor(1);
  if (r > 0) u8g2.drawRBox(x, y, w, h, r); else u8g2.drawBox(x, y, w, h);

  u8g2.setDrawColor(0);
  // верхнее веко (с наклоном)
  if (e.lid > 0.01f || fabsf(e.tilt) > 0.01f) {
    int lt = (int)lroundf(e.lid * h);
    int dt = (int)lroundf(e.tilt * h * 0.5f);
    int yInner = y + lt + dt;   // внутренний край (к носу)
    int yOuter = y + lt - dt;
    int yl = (idx == 0) ? yOuter : yInner;
    int yr = (idx == 0) ? yInner : yOuter;
    int x0 = x - 1, x1 = x + w + 1, yt = y - 1;
    yl = max(yl, yt);
    yr = max(yr, yt);
    u8g2.drawTriangle(x0, yt, x1, yt, x1, yr);
    u8g2.drawTriangle(x0, yt, x1, yr, x0, yl);
  }
  // «улыбающиеся» глаза: чёрный диск срезает низ глаза дугой
  if (e.happy > 0.01f) {
    int R = (int)(w * 0.9f);
    int topDisc = y + h - (int)(e.happy * h * 0.7f);
    u8g2.drawDisc(x + w / 2, topDisc + R, R);
  }
  u8g2.setDrawColor(1);
}

void drawSmile() {
  for (int x = -9; x < 9; x++) {
    int y1 = 49 + (x * x) / 18;
    int y2 = 49 + ((x + 1) * (x + 1)) / 18;
    u8g2.drawLine(64 + x, y1, 65 + x, y2);
    u8g2.drawLine(64 + x, y1 + 1, 65 + x, y2 + 1);
  }
}

void drawTalkMouth(float open) {
  int h = 2 + (int)(open * 11);
  int w = 20 - (int)(open * 6);
  int y = 53 - h / 2;
  if (h <= 3) u8g2.drawBox(64 - w / 2, y, w, h);
  else u8g2.drawRBox(64 - w / 2, y, w, h, min(4, h / 2));
}

void drawOfflineIcon() {
  // маленький значок Wi-Fi с перечёркиванием в правом верхнем углу
  u8g2.drawDisc(120, 13, 1);
  u8g2.drawCircle(120, 13, 4, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
  u8g2.drawCircle(120, 13, 7, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
  u8g2.drawLine(113, 15, 126, 2);
}

void step(uint32_t now, float dt, Mood& effOut) {
  Mood req = g_mood;
  Mood eff = req;

  // --- автономные эмоции в режиме ожидания ---
  if (req == Mood::CALM) {
    if (now >= nextIdleExpr && idleExpr == Mood::CALM) {
      int r = random(100);
      uint32_t dur;
      if (r < 60) { idleExpr = Mood::HAPPY; dur = 2600; }
      else        { idleExpr = Mood::SURPRISED; dur = 1300; }
      idleExprEnd = now + dur;
      nextIdleExpr = idleExprEnd + random(12000, 30000);
    }
    if (idleExpr != Mood::CALM && now >= idleExprEnd) idleExpr = Mood::CALM;
    eff = idleExpr;
  } else {
    idleExpr = Mood::CALM;
    nextIdleExpr = now + random(8000, 20000);
  }

  computeTargets(eff, g_talk);

  // --- взгляд ---
  bool gazeFree = (eff == Mood::CALM || eff == Mood::HAPPY || eff == Mood::TALKING || eff == Mood::OFFLINE);
  if (eff == Mood::THINKING) { gazeTX = 7; gazeTY = -7; }
  else if (!gazeFree) { gazeTX = 0; gazeTY = 0; }
  else if (now >= nextGaze) {
    nextGaze = now + random(1200, 3800);
    if (random(100) < 30) { gazeTX = 0; gazeTY = 0; }
    else {
      float range = (eff == Mood::TALKING) ? 0.6f : 1.0f;
      gazeTX = random(-9, 10) * range;
      gazeTY = random(-5, 6) * range;
    }
  }

  // --- сглаживание ---
  float k = 1.0f - expf(-dt * 16.0f);
  float kg = 1.0f - expf(-dt * 12.0f);
  for (int i = 0; i < 2; i++) {
    approach(cur[i].w, tgt[i].w, k);
    approach(cur[i].h, tgt[i].h, k);
    approach(cur[i].ox, tgt[i].ox, k);
    approach(cur[i].oy, tgt[i].oy, k);
    approach(cur[i].lid, tgt[i].lid, k);
    approach(cur[i].tilt, tgt[i].tilt, k);
    approach(cur[i].happy, tgt[i].happy, k);
  }
  approach(gazeX, gazeTX, kg);
  approach(gazeY, gazeTY, kg);

  // --- уровень звука / рот ---
  float in = g_level;
  levelSm += (in > levelSm ? 0.6f : 0.25f) * (in - levelSm);
  float mt = 0;
  if (eff == Mood::TALKING && levelSm > 0.04f) mt = 0.15f + levelSm * 0.85f;
  approach(mouthOpen, mt, 1.0f - expf(-dt * 22.0f));

  effOut = eff;
}

void render(uint32_t now, Mood eff) {
  // --- моргание ---
  float blinkF = 1.0f;
  if (eff != Mood::SLEEP) {
    if (!blinking && now >= nextBlink) { blinking = true; blinkStart = now; }
    if (blinking) {
      float t = (now - blinkStart) / 220.0f;
      if (t >= 1.0f) {
        blinking = false;
        if (doubleBlink) { doubleBlink = false; nextBlink = now + 130; }
        else { nextBlink = now + random(2200, 6000); doubleBlink = random(100) < 18; }
      } else {
        blinkF = 1.0f - 0.93f * sinf(t * (float)PI);
      }
    }
  }

  u8g2.clearBuffer();
  drawEye(0, EYE_LX, blinkF);
  drawEye(1, EYE_RX, blinkF);

  switch (eff) {
    case Mood::HAPPY:     drawSmile(); break;
    case Mood::SURPRISED: u8g2.drawCircle(64, 54, 3); break;
    case Mood::TALKING:   if (mouthOpen > 0.02f) drawTalkMouth(mouthOpen); break;
    case Mood::LISTENING: {
      int w = 8 + (int)(levelSm * 70.0f);
      u8g2.drawRBox(64 - w / 2, 58, w, 3, 1);
      break;
    }
    case Mood::THINKING: {
      int n = (now / 350) % 4;
      for (int i = 0; i < n; i++) u8g2.drawDisc(56 + i * 8, 55, 2);
      break;
    }
    case Mood::SLEEP: {
      u8g2.setFont(u8g2_font_6x10_tr);
      for (int i = 0; i < 2; i++) {
        float p = ((now + i * 1500) % 3000) / 3000.0f;
        if (p < 0.9f) u8g2.drawStr(94 + (int)(p * 12), 22 - (int)(p * 16), i ? "Z" : "z");
      }
      break;
    }
    default: break;
  }

  if (!g_online && eff != Mood::SLEEP) drawOfflineIcon();
  u8g2.sendBuffer();
}

void faceTask(void*) {
  Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
  u8g2.begin();
  u8g2.setBusClock(400000);
  u8g2.setContrast(255);

  // старт со «спящих» глаз — при включении лицо просыпается
  for (int i = 0; i < 2; i++) cur[i] = {30, 3, 0, 6, 0, 0, 0};

  uint32_t last = millis();
  nextBlink = last + 2500;
  nextGaze = last + 2000;
  nextIdleExpr = last + random(10000, 20000);

  TickType_t tick = xTaskGetTickCount();
  for (;;) {
    uint32_t now = millis();
    float dt = (now - last) / 1000.0f;
    if (dt > 0.1f) dt = 0.1f;
    last = now;

    Mood eff;
    step(now, dt, eff);
    render(now, eff);
    vTaskDelayUntil(&tick, pdMS_TO_TICKS(33));
  }
}

}  // namespace

namespace Face {

void begin() {
  xTaskCreatePinnedToCore(faceTask, "face", 4096, nullptr, 2, nullptr, 1);
}

void setMood(Mood m) { g_mood = m; }
void setTalkEmotion(Mood m) { g_talk = m; }
void setLevel(float l) { g_level = l < 0 ? 0 : (l > 1 ? 1 : l); }
void setOnline(bool o) { g_online = o; }

}  // namespace Face
