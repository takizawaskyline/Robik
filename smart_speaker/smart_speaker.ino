// Умная колонка с ИИ-ассистентом, OLED-лицом и RGB-подсветкой (ESP32 DevKit)
// Main Controller: конечный автомат диалога + кнопка + связка модулей.

#include <Arduino.h>
#include "config.h"
#include "types.h"
#include "settings.h"
#include "wifi_manager.h"
#include "face.h"
#include "lighting.h"
#include "audio_in.h"
#include "audio_out.h"
#include "ai_client.h"
#include "voice_commands.h"

#if defined(TEST_FACE) || defined(TEST_LED) || defined(TEST_AUDIO)
#define TEST_BUILD 1
#endif

#ifdef TEST_BUILD
// ====================================================================
//                       ТЕСТОВЫЕ СБОРКИ ЖЕЛЕЗА
// ====================================================================

void setup() {
  Serial.begin(115200);
  delay(300);
  Settings::begin();
#ifdef TEST_FACE
  Serial.println("TEST_FACE: циклический показ всех выражений лица");
  Face::begin();
  Face::setOnline(true);
#endif
#ifdef TEST_LED
  Serial.println("TEST_LED: циклический показ всех эффектов подсветки");
  Lighting::begin();
#endif
#ifdef TEST_AUDIO
  Serial.println("TEST_AUDIO: сигнал -> запись 3 с -> воспроизведение");
  Serial.printf("AudioOut: %s\n",
              AudioOut::begin() ? "OK" : "ERROR");

Serial.printf("AudioIn: %s\n",
              AudioIn::begin() ? "OK" : "ERROR");
#endif
}

void loop() {
#ifdef TEST_FACE
  static const Mood moods[] = {Mood::CALM, Mood::HAPPY, Mood::SURPRISED, Mood::THINKING,
                               Mood::LISTENING, Mood::TALKING, Mood::SLEEP, Mood::OFFLINE};
  static const char* names[] = {"calm", "happy", "surprised", "thinking", "listening", "talking", "sleep", "offline"};
  static uint32_t t = 0;
  static int i = -1;
  if (i < 0 || millis() - t > (moods[i] == Mood::CALM ? 12000 : 4000)) {
    t = millis();
    i = (i + 1) % 8;
    Face::setMood(moods[i]);
    Face::setOnline(moods[i] != Mood::OFFLINE);
    Face::setTalkEmotion(i % 2 ? Mood::HAPPY : Mood::CALM);
    Serial.printf("mood: %s\n", names[i]);
  }
  Face::setLevel(0.5f + 0.5f * sinf(millis() / 110.0f) * sinf(millis() / 370.0f));
  delay(20);
#endif

#ifdef TEST_LED
  static uint32_t t = 0;
  static int i = -1;
  if (i < 0 || millis() - t > 7000) {
    t = millis();
    i = (i + 1) % (int)LightEffect::COUNT;
    Lighting::setEffect((LightEffect)i);
    Serial.printf("effect: %s\n", Lighting::effectName((LightEffect)i));
  }
  delay(50);
#endif

#ifdef TEST_AUDIO
  constexpr size_t REC_SAMPLES = AUDIO_SAMPLE_RATE * 3;
  static int16_t* rec = nullptr;
  if (!rec) rec = (int16_t*)malloc(REC_SAMPLES * sizeof(int16_t));
  if (!rec) { Serial.println("нет памяти"); delay(1000); return; }

  Serial.println("Сигнал...");
  AudioOut::chime(AudioOut::Chime::READY);
  while (AudioOut::isBusy()) delay(10);
  delay(300);

  Serial.println("Запись 3 с — говорите!");
  AudioIn::start();
  size_t n = 0;
  uint32_t t0 = millis();
  while (n < REC_SAMPLES && millis() - t0 < 5000) {
    n += AudioIn::read(rec + n, min((size_t)MIC_CHUNK_SAMPLES, REC_SAMPLES - n));
    delay(2);
  }
  AudioIn::stop();

  int peak = 0;
  double acc = 0;
  for (size_t i = 0; i < n; i++) {
    int a = abs((int)rec[i]);
    if (a > peak) peak = a;
    acc += (double)rec[i] * rec[i];
  }
  Serial.printf("записано %u отсчётов, peak=%d, rms=%.0f (тишина ~50..300, речь ~1000..8000)\n",
                (unsigned)n, peak, n ? sqrt(acc / n) : 0.0);

  Serial.println("Воспроизведение...");
  AudioOut::beginStream();
  size_t off = 0;
  while (off < n) {
    size_t c = min((size_t)512, n - off);
    AudioOut::pushBlocking((const uint8_t*)(rec + off), c * 2, 1000);
    off += c;
  }
  AudioOut::endStream();
  while (AudioOut::isBusy()) delay(10);
  delay(1500);
#endif
}

#else
// ====================================================================
//                            БОЕВАЯ ПРОШИВКА
// ====================================================================

static State state = State::CONNECTING;
static uint32_t stateSince = 0;
static uint32_t lastActivity = 0;
static bool online = false;
static bool ttsEnded = false;
static bool endDialog = false;

// --- кнопка ---
static bool btnDown = false, btnLongFired = false;
static uint32_t btnT = 0;

static const char* stateName(State s) {
  switch (s) {
    case State::CONNECTING: return "CONNECTING";
    case State::IDLE: return "IDLE";
    case State::LISTENING: return "LISTENING";
    case State::THINKING: return "THINKING";
    case State::SPEAKING: return "SPEAKING";
    case State::SLEEPING: return "SLEEPING";
    case State::FAULT: return "FAULT";
  }
  return "?";
}

static void applyFace() {
  switch (state) {
    case State::CONNECTING: Face::setMood(Mood::OFFLINE); break;
    case State::IDLE:       Face::setMood(online ? Mood::CALM : Mood::OFFLINE); break;
    case State::LISTENING:  Face::setMood(Mood::LISTENING); break;
    case State::THINKING:   Face::setMood(Mood::THINKING); break;
    case State::SPEAKING:   Face::setMood(Mood::TALKING); break;
    case State::SLEEPING:   Face::setMood(Mood::SLEEP); break;
    case State::FAULT:      Face::setMood(Mood::SURPRISED); break;
  }
}

static void setState(State s) {
  if (s != state) Serial.printf("[main] %s -> %s\n", stateName(state), stateName(s));
  state = s;
  stateSince = millis();
  lastActivity = stateSince;
  applyFace();
}

static void backToIdle() { setState(online ? State::IDLE : State::CONNECTING); }

static void fault(const char* why) {
  Serial.printf("[main] fault: %s\n", why);
  AudioOut::chime(AudioOut::Chime::ERROR);
  setState(State::FAULT);
}

static void startListening() {
  if (!AIClient::connected()) { fault("нет связи с сервером"); return; }
  AIClient::startListening(Settings::get().conversation);
  Face::setTalkEmotion(Mood::CALM);
  ttsEnded = false;
  setState(State::LISTENING);
}

static void onShortPress() {
  switch (state) {
    case State::CONNECTING:
    case State::IDLE:
    case State::SLEEPING:
      startListening();
      break;
    case State::LISTENING:        // закончить фразу вручную
      AIClient::stopListening();
      setState(State::THINKING);
      break;
    case State::THINKING:         // отмена
      AIClient::abort();
      backToIdle();
      break;
    case State::SPEAKING:         // перебить и сказать новое
      startListening();
      break;
    case State::FAULT:
      backToIdle();
      break;
  }
}

static void onLongPress() {
  Lighting::nextEffect();
  Serial.printf("[main] эффект: %s\n", Lighting::effectName((LightEffect)Settings::get().effect));
}

static void pollButton() {
  bool down = digitalRead(PIN_BUTTON) == LOW;
  uint32_t now = millis();
  if (down && !btnDown) {
    btnDown = true; btnT = now; btnLongFired = false;
  } else if (down && btnDown && !btnLongFired && now - btnT > BUTTON_LONG_MS) {
    btnLongFired = true;
    onLongPress();
  } else if (!down && btnDown) {
    btnDown = false;
    if (!btnLongFired && now - btnT > 40) onShortPress();
  }
}

static void handleEvent(const AIClient::Event& ev) {
  using ET = AIClient::EventType;
  switch (ev.type) {
    case ET::CONNECTED:
      online = true;
      Face::setOnline(true);
      if (state == State::CONNECTING) {
        AudioOut::chime(AudioOut::Chime::READY);
        setState(State::IDLE);
      }
      break;

    case ET::DISCONNECTED:
      online = false;
      Face::setOnline(false);
      if (state == State::LISTENING || state == State::THINKING || state == State::SPEAKING) {
        AudioOut::flush();
        setState(State::CONNECTING);
      } else if (state == State::IDLE) {
        setState(State::CONNECTING);
      }
      break;

    case ET::WAKE:
      if (state == State::IDLE || state == State::SLEEPING) {
        Serial.println("[main] слово активации");
        Face::setTalkEmotion(Mood::CALM);
        ttsEnded = false;
        setState(State::LISTENING);      // микрофон уже стримит, startListening() не нужен
      }
      break;

    case ET::LISTEN_DONE:
      if (state == State::LISTENING) setState(State::THINKING);
      break;

    case ET::NO_SPEECH:
      if (state == State::LISTENING || state == State::THINKING) backToIdle();
      break;

    case ET::ACTIONS: {
      Mood em = Mood::CALM;
      bool has = false;
      VoiceCommands::apply(ev.text, em, has);
      if (has) Face::setTalkEmotion(em);
      break;
    }

    case ET::TTS_START:
      if (state == State::THINKING || state == State::LISTENING) setState(State::SPEAKING);
      ttsEnded = false;
      break;

    case ET::TTS_END:
      ttsEnded = true;
      endDialog = ev.flag;
      if (state == State::THINKING) setState(State::SPEAKING);
      break;

    case ET::SERVER_ERROR:
      Serial.printf("[main] server error: %s\n", ev.text);
      fault("ошибка сервера");
      break;
  }
}

static void watchdogs() {
  uint32_t now = millis();

  if (state == State::LISTENING && now - stateSince > LISTEN_MAX_MS) {
    AIClient::stopListening();
    setState(State::THINKING);
  }
  if (state == State::THINKING && now - stateSince > THINK_TIMEOUT_MS) {
    AIClient::abort();
    fault("таймаут ответа");
  }
  if (state == State::SPEAKING && now - stateSince > SPEAK_TIMEOUT_MS) {
    AIClient::abort();
    backToIdle();
  }
  if (state == State::FAULT && now - stateSince > 1500) backToIdle();
  if (state == State::IDLE && now - lastActivity > SLEEP_AFTER_MS) setState(State::SLEEPING);

  // память
  static uint32_t lastHeap = 0;
  if (now - lastHeap > 5000) {
    lastHeap = now;
    uint32_t freeHeap = ESP.getFreeHeap();
    if (freeHeap < LOW_HEAP_WARN) Serial.printf("[main] мало памяти: %u\n", freeHeap);
    if (freeHeap < LOW_HEAP_RESTART) {
      Serial.println("[main] критически мало памяти — перезагрузка");
      Settings::saveNow();
      delay(100);
      ESP.restart();
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\n=== Smart speaker boot ===");
  pinMode(PIN_BUTTON, INPUT_PULLUP);

  Settings::begin();          // настройки из NVS (после перезагрузки всё восстанавливается)
  Face::begin();              // лицо и подсветка стартуют сразу, не дожидаясь сети
  Lighting::begin();
  AudioOut::begin();
  AudioIn::begin();
  WifiManager::begin();
  AIClient::begin();

  stateSince = lastActivity = millis();
  applyFace();
}

void loop() {
  Settings::loop();
  WifiManager::loop();
  pollButton();

  AIClient::Event ev;
  while (AIClient::pollEvent(ev)) handleEvent(ev);

  // уровень звука для лица
  if (state == State::LISTENING) Face::setLevel(AudioIn::level());
  else if (state == State::SPEAKING) Face::setLevel(AudioOut::level());
  else Face::setLevel(0);

  // озвучка закончилась -> продолжить диалог или уйти в ожидание
  if (state == State::SPEAKING && ttsEnded && !AudioOut::isBusy()) {
    ttsEnded = false;
    if (Settings::get().conversation && !endDialog && AIClient::connected()) startListening();
    else backToIdle();
  }

  // ожидание слова активации: в покое держим микрофон включённым (звук уходит на сервер в ЛВС)
  if (WAKE_WORD_ENABLED && (state == State::IDLE || state == State::SLEEPING) &&
      AIClient::wakeAvailable() && !AIClient::wakeActive() &&
      !AudioOut::isBusy() && millis() - stateSince > WAKE_REARM_MS) {
    AIClient::startWakeListening();
  }

  watchdogs();
  delay(5);
}

#endif  // TEST_BUILD
