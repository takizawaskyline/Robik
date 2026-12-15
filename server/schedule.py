"""Расписание: добавление/вопросы по расписанию, в том числе голосом.

Поддерживает фразы вида:
  «В четверг у меня в 15:30 баскетбол»
  «Завтра в 9 урок английского»
  «Что у меня завтра?» / «Какое расписание на пятницу?»
"""
import logging
import re
from datetime import datetime, timedelta

import store
from reminders import WEEKDAYS, parse_clock

log = logging.getLogger("schedule")

ADD_RE = re.compile(
    r"(?:в\s+)(?P<day>понедельник|понедельника|пн|вторник|вторника|вт|среду|среда|среды|ср|"
    r"четверг|четверга|чт|пятницу|пятница|пятницы|пт|субботу|суббота|субботы|сб|"
    r"воскресенье|воскресенья|вс)\s+у\s+меня",
    re.IGNORECASE,
)

DAY_ALIASES = {
    "завтра": 1, "послезавтра": 2, "сегодня": 0,
}


def _norm(s: str) -> str:
    return s.lower().replace("ё", "е").strip(" .,!?\n")


def _find_day(text: str) -> datetime | None:
    """Возвращает дату (datetime 00:00), к которой относится фраза, или None."""
    t = _norm(text)
    now = datetime.now()
    for word, off in DAY_ALIASES.items():
        if re.search(r"\b" + word + r"\b", t):
            return (now + timedelta(days=off)).replace(hour=0, minute=0, second=0, microsecond=0)
    m = ADD_RE.search(t)
    if m:
        wd = WEEKDAYS.get(_norm(m.group("day")))
        if wd is not None:
            delta = (wd - now.weekday()) % 7
            return (now + timedelta(days=delta)).replace(hour=0, minute=0, second=0, microsecond=0)
    # «в четверг ...» без «у меня»
    for w, wd in WEEKDAYS.items():
        if re.search(r"\b(?:в|по)\s+" + w + r"\b", t):
            delta = (wd - now.weekday()) % 7
            return (now + timedelta(days=delta)).replace(hour=0, minute=0, second=0, microsecond=0)
    return None


def _extract_title(text: str) -> str:
    t = _norm(text)
    # убрать типичные служебные начала
    t = re.sub(r"^(робик|рубик)[,\s]+", "", t)
    t = re.sub(r"^(добавь|запиши|запомни|занеси|внеси)\s+(в\s+)?(мой\s+)?расписание\s+", "", t)
    t = re.sub(r"^(у\s+меня\s+)?(будет|стоит|запланировано)\s+", "", t)
    # вырезать день и время
    t = re.sub(r"\b(?:в|по)\s+(?:понедельник\w*|пн|вторник\w*|вт|сред\w*|ср|четверг\w*|чт|"
               r"пятниц\w*|пт|суббот\w*|сб|воскресень\w*|вс)\b", "", t)
    t = re.sub(r"\b(?:завтра|послезавтра|сегодня)\b", "", t)
    t = re.sub(r"\b(?:в|во)\s+\d{1,2}\s*[:.\s]\s*\d{2}\b", "", t)
    t = re.sub(r"\b(?:в|во)\s+\d{1,2}\s*(утра|дня|вечера|ночи)?\b", "", t)
    t = re.sub(r"^\s*у\s+меня\s+", "", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" ,.:;-")
    return t


def _fmt_date(d: str) -> str:
    try:
        dt = datetime.strptime(d, "%Y-%m-%d")
    except ValueError:
        return d
    names = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
    today = datetime.now().date()
    if dt.date() == today:
        return "сегодня"
    if dt.date() == today + timedelta(days=1):
        return "завтра"
    if dt.date() == today + timedelta(days=2):
        return "послезавтра"
    return f"в {names[dt.weekday()]}"


def events_for(date_str: str) -> list[dict]:
    evs = [e for e in store.get_all()["schedule"] if e.get("date") == date_str]
    evs.sort(key=lambda e: (e.get("time") or "99:99", str(e.get("title", ""))))
    return evs


def widget(events: list[dict], title: str) -> dict:
    return {
        "kind": "schedule",
        "title": title,
        "items": [{"time": e.get("time", ""), "text": e.get("title", "")} for e in events],
    }


def handle_schedule(text: str):
    """Возвращает Reply или None, если запрос не про расписание."""
    from llm import Reply

    t = _norm(text)

    is_query = bool(re.search(
        r"(что|какое|какие|сколько|покажи|расскажи|напомни)\b[^?.]*"
        r"(расписан|план[а-я]* на|дел[а-я]* (у меня )?(сегодня|завтра|на))"
        r"|расписан\w*\s+(у меня\s+)?(сегодня|завтра|послезавтра|на\s+\w+)"
        r"|(что|как)\s+(у\s+меня\s+)?(запланировано|в плане)",
        t)) or bool(re.search(r"\bрасписан", t) and re.search(r"(что|какое|какие|покажи|какой)", t))

    is_add = bool(re.search(r"(добав|запиш|запомн|занес|внес)", t) and "расписан" in t) \
        or bool(ADD_RE.search(t)) \
        or (bool(re.search(r"у меня", t)) and _find_day(t) is not None and parse_clock(t) is not None
            and not is_query)

    is_clear = bool(re.search(r"(очист|удал|стира)\w*\s+(все\s+)?(мо[ji]е\s+)?расписан", t))

    if not (is_query or is_add or is_clear):
        return None

    if is_clear:
        for e in store.get_all()["schedule"]:
            store.delete_event(int(e["id"]))
        return Reply(say="Расписание очищено.", widget=widget([], "Расписание"))

    if is_add:
        day = _find_day(t)
        hm = parse_clock(t)
        title = _extract_title(text)
        if day is None:
            return Reply(say="Не понял, на какой день записать. Скажи: в четверг у меня в пятнадцать тридцать баскетбол.")
        if not title:
            return Reply(say="Не понял, что именно записать.")
        item = store.add_event(day.strftime("%Y-%m-%d"),
                               f"{hm[0]:02d}:{hm[1]:02d}" if hm else "",
                               title)
        when = _fmt_date(item["date"])
        say = f"Записал: {title}"
        if item["time"]:
            say += f", {when} в {item['time']}"
        else:
            say += f" — {when}"
        say += "."
        return Reply(say=say, widget=widget(events_for(item["date"]),
                                           f"Расписание ({when})"))

    # --- вопрос о расписании ---
    day = _find_day(t)
    if day is None:
        # «какое расписание» без дня -> сегодня
        day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    date_str = day.strftime("%Y-%m-%d")
    evs = events_for(date_str)
    when = _fmt_date(date_str)
    if not evs:
        return Reply(say=f"На {when} у тебя ничего не запланировано.",
                     widget=widget([], f"Расписание ({when})"))
    parts = []
    for e in evs:
        if e.get("time"):
            parts.append(f"в {e['time']} — {e['title']}")
        else:
            parts.append(e["title"])
    say = f"На {when}: " + "; ".join(parts) + "."
    return Reply(say=say, widget=widget(evs, f"Расписание ({when})"))
