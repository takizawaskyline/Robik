
#include "audio_in.h"
#include "config.h"
#include <driver/i2s.h>
#include <math.h>

namespace {
constexpr i2s_port_t PORT = I2S_NUM_0;

bool ok = false;
float lvl = 0;
float hpX = 0;
float hpY = 0;
uint32_t discard = 0;

int32_t raw[MIC_CHUNK_SAMPLES * 2];
}

namespace AudioIn {

bool begin() {
  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  cfg.sample_rate = AUDIO_SAMPLE_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  cfg.channel_format = I2S_CHANNEL_FMT_RIGHT_LEFT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 8;
  cfg.dma_buf_len = 256;
  cfg.use_apll = false;
  cfg.tx_desc_auto_clear = false;
  cfg.fixed_mclk = 0;

  if (i2s_driver_install(PORT, &cfg, 0, nullptr) != ESP_OK) {
    Serial.println("[mic] i2s_driver_install failed");
    return false;
  }

  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = PIN_MIC_SCK;
  pins.ws_io_num = PIN_MIC_WS;
  pins.data_out_num = I2S_PIN_NO_CHANGE;
  pins.data_in_num = PIN_MIC_SD;

  if (i2s_set_pin(PORT, &pins) != ESP_OK) {
    Serial.println("[mic] i2s_set_pin failed");
    return false;
  }

  i2s_stop(PORT);
  ok = true;

  return true;
}

void start() {
  if (!ok) return;

  i2s_stop(PORT);
  i2s_zero_dma_buffer(PORT);
  i2s_start(PORT);

  hpX = 0;
  hpY = 0;
  lvl = 0;
  discard = AUDIO_SAMPLE_RATE / 5;
}

void stop() {
  if (!ok) return;

  i2s_stop(PORT);
  lvl = 0;
}

size_t read(int16_t* dst, size_t maxSamples) {
  if (!ok || !dst || maxSamples == 0) return 0;

  size_t want = maxSamples < MIC_CHUNK_SAMPLES
                    ? maxSamples
                    : MIC_CHUNK_SAMPLES;

  size_t bytes = 0;

  esp_err_t err = i2s_read(
      PORT,
      raw,
      want * 2 * sizeof(int32_t),
      &bytes,
      pdMS_TO_TICKS(50)
  );

  static uint32_t debugCount = 0;

  if (debugCount < 20) {
    Serial.printf(
        "[MIC I2S] error=%s, bytes=%u\n",
        esp_err_to_name(err),
        (unsigned)bytes
    );
  }

  if (err != ESP_OK) return 0;

  size_t frames = bytes / (2 * sizeof(int32_t));

  if (frames == 0) {
    debugCount++;
    return 0;
  }

  if (debugCount < 20) {
    Serial.print("[MIC RAW] ");

    size_t count = frames < 4 ? frames : 4;

    for (size_t i = 0; i < count; i++) {
      Serial.printf(
          "%08lX %08lX ",
          (uint32_t)raw[i * 2],
          (uint32_t)raw[i * 2 + 1]
      );
    }

    Serial.println();
    debugCount++;
  }

  size_t skip = discard < frames ? discard : frames;
  discard -= skip;

  float acc = 0;
  size_t outCount = frames - skip;

  for (size_t i = 0; i < outCount; i++) {
    float x = (float)(raw[(i + skip) * 2] >> MIC_SHIFT);

    float y = x - hpX + 0.995f * hpY;

    hpX = x;
    hpY = y;

    int32_t o = (int32_t)y;

    if (o > 32767) o = 32767;
    if (o < -32768) o = -32768;

    dst[i] = (int16_t)o;

    acc += (float)o * (float)o;
  }

  if (outCount > 0) {
    float rms = sqrtf(acc / outCount);
    float t = rms / 6000.0f;

    if (t > 1) t = 1;

    lvl += 0.3f * (t - lvl);
  }

  return outCount;
}

float level() {
  return lvl;
}

}
