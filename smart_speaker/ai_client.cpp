#include "ai_client.h"
#include "config.h"
#include "audio_in.h"
#include "audio_out.h"
#include "wifi_manager.h"
#include <WebSocketsClient.h>
#include <ArduinoJson.h>

namespace {

enum : uint8_t { CMD_START, CMD_STOP, CMD_ABORT, CMD_RESET, CMD_WAKE };
struct Cmd { uint8_t type; bool flag; };

WebSocketsClient ws;
QueueHandle_t evQ = nullptr;
QueueHandle_t cmdQ = nullptr;
volatile bool wsConnected = false;
volatile bool streaming = false;   // идёт передача звука с микрофона
volatile bool serverWake = false;  // сервер сообщил: слово активации доступно
volatile bool wakeArmed = false;   // микрофон стримит в режиме ожидания слова (сбрасывается при остановке микрофона)
bool begun = false;

// звук копим до 100 мс и отправляем одним пакетом (всё это делается только в задаче aiTask)
int16_t sendBuf[WS_SEND_SAMPLES + MIC_CHUNK_SAMPLES];
size_t sendN = 0;

void flushSend() {
  if (sendN) {
    ws.sendBIN((uint8_t*)sendBuf, sendN * sizeof(int16_t));
    sendN = 0;
  }
}

void post(AIClient::EventType t, bool flag = false, const char* text = nullptr, size_t len = 0) {
  AIClient::Event ev = {};
  ev.type = t;
  ev.flag = flag;
  if (text) {
    size_t n = len < sizeof(ev.text) - 1 ? len : sizeof(ev.text) - 1;
    memcpy(ev.text, text, n);
    ev.text[n] = 0;
  }
  xQueueSend(evQ, &ev, 0);
}

void stopMic() {
  wakeArmed = false;
  sendN = 0;
  if (streaming) {
    streaming = false;
    AudioIn::stop();
  }
}

void handleText(uint8_t* p, size_t len) {
  JsonDocument doc;
  if (deserializeJson(doc, (const char*)p, len)) {
    post(AIClient::EventType::SERVER_ERROR, false, "bad json from server");
    return;
  }
  const char* type = doc["type"] | "";

  if (!strcmp(type, "hello")) {
    serverWake = doc["wake"] | false;
    Serial.printf("[ws] hello, wake=%d\n", (int)serverWake);
  } else if (!strcmp(type, "wake")) {
    // микрофон НЕ останавливаем: фраза после «Робик» уже летит на сервер.
    // wakeArmed тоже оставляем true до остановки микрофона — иначе основной цикл успеет заново «взвести» ожидание
    // и сервер сбросит накопленный звук.
    post(AIClient::EventType::WAKE);
  } else if (!strcmp(type, "listening_done")) {
    stopMic();
    post(AIClient::EventType::LISTEN_DONE);
  } else if (!strcmp(type, "no_speech")) {
    stopMic();
    post(AIClient::EventType::NO_SPEECH);
  } else if (!strcmp(type, "actions")) {
    post(AIClient::EventType::ACTIONS, false, (const char*)p, len);
  } else if (!strcmp(type, "tts_start")) {
    AudioOut::beginStream();
    post(AIClient::EventType::TTS_START);
  } else if (!strcmp(type, "tts_end")) {
    AudioOut::endStream();
    post(AIClient::EventType::TTS_END, doc["end_dialog"] | false);
  } else if (!strcmp(type, "error")) {
    const char* msg = doc["msg"] | "server error";
    post(AIClient::EventType::SERVER_ERROR, false, msg, strlen(msg));
  }
}

void onWsEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      wsConnected = true;
      Serial.println("[ws] connected");
      post(AIClient::EventType::CONNECTED);
      break;
    case WStype_DISCONNECTED:
      if (wsConnected) {
        Serial.println("[ws] disconnected");
        wsConnected = false;
        serverWake = false;
        stopMic();
        AudioOut::flush();
        post(AIClient::EventType::DISCONNECTED);
      }
      break;
    case WStype_TEXT:
      handleText(payload, length);
      break;
    case WStype_BIN:
      AudioOut::push(payload, length);
      break;
    default:
      break;
  }
}

void processCommands() {
  Cmd c;
  while (xQueueReceive(cmdQ, &c, 0) == pdTRUE) {
    switch (c.type) {
      case CMD_START: {
        AudioOut::flush();
        char msg[64];
        snprintf(msg, sizeof(msg), "{\"type\":\"start\",\"conv\":%s}", c.flag ? "true" : "false");
        ws.sendTXT(msg);
        wakeArmed = false;
        sendN = 0;
        AudioIn::start();
        streaming = true;
        break;
      }
      case CMD_WAKE:
        if (!serverWake) { wakeArmed = false; break; }
        ws.sendTXT("{\"type\":\"wake_listen\"}");
        sendN = 0;
        AudioIn::start();
        streaming = true;
        break;
      case CMD_STOP:
        flushSend();
        stopMic();
        ws.sendTXT("{\"type\":\"end\"}");
        break;
      case CMD_ABORT:
        stopMic();
        AudioOut::flush();
        ws.sendTXT("{\"type\":\"abort\"}");
        break;
      case CMD_RESET:
        ws.sendTXT("{\"type\":\"reset\"}");
        break;
    }
  }
}

void aiTask(void*) {
  int16_t buf[MIC_CHUNK_SAMPLES];

  for (;;) {
    if (WifiManager::connected()) {
      if (!begun) {
        ws.begin(SERVER_HOST, SERVER_PORT, "/ws?device=" DEVICE_NAME "&token=" DEVICE_TOKEN);
        ws.onEvent(onWsEvent);
        ws.setReconnectInterval(3000);
        ws.enableHeartbeat(15000, 3000, 2);   // обнаружение «молчащего» сервера
        begun = true;
      }
      ws.loop();
      processCommands();

      if (streaming && wsConnected) {
        size_t n = AudioIn::read(buf, MIC_CHUNK_SAMPLES);
        if (n) {
          memcpy(sendBuf + sendN, buf, n * sizeof(int16_t));
          sendN += n;
          if (sendN >= WS_SEND_SAMPLES) flushSend();
        }
      }
    } else {
      if (begun) {   // потеряли Wi-Fi
        ws.disconnect();
        begun = false;
        if (wsConnected) {
          wsConnected = false;
          serverWake = false;
          stopMic();
          AudioOut::flush();
          post(AIClient::EventType::DISCONNECTED);
        }
      }
      // команды без связи сбрасываем
      Cmd c;
      while (xQueueReceive(cmdQ, &c, 0) == pdTRUE) {}
    }
    vTaskDelay(pdMS_TO_TICKS(streaming ? 2 : 5));
  }
}

bool sendCmd(uint8_t type, bool flag = false) {
  Cmd c = {type, flag};
  return xQueueSend(cmdQ, &c, 0) == pdTRUE;
}

}  // namespace

namespace AIClient {

void begin() {
  evQ = xQueueCreate(8, sizeof(Event));
  cmdQ = xQueueCreate(8, sizeof(Cmd));
  xTaskCreatePinnedToCore(aiTask, "ai", 8192, nullptr, 3, nullptr, 0);
}

bool connected() { return wsConnected; }

bool startWakeListening() {
  if (!wsConnected || !serverWake) return false;
  wakeArmed = true;                 // сразу, чтобы основной цикл не отправил команду повторно
  if (!sendCmd(CMD_WAKE)) { wakeArmed = false; return false; }
  return true;
}

bool wakeAvailable() { return serverWake; }
bool wakeActive() { return wakeArmed; }

bool startListening(bool conversation) {
  if (!wsConnected) return false;
  return sendCmd(CMD_START, conversation);
}

void stopListening() { sendCmd(CMD_STOP); }
void abort() { sendCmd(CMD_ABORT); }
void resetContext() { sendCmd(CMD_RESET); }

bool pollEvent(Event& ev) {
  return xQueueReceive(evQ, &ev, 0) == pdTRUE;
}

}  // namespace AIClient
