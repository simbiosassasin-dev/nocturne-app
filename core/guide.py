"""Умный собеседник Hollow Guide (онлайн поиск/диалог + офлайн шаблоны)."""
import json
import random
import re
import socket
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

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

def _check_online(timeout=1.8):
    """Быстрая проверка интернета через TCP-соединение."""
    for host, port in (("77.88.8.8", 53), ("1.1.1.1", 53), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except Exception:
            continue
    return False

def _clean_query(text):
    q = str(text or "").strip()
    q = re.sub(
        r"^(привет|смайл|smile|hollow\s*guide|скажи|расскажи|найди|поищи|загугли|погугли)[,\s!?:.-]+",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ?!.")
    return q or str(text or "").strip(" ?!.")

def _strip_tags(html_text):
    t = re.sub(r"<[^>]+>", " ", str(html_text or ""))
    t = (
        t.replace("&quot;", '"')
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&#39;", "'")
        .replace("&nbsp;", " ")
        .replace("&mdash;", "—")
        .replace("&ndash;", "–")
    )
    return re.sub(r"\s+", " ", t).strip()

def _search_facts(query, timeout=5.0):
    """Ищет реальные сниппеты в сети через DuckDuckGo HTML / Lite."""
    q = _clean_query(query)
    if len(q) < 2:
        return ""
    qs = urllib.parse.urlencode({"q": q, "kl": "ru-ru"})
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9",
    }
    u_html = "https://" + "html." + "duckduckgo.com" + "/html/?" + qs
    u_lite = "https://" + "lite." + "duckduckgo.com" + "/lite/?" + qs
    endpoints = [
        (u_html, r'class="result__snippet"[^>]*>(.*?)</a>'),
        (u_lite, r'class=["\']result-snippet["\'][^>]*>(.*?)</td>'),
    ]
    for url, pattern in endpoints:
        try:
            req = urllib.request.Request(url, method="GET", headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                html = resp.read().decode("utf-8", "ignore")
            snippets = re.findall(pattern, html, flags=re.S | re.I)
            cleaned = []
            for sn in snippets[:2]:
                st = _strip_tags(sn)
                if len(st) > 25 and st not in cleaned:
                    cleaned.append(st)
            if cleaned:
                return " ".join(cleaned)[:580]
        except Exception:
            continue
    return ""


def _online_conversational_reply(user_text, history=None):
    """Формирует живой ответ собеседника с опорой на интернет-поиск."""
    raw = str(user_text or "").strip()
    low = raw.lower()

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

    if any(w in low for w in ("nocturne", "ноктурн", "добавить друга", "nocturne id")):
        return random.choice(OFFLINE_TEMPLATES["nocturne"])

    fact = _search_facts(raw)
    if fact:
        intro = random.choice([
            "Вот что я нашла в сети:\n",
            "Заглянула в поиск — делюсь:\n",
            "По моим данным из сети:\n",
        ])
        return intro + fact

    if "?" in raw:
        return (
            f"Интересный вопрос про «{_clean_query(raw)}»! "
            "Точной справки в выдаче с ходу не нашлось, но давай обсудим — что именно тебя в этом интересует?"
        )

    return random.choice([
        "Поняла тебя! Расскажи подробнее, что думаешь об этом — я внимательно слушаю.",
        "Звучит любопытно. Хочешь, поищу по этой теме факты в сети или просто обсудим?",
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
