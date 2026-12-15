"""Будильники и таймеры: голосовой разбор фраз + планировщик срабатываний.

Срабатывание: сервер сам «задаёт вопрос» в активную сессию колонки —
произносит сигнал и текст через TTS, на экран выводится виджет.
"""
import asyncio
import logging
import re
import time
from datetime import datetime, timedelta

import config
import store

log = logging.getLogger("reminders")

WEEKDAYS = {  # имя -> weekday() (0=понедельник)
    "понедельник": 0, "понедельника": 0, "пн": 0,
    "вторник": 1, "вторника": 1, "вт": 1,
    "среду": 2, "среда": 2, "среды": 2, "ср": 2,
    "четверг": 3, "четверга": 3, "чт": 3,
    "пятницу": 4, "пятница": 4, "пятницы": 4, "пт": 4,
    "субботу": 5, "суббота": 5, "субботы": 5, "сб": 5,
    "воскресенье": 6, "воскресенья": 6, "вс": 6,
}


def _now() -> datetime:
    return datetime.now()


# ---------------- разбор времени ----------------

def parse_clock(text: str) -> tuple[int, int] | None:
    """'15:30', 'в 7', 'в 7 утра/вечера/дня/ночи' -> (часы, минуты)."""
    m = re.search(r"(\d{1,2})\s*[:.\s]\s*(\d{2})(?!\d)", text)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h < 24 and 0 <= mi < 60:
            return h, mi
    m = re.search(r"(?:в|во)\s+(\d{1,2})(?!\d)\s*(утра|утро|вечера|вечер|дня|день|ночи|ночь)?", text)
    if m:
        h = int(m.group(1))
        part = (m.group(2) or "").lower()
        if 1 <= h <= 12:
            if part.startswith(("веч", "дн", "ден")):
                h += 12
            elif part.startswith(("ноч",)) and h >= 6:
                h -= 12
        if 0 <= h < 24:
            return h, 0
    return None


_NUM_WORDS = {
    "одну": 1, "один": 1, "одна": 1, "две": 2, "двух": 2, "три": 3, "трех": 3, "трёх": 3,
    "четыре": 4, "четырех": 4, "четырёх": 4, "пять": 5, "шести": 6, "шесть": 6,
    "семь": 7, "семи": 7, "восемь": 8, "восьми": 8, "девять": 9, "девяти": 9,
    "десять": 10, "десяти": 10, "одиннадцать": 11, "двенадцать": 12,
    "полчаса": 30, "половину": 30,
}


def parse_duration(text: str) -> int | None:
    """Возвращает длительность в секундах."""
    t = text.lower().replace("ё", "е")
    total = 0

    m = re.search(r"(\d+)\s*(час|часа|часов|ч\b)", t)
    if m:
        total += int(m.group(1)) * 3600
    else:
        m = re.search(r"(полтора|полутора)\s+часа", t)
        if m:
            total += 5400
        else:
            for w in ("один", "одна"):
                if re.search(w + r"\s+час", t):
                    total += 3600
                    break

    m = re.search(r"(\d+)\s*(минут|мин\b|минуты|минуту)", t)
    if m:
        total += int(m.group(1)) * 60
    else:
        for w, v in _NUM_WORDS.items():
            if re.search(r"\b" + w + r"\s+мин", t):
                total += v * 60
                break
        if total == 0 and ("полчаса" in t or "половин" in t):
            total += 30 * 60

    m = re.search(r"(\d+)\s*(секунд|сек\b|секунды|секунду)", t)
    if m:
        total += int(m.group(1))
    else:
        for w, v in _NUM_WORDS.items():
            if re.search(r"\b" + w + r"\s+сек", t):
                total += v
                break

    return total or None


def _next_occurrence(h: int, m: int, day_offset: int = 0, weekday: int | None = None) -> float:
    now = _now() + timedelta(days=day_offset)
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if weekday is not None:
        delta = (weekday - target.weekday()) % 7
        target = (target + timedelta(days=delta))
        if day_offset == 0 and target <= _now():
            target += timedelta(days=7)
    elif target <= _now():
        target += timedelta(days=1)
    return target.timestamp()


# ---------------- команды пользователя ----------------

def handle_alarm_command(text: str) -> dict | None:
    """Возвращает Reply-подобный результат или None, если это не команда будильника."""
    from llm import Reply

    t = text.lower().replace("ё", "е")
    is_set = bool(re.search(r"(будильник|разбуди|подними меня|напомни мне встать)", t)) and \
        any(w in t for w in ("постав", "включ", "установ", "заведи", "сделай", "разбуди", "напомни"))
    is_list = bool(re.search(r"какие\s+(у\s+меня\s+)?будильник|список будильник|мои будильник", t))
    is_delete = bool(re.search(r"(удали|убери|выключ|отключ|останов)\S*\s*(все\s+)?будильник", t))
    is_test = "тестовый будильник" in t or "тест будильника" in t

    if not (is_set or is_list or is_delete or is_test):
        return None

    if is_list:
        alarms = [a for a in store.get_all()["alarms"] if a.get("enabled", True)]
        if not alarms:
            return Reply(say="Активных будильников нет.", widget=_widget_alarms(store.get_all()["alarms"]))
        lines = [f"{a['time']} {a.get('label', '')}".strip() for a in alarms]
        return Reply(say="У тебя будильники: " + ", ".join(lines) + ".",
                     widget=_widget_alarms(store.get_all()["alarms"]))

    if is_delete:
        for a in store.get_all()["alarms"]:
            store.delete_alarm(int(a["id"]))
        return Reply(say="Все будильники удалены.", widget=_widget_alarms([]))

    if is_test:
        end = time.time() + 8
        item = store.add_timer(end, "тестовый будильник")
        return Reply(say="Хорошо, тестовый сигнал через восемь секунд.",
                     widget=_widget_timer(item, 8))

    hm = parse_clock(t)
    if not hm:
        return Reply(say="Не понял время. Скажи, например: поставь будильник на семь тридцать.")

    h, m = hm
    tomorrow = bool(re.search(r"завтра|утром", t))
    label = ""
    lm = re.search(r"(?:напомни|чтобы|про|для)\s+([а-яa-z0-9 .,-]{3,60})$", t)
    if lm:
        label = lm.group(1).strip(" .,!")

    if re.search(r"каждый день|ежедневно|по будням|каждое утро", t):
        repeat = "daily"
    elif re.search(r"по (понедельник|вторник|сред|четверг|пятниц|суббот|воскресень)", t):
        repeat = "weekly"
    else:
        repeat = "once"

    days = sorted({WEEKDAYS[w] for w in WEEKDAYS if re.search(r"\b" + w + r"\b", t)})
    if repeat == "weekly" and not days:
        days = [wd for wd in range(5)]  # «по будням»

    if days and repeat != "weekly":
        repeat = "weekly"

    store.add_alarm(f"{h:02d}:{m:02d}", label=label, repeat=repeat, days=days)
    when = f"{h:02d} часов {m:02d} минут"
    if tomorrow or repeat == "once":
        when = "завтра в " + when if not re.search(r"сегодня", t) else "сегодня в " + when
    say = f"Будильник установлен на {when}."
    if label:
        say += f" Напомню: {label}."
    return Reply(say=say, widget=_widget_alarms(store.get_all()["alarms"]))


def handle_timer_command(text: str) -> dict | None:
    from llm import Reply

    t = text.lower().replace("ё", "е")
    if not re.search(r"таймер|обратный отсчет|через .{1,20}(минут|час|секунд)", t):
        return None

    if re.search(r"(останов|выключ|отмен|сброс|удал)\S*\s*(все\s+)?таймер", t):
        for it in store.get_all()["timers"]:
            store.delete_timer(int(it["id"]))
        return Reply(say="Таймеры остановлены.", widget=None)

    if re.search(r"какие\s+(у\s+меня\s+)?таймер|сколько\s+осталось|состояние таймер", t):
        active = [x for x in store.get_all()["timers"] if x.get("state") == "active"]
        if not active:
            return Reply(say="Активных таймеров нет.")
        parts = []
        for x in active:
            left = max(0, int(x["end_ts"] - time.time()))
            parts.append(_fmt_left(left) + (f" ({x['label']})" if x.get("label") else ""))
        return Reply(say="До конца таймера: " + ", ".join(parts) + ".")

    dur = parse_duration(t)
    if not dur:
        return Reply(say="Не понял, на сколько ставить таймер. Например: таймер на десять минут.")

    label = ""
    lm = re.search(r"(?:таймер|отсчет)\s+(?:на\s+[\w\s:]+?)\s*(?:чтобы|про|на тему|о том что)?\s*([а-яa-z0-9 .,-]{4,60})$", t)
    if lm:
        label = lm.group(1).strip(" .,!")

    item = store.add_timer(time.time() + dur, label)
    return Reply(say=f"Таймер запущен: {_fmt_left(dur)}.",
                 widget=_widget_timer(item, dur))


def _fmt_left(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} час" if h == 1 else f"{h} часа" if h < 5 else f"{h} часов")
    if m:
        parts.append(f"{m} минут")
    if s and not h:
        parts.append(f"{s} секунд")
    return " ".join(parts) or "меньше минуты"


# ---------------- виджеты ----------------

def _widget_alarms(alarms: list) -> dict:
    return {"kind": "alarms", "title": "Будильники",
            "items": [{"time": a.get("time", ""), "text": (a.get("label") or "") +
                      (" 🔁" if a.get("repeat") not in (None, "once") else ""),
                      "enabled": a.get("enabled", True)} for a in alarms]}


def _widget_timer(item: dict, seconds: int) -> dict:
    return {"kind": "timer", "title": "Таймер",
            "countdown": int(seconds),
            "text": item.get("label", ""),
            "items": []}


# ---------------- планировщик ----------------

class Scheduler:
    def __init__(self):
        self._task: asyncio.Task | None = None
        self._fired: set[str] = set()   # чтобы не срабатывать дважды в минуту/секунду

    def start(self):
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None

    async def _loop(self):
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(1.0)

    async def _tick(self):
        now = time.time()
        dt = _now()
        key_now = dt.strftime("%Y-%m-%d %H:%M")

        # --- будильники ---
        for a in store.get_all()["alarms"]:
            if not a.get("enabled", True):
                continue
            if a.get("time") != key_now[11:] or not a.get("time"):
                continue
            rep = a.get("repeat", "once")
            if rep == "weekly":
                if dt.weekday() not in [int(d) for d in a.get("days", [])]:
                    continue
            key = f"alarm:{a['id']}:{key_now}"
            if key in self._fired:
                continue
            self._fired.add(key)
            if rep == "once":
                store.update_alarm(int(a["id"]), {"enabled": False})
            label = (a.get("label") or "").strip()
            say = "Время! " + (f"Напоминание: {label}. " if label else "") + "Сработал твой будильник."
            await _broadcast(say, kind="alarm", title="Будильник",
                             text=label or a["time"], countdown=None)

        # --- таймеры ---
        for tm in store.get_all()["timers"]:
            if tm.get("state") != "active":
                continue
            if float(tm.get("end_ts", 1e18)) > now:
                continue
            store.delete_timer(int(tm["id"]))
            label = (tm.get("label") or "").strip()
            say = "Таймер завершён!" + (f" {label}." if label else "")
            await _broadcast(say, kind="timer", title="Таймер", text=label or "Готово", countdown=None)

        # чистим ключи, чтобы набор не рос бесконечно
        if len(self._fired) > 500:
            self._fired.clear()

    def remaining_timers_widget(self) -> dict | None:
        active = [x for x in store.get_all()["timers"] if x.get("state") == "active"]
        if not active:
            return None
        x = min(active, key=lambda i: float(i.get("end_ts", 0)))
        return _widget_timer(x, max(0, int(float(x["end_ts"]) - time.time())))


scheduler = Scheduler()


async def _broadcast(say: str, kind: str, title: str, text: str, countdown: int | None):
    """Отправляет событие всем активным WebSocket-сессиям (см. main.broadcast_event)."""
    from main import broadcast_event
    await broadcast_event(say=say, widget={"kind": kind, "title": title, "text": text,
                                           "countdown": countdown, "items": []})
