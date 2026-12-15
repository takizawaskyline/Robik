#pragma once
#include <Arduino.h>

// Клиент Python-сервера по WebSocket. Работает в своей задаче (ядро 0):
// держит соединение, стримит звук с микрофона, принимает аудио-ответ прямо в AudioOut.
// Основному циклу события отдаются через очередь.
namespace AIClient {

enum class EventType : uint8_t {
  CONNECTED,
  DISCONNECTED,
  WAKE,          // сервер услышал слово активации (микрофон уже стримит — просто говорите)
  LISTEN_DONE,   // сервер услышал конец фразы, идёт обработка
  NO_SPEECH,     // речи не было
  ACTIONS,       // JSON с командами (подсветка, громкость, эмоция); текст в Event::text
  TTS_START,
  TTS_END,       // flag = end_dialog (пользователь попрощался)
  SERVER_ERROR
};

struct Event {
  EventType type;
  bool flag;
  char text[320];
};

void begin();
bool connected();
bool startListening(bool conversation);
bool startWakeListening();  // режим ожидания: стримим звук, сервер ищет слово активации
bool wakeAvailable();       // сервер сообщил, что слово активации у него включено и работает
bool wakeActive();          // микрофон уже работает в режиме ожидания (или команда на это отправлена)
void stopListening();   // пользователь закончил говорить вручную
void abort();           // прервать обработку/озвучку
void resetContext();    // забыть историю диалога
bool pollEvent(Event& ev);
}
