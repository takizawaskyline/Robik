"""Распознавание речи: локальный faster-whisper (бесплатно, хороший русский)."""
import asyncio
import logging

import config

log = logging.getLogger("stt")

# Типичные «галлюцинации» Whisper на тишине/шуме
_JUNK = ("продолжение следует", "субтитры", "спасибо за просмотр", "подписывайтесь", "редактор субтитров")


class SpeechToText:
    def __init__(self):
        self._model = None

    def _load(self):
        from faster_whisper import WhisperModel
        log.info("Загрузка Whisper '%s' (%s, %s)...", config.WHISPER_MODEL, config.WHISPER_DEVICE, config.WHISPER_COMPUTE)
        kwargs = {"cpu_threads": config.WHISPER_THREADS} if config.WHISPER_THREADS > 0 else {}
        self._model = WhisperModel(config.WHISPER_MODEL, device=config.WHISPER_DEVICE,
                                   compute_type=config.WHISPER_COMPUTE, **kwargs)

    def warmup(self):
        """Загрузка модели + один пробный прогон: первый реальный запрос иначе тратит лишние секунды."""
        if config.MOCK_AI:
            return
        if self._model is None:
            self._load()
        import numpy as np
        segs, _ = self._model.transcribe(np.zeros(config.SAMPLE_RATE, dtype=np.float32), language="ru",
                                         beam_size=1, vad_filter=False, without_timestamps=True)
        list(segs)

    def _run(self, audio: bytes) -> str:
        if config.MOCK_AI:
            return config.MOCK_TEXT
        import numpy as np
        if self._model is None:
            self._load()
        x = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        if x.size == 0:
            return ""
        peak = float(np.max(np.abs(x)))
        if 0 < peak < 0.3:                      # тихий микрофон — подтягиваем уровень
            x = x * min(0.6 / peak, 8.0)
        # temperature=0.0 — без повторных «попыток с шумом» (они молча удваивают время распознавания)
        segments, _ = self._model.transcribe(
            x, language="ru", vad_filter=True, beam_size=1, best_of=1, temperature=0.0,
            without_timestamps=True, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segments).strip()
        if any(j in text.lower() for j in _JUNK) and len(text) < 60:
            return ""
        return text

    async def transcribe(self, audio: bytes) -> str:
        return await asyncio.to_thread(self._run, audio)
