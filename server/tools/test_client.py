"""Тест сервера без ESP32: эмулирует колонку.

  python tools/test_client.py                 # синтетическая «речь»
  python tools/test_client.py my.wav          # свой файл (WAV, 16 кГц, 16 бит, моно)
  python tools/test_client.py my.wav --wake   # как колонка в ожидании: сначала слово активации, потом фраза
                                              # (в WAV должно быть «Робик, ...»; при MOCK_AI=1 срабатывает на любой громкий звук)

Ответ сохраняется в out.wav.
"""
import argparse
import asyncio
import json
import math
import random
import struct
import time
import wave

import websockets

RATE = 16000


def synth_speech(seconds=1.5) -> bytes:
    rnd = random.Random(1)
    quiet = [int(rnd.gauss(0, 60)) for _ in range(int(0.5 * RATE))]
    loud = [int(3500 * math.sin(2 * math.pi * 180 * i / RATE) * (0.6 + 0.4 * math.sin(i / 700)) + rnd.gauss(0, 300))
            for i in range(int(seconds * RATE))]
    return struct.pack(f"<{len(quiet) + len(loud)}h", *(quiet + loud))


def load_wav(path) -> bytes:
    with wave.open(path, "rb") as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, \
            "нужен WAV 16 кГц / 16 бит / моно"
        return w.readframes(w.getnframes())


async def main(a):
    pcm = load_wav(a.wav) if a.wav else synth_speech()
    if a.wake:
        pcm = b"\x00\x00" * RATE + pcm          # секунда тишины перед фразой — колонка ждёт слово активации
    pcm += b"\x00\x00" * (RATE * 3)          # хвост тишины, чтобы сработал детектор конца фразы
    uri = f"ws://{a.host}:{a.port}/ws?device=test&token={a.token}"
    out = bytearray()
    done_sending = asyncio.Event()

    t0 = t_done = time.monotonic()
    async with websockets.connect(uri, max_size=None) as ws:
        await ws.send(json.dumps({"type": "wake_listen"} if a.wake else {"type": "start", "conv": False}))

        async def sender():
            for i in range(0, len(pcm), 640):
                if done_sending.is_set():
                    return
                await ws.send(pcm[i:i + 640])
                await asyncio.sleep(0.02)

        send_task = asyncio.create_task(sender())
        async for msg in ws:
            if isinstance(msg, bytes):
                out += msg
                continue
            print("<-", msg)
            t = json.loads(msg).get("type")
            if t == "wake":
                print(f"   (слово активации услышано, t={time.monotonic() - t0:.1f} c)")
            if t == "listening_done":
                t_done = time.monotonic()
                print(f"   (конец фразы, t={time.monotonic() - t0:.1f} c)")
                done_sending.set()
            if t == "tts_start":
                print(f"   (ответ начался через {time.monotonic() - t_done:.1f} c после конца фразы)")
            if t in ("tts_end", "no_speech", "error"):
                break
        send_task.cancel()

    if out:
        with wave.open("out.wav", "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(bytes(out))
        print(f"сохранено out.wav: {len(out) / 2 / RATE:.1f} с аудио")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("wav", nargs="?")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--token", default="change-me")
    p.add_argument("--wake", action="store_true", help="режим ожидания слова активации")
    asyncio.run(main(p.parse_args()))
