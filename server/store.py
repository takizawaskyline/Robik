"""Хранилище настроек, будильников, таймеров и расписания (JSON-файл рядом с сервером).

Файл: server/data.json. Все списки хранятся как [{"id": int, ...}, ...].
"""
import json
import logging
import threading
from pathlib import Path

log = logging.getLogger("store")

DATA_FILE = Path(__file__).parent / "data.json"

_lock = threading.Lock()
_defaults = {
    "settings": {
        "assistant_name": "Робик",
        "wake_words": ["робик", "рубик"],
        "weather_city": "Липецк",
        "news_language": "ru",
        "tts_voice": "ru-RU-SvetlanaNeural",
        "tts_rate": "+0%",
        "volume": 80,
        "widget_enabled": True,
        "widget_timeout_sec": 60,
        "timezone": "Europe/Moscow",
        "persona": "",
    },
    "alarms": [],      # {id,time,repeat,days,label,enabled}
    "timers": [],      # {id,end_ts,label,state}
    "schedule": [],    # {id,date,time,title}
}


def _load() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    out = {k: (v.copy() if isinstance(v, (dict, list)) else v) for k, v in _defaults.items()}
    for key in ("settings",):
        if isinstance(data.get(key), dict):
            out[key].update(data[key])
    for key in ("alarms", "timers", "schedule"):
        if isinstance(data.get(key), list):
            out[key] = [x for x in data[key] if isinstance(x, dict)]
    return out


def _save(data: dict):
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def get_all() -> dict:
    with _lock:
        return _load()


def save_all(data: dict):
    with _lock:
        cur = _load()
        for section in ("settings", "alarms", "timers", "schedule"):
            if section in data:
                cur[section] = data[section]
        _save(cur)


def update_settings(patch: dict) -> dict:
    with _lock:
        data = _load()
        if isinstance(patch, dict):
            data["settings"].update(patch)
        _save(data)
        return data["settings"]


def _add_item(section: str, item: dict) -> dict:
    with _lock:
        data = _load()
        items = data[section]
        item["id"] = max([int(x.get("id", 0)) for x in items], default=0) + 1
        items.append(item)
        _save(data)
        return item


def _update_item(section: str, item_id: int, patch: dict) -> bool:
    with _lock:
        data = _load()
        for it in data[section]:
            if int(it.get("id", -1)) == item_id:
                it.update(patch)
                it["id"] = item_id
                _save(data)
                return True
    return False


def _delete_item(section: str, item_id: int) -> bool:
    with _lock:
        data = _load()
        before = len(data[section])
        data[section] = [it for it in data[section] if int(it.get("id", -1)) != item_id]
        if len(data[section]) != before:
            _save(data)
            return True
    return False


# --- будильники ---
def add_alarm(time_: str, label: str = "", repeat: str = "once", days=None) -> dict:
    return _add_item("alarms", {
        "time": time_, "label": label, "repeat": repeat,
        "days": days or [], "enabled": True,
    })


def update_alarm(item_id: int, patch: dict) -> bool:
    return _update_item("alarms", item_id, patch)


def delete_alarm(item_id: int) -> bool:
    return _delete_item("alarms", item_id)


# --- таймеры ---
def add_timer(end_ts: float, label: str = "") -> dict:
    return _add_item("timers", {"end_ts": end_ts, "label": label, "state": "active"})


def update_timer(item_id: int, patch: dict) -> bool:
    return _update_item("timers", item_id, patch)


def delete_timer(item_id: int) -> bool:
    return _delete_item("timers", item_id)


# --- расписание ---
def add_event(date: str, time_: str, title: str) -> dict:
    return _add_item("schedule", {"date": date, "time": time_ or "", "title": title})


def update_event(item_id: int, patch: dict) -> bool:
    return _update_item("schedule", item_id, patch)


def delete_event(item_id: int) -> bool:
    return _delete_item("schedule", item_id)
