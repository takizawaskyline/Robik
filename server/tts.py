
import asyncio
import logging
import math
import os
import shutil
import struct
import time
from contextlib import suppress
from pathlib import Path

import config
import piper_engine

log = logging.getLogger("tts")

TTS_ATTEMPTS = 3
TTS_RETRY_DELAY = 0.5


def _find_ffmpeg():
    configured = getattr(config, "FFMPEG_PATH", "")
    if configured and Path(configured).is_file():
        return str(configured)

    found = shutil.which("ffmpeg")
    if found:
        return found

    raise FileNotFoundError(
        "FFmpeg не найден. Проверь FFMPEG_PATH в config.py"
    )


async def _mock_stream(text: str):
    seconds = min(4.0, 0.3 + 0.06 * len(text))
    total = int(seconds * config.SAMPLE_RATE)
    chunk = 1024

    for start in range(0, total, chunk):
        n = min(chunk, total - start)
        env = min(1.0, start / 800, (total - start) / 800)

        data = b"".join(
            struct.pack(
                "<h",
                int(
                    6000
                    * env
                    * (0.6 + 0.4 * math.sin((start + i) / 900))
                    * math.sin(
                        2 * math.pi * 330 * (start + i)
                        / config.SAMPLE_RATE
                    )
                )
            )
            for i in range(n)
        )

        yield data
        await asyncio.sleep(0)


async def _edge_mp3_chunks(text: str):
    """MP3 от Edge TTS приходит кусками по мере синтеза — не ждём конца."""
    import edge_tts

    communicate = edge_tts.Communicate(text, config.TTS_VOICE, rate=config.TTS_RATE)
    async for item in communicate.stream():
        if item["type"] == "audio" and item["data"]:
            yield item["data"]


async def _stream_once(ffmpeg: str, text: str, source=None, in_args=("-f", "mp3")):
    """Источник звука -> (stdin) ffmpeg -> (stdout) PCM16 16 кГц. Первый звук идёт, пока синтез ещё продолжается.
    По умолчанию источник — Edge TTS (mp3); для Piper — сырой PCM (in_args задаёт его формат)."""
    source = source or _edge_mp3_chunks
    t0 = time.monotonic()
    marks = {}
    process = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error",
        "-probesize", "8192", "-analyzeduration", "0",
        *in_args, "-i", "pipe:0",
        "-f", "s16le", "-ar", str(config.SAMPLE_RATE), "-ac", "1", "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    marks["spawn"] = time.monotonic() - t0

    async def feed():
        try:
            async for data in source(text):
                marks.setdefault("edge", time.monotonic() - t0)
                process.stdin.write(data)
                await process.stdin.drain()
        finally:
            with suppress(Exception):
                process.stdin.close()

    feeder = asyncio.create_task(feed())
    try:
        while True:
            data = await process.stdout.read(2048)
            if not data:
                break
            if "pcm" not in marks:
                marks["pcm"] = time.monotonic() - t0
                log.info("TTS: запуск ffmpeg %.2fs | первый mp3 от Edge %.2fs | первый звук %.2fs",
                         marks["spawn"], marks.get("edge", -1), marks["pcm"])
            yield data

        await feeder                       # если Edge TTS упал — ошибка всплывёт здесь
        await process.wait()
        if process.returncode != 0:
            error = await process.stderr.read()
            raise RuntimeError("FFmpeg завершился с ошибкой: " + error.decode("utf-8", errors="replace"))
    finally:
        if not feeder.done():
            feeder.cancel()
        with suppress(Exception, asyncio.CancelledError):
            await feeder
        if process.returncode is None:
            process.kill()
            await process.wait()


async def synth_stream(text: str):
    if not text.strip():
        return

    if config.MOCK_AI:
        async for chunk in _mock_stream(text):
            yield chunk
        return

    ffmpeg = _find_ffmpeg()

    if piper_engine.available():
        started = False
        try:
            in_args = ("-f", "s16le", "-ar", str(await asyncio.to_thread(piper_engine.sample_rate)), "-ac", "1")
            async for chunk in _stream_once(ffmpeg, text, piper_engine.pcm_chunks, in_args):
                started = True
                yield chunk
            return
        except Exception:
            log.exception("Piper не сработал")
            if started or piper_engine.ENGINE == "piper":
                raise
            log.warning("Перехожу на Edge TTS")

    for attempt in range(1, TTS_ATTEMPTS + 1):
        started = False
        try:
            async for chunk in _stream_once(ffmpeg, text):
                started = True
                yield chunk
            return
        except Exception:
            log.exception("Ошибка синтеза речи, попытка %d/%d", attempt, TTS_ATTEMPTS)
            # если звук уже пошёл на колонку — повторять нельзя (будет дубль), просто сообщаем об ошибке
            if started or attempt >= TTS_ATTEMPTS:
                raise
            await asyncio.sleep(TTS_RETRY_DELAY)


# Голос Piper грузится в фоне при запуске сервера, чтобы первый ответ не ждал загрузки
if piper_engine.available() and not config.MOCK_AI:
    import threading
    threading.Thread(target=piper_engine.preload, daemon=True).start()
