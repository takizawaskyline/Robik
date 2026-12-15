#include "audio_out.h"
#include "config.h"
#include "settings.h"
#include <driver/i2s.h>
#include <freertos/FreeRTOS.h>
#include <freertos/stream_buffer.h>
#include <math.h>

namespace {
constexpr i2s_port_t PORT = I2S_NUM_1;

StreamBufferHandle_t sb = nullptr;
volatile bool streaming = false;   // поток открыт или ещё доигрывается
volatile bool accepting = false;   // push() принимает данные
volatile bool ended = false;
volatile bool abortFlag = false;
volatile float lvl = 0;
uint32_t overflowCount = 0;

alignas(4) uint8_t inBuf[1024];
int16_t outBuf[(sizeof(inBuf) / 2) * 2];

void i2sWriteAll(const void* data, size_t bytes) {
  size_t written = 0;
  const uint8_t* p = (const uint8_t*)data;
  while (written < bytes) {
    size_t w = 0;
    if (i2s_write(PORT, p + written, bytes - written, &w, portMAX_DELAY) != ESP_OK) {
      Serial.println("[spk] i2s_write error");
      return;
    }
    written += w;
  }
}

void drainBuffer() {
  uint8_t tmp[256];
  while (xStreamBufferReceive(sb, tmp, sizeof(tmp), 0) > 0) {}
}

void audioTask(void*) {
  size_t have = 0;
  bool started = false;

  for (;;) {
    if (abortFlag) {
      drainBuffer();
      i2s_zero_dma_buffer(PORT);
      have = 0;
      started = false;
      ended = false;
      streaming = false;
      lvl = 0;
      abortFlag = false;
      continue;
    }

    if (!streaming) {
      lvl *= 0.8f;
      vTaskDelay(pdMS_TO_TICKS(10));
      continue;
    }

    // предбуферизация — защита от заиканий в начале
    if (!started) {
      if (xStreamBufferBytesAvailable(sb) >= AUDIO_PREBUFFER || ended) started = true;
      else { vTaskDelay(pdMS_TO_TICKS(5)); continue; }
    }

    size_t n = xStreamBufferReceive(sb, inBuf + have, sizeof(inBuf) - have, pdMS_TO_TICKS(20));
    have += n;
    size_t samples = have / 2;

    if (samples == 0) {
      lvl *= 0.7f;
      if (ended && xStreamBufferIsEmpty(sb)) {
        // всё отправлено в DMA — ждём, пока доиграет хвост, и закрываем поток
        vTaskDelay(pdMS_TO_TICKS(140));
        i2s_zero_dma_buffer(PORT);
        have = 0;
        started = false;
        ended = false;
        streaming = false;
        lvl = 0;
      }
      continue;
    }

    const int16_t* in = (const int16_t*)inBuf;
    float vol = Settings::get().volume / 100.0f;
    int32_t gain = (int32_t)(vol * vol * 256.0f);   // квадратичная кривая громкости
    float acc = 0;
    for (size_t i = 0; i < samples; i++) {
      acc += (float)in[i] * (float)in[i];
      int32_t v = ((int32_t)in[i] * gain) >> 8;
      if (v > 32767) v = 32767;
      if (v < -32768) v = -32768;
      outBuf[2 * i] = (int16_t)v;       // L
      outBuf[2 * i + 1] = (int16_t)v;   // R (MAX98357A сам смешивает (L+R)/2)
    }
    float t = sqrtf(acc / samples) / 5000.0f;
    if (t > 1) t = 1;
    lvl += 0.5f * (t - lvl);

    i2sWriteAll(outBuf, samples * 4);

    // нечётный байт переносим в начало
    size_t used = samples * 2;
    if (have > used) inBuf[0] = inBuf[used];
    have -= used;
  }
}

}  // namespace

namespace AudioOut {

bool begin() {
  sb = xStreamBufferCreate(AUDIO_BUF_BYTES, 1);
  if (!sb) {
    Serial.println("[spk] no memory for stream buffer");
    return false;
  }

  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
  cfg.sample_rate = AUDIO_SAMPLE_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
  cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 8;
  cfg.dma_buf_len = 256;
  cfg.use_apll = false;
  cfg.tx_desc_auto_clear = true;   // при отсутствии данных — тишина, а не «зацикленный» звук
  cfg.fixed_mclk = 0;

  if (i2s_driver_install(PORT, &cfg, 0, nullptr) != ESP_OK) {
    Serial.println("[spk] i2s_driver_install failed");
    return false;
  }
  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = PIN_AMP_BCLK;
  pins.ws_io_num = PIN_AMP_LRC;
  pins.data_out_num = PIN_AMP_DIN;
  pins.data_in_num = I2S_PIN_NO_CHANGE;
  if (i2s_set_pin(PORT, &pins) != ESP_OK) {
    Serial.println("[spk] i2s_set_pin failed");
    return false;
  }
  i2s_zero_dma_buffer(PORT);

  xTaskCreatePinnedToCore(audioTask, "audio_out", 4096, nullptr, 4, nullptr, 1);
  return true;
}

void flush() {
  if (!sb) return;
  accepting = false;
  abortFlag = true;
  for (int i = 0; i < 40 && abortFlag; i++) vTaskDelay(pdMS_TO_TICKS(2));
}

void beginStream() {
  if (!sb) return;
  if (streaming || abortFlag) flush();
  ended = false;
  accepting = true;
  streaming = true;
}

size_t push(const uint8_t* data, size_t len) {
  if (!sb || !accepting || !len) return 0;
  size_t sent = xStreamBufferSend(sb, data, len, 0);
  if (sent < len) overflowCount++;
  return sent;
}

size_t pushBlocking(const uint8_t* data, size_t len, uint32_t timeoutMs) {
  if (!sb || !accepting || !len) return 0;
  return xStreamBufferSend(sb, data, len, pdMS_TO_TICKS(timeoutMs));
}

void endStream() {
  if (!accepting) return;   // поток уже прерван
  accepting = false;
  ended = true;
}

bool isBusy() { return streaming; }
float level() { return lvl; }

void chime(Chime c) {
  if (!sb) return;
  struct Note { float hz; int ms; };
  Note ready[] = {{660, 90}, {880, 130}};
  Note err[] = {{440, 130}, {294, 200}};
  Note* notes = (c == Chime::READY) ? ready : err;

  beginStream();
  int16_t tmp[256];
  for (int k = 0; k < 2; k++) {
    int total = notes[k].ms * (AUDIO_SAMPLE_RATE / 1000);
    int done = 0;
    while (done < total) {
      int n = min(256, total - done);
      for (int i = 0; i < n; i++) {
        int pos = done + i;
        float env = 1.0f;
        int fade = 80;   // ~5 мс — без щелчков
        if (pos < fade) env = pos / (float)fade;
        if (total - pos < fade) env = (total - pos) / (float)fade;
        tmp[i] = (int16_t)(9000.0f * env * sinf(2.0f * (float)PI * notes[k].hz * pos / AUDIO_SAMPLE_RATE));
      }
      push((const uint8_t*)tmp, n * 2);
      done += n;
    }
  }
  endStream();
}

}  // namespace AudioOut
