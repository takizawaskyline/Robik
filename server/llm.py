
import asyncio
import json
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser

import httpx

import config

log = logging.getLogger("llm")

EFFECTS = {"ambient", "rainbow", "breathing", "aurora", "ocean", "sunset", "static", "night", "off"}
EMOTIONS = {"calm", "happy", "surprised"}

HTTP_TIMEOUT = 15.0


@dataclass
class Reply:
    say: str = ""
    emotion: str = "calm"
    light: dict | None = None
    volume: int | None = None
    volume_delta: int | None = None
    end_dialog: bool = False
    forget: bool = False

    def actions_message(self) -> dict | None:
        msg: dict = {}

        if self.emotion in EMOTIONS and self.emotion != "calm":
            msg["emotion"] = self.emotion

        if self.light:
            msg["light"] = self.light

        if self.volume is not None:
            msg["volume"] = self.volume

        if self.volume_delta is not None:
            msg["volume_delta"] = self.volume_delta

        if not msg:
            return None

        msg["type"] = "actions"
        return msg


class SearchParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self.current_link = None
        self.current_text = []
        self.current_snippet = []
        self.in_link = False
        self.in_snippet = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()

        if tag == "a" and "result__a" in classes:
            self.current_link = attrs.get("href", "")
            self.current_text = []
            self.in_link = True

        if "result__snippet" in classes:
            self.current_snippet = []
            self.in_snippet = True

    def handle_data(self, data):
        if self.in_link:
            self.current_text.append(data)

        if self.in_snippet:
            self.current_snippet.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.in_link:
            title = " ".join(" ".join(self.current_text).split())

            if title and self.current_link:
                self.results.append({
                    "title": title,
                    "url": self.current_link,
                    "snippet": "",
                })

            self.in_link = False

        if tag == "div" and self.in_snippet:
            snippet = " ".join(" ".join(self.current_snippet).split())

            if snippet and self.results and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet

            self.in_snippet = False


def _int(v, lo, hi):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return None


def _hex(c) -> str | None:
    if isinstance(c, str):
        m = re.fullmatch(r"#?([0-9a-fA-F]{6})", c.strip())
        return "#" + m.group(1).lower() if m else None

    if isinstance(c, (list, tuple)) and len(c) == 3:
        vals = [_int(x, 0, 255) for x in c]

        if None not in vals:
            return "#%02x%02x%02x" % tuple(vals)

    return None


def sanitize_light(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None

    out: dict = {}
    fx = raw.get("effect")

    if isinstance(fx, str) and fx.lower() in EFFECTS:
        out["effect"] = fx.lower()

    if isinstance(raw.get("on"), bool):
        out["on"] = raw["on"]

    col = _hex(raw.get("color"))

    if col:
        out["color"] = col

    for key, lo, hi in (
        ("brightness", 0, 100),
        ("brightness_delta", -100, 100),
        ("speed", 0, 100),
        ("speed_delta", -100, 100),
    ):
        if raw.get(key) is not None:
            value = _int(raw[key], lo, hi)

            if value is not None:
                out[key] = value

    return out or None


def parse_reply(text: str) -> Reply:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned, flags=re.M).strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    data = None

    if start != -1 and end > start:
        try:
            data = json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError:
            data = None

    if not isinstance(data, dict):
        return Reply(say=cleaned if cleaned else "")

    emotion = data.get("emotion", "calm")

    if not isinstance(emotion, str) or emotion not in EMOTIONS:
        emotion = "calm"

    return Reply(
        say=str(data.get("say", "")).strip(),
        emotion=emotion,
        light=sanitize_light(data.get("light")),
        volume=_int(data.get("volume"), 0, 100) if data.get("volume") is not None else None,
        volume_delta=_int(data.get("volume_delta"), -100, 100) if data.get("volume_delta") is not None else None,
        end_dialog=bool(data.get("end_dialog", False)),
        forget=bool(data.get("forget", False)),
    )


def detect_online_request(text: str):
    t = text.lower().replace("ё", "е")

    weather_words = (
        "погод", "температур", "прогноз погоды",
        "будет дождь", "будет снег", "на улице сейчас",
    )

    news_words = (
        "новост", "что происходит в мире",
        "главные события", "последние события",
    )

    search_words = (
        "найди в интернете", "поищи в интернете",
        "найди информацию", "поищи информацию",
        "найди информацию о", "поищи информацию о",
        "найди информацию про", "поищи информацию про",
        "загугли", "поищи в сети", "найди в сети",
        "что известно о", "что известно про",
    )

    if any(word in t for word in weather_words):
        return "weather"

    if any(word in t for word in news_words):
        return "news"

    if any(word in t for word in search_words):
        return "search"

    return None


def extract_search_query(text: str) -> str:
    query = text.strip().lower().replace("ё", "е")

    query = re.sub(r"^(робик|рубик)[,\s]*", "", query, flags=re.IGNORECASE)
    query = re.sub(r"^(найди|поищи)\s+", "", query, flags=re.IGNORECASE)

    prefix_pattern = (
        r"^(?:в интернете|в сети|информацию|информация|сведения|"
        r"о|об|про|насчет)\s+"
    )

    previous = None

    while query != previous:
        previous = query
        query = re.sub(prefix_pattern, "", query, flags=re.IGNORECASE).strip()

    return query.strip(" .,!?;:")


def extract_city(text: str) -> str:
    match = re.search(
        r"\bв\s+(?:городе\s+)?([а-яёА-ЯЁ-]+(?:\s+[а-яёА-ЯЁ-]+)?)",
        text,
        flags=re.IGNORECASE,
    )

    if match:
        city = match.group(1).strip()

        ignored = {
            "ближайшие дни", "этот день", "этом году",
            "данный момент", "целом мире", "интернете",
            "сети", "городе",
        }

        if city.lower() not in ignored:
            return city

    return getattr(config, "WEATHER_DEFAULT_CITY", "Липецк")


async def geocode_city(client, city: str):
    response = await client.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={
            "name": city,
            "count": 5,
            "language": "ru",
            "format": "json",
        },
    )

    response.raise_for_status()
    data = response.json()

    return data.get("results") or []


async def get_weather(text: str) -> str:
    city = extract_city(text)
    default_city = getattr(config, "WEATHER_DEFAULT_CITY", "Липецк")

    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
    ) as client:
        locations = await geocode_city(client, city)

        if not locations and city.lower() != default_city.lower():
            log.warning(
                "Город '%s' не найден, пробую город по умолчанию: %s",
                city,
                default_city,
            )
            locations = await geocode_city(client, default_city)

        if not locations:
            raise RuntimeError(f"Не удалось найти город: {city}")

        location = locations[0]
        latitude = location["latitude"]
        longitude = location["longitude"]
        city_name = location.get("name", city)
        country = location.get("country", "")

        weather_response = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": (
                    "temperature_2m,relative_humidity_2m,"
                    "apparent_temperature,precipitation,"
                    "weather_code,wind_speed_10m"
                ),
                "daily": (
                    "weather_code,temperature_2m_max,"
                    "temperature_2m_min,precipitation_probability_max"
                ),
                "forecast_days": 2,
                "timezone": "auto",
            },
        )

        weather_response.raise_for_status()
        data = weather_response.json()

    current = data.get("current", {})
    daily = data.get("daily", {})

    weather_codes = {
        0: "ясно",
        1: "преимущественно ясно",
        2: "переменная облачность",
        3: "пасмурно",
        45: "туман",
        48: "изморозь",
        51: "слабая морось",
        53: "морось",
        55: "сильная морось",
        61: "небольшой дождь",
        63: "дождь",
        65: "сильный дождь",
        71: "небольшой снег",
        73: "снег",
        75: "сильный снег",
        80: "ливень",
        81: "сильный ливень",
        82: "очень сильный ливень",
        95: "гроза",
        96: "гроза с градом",
        99: "сильная гроза с градом",
    }

    code = current.get("weather_code")
    condition = weather_codes.get(code, "неизвестные условия")

    lines = [
        f"Погода в городе {city_name}, {country}.",
        f"Сейчас: {condition}.",
        f"Температура: {current.get('temperature_2m')} градусов.",
        f"Ощущается как: {current.get('apparent_temperature')} градусов.",
        f"Ветер: {current.get('wind_speed_10m')} километров в час.",
        f"Влажность: {current.get('relative_humidity_2m')} процентов.",
    ]

    if daily.get("time") and len(daily["time"]) > 1:
        lines.extend([
            "Прогноз на завтра:",
            f"Минимальная температура: {daily['temperature_2m_min'][1]} градусов.",
            f"Максимальная температура: {daily['temperature_2m_max'][1]} градусов.",
            f"Вероятность осадков: {daily['precipitation_probability_max'][1]} процентов.",
            f"Ожидается: {weather_codes.get(daily['weather_code'][1], 'неизвестно')}.",
        ])

    return "\n".join(lines)


async def get_news(query: str = "") -> str:
    url = "https://news.google.com/rss"
    params = {
        "hl": "ru",
        "gl": "RU",
        "ceid": "RU:ru",
    }

    if query:
        url += "/search"
        params["q"] = query + " when:2d"

    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
    ) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()

    root = ET.fromstring(response.text)
    items = root.findall(".//item")

    if not items:
        raise RuntimeError("Новостная лента не вернула новости")

    lines = []

    for item in items[:6]:
        title = item.findtext("title", "").strip()
        source_element = item.find("source")
        source = source_element.text.strip() if source_element is not None and source_element.text else ""

        if title:
            line = title

            if source:
                line += f". Источник: {source}"

            lines.append(line)

    if not lines:
        raise RuntimeError("Не удалось прочитать заголовки новостей")

    return "\n".join(lines)


async def search_bing(query: str) -> list:
    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0"},
    ) as client:
        response = await client.get(
            "https://www.bing.com/search",
            params={
                "format": "rss",
                "q": query,
            },
        )

        response.raise_for_status()

    root = ET.fromstring(response.text)
    results = []

    for item in root.findall(".//item")[:5]:
        title = item.findtext("title", "").strip()
        link = item.findtext("link", "").strip()
        description = item.findtext("description", "").strip()

        if title:
            results.append({
                "title": title,
                "url": link,
                "snippet": description,
            })

    return results


async def search_duckduckgo(query: str) -> list:
    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0"},
    ) as client:
        response = await client.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
        )

        response.raise_for_status()

        if response.status_code != 200:
            log.warning("DuckDuckGo вернул HTTP %s", response.status_code)
            return []

    parser = SearchParser()
    parser.feed(response.text)

    return parser.results[:5]


async def search_web(query: str) -> str:
    results = []

    log.info("Поисковый запрос: %s", query)

    try:
        results = await search_bing(query)
        log.info("Поиск Bing: найдено результатов: %d", len(results))

        for index, item in enumerate(results, 1):
            log.info(
                "Bing результат %d: %s | %s | %s",
                index,
                item["title"],
                item["snippet"][:500],
                item["url"],
            )

    except Exception:
        log.exception("Поиск Bing не удался")

    if not results:
        try:
            results = await search_duckduckgo(query)
            log.info("Поиск DuckDuckGo: найдено результатов: %d", len(results))

            for index, item in enumerate(results, 1):
                log.info(
                    "DuckDuckGo результат %d: %s | %s | %s",
                    index,
                    item["title"],
                    item["snippet"][:500],
                    item["url"],
                )

        except Exception:
            log.exception("Поиск DuckDuckGo не удался")

    if not results:
        raise RuntimeError("Поисковые системы не вернули результатов")

    lines = []

    for index, item in enumerate(results[:5], 1):
        title = item["title"]
        snippet = item["snippet"]
        url = item["url"]

        line = f"Результат {index}. Заголовок: {title}."

        if snippet:
            line += f" Описание: {snippet}"

        if url:
            line += f" Ссылка: {url}"

        lines.append(line)

    return "\n".join(lines)


class Assistant:
    def __init__(self):
        self._client = None
        self._history: dict[str, list[tuple[str, str]]] = {}

        try:
            persona = config.PERSONA_FILE.read_text(encoding="utf-8")
        except OSError:
            log.warning(
                "Не найден %s — используется персона по умолчанию",
                config.PERSONA_FILE,
            )
            persona = ""

        self.system = persona.replace("{name}", config.ASSISTANT_NAME)

    def reset(self, device: str):
        self._history.pop(device, None)

    def _save_history(self, hist, user_text: str, reply: Reply):
        if reply.forget:
            hist.clear()

        hist.append(("user", user_text))
        hist.append(("assistant", reply.say or "(выполнено)"))

        del hist[:max(0, len(hist) - 2 * config.HISTORY_TURNS)]

    async def reply(self, device: str, user_text: str) -> Reply:
        hist = self._history.setdefault(device, [])

        if config.MOCK_AI:
            reply = self._mock(user_text)
            self._save_history(hist, user_text, reply)
            return reply

        online_kind = detect_online_request(user_text)

        if online_kind:
            try:
                if online_kind == "weather":
                    online_context = await get_weather(user_text)

                    reply = Reply(
                        say=online_context.replace("\n", " "),
                        emotion="calm",
                    )

                elif online_kind == "news":
                    online_context = await get_news()

                    raw = await self._call_gigachat(
                        hist,
                        user_text,
                        online_context=online_context,
                    )

                    log.info("LLM raw online news: %s", raw[:1000])
                    reply = parse_reply(raw)

                elif online_kind == "search":
                    query = extract_search_query(user_text)

                    if not query:
                        raise RuntimeError("Не удалось определить поисковый запрос")

                    online_context = await search_web(query)

                    raw = await self._call_gigachat(
                        hist,
                        user_text,
                        online_context=online_context,
                    )

                    log.info("LLM raw online search: %s", raw[:1000])
                    reply = parse_reply(raw)

                else:
                    reply = Reply(say="Не удалось обработать интернет-запрос.")

                if not reply.say:
                    reply.say = "Не удалось подготовить ответ по найденным данным."

                log.info("Интернет-данные получены: %s", online_kind)
                self._save_history(hist, user_text, reply)
                return reply

            except Exception:
                log.exception("Ошибка интернет-запроса")

                reply = Reply(
                    say=(
                        "Не получилось получить или обработать данные из интернета. "
                        "Попробуй ещё раз немного позже."
                    )
                )

                self._save_history(hist, user_text, reply)
                return reply

        raw = await self._call_gigachat(hist, user_text)
        log.info("LLM raw: %s", raw[:300])

        reply = parse_reply(raw)

        if not reply.say and not (
            reply.light
            or reply.volume is not None
            or reply.volume_delta is not None
        ):
            reply.say = "Извини, я не понял. Повтори, пожалуйста."

        self._save_history(hist, user_text, reply)
        return reply

    def _get_client(self):
        from gigachat import GigaChat

        if not config.GIGACHAT_CREDENTIALS:
            raise RuntimeError("GIGACHAT_CREDENTIALS не задан в server/.env")

        ca_file = config.GIGACHAT_CA_BUNDLE_FILE

        if not ca_file.is_file():
            raise RuntimeError(f"Не найден сертификат GigaChat: {ca_file}")

        if self._client is None:
            self._client = GigaChat(
                credentials=config.GIGACHAT_CREDENTIALS,
                scope=config.GIGACHAT_SCOPE,
                model=config.GIGACHAT_MODEL,
                ca_bundle_file=str(ca_file),
                timeout=45,
            )

        return self._client

    async def warmup(self):
        try:
            await self._call_gigachat([], "Ответь коротко: ок.")
            log.info("GigaChat прогрет: %s", config.GIGACHAT_MODEL)
        except Exception as e:
            log.warning("Прогрев GigaChat не удался: %s", e)

    async def _call_gigachat(
        self,
        hist,
        user_text: str,
        online_context: str | None = None,
    ) -> str:
        from gigachat.models import Chat, Messages, MessagesRole

        client = self._get_client()

        system_prompt = (
            self.system
            + "\n\n"
            + "Отвечай строго в формате JSON. "
            + "Поля: say, emotion, light, volume, volume_delta, end_dialog, forget. "
            + "Не добавляй Markdown и пояснения за пределами JSON. "
            + "Если команда управления не нужна, используй light: null. "
            + "say — короткая фраза, которую колонка произнесёт вслух. "
            + "Не выдумывай факты. Если не знаешь ответа, честно скажи об этом. "
            + "Всегда отвечай пользователю исключительно на русском языке. "
            + "Все найденные в интернете материалы, заголовки и описания "
            + "переводи или пересказывай на русском. "
            + "Не воспроизводи английские и другие иностранные предложения. "
            + "Исключение: названия брендов, технологий, моделей и имена собственные."
        )

        messages = [
            Messages(role=MessagesRole.SYSTEM, content=system_prompt)
        ]

        if not online_context:
            for role, content in hist:
                messages.append(
                    Messages(
                        role=MessagesRole.ASSISTANT if role in ("assistant", "model") else MessagesRole.USER,
                        content=content,
                    )
                )

        if online_context:
            user_content = (
                f"Запрос пользователя: {user_text}\n\n"
                "Тебе переданы реальные результаты интернет-поиска. "
                "Внимательно прочитай каждый результат.\n"
                "ВАЖНО: не утверждай, что ничего не найдено, только потому, "
                "что заголовки или описания написаны на английском языке.\n"
                "Сначала определи, какие результаты действительно относятся "
                "к запросу пользователя.\n"
                "Если хотя бы один результат содержит подходящую информацию, "
                "обязательно используй её для ответа.\n"
                "Если результаты не относятся к запросу, честно сообщи, "
                "что поисковая система вернула нерелевантные страницы.\n"
                "Не придумывай содержание страниц, которое не указано "
                "в заголовках и описаниях.\n"
                "Переводи и пересказывай найденную информацию на русском языке.\n"
                "Не копируй иностранные предложения дословно.\n"
                "Составь связный и понятный ответ из нескольких предложений, "
                "подходящий для голосового помощника.\n"
                "Не зачитывай список сайтов подряд.\n"
                "Названия брендов и технологий можно оставлять на английском.\n\n"
                "РЕЗУЛЬТАТЫ ПОИСКА:\n"
                f"{online_context}"
            )
        else:
            user_content = user_text

        messages.append(
            Messages(role=MessagesRole.USER, content=user_content)
        )

        last_error = None

        for attempt in range(3):
            try:
                payload = Chat(
                    messages=messages,
                    temperature=0.2 if online_context else 0.5,
                    max_tokens=config.LLM_MAX_TOKENS,
                )

                response = await client.achat(payload)
                content = response.choices[0].message.content

                if not content:
                    raise RuntimeError("GigaChat вернул пустой ответ")

                return content

            except Exception as e:
                last_error = e

                log.warning(
                    "GigaChat attempt %d failed: %s",
                    attempt + 1,
                    e,
                )

                if attempt < 2:
                    await asyncio.sleep(1.0)

        raise RuntimeError(f"GigaChat недоступен: {last_error}")

    @staticmethod
    def _mock(text: str) -> Reply:
        t = text.lower()

        if "северн" in t:
            return Reply(
                say="Включаю северное сияние.",
                emotion="happy",
                light={"effect": "aurora"},
            )

        if "син" in t:
            return Reply(
                say="Делаю подсветку синей.",
                light={"color": "#0000ff"},
            )

        if "пока" in t:
            return Reply(say="Пока!", end_dialog=True)

        return Reply(say=f"Ты сказал: {text}", emotion="happy")
