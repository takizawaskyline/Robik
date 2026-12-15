"""Сервер умной колонки: WebSocket-мост между ESP32 и STT -> LLM -> TTS.

Протокол (WebSocket /ws?device=NAME&token=TOKEN):
  ESP -> сервер:  text {"type":"start","conv":bool} | {"type":"wake_listen"} | {"type":"end"} | {"type":"abort"} | {"type":"reset"}
                  binary: PCM16 16 кГц моно (пока идёт запись или ожидание слова активации)
  сервер -> ESP:  text {"type":"hello","wake":bool} | {"type":"wake"} | {"type":"listening_done"} | {"type":"no_speech"} | {"type":"actions",...}
                       {"type":"tts_start","rate":16000} | {"type":"tts_end","end_dialog":bool}
                       {"type":"error","msg":"..."}
                  binary: PCM16 16 кГц моно (озвучка)
"""
import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager, suppress

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

import config
import store
import wake
import webapi
from llm import Assistant
from reminders import scheduler
from stt import SpeechToText
from tts import synth_stream
from vad import EndpointDetector

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("server")

stt = SpeechToText()
assistant = Assistant()
sessions: "set[Session]" = set()

BYTES_PER_SEC = config.SAMPLE_RATE * 2
LEAD_SECONDS = 0.6     # на сколько секунд вперёд можно опережать воспроизведение (буфер ESP32 ~1 с)
CHUNK = 1024


async def broadcast_event(say: str, widget: dict | None = None):
    """Серверное событие (будильник/таймер): озвучка + виджет на всех подключённых колонках."""
    if widget:
        webapi.publish_widget(widget)
    for ses in list(sessions):
        try:
            await ses.announce(say, widget)
        except Exception:
            log.exception("broadcast to %s failed", ses.device)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not config.MOCK_AI:
        # всё «прогреваем» заранее, чтобы первый ответ не тормозил
        await asyncio.to_thread(stt.warmup)
        await assistant.warmup()
    app.state.wake_ok = await asyncio.to_thread(wake.init)
    scheduler.start()
    log.info("Сервер готов. MOCK_AI=%s, слово активации=%s", config.MOCK_AI,
             config.WAKE_WORDS if app.state.wake_ok else "выключено")
    yield
    await scheduler.stop()


app = FastAPI(title="Smart speaker server", lifespan=lifespan)
app.include_router(webapi.router)   # веб-приложение настроек: /, /api/*, /ws/ui


class Pacer:
    """Отдаёт аудио чуть быстрее реального времени, чтобы не переполнить буфер ESP32."""

    def __init__(self, send_bytes):
        self._send = send_bytes
        self._sent = 0
        self._t0 = None
        self._rest = b""

    async def send(self, data: bytes):
        data = self._rest + data
        usable = len(data) - (len(data) % 2)       # PCM16: только чётное число байт
        self._rest = data[usable:]
        data = data[:usable]
        loop = asyncio.get_running_loop()
        for i in range(0, len(data), CHUNK):
            chunk = data[i:i + CHUNK]
            if self._t0 is None:
                self._t0 = loop.time()
            await self._send(chunk)
            self._sent += len(chunk)
            ahead = self._sent / BYTES_PER_SEC - (loop.time() - self._t0)
            if ahead > LEAD_SECONDS:
                await asyncio.sleep(ahead - LEAD_SECONDS)


class Session:
    def __init__(self, ws: WebSocket, device: str):
        self.ws = ws
        self.device = device
        self.busy = False                      # идёт диалог/озвучка — можно анонсировать будильник
        self.lock = asyncio.Lock()
        self.mode = "idle"                     # idle | wake (ждём слово активации) | listen (слушаем фразу)
        self.detector: EndpointDetector | None = None
        self.wake = None
        self.preroll = bytearray()             # последние ~секунда звука до слова активации
        self.noise: float | None = None        # уровень шума комнаты, пока ждали слово
        self.settle = 0                        # сколько байт после активации не отдавать детектору конца фразы
        self.from_wake = False
        self.buf = bytearray()
        self.task: asyncio.Task | None = None

    # --- отправка ---
    async def send_json(self, obj: dict):
        async with self.lock:
            await self.ws.send_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    async def send_bytes(self, data: bytes):
        async with self.lock:
            await self.ws.send_bytes(data)

    # --- управление ---
    async def cancel_task(self):
        if self.task and not self.task.done():
            self.task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self.task
        self.task = None

    async def announce(self, say: str, widget: dict | None = None):
        """Проактивное событие: виджет + голос поверх тишины колонки."""
        if self.mode != "idle":
            return
        self.busy = True
        try:
            if widget:
                await self.send_json({"type": "actions", "widget": widget})
            await self.send_json({"type": "tts_start", "rate": config.SAMPLE_RATE})
            pacer = Pacer(self.send_bytes)
            async for chunk in synth_stream(say):
                await pacer.send(chunk)
            await self.send_json({"type": "tts_end", "end_dialog": True})
        finally:
            self.busy = False

    async def on_text(self, raw: str):
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        kind = msg.get("type")
        if kind == "start":
            await self.cancel_task()
            self.buf.clear()
            self.detector = EndpointDetector()
            self.from_wake = False
            self.settle = 0                    # остаток от прошлой активации не должен «съедать» начало новой фразы
            self.mode = "listen"
            log.info("[%s] start listening (conv=%s)", self.device, msg.get("conv"))
        elif kind == "wake_listen":
            if self.wake is None and wake.available():
                self.wake = wake.create()
            if self.wake is not None:
                self.wake.reset()
                self.preroll.clear()
                self.noise = None
                self.mode = "wake"
                log.info("[%s] waiting for wake word", self.device)
        elif kind == "end":
            if self.mode == "listen":
                await self.finish_listening()
        elif kind == "abort":
            self.mode = "idle"
            await self.cancel_task()
            log.info("[%s] abort", self.device)
        elif kind == "reset":
            assistant.reset(self.device)
            log.info("[%s] context reset", self.device)

    async def on_audio(self, data: bytes):
        if self.mode == "wake":
            await self.on_wake_audio(data)
            return
        if self.mode != "listen" or self.detector is None:
            return
        self.buf += data
        feed = data
        if self.settle > 0:                    # хвост самого слова «Робик» не считаем началом фразы
            skip = min(self.settle, len(data)) // 2 * 2
            self.settle -= skip
            feed = data[skip:]
        res = self.detector.feed(feed) if feed else None
        if res == "end":
            await self.finish_listening()
        elif res == "no_speech":
            self.mode = "idle"
            log.info("[%s] no speech", self.device)
            await self.send_json({"type": "no_speech"})

    async def on_wake_audio(self, data: bytes):
        # уровень шума комнаты (без громких всплесков) — пригодится детектору конца фразы
        a = np.frombuffer(data[: len(data) // 2 * 2], dtype=np.int16).astype(np.float32)
        if a.size:
            r = float(np.sqrt(np.mean(a * a)))
            self.noise = r if self.noise is None else self.noise + 0.05 * (min(r, self.noise * 2.0) - self.noise)

        # кольцевой буфер «до слова активации»
        self.preroll += data
        keep = int(config.WAKE_PREROLL * BYTES_PER_SEC) // 2 * 2
        cut = len(self.preroll) - keep
        if cut > 0:
            del self.preroll[: cut // 2 * 2]

        if self.wake.feed(data):
            log.info("[%s] wake word!", self.device)
            self.buf = bytearray(self.preroll)
            self.preroll.clear()
            self.detector = EndpointDetector(noise=max(self.noise or 0.0, 30.0))
            self.settle = int(config.WAKE_SETTLE * BYTES_PER_SEC) // 2 * 2
            self.from_wake = True
            self.mode = "listen"
            await self.send_json({"type": "wake"})

    async def finish_listening(self):
        self.mode = "idle"
        audio = bytes(self.buf)
        self.buf.clear()
        if len(audio) < BYTES_PER_SEC * 0.3:
            await self.send_json({"type": "no_speech"})
            return
        await self.send_json({"type": "listening_done"})
        self.task = asyncio.create_task(self.process(audio, self.from_wake))

    # --- STT -> LLM -> TTS ---
    async def process(self, audio: bytes, from_wake: bool = False):
        t0 = time.monotonic()
        try:
            text = await stt.transcribe(audio)
            if from_wake:
                text = wake.strip_wake(text)       # «Робик, включи свет» -> «включи свет»
            log.info("[%s] STT %.1fs: %r", self.device, time.monotonic() - t0, text)
            if not text.strip():
                await self.send_json({"type": "no_speech"})
                return

            t1 = time.monotonic()
            reply = await assistant.reply(self.device, text)
            log.info("[%s] LLM %.1fs: %r light=%s", self.device, time.monotonic() - t1, reply.say, reply.light)

            actions = reply.actions_message()
            if actions:
                await self.send_json(actions)

            await self.send_json({"type": "tts_start", "rate": config.SAMPLE_RATE})
            pacer = Pacer(self.send_bytes)
            t_send = time.monotonic()
            total = 0                              # сколько байт аудио ушло на колонку (с тишиной в начале)
            first = True
            async for chunk in synth_stream(reply.say):
                if first:
                    first = False
                    log.info("[%s] TTS: первый кусок (тишина) через %.1fs после вопроса",
                             self.device, time.monotonic() - t0)
                total += len(chunk)
                await pacer.send(chunk)
            log.info("[%s] TTS: аудио %.1f с, отправка заняла %.1f с",
                     self.device, total / BYTES_PER_SEC, time.monotonic() - t_send)
            await self.send_json({"type": "tts_end", "end_dialog": reply.end_dialog})
            log.info("[%s] done in %.1fs", self.device, time.monotonic() - t0)

        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("[%s] processing failed", self.device)
            with suppress(Exception):
                await self.send_json({"type": "error", "msg": str(e)[:120]})


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, device: str = "default", token: str = ""):
    if token != config.DEVICE_TOKEN:
        await ws.close(code=4401)
        return
    await ws.accept()
    log.info("[%s] connected", device)
    session = Session(ws, device)
    sessions.add(session)
    try:
        await session.send_json({"type": "hello", "wake": bool(getattr(app.state, "wake_ok", False))})
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                await session.on_audio(msg["bytes"])
            elif msg.get("text") is not None:
                await session.on_text(msg["text"])
    except WebSocketDisconnect:
        pass
    finally:
        sessions.discard(session)
        await session.cancel_task()
        log.info("[%s] disconnected", device)


@app.get("/health")
async def health():
    return {"ok": True, "mock": config.MOCK_AI}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=config.HOST, port=config.PORT, log_level="info")