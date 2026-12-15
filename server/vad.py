"""Простой энергетический детектор конца фразы (endpointing) для потока PCM16 16 кГц."""
import numpy as np

import config

FRAME = 320  # 20 мс при 16 кГц


class EndpointDetector:
    def __init__(self, noise: float | None = None):
        """noise — уже известный уровень шума (после слова-активации), чтобы не оценивать его заново."""
        self._rest = b""
        self._frames = 0
        self._noise = max(noise, 1.0) if noise else None
        self._init_rms = []
        self._speech = False
        self._voiced_run = 0
        self._silence = 0
        self.speech_started_at = None

    @property
    def elapsed(self) -> float:
        return self._frames * FRAME / config.SAMPLE_RATE

    def feed(self, pcm: bytes):
        """Возвращает 'end' (фраза закончилась), 'no_speech' (так и не заговорили) или None."""
        data = self._rest + pcm
        n_frames = len(data) // (FRAME * 2)
        self._rest = data[n_frames * FRAME * 2:]
        if n_frames == 0:
            return None

        arr = np.frombuffer(data[: n_frames * FRAME * 2], dtype=np.int16).astype(np.float32)
        arr = arr.reshape(n_frames, FRAME)
        rms = np.sqrt(np.mean(arr * arr, axis=1))

        end_frames = int(config.VAD_END_SILENCE * 1000 / 20)
        for r in rms:
            self._frames += 1

            # оценка шумового пола по первым 200 мс
            if self._noise is None:
                self._init_rms.append(float(r))
                if len(self._init_rms) >= 10:
                    self._noise = float(np.mean(self._init_rms))
                continue

            thr = max(config.VAD_MIN_THRESHOLD, self._noise * 3.0)
            voiced = r > thr

            if voiced:
                self._voiced_run += 1
                self._silence = 0
                if not self._speech and self._voiced_run >= 4:   # >= 80 мс подряд — это речь, а не щелчок
                    self._speech = True
                    self.speech_started_at = self.elapsed
            else:
                self._voiced_run = 0
                if self._speech:
                    self._silence += 1
                else:
                    self._noise = 0.95 * self._noise + 0.05 * float(r)

            if self._speech and self._silence >= end_frames:
                return "end"
            if not self._speech and self.elapsed > config.VAD_START_TIMEOUT:
                return "no_speech"
            if self.elapsed > config.VAD_MAX_UTTERANCE:
                return "end" if self._speech else "no_speech"
        return None
