"""Офлайн-озвучка через Piper — быстро (первый звук за доли секунды) и не зависит от интернета.

Включается сама, если скачан голос (python tools/download_piper_voice.py).
Настройки (необязательно, в .env):
  TTS_ENGINE=auto|piper|edge     auto = Piper, если есть голос, иначе Edge TTS
  PIPER_MODEL=путь\\к\\голосу.onnx
  PIPER_SPEED=1.0                > 1 медленнее, < 1 быстрее (например 0.9)
"""
import asyncio
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger("piper")

ENGINE = os.getenv("TTS_ENGINE", "auto").strip().lower()
MODEL = Path(os.getenv("PIPER_MODEL") or Path(__file__).parent / "models" / "piper" / "ru_RU-irina-medium.onnx")
SPEED = float(os.getenv("PIPER_SPEED", "1.0"))

_voice = None
_syn_cfg = None
_lock = threading.Lock()
_failed = False


def available() -> bool:
    return ENGINE != "edge" and not _failed and MODEL.is_file()


def _load():
    global _voice, _syn_cfg, _failed
    with _lock:
        if _voice is not None:
            return _voice
        try:
            try:
                from piper_tts import PiperVoice, SynthesisConfig
            except ImportError:                      # старое имя пакета
                from piper import PiperVoice, SynthesisConfig
            _voice = PiperVoice.load(str(MODEL))
            _syn_cfg = SynthesisConfig(length_scale=SPEED)
            for _ in _voice.synthesize("привет", syn_config=_syn_cfg):   # прогрев
                pass
            log.info("Piper готов: %s (%d Гц)", MODEL.name, _voice.config.sample_rate)
        except Exception:
            _failed = True
            log.exception("Piper не загрузился — используется Edge TTS. Нужен piper-tts>=1.3 (pip install -U piper-tts)")
            raise
        return _voice


def preload():
    try:
        _load()
    except Exception:
        pass


def sample_rate() -> int:
    return _load().config.sample_rate


async def pcm_chunks(text: str):
    """Сырой PCM16 моно (sample_rate() Гц), кусок на предложение — по мере готовности."""
    loop = asyncio.get_running_loop()
    voice = await asyncio.to_thread(_load)
    q: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()

    def work():
        try:
            for chunk in voice.synthesize(text, syn_config=_syn_cfg):
                if stop.is_set():
                    return
                loop.call_soon_threadsafe(q.put_nowait, chunk.audio_int16_bytes)
            loop.call_soon_threadsafe(q.put_nowait, None)
        except Exception as e:
            loop.call_soon_threadsafe(q.put_nowait, e)

    threading.Thread(target=work, daemon=True).start()
    try:
        while True:
            item = await q.get()
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        stop.set()
