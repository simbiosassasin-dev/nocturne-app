"""Умный собеседник Hollow Guide (онлайн поиск, погода, факты, музыка + офлайн шаблоны)."""
import json
import random
import re
import socket
import time
import urllib.parse
import urllib.request

# Кэш результата проверки связи, чтобы каждое сообщение не инициировало
# до трёх socket-подключений подряд на медленной/фильтруемой сети.
_ONLINE_CACHE = {"ts": 0.0, "value": False}
_ONLINE_TTL = 10.0

OFFLINE_STICKERS = [
    ("hollow_smile_solo", "01_privet"),
    ("hollow_smile_solo", "16_ulybnis"),
    ("hollow_smile_solo", "19_hollow_smile"),
    ("hollow_smile_duo", "01_nu_privet"),
]

OFFLINE_TEMPLATES = {
    "greet": [
        "Привет! Я на связи, даже без интернета. О чём поболтаем?",
        "И тебе привет из сумрака Hollow Smile! Сейчас я в офлайне, но всегда готов подсказать по Nocturne.",
    ],
    "mood": [
        "У меня всё тихо и атмосферно, как в лучшую ночь в Hollow Smile. А как твоё настроение?",
        "Отлично! Слежу за порядком в Nocturne и жду твоих историй.",
    ],
    "nocturne": [
        "Nocturne хранит все данные локально. Чтобы добавить друга, передай ему свой короткий Nocturne ID (NCT-XXXX-XXXX) из профиля.",
        "В Nocturne можно слушать музыку и синхронизировать ПК с телефоном во вкладке «Синхронизация».",
    ],
    "music": [
        "Добавь любимые треки в карточку «Музыка» в профиле или открой вкладку «Поиск», чтобы найти композиции.",
    ],
    "default": [
        "Сейчас нет подключения к интернету, поэтому я отвечаю по локальным шаблонам. Подключи сеть — и я смогу смотреть погоду, искать факты и болтать свободнее!",
        "Сигнал из сети не проходит, но я рядом. Спроси меня про друзей, музыку или синхронизацию!",
    ],
}

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"

def _http_json(url, timeout=4.5):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

def _check_online(timeout=1.2, use_cache=True):
    now = time.time()
    if use_cache and now - float(_ONLINE_CACHE.get("ts") or 0.0) < _ONLINE_TTL:
        return bool(_ONLINE_CACHE.get("value"))
    ok = False
    for host, port in (("77.88.8.8", 53), ("1.1.1.1", 53), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                ok = True
                break
        except Exception:
            continue
    _ONLINE_CACHE["ts"] = now
    _ONLINE_CACHE["value"] = ok
    return ok

def _clean_query(text):
    q = str(text or "").strip()
    q = re.sub(
        r"^(привет|смайл|smile|hollow\s*guide|скажи|расскажи|найди|поищи|загугли|погугли|что\s+такое|кто\s+такой|кто\s+такая|кто\s+такие)[,\s!?:.-]+",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ?!.")
    return q or str(text or "").strip(" ?!.")

def _weather_reply(text):
    low = str(text or "").lower()
    if "погод" not in low and "температур" not in low:
        return ""
    m = re.search(r"(?:погод[ауеы]?|температур[ауеы]?)\s+(?:в|во|для)?\s*([а-яёa-z\-]{2,35})", low)
    city = m.group(1).strip(" ?!.") if m else "Новокузнецк"
    city_q = (city[:-1] if city.endswith("е") and len(city) > 4 else
              (city[:-1] + "ь" if city.endswith("и") and len(city) > 4 else city))
    try:
        geo_qs = urllib.parse.urlencode({"name": city_q, "count": 1, "language": "ru", "format": "json"})
        geo_url = "https://" + "geocoding-api." + "open-meteo.com" + "/v1/search?" + geo_qs
        geo = _http_json(geo_url, timeout=4.0)
        res = geo.get("results") or []
        if not res:
            return ""
        place = res[0]
        w_qs = urllib.parse.urlencode({
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "current": "temperature_2m,apparent_temperature,wind_speed_10m,weather_code",
            "wind_speed_unit": "ms",
        })
        w_url = "https://" + "api." + "open-meteo.com" + "/v1/forecast?" + w_qs
        cur = (_http_json(w_url, timeout=4.0).get("current")) or {}
        code = int(cur.get("weather_code") or 0)
        desc = (
            "ясно" if code == 0 else
            "переменная облачность" if code in (1, 2, 3) else
            "туман" if code in (45, 48) else
            "морось или дождь" if code in (51, 53, 55, 61, 63, 65, 80, 81, 82) else
            "снег" if code in (71, 73, 75, 77, 85, 86) else
            "гроза" if code >= 95 else "облачно"
        )
        return (
            f"Погода в городе {place.get('name') or city.capitalize()}: "
            f"сейчас {cur.get('temperature_2m')}°C (ощущается как {cur.get('apparent_temperature')}°C), "
            f"{desc}, ветер {cur.get('wind_speed_10m')} м/с."
        )
    except Exception:
        return ""

def _search_wikidata(query, timeout=4.0):
    q = _clean_query(query)
    if len(q) < 2:
        return ""
    try:
        qs = urllib.parse.urlencode({
            "action": "wbsearchentities",
            "search": q,
            "language": "ru",
            "uselang": "ru",
            "limit": 2,
            "format": "json",
        })
        url = "https://" + "www." + "wikidata.org" + "/w/api.php?" + qs
        hits = _http_json(url, timeout=timeout).get("search") or []
        lines = [f"{h['label']} — {h['description']}" for h in hits if h.get("label") and h.get("description")]
        if lines:
            return "Вот что я нашла в базе знаний:\n" + "; ".join(lines) + "."
    except Exception:
        pass
    return ""

def _search_music_hint(text):
    low = str(text or "").lower()
    if not any(w in low for w in ("песн", "трек", "музык", "послушать", "исполнител")):
        return ""
    q = re.sub(
        r"^(посоветуй|найди|включи|подбери|поищи|какую|какой|песню|трек|музыку|послушать)[,\s!?:.-]+",
        "",
        low,
    ).strip(" ?!.") or "hollow knight"
    try:
        qs = urllib.parse.urlencode({"q": q, "limit": 3})
        url = "https://" + "api." + "deezer.com" + "/search?" + qs
        tracks = []
        for t in (_http_json(url, timeout=4.0).get("data") or [])[:3]:
            title = t.get("title") or ""
            artist = ((t.get("artist") or {}).get("name")) or ""
            if title:
                tracks.append(f"«{artist} — {title}»" if artist else f"«{title}»")
        if tracks:
            return "Нашла в сети такие треки: " + ", ".join(tracks) + ". Можешь включить их во вкладке «Поиск»!"
    except Exception:
        pass
    return ""

def _online_conversational_reply(user_text, history=None):
    raw = str(user_text or "").strip()
    low = raw.lower()
    if re.fullmatch(r"(привет|здравствуй|здравствуйте|хай|ку|здаров|smile|смайл)[!.,?\s]*", low):
        return random.choice([
            "Привет! Я в сети и готова поболтать, подсказать погоду, найти треки или справку. О чём поговорим?",
            "Привет, путник! Интернет на связи — спрашивай о чём угодно или просто расскажи, как проходит день.",
            "И тебе привет из Hollow Smile! Я онлайн — задавай любой вопрос.",
        ])
    if any(w in low for w in ("как дела", "как ты", "как жизнь", "что нового", "как настроение")):
        return random.choice([
            "У меня всё отлично — сеть ловит, фонари в Hollow Smile горят, я на связи! А у тебя как день проходит?",
            "Прекрасно! Готова смотреть погоду, искать факты или просто поболтать. Что у тебя нового?",
        ])
    if any(w in low for w in ("кто ты", "что ты умеешь", "помощь", "help")):
        return (
            "Я Hollow Guide — твой цифровой проводник в Nocturne. "
            "Когда есть интернет, я могу подсказать погоду, найти справку по терминам и людям, "
            "посоветовать треки из сети и просто поболтать, а без сети работаю по локальным шаблонам."
        )
    if any(w in low for w in ("nocturne", "ноктурн", "добавить друга", "nocturne id")):
        return random.choice(OFFLINE_TEMPLATES["nocturne"])
    w_ans = _weather_reply(raw)
    if w_ans:
        return w_ans
    m_ans = _search_music_hint(raw)
    if m_ans:
        return m_ans
    f_ans = _search_wikidata(raw)
    if f_ans:
        return f_ans
    if "?" in raw:
        return (
            f"Любопытный вопрос про «{_clean_query(raw)}»! "
            "Давай обсудим — расскажи, что именно тебя в этом интересует?"
        )
    return random.choice([
        "Поняла тебя! Расскажи подробнее, что думаешь об этом — я внимательно слушаю.",
        "Звучит интересно. Хочешь, посмотрю погоду, найду музыку или просто поболтаем?",
        "Я на связи и читаю твои мысли. Продолжай — о чём ещё поговорим?",
    ])

def _offline_reply(user_text, idx=0):
    low = str(user_text or "").lower().strip()
    sticker = OFFLINE_STICKERS[idx % len(OFFLINE_STICKERS)]
    if any(w in low for w in ("привет", "здравствуй", "хай", "ку", "здаров", "доброе", "добрый")):
        return random.choice(OFFLINE_TEMPLATES["greet"]), sticker
    if any(w in low for w in ("как дела", "как ты", "что нового", "настроение")):
        return random.choice(OFFLINE_TEMPLATES["mood"]), None
    if any(w in low for w in ("друг", "друзья", "id", "код", "синхрон", "nocturne", "ноктурн")):
        return random.choice(OFFLINE_TEMPLATES["nocturne"]), None
    if any(w in low for w in ("музык", "трек", "песн", "плеер")):
        return random.choice(OFFLINE_TEMPLATES["music"]), None
    if not low:
        return "", sticker
    return random.choice(OFFLINE_TEMPLATES["default"]), (sticker if idx % 2 == 0 else None)

def generate_reply(user_text, history=None, idx=0):
    q = str(user_text or "").strip()
    if q and _check_online():
        try:
            text = _online_conversational_reply(q, history=history)
            low = q.lower()
            sticker = ("hollow_smile_solo", "01_privet") if any(
                w in low for w in ("привет", "здравствуй", "хай", "ку")
            ) else None
            return {"text": text, "sticker": sticker, "online": True}
        except Exception:
            pass
    text, sticker = _offline_reply(q, idx=idx)
    return {"text": text, "sticker": sticker, "online": False}
