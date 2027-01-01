"""Умный собеседник Hollow Guide (онлайн ИИ + поиск в сети / офлайн шаблоны)."""
import json
import random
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
        "Nocturne хранит все данные локально на твоём устройстве. Чтобы добавить друга, передай ему свой короткий Nocturne ID (NCT-XXXX-XXXX) из профиля.",
        "В Nocturne можно слушать музыку, обмениваться постами в локальной сети и синхронизировать ПК с телефоном во вкладке «Синхронизация».",
    ],
    "music": [
        "Добавь любимые треки в карточку «Музыка» в профиле или открой вкладку «Поиск», чтобы найти композиции.",
        "Музыка в Nocturne работает даже без сети, если треки сохранены локально.",
    ],
    "default": [
        "Сейчас нет подключения к ИИ-серверу, поэтому я отвечаю в офлайн-режиме. Могу подсказать по функциям Nocturne или просто составить компанию!",
        "Сигнал из внешнего мира сейчас слабый — общаюсь локально. Спроси меня про друзей, музыку или синхронизацию!",
        "Я рядом! Пока онлайн-модуль недоступен, но как только появится связь, смогу отвечать на любые вопросы.",
    ],
}

SYSTEM_PROMPT = (
    "Ты — Hollow Guide, дружелюбный и харизматичный цифровой проводник в приложении Nocturne "
    "(связанном с атмосферной инди-игрой Hollow Smile). Отвечай на русском языке, живо, "
    "кратко (2–4 предложения), по существу, как умный и тёплый собеседник."
)


def _wiki_snippet(query, timeout=2.0):
    q = str(query or "").strip()
    if len(q) < 4 or len(q) > 100:
        return ""
    try:
        search_url = (
            "https://wikipedia.org"
            + urllib.parse.quote(q)
        )
        req = urllib.request.Request(search_url, headers={"User-Agent": "NocturneApp/2.15"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        if isinstance(data, list) and len(data) >= 4 and data[1]:
            title = data[1][0]
            sum_url = "https://wikipedia.org" + urllib.parse.quote(title)
            req2 = urllib.request.Request(sum_url, headers={"User-Agent": "NocturneApp/2.15"})
            with urllib.request.urlopen(req2, timeout=timeout) as resp2:
                sdata = json.loads(resp2.read().decode("utf-8", "ignore"))
            return str(sdata.get("extract") or "").strip()[:450]
    except Exception:
        pass
    return ""


def _online_chat(user_text, history=None, timeout=5.0):
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    wiki = _wiki_snippet(user_text)
    if wiki:
        messages.append({
            "role": "system",
            "content": f"Справка из Википедии по запросу пользователя: {wiki}",
        })
    for m in (history or [])[-6:]:
        if not isinstance(m, dict):
            continue
        t = str(m.get("text") or "").strip()
        if t:
            messages.append({
                "role": "user" if m.get("me") else "assistant",
                "content": t[:400],
            })
    if not messages or messages[-1].get("content") != user_text:
        messages.append({"role": "user", "content": str(user_text or "")[:600]})

    payload = json.dumps({
        "model": "openai",
        "messages": messages,
        "seed": random.randint(1, 99999),
    }, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        "https://pollinations.ai",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "NocturneApp/2.15",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "ignore").strip()
    data = json.loads(raw)
    reply = (
        data.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
        .strip()
    )
    if not reply:
        raise ValueError("empty_reply")
    return reply[:1200]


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
    if q:
        try:
            text = _online_chat(q, history=history)
            low = q.lower()
            sticker = ("hollow_smile_solo", "01_privet") if any(
                w in low for w in ("привет", "здравствуй", "хай", "ку")
            ) else None
            return {"text": text, "sticker": sticker, "online": True}
        except Exception:
            pass
    text, sticker = _offline_reply(q, idx=idx)
    return {"text": text, "sticker": sticker, "online": False}
