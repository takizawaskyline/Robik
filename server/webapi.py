"""REST API + веб-интерфейс (дашборд) для умной колонки.

Подключается к main.py: app.include_router(router)
Дашборд: http://<сервер>:8765/ui
"""
import asyncio
import logging
import time
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
import store

log = logging.getLogger("web")

router = FastAPI()  # отдельный роутер; монтируем в main через include_router

UI_DIR = Path(__file__).parent / "ui"


# ---------- схемы ----------

class AlarmIn(BaseModel):
    time: str                      # "HH:MM"
    label: str = ""
    repeat: str = "once"           # once | daily | weekly
    days: list[int] = []           # 0=пн ... 6=вс
    enabled: bool = True


class TimerIn(BaseModel):
    seconds: int
    label: str = ""


class EventIn(BaseModel):
    date: str                      # YYYY-MM-DD
    time: str = ""                 # "HH:MM" или ""
    title: str


class SettingsIn(BaseModel):
    assistant_name: Optional[str] = None
    wake_words: Optional[list[str]] = None
    weather_city: Optional[str] = None
    tts_voice: Optional[str] = None
    tts_rate: Optional[str] = None
    volume: Optional[int] = None
    widget_enabled: Optional[bool] = None
    widget_timeout_sec: Optional[int] = None
    timezone: Optional[str] = None
    persona: Optional[str] = None


# ---------- настройки ----------

@router.get("/api/settings")
async def get_settings():
    return store.get_all()["settings"]


@router.put("/api/settings")
async def put_settings(patch: dict = Body(...)):
    settings = store.update_settings(patch)
    # применяем на лету то, что можно
    if patch.get("wake_words"):
        config.WAKE_WORDS[:] = [w.lower().strip() for w in patch["wake_words"] if w.strip()]
    if patch.get("tts_voice"):
        config.TTS_VOICE = patch["tts_voice"]
    if patch.get("tts_rate"):
        config.TTS_RATE = patch["tts_rate"]
    if patch.get("assistant_name"):
        config.ASSISTANT_NAME = patch["assistant_name"]
        try:
            from main import assistant as ai
            persona = settings.get("persona") or config.PERSONA_FILE.read_text(encoding="utf-8")
            ai.system = persona.replace("{name}", config.ASSISTANT_NAME)
        except Exception:
            log.exception("не удалось обновить персону")
    if "persona" in patch and patch["persona"]:
        try:
            from main import assistant as ai
            ai.system = patch["persona"].replace("{name}", settings.get("assistant_name", config.ASSISTANT_NAME))
        except Exception:
            pass
    return settings


# ---------- будильники ----------

@router.get("/api/alarms")
async def list_alarms():
    return store.get_all()["alarms"]


@router.post("/api/alarms")
async def create_alarm(a: AlarmIn):
    if not _valid_time(a.time):
        raise HTTPException(400, "Время в формате ЧЧ:ММ")
    return store.add_alarm(a.time, a.label, a.repeat, a.days)


@router.put("/api/alarms/{item_id}")
async def edit_alarm(item_id: int, patch: dict = Body(...)):
    patch.pop("id", None)
    if "time" in patch and not _valid_time(patch["time"]):
        raise HTTPException(400, "Время в формате ЧЧ:ММ")
    if not store.update_alarm(item_id, patch):
        raise HTTPException(404, "Будильник не найден")
    return {"ok": True}


@router.delete("/api/alarms/{item_id}")
async def remove_alarm(item_id: int):
    if not store.delete_alarm(item_id):
        raise HTTPException(404, "Будильник не найден")
    return {"ok": True}


# ---------- таймеры ----------

@router.get("/api/timers")
async def list_timers():
    return store.get_all()["timers"]


@router.post("/api/timers")
async def create_timer(t: TimerIn):
    if t.seconds <= 0 or t.seconds > 24 * 3600:
        raise HTTPException(400, "Слишком большое значение")
    return store.add_timer(time.time() + t.seconds, t.label)


@router.delete("/api/timers/{item_id}")
async def remove_timer(item_id: int):
    if not store.delete_timer(item_id):
        raise HTTPException(404, "Таймер не найден")
    return {"ok": True}


# ---------- расписание ----------

@router.get("/api/schedule")
async def list_schedule(date: str = ""):
    evs = store.get_all()["schedule"]
    if date:
        evs = [e for e in evs if e.get("date") == date]
    evs.sort(key=lambda e: (str(e.get("date", "")), str(e.get("time", ""))))
    return evs


@router.post("/api/schedule")
async def create_event(e: EventIn):
    if not _valid_date(e.date):
        raise HTTPException(400, "Дата в формате ГГГГ-ММ-ДД")
    if e.time and not _valid_time(e.time):
        raise HTTPException(400, "Время в формате ЧЧ:ММ")
    if not e.title.strip():
        raise HTTPException(400, "Пустое название")
    return store.add_event(e.date, e.time, e.title.strip())


@router.put("/api/schedule/{item_id}")
async def edit_event(item_id: int, patch: dict = Body(...)):
    patch.pop("id", None)
    if "date" in patch and not _valid_date(str(patch["date"])):
        raise HTTPException(400, "Неверная дата")
    if "time" in patch and patch["time"] and not _valid_time(str(patch["time"])):
        raise HTTPException(400, "Неверное время")
    if not store.update_event(item_id, patch):
        raise HTTPException(404, "Событие не найдено")
    return {"ok": True}


@router.delete("/api/schedule/{item_id}")
async def remove_event(item_id: int):
    if not store.delete_event(item_id):
        raise HTTPException(404, "Событие не найдено")
    return {"ok": True}


# ---------- события с колонок / виджеты ----------

_latest_widget: dict = {"widget": None, "ts": 0}


def publish_widget(widget: dict | None):
    _latest_widget["widget"] = widget
    _latest_widget["ts"] = time.time()


@router.get("/api/widget")
async def get_widget():
    w = _latest_widget["widget"]
    if w and time.time() - _latest_widget["ts"] > store.get_all()["settings"].get("widget_timeout_sec", 60):
        return {"widget": None}
    return {"widget": w}


@router.websocket("/ws/ui")
async def ui_ws(ws):
    """Живая лента событий для дашборда."""
    await ws.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=10)
    _ui_queues.add(queue)
    try:
        # сразу присылаем текущий виджет
        w = _latest_widget["widget"]
        if w:
            await ws.send_json({"type": "widget", "widget": w})
        while True:
            msg = await queue.get()
            await ws.send_json(msg)
    except Exception:
        pass
    finally:
        _ui_queues.discard(queue)


_ui_queues: set[asyncio.Queue] = set()


def ui_broadcast(obj: dict):
    for q in list(_ui_queues):
        try:
            q.put_nowait(obj)
        except asyncio.QueueFull:
            pass


# ---------- состояние ----------

@router.get("/api/state")
async def state():
    data = store.get_all()
    now = time.time()
    timers = []
    for t in data["timers"]:
        left = max(0, int(float(t.get("end_ts", now)) - now))
        timers.append({**t, "left": left})
    try:
        from main import sessions
        devices = sorted(s.device for s in sessions)
    except Exception:
        devices = []
    return {
        "settings": data["settings"],
        "alarms": data["alarms"],
        "timers": timers,
        "schedule": data["schedule"],
        "devices": devices,
        "mock": config.MOCK_AI,
        "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------- страницы ----------

@router.get("/")
async def root():
    return FileResponse(UI_DIR / "index.html")


@router.get("/ui")
async def ui():
    return FileResponse(UI_DIR / "index.html")


def _valid_time(v: str) -> bool:
    import re
    return bool(re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v or ""))


def _valid_date(v: str) -> bool:
    import re
    from datetime import datetime
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v or ""):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%d")
        return True
    except ValueError:
        return False
