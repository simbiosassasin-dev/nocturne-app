"""Тематические бейджи верификации профиля (Этап 13, Задача 1).

Расширяемый реестр ролей рядом с именем пользователя:

* ``youtube``  — подтверждённый YouTube-канал;
* ``tiktok``   — подтверждённый TikTok-профиль;
* ``musician`` — подтверждённый профиль музыканта (нота/пластинка/эквалайзер).

Хранятся в ``profile.json`` как ``verified_badges`` — упорядоченный список
``{"id": ..., "url": ...}``. Модуль чистый (без Qt/Flet), поэтому одинаково
используется десктопом, телефоном и при обмене карточками друзей.
"""
from . import store

BADGE_YOUTUBE = "youtube"
BADGE_TIKTOK = "tiktok"
BADGE_MUSICIAN = "musician"

# Порядок показа бейджей.
BADGE_ORDER = (BADGE_YOUTUBE, BADGE_TIKTOK, BADGE_MUSICIAN)

# Расширяемый реестр: добавить новую роль — значит добавить запись сюда.
BADGE_REGISTRY = {
    BADGE_YOUTUBE: {
        "id": BADGE_YOUTUBE,
        "label": "YouTube",
        "glyph": "▶",                       # фирменная красная кнопка YouTube
        "tooltip": "Подтверждённый профиль YouTube",
        "color": "#FF0033",                 # YouTube red
        "fg": "#FFFFFF",
        "url_hint": "https://youtube.com/@ваш-канал",
        "opens": "url",
    },
    BADGE_TIKTOK: {
        "id": BADGE_TIKTOK,
        "label": "TikTok",
        "glyph": "♪",                       # фирменная нота TikTok
        "tooltip": "Подтверждённый профиль TikTok",
        "color": "#0B0B0E",                 # TikTok black
        "fg": "#25F4EE",                    # TikTok cyan (второй акцент — #FE2C55)
        "accent": "#FE2C55",
        "url_hint": "https://www.tiktok.com/@ваш-ник",
        "opens": "url",
    },
    BADGE_MUSICIAN: {
        "id": BADGE_MUSICIAN,
        "label": "Музыкант",
        "glyph": "♫",                       # нота/эквалайзер
        "tooltip": "Подтверждённый профиль музыканта",
        "color": "#C9A24B",                 # nocturne gold
        "fg": "#1A1208",
        "url_hint": "",
        "opens": "music",                   # клик ведёт в раздел «Моя музыка»
    },
}

MAX_URL_LEN = 240


def meta(badge_id):
    """Метаданные бейджа по id (или None для неизвестной роли)."""
    return BADGE_REGISTRY.get(str(badge_id or ""))


def _clean_url(value):
    url = str(value or "").strip()
    if not url:
        return ""
    if len(url) > MAX_URL_LEN:
        url = url[:MAX_URL_LEN]
    # Разрешаем только http(s)-ссылки и относительные плейсхолдеры без пробелов.
    if " " in url:
        url = url.split()[0]
    if url and not (url.startswith("http://") or url.startswith("https://")):
        # пользователь мог ввести youtube.com/@x без схемы
        if "." in url and not url.startswith(("mailto:", "tel:")):
            url = "https://" + url
    return url


def normalize_badges(raw):
    """Приводит произвольное хранилище к списку ``{"id","url"}`` в порядке реестра.

    Принимает:
      * список строк ``["youtube"]``;
      * список словарей ``[{"id": "youtube", "url": "..."}]``;
      * словарь ``{"youtube": "https://...", "tiktok": true}``.
    Неизвестные id и дубликаты отбрасываются.
    """
    entries = []
    if isinstance(raw, dict):
        for bid, val in raw.items():
            if isinstance(val, dict):
                entries.append({"id": bid, "url": val.get("url") or val.get("link") or ""})
            else:
                entries.append({"id": bid, "url": val if isinstance(val, str) else ""})
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, str):
                entries.append({"id": item, "url": ""})
            elif isinstance(item, dict):
                entries.append({"id": item.get("id") or item.get("type") or "",
                                "url": item.get("url") or item.get("link") or ""})
    by_id = {}
    for e in entries:
        bid = str(e.get("id") or "").strip().lower()
        if bid not in BADGE_REGISTRY:
            continue
        url = _clean_url(e.get("url"))
        if bid in by_id:
            # дубликат: сохраняем непустую ссылку, если первая запись была без неё
            if not by_id[bid]["url"] and url:
                by_id[bid]["url"] = url
            continue
        by_id[bid] = {"id": bid, "url": url}
    return [dict(by_id[bid]) for bid in BADGE_ORDER if bid in by_id]


def get_badges(profile=None):
    """Бейджи из переданного профиля или из profile.json."""
    if profile is None:
        try:
            profile = store.load_profile()
        except Exception:
            profile = {}
    return normalize_badges((profile or {}).get("verified_badges"))


def save_badges(badges):
    """Сохраняет нормализованный список бейджей в profile.json и возвращает его."""
    clean = normalize_badges(badges)
    pr = store.load_profile()
    pr["verified_badges"] = clean
    store.save_profile(pr)
    return clean


def badges_for_exchange(profile=None):
    """Компактная копия для карточки друга / P2P-обмена."""
    return [{"id": b["id"], "url": b.get("url", "")} for b in get_badges(profile)]


def badge_tooltip(badge_id):
    m = meta(badge_id)
    return m["tooltip"] if m else "Подтверждённый профиль"
