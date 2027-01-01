"""Умный собеседник Hollow Guide (онлайн поиск/диалог + офлайн шаблоны)."""
import json
import random
import re
import urllib.parse
import urllib.request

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
        "Здравствуй! Сеть сейчас недоступна, поэтому общаюсь в локальном режиме.",
    ],
    "mood": [
        "У меня всё тихо и атмосферно, как в лучшую ночь в Hollow Smile. А как твоё настроение?",
        "Отлично! Слежу за порядком в Nocturne и жду твоих историй.",
    ],
    "nocturne": [
        "Nocturne хранит все данные локально. Чтобы добавить друга, передай ему свой короткий Nocturne ID (NCT-XXXX-XXXX) из профиля.",
        "В Nocturne можно слушать музыку, обмениваться постами в локальной сети и синхронизировать ПК с телефоном во вкладке «Синхронизация».",
    ],
    "music": [
        "Добавь любимые треки в карточку «Музыка» в профиле или открой вкладку «Поиск», чтобы найти композиции.",
        "Музыка в Nocturne работает даже без сети, если треки сохранены локально.",
    ],
    "default": [
        "Сейчас нет подключения к интернету, поэтому я отвечаю по локальным шаблонам. Подключи сеть — и я смогу искать факты и болтать свободнее!",
        "Похоже, мы сейчас без сети — могу подсказать по функциям Nocturne или просто составить компанию!",
        "Сигнал из сети не проходит, но я рядом. Спроси меня про друзей, музыку или синхронизацию!",
    ],
}

UA = "NocturneApp/2.15 (Desktop; Linux)"


def _http_get_json(url, timeout=4.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def _check_online(timeout=2.5):
    """Быстрая проверка реального доступа в интернет."""
    for host, path in (("ru.wikipedia.org", "/w/api.php?action=query&meta=siteinfo&format=json"),
                       ("https://duckduckgo.com", "/?q=test&format=json")):
        try:
            url = urllib.parse.urlunsplit(("https", host, path.split("?")[0], path.split("?")[1], ""))
            _http_get_json(url, timeout=timeout)
            return True
        except Exception:
            continue
    return False


def _clean_query(text):
    q = str(text or "").strip()
    q = re.sub(
        r"^(привет|смайл|smile|hollow\s*guide|скажи|расскажи|найди|поищи|что\s+такое|кто\s+такой|кто\s+такая|загугли|погугли)[,\s!?:.-]+",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ?!.")
    return q or str(text or "").strip(" ?!.")


def _search_wikipedia(query, timeout=4.0):
    """Ищет статью в русской (а при неудаче — английской) Википедии."""
    q = _clean_query(query)
    if len(q) < 2:
        return ""
    for lang in ("ru", "en"):
        try:
            qs = urllib.parse.urlencode({
                "action": "query",
                "list": "search",
                "srsearch": q,
                "srlimit": 1,
                "format": "json",
            })
            url = urllib.parse.urlunsplit(("https", f"{lang}.wikipedia.org", "/w/api.php", qs, ""))
            data = _http_get_json(url, timeout=timeout)
            hits = data.get("query", {}).get("search") or []
            if not hits:
                continue
            title = hits[0].get("title") or ""
            if not title:
                continue
            qs2 = urllib.parse.urlencode({
                "action": "query",
                "prop": "extracts",
                "exintro": 1,
                "explaintext": 1,
                "exsentences": 3,
                "titles": title,
                "format": "json",
            })
            url2 = urllib.parse.urlunsplit(("https", f"{lang}.wikipedia.org", "/w/api.php", qs2, ""))
            data2 = _http_get_json(url2, timeout=timeout)
            pages = data2.get("query", {}).get("pages") or {}
            for pdata in pages.values():
                extract = str(pdata.get("extract") or "").strip()
                if extract:
                    return f"{title}: {extract[:550]}"
        except Exception:
            continue
    return ""


def _search_ddg(query, timeout=3.5):
    """Запрашивает краткую справку из DuckDuckGo Instant Answer API."""
    q = _clean_query(query)
    if len(q) < 2:
        return ""
    try:
        qs = urllib.parse.urlencode({"q": q, "format": "json", "no_html": 1, "skip_disambig": 1})
        url = urllib.parse.urlunsplit(("https", "https://duckduckgo.com", "/", qs, ""))
        data = _http_get_json(url, timeout=timeout)
        ans = str(data.get("AbstractText") or data.get("Answer") or "").strip()
        if ans:
            return ans[:550]
    except Exception:
        pass
    return ""


def _online_conversational_reply(user_text, history=None):
    """Формирует живой ответ собеседника с опорой на интернет-поиск."""
    raw = str(user_text or "").strip()
    low = raw.lower()

    # 1. Приветствия и смол-ток в онлайне
    if re.fullmatch(r"(привет|здравствуй|здравствуйте|хай|ку|здаров|smile|смайл)[!.,?\s]*", low):
        return random.choice([
            "Привет! Я в сети и готова поболтать или найти для тебя что-нибудь интересное. О чём поговорим?",
            "Привет, путник! Интернет на связи — спрашивай о чём угодно или просто расскажи, как проходит день.",
            "И тебе привет из Hollow Smile! Я онлайн — задавай любой вопрос.",
        ])

    if any(w in low for w in ("как дела", "как ты", "как жизнь", "что нового", "как настроение")):
        return random.choice([
            "У меня всё отлично — сеть ловит, фонари в Hollow Smile горят, я на связи! А у тебя как день проходит?",
            "Прекрасно! Готова искать для тебя факты в сети или просто поболтать. Что у тебя нового?",
        ])

    if any(w in low for w in ("кто ты", "что ты умеешь", "помощь", "help")):
        return (
            "Я Hollow Guide — твой цифровой проводник в Nocturne. "
            "Когда есть интернет, я могу искать информацию в сети и поддерживать беседу, "
            "а без сети подскажу по функциям приложения и отправлю стикеры."
        )

    # 2. Вопросы про само приложение Nocturne
    if any(w in low for w in ("nocturne", "ноктурн", "добавить друга", "nocturne id")):
        return random.choice(OFFLINE_TEMPLATES["nocturne"])

    # 3. Поиск фактической информации в сети (Википедия + DuckDuckGo)
    fact = _search_wikipedia(raw) or _search_ddg(raw)
    if fact:
        intro = random.choice([
            "Вот что я нашла в сети:\n",
            "Заглянула в энциклопедию — делюсь:\n",
            "По моим данным из сети:\n",
        ])
        return intro + fact

    # 4. Поддержание свободного диалога, если это не энциклопедический запрос
    if "?" in raw:
        return (
            f"Интересный вопрос про «{_clean_query(raw)}»! "
            "Точной справки в открытой энциклопедии с ходу не нашлось, но давай обсудим — что именно тебя в этом интересует?"
        )

    return random.choice([
        f"Поняла тебя! Расскажи подробнее, что думаешь об этом — я внимательно слушаю.",
        f"Звучит любопытно. Хочешь, поищу по этой теме факты в сети или просто обсудим?",
        f"Я на связи и читаю твои мысли. Продолжай — о чём ещё поговорим?",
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
    """Возвращает dict: {'text': str, 'sticker': tuple|None, 'online': bool}."""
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
