"""Слово активации («Робик») — как «Привет, Siri».

Работает на сервере: ESP32 в режиме ожидания стримит звук с микрофона, а здесь лёгкий офлайн-распознаватель
Vosk слушает только заданные слова (грамматика из 1–2 слов — это очень дёшево по процессору).
Звук наружу (в интернет) не уходит; в Gemini попадает только текст ПОСЛЕ активации.
"""
import difflib
import json
import logging
import re
from pathlib import Path

import numpy as np

import config

log = logging.getLogger("wake")

_model = None
_ready = False
_vocab_words: list[str] = []      # слова активации, которые есть в словаре модели

MIN_BYTES = 3200                  # кормим распознаватель кусками по 100 мс


def _ascii_model_path(path) -> str:
    """Vosk (C++) на Windows не открывает папки с кириллицей в пути (например «D:\\Загрузки\\...»).
    Берём короткое (8.3) имя пути, а если не вышло — копируем модель в папку с латинским путём."""
    import os
    import shutil
    import sys

    p = str(path)
    if p.isascii():
        return p
    if sys.platform == "win32":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.kernel32.GetShortPathNameW(p, buf, 1024) and buf.value.isascii():
                log.info("Путь к модели содержит не-ASCII символы, использую короткое имя: %s", buf.value)
                return buf.value
        except Exception:
            pass
    for base in (os.environ.get("ProgramData"), os.environ.get("PUBLIC"), "C:\\" if sys.platform == "win32" else "/tmp"):
        if not base or not str(base).isascii():
            continue
        dst = Path(base) / "smart-speaker-vosk" / Path(p).name
        try:
            if not dst.is_dir():
                log.info("Копирую модель в %s (в исходном пути есть не-ASCII символы)...", dst)
                shutil.copytree(p, dst)
            return str(dst)
        except Exception as e:
            log.warning("Не удалось скопировать модель в %s: %s", dst, e)
    raise RuntimeError("Путь к модели содержит кириллицу. Переместите папку модели в путь без неё и задайте VOSK_MODEL_PATH в .env")


def init() -> bool:
    """Загрузить модель (вызывать при старте, в потоке). Возвращает True, если активация доступна."""
    global _model, _ready, _vocab_words
    if not config.WAKE_ENABLED:
        log.info("Слово активации выключено (WAKE_ENABLED=0)")
        return False
    if config.MOCK_AI:
        log.info("MOCK_AI: вместо слова активации срабатывает любой громкий звук (для проверки протокола)")
        _ready = True
        return True
    try:
        from vosk import Model, SetLogLevel
        SetLogLevel(-1)
        path = config.VOSK_MODEL_PATH
        if not path.is_dir():
            raise FileNotFoundError(
                f"Нет модели Vosk: {path}\nСкачайте: python tools/download_vosk_model.py")
        log.info("Загрузка Vosk: %s", path)
        _model = Model(_ascii_model_path(path))
        _vocab_words = []
        for w in config.WAKE_WORDS:
            try:
                known = _model.vosk_model_find_word(w) >= 0
            except Exception:
                known = True      # старая версия vosk без проверки — пробуем как есть
            log.info("Слово активации %r: %s", w, "есть в словаре" if known else "НЕТ в словаре модели")
            if known:
                _vocab_words.append(w)
        if not _vocab_words:
            log.warning("Ни одного слова активации нет в словаре модели — включён нечёткий режим "
                        "(менее точный). Лучше выберите другое слово в WAKE_WORDS.")
        _ready = True
    except Exception as e:
        log.error("Слово активации недоступно, работает только кнопка: %s", e)
        _ready = False
    return _ready


def available() -> bool:
    return _ready


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower().replace("ё", "е"))


def _similar(token: str, words) -> bool:
    for w in words:
        w = _norm(w)
        if token == w or difflib.SequenceMatcher(None, token, w).ratio() >= config.WAKE_FUZZY:
            return True
    return False


def strip_wake(text: str) -> str:
    """Убрать «Робик,» из начала распознанной фразы (Whisper слышит его в pre-roll)."""
    words = text.split()
    for i, w in enumerate(words[:4]):
        if _similar(_norm(w), config.WAKE_WORDS):
            return " ".join(words[i + 1:]).lstrip(" ,.!?-—:;")
    return text


class VoskWakeDetector:
    def __init__(self):
        from vosk import KaldiRecognizer
        self._fuzzy = not _vocab_words
        if self._fuzzy:
            self._rec = KaldiRecognizer(_model, config.SAMPLE_RATE)
        else:
            grammar = json.dumps(_vocab_words + ["[unk]"], ensure_ascii=False)
            self._rec = KaldiRecognizer(_model, config.SAMPLE_RATE, grammar)
        self._buf = bytearray()

    def reset(self):
        self._rec.Reset()
        self._buf.clear()

    def _match(self, text: str) -> bool:
        for tok in text.split():
            if tok == "[unk]":
                continue
            t = _norm(tok)
            if self._fuzzy:
                if _similar(t, config.WAKE_WORDS):
                    return True
            elif t in _vocab_words:
                return True
        return False

    def feed(self, pcm: bytes) -> bool:
        self._buf += pcm
        if len(self._buf) < MIN_BYTES:
            return False
        data = bytes(self._buf)
        self._buf.clear()
        if self._rec.AcceptWaveform(data):
            text = json.loads(self._rec.Result()).get("text", "")
        else:
            text = json.loads(self._rec.PartialResult()).get("partial", "")   # частичный результат — быстрее всего
        if text and self._match(text):
            self._rec.Reset()
            return True
        return False


class MockWakeDetector:
    """Для MOCK_AI: срабатывает на ~300 мс громкого звука (вместо настоящего слова)."""

    def __init__(self):
        self._run = 0.0

    def reset(self):
        self._run = 0.0

    def feed(self, pcm: bytes) -> bool:
        a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
        if a.size == 0:
            return False
        rms = float(np.sqrt(np.mean(a * a)))
        dt = a.size / config.SAMPLE_RATE
        # короткие провалы громкости внутри речи не сбрасывают счётчик — он просто убывает
        self._run = self._run + dt if rms > 600 else max(0.0, self._run - dt)
        return self._run >= 0.3


def create():
    return MockWakeDetector() if config.MOCK_AI else VoskWakeDetector()
