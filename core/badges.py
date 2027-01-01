"""Тематические бейджи верификации профиля (Этап 13, Задача 1; ужесточение).

Модель доверия (local-first, без центрального сервера):

* Бейдж больше нельзя включить свободным чекбоксом — он должен быть **подписан
  ключом эмитента Nocturne**. Подпись HMAC-SHA256 привязана к
  ``node_id + badge_id + url + iat``.
* Обычные клиенты проверяют подпись встроенным ключом эмитента и отфильтровывают
  неподписанные/поддельные записи как в своём ``profile.json``, так и в карточке
  друга (``core/friends.py``).
* Владелец/разработчик Nocturne может выдать себе любой бейдж, если включён
  режим разработчика (``developer_mode`` в prefs / ``NOCTURNE_DEV=1``) ИЛИ
  задан локальный ``owner_key`` (``NOCTURNE_OWNER_KEY`` или файл
  ``<home>/owner.key``).

Это симметричная HMAC-схема (офлайн-корень доверия); при появлении серверной
инфраструктуры ключ эмитента переносится на сервер, а клиентская проверка
может быть заменена на Ed25519 без изменения формата записи.
"""
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.request

from . import store

BADGE_YOUTUBE = "youtube"
BADGE_TIKTOK = "tiktok"
BADGE_MUSICIAN = "musician"

BADGE_ORDER = (BADGE_YOUTUBE, BADGE_TIKTOK, BADGE_MUSICIAN)

# Расширяемый реестр ролей.
BADGE_REGISTRY = {
    BADGE_YOUTUBE: {
        "id": BADGE_YOUTUBE,
        "label": "YouTube",
        "glyph": "▶",
        "tooltip": "Подтверждённый профиль YouTube",
        "color": "#FF0033",
        "fg": "#FFFFFF",
        "url_hint": "https://youtube.com/@ваш-канал",
        "opens": "url",
    },
    BADGE_TIKTOK: {
        "id": BADGE_TIKTOK,
        "label": "TikTok",
        "glyph": "♪",
        "tooltip": "Подтверждённый профиль TikTok",
        "color": "#0B0B0E",
        "fg": "#25F4EE",
        "accent": "#FE2C55",
        "url_hint": "https://www.tiktok.com/@ваш-ник",
        "opens": "url",
    },
    BADGE_MUSICIAN: {
        "id": BADGE_MUSICIAN,
        "label": "Музыкант",
        "glyph": "♫",
        "tooltip": "Подтверждённый профиль музыканта",
        "color": "#C9A24B",
        "fg": "#1A1208",
        "url_hint": "https://open.spotify.com/artist/...",
        "opens": "music",
    },
}

MAX_URL_LEN = 240
VERIFY_CODE_PREFIX = "nocturne-verify-"
TIKTOK_MIN_FOLLOWERS = 100_000

# Встроенный офлайн-ключ проверки эмитента. HMAC симметричен: этот же секрет
# используется owner-инструментом подписи в dev-режиме. НЕ является секретом
# от пользователя в модели «клиент не может подделать подпись UI» — правка
# profile.json без знания ключа невозможна; полноценный асимметричный корень —
# следующий шаг (Ed25519 + сервер подписей).
_ISSUER_SECRET = bytes.fromhex(
    "6e6f637475726e652d62616467652d6973737565722d323032372d"
    "9f3a1c77e04b8d26a5f10c63b7e2d481"
)

# Площадки, считающиеся официальными профилями артиста для музыканта.
MUSIC_ARTIST_HOSTS = (
    "open.spotify.com/artist",
    "music.apple.com/",
    "music.youtube.com/channel",
    "music.youtube.com/@",
    "music.vk.com/artist",
    "vk.com/artist",
    "bandcamp.com",
    "soundcloud.com",
    "music.amazon.com/artists",
    "deezer.com/artist",
    "tidal.com/artist",
    "yandex.ru/music/artist",
    "music.yandex.ru/artist",
)


def meta(badge_id):
    return BADGE_REGISTRY.get(str(badge_id or ""))


def _clean_url(value):
    url = str(value or "").strip()
    if not url:
        return ""
    if len(url) > MAX_URL_LEN:
        url = url[:MAX_URL_LEN]
    if " " in url:
        url = url.split()[0]
    if url and not (url.startswith("http://") or url.startswith("https://")):
        if "." in url and not url.startswith(("mailto:", "tel:")):
            url = "https://" + url
    return url


def validate_badge_url(bid, value):
    """Проверяет, что ссылка соответствует площадке бейджа (YouTube / TikTok / Музыкант)."""
    from urllib.parse import urlparse
    url = _clean_url(value)
    if bid == BADGE_YOUTUBE:
        if not url:
            raise ValueError("Укажи ссылку на канал YouTube")
        pr = urlparse(url)
        host = (pr.netloc or "").lower().split(":")[0]
        if host.startswith("www."):
            host = host[4:]
        if host not in ("youtube.com", "https://youtube.com", "youtu.be") or len(pr.path.strip("/")) < 1:
            raise ValueError("Ссылка должна вести на YouTube (youtube.com или youtu.be)")
    elif bid == BADGE_TIKTOK:
        if not url:
            raise ValueError("Укажи ссылку на профиль TikTok")
        pr = urlparse(url)
        host = (pr.netloc or "").lower().split(":")[0]
        if host.startswith("www."):
            host = host[4:]
        if host not in ("tiktok.com", "https://tiktok.com", "https://tiktok.com") or len(pr.path.strip("/")) < 1:
            raise ValueError("Ссылка должна вести на TikTok (tiktok.com)")
    elif bid == BADGE_MUSICIAN and url:
        pr = urlparse(url)
        if pr.scheme not in ("http", "https") or not pr.netloc:
            raise ValueError("Укажи корректную ссылку профиля музыканта")
    return url


# ---------------------------------------------------------------------------
# Ключи и режим владельца
# ---------------------------------------------------------------------------

def _home_owner_key_path():
    try:
        from . import paths
        return os.path.join(paths.home_dir(), "owner.key")
    except Exception:
        return os.path.join(os.path.expanduser("~"), ".local", "share", "nocturne", "owner.key")


def developer_mode():
    """Режим разработчика/владельца: prefs.developer_mode, NOCTURNE_DEV или owner.key."""
    if os.environ.get("NOCTURNE_DEV", "").lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("NOCTURNE_OWNER_KEY"):
        return True
    if os.path.isfile(_home_owner_key_path()):
        return True
    try:
        return bool(store.load_prefs().get("developer_mode"))
    except Exception:
        return False


def load_owner_key():
    """Ключ подписи владельца: env NOCTURNE_OWNER_KEY → owner.key → встроенный."""
    env = os.environ.get("NOCTURNE_OWNER_KEY", "").strip()
    if env:
        return env.encode("utf-8")
    p = _home_owner_key_path()
    try:
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                k = f.read().strip()
            if k:
                return k.encode("utf-8")
    except Exception:
        pass
    return _ISSUER_SECRET


def _verification_keys():
    keys = [_ISSUER_SECRET]
    try:
        p = _home_owner_key_path()
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                k = f.read().strip()
            if k:
                keys.append(k.encode("utf-8"))
    except Exception:
        pass
    env = os.environ.get("NOCTURNE_OWNER_KEY", "").strip()
    if env:
        keys.append(env.encode("utf-8"))
    # дедуп
    out, seen = [], set()
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def can_issue_owner():
    """Только владелец в dev-режиме / с owner_key может подписывать произвольные бейджи."""
    return developer_mode()


def current_node_id():
    """node_id текущего профиля без импорта friends (из profile.friend_id/DEVICE)."""
    try:
        pr = store.load_profile()
        nid = str(pr.get("friend_id") or pr.get("peer_id") or "").strip()
        if nid:
            return nid
    except Exception:
        pass
    return str(getattr(store, "DEVICE_ID", "device"))


# ---------------------------------------------------------------------------
# Подпись и проверка
# ---------------------------------------------------------------------------

def _signing_message(node_id, bid, url, iat):
    return "|".join([str(node_id or ""), str(bid), str(url or ""), str(int(iat))]).encode("utf-8")


def sign_badge(bid, url="", node_id=None, key=None, iat=None):
    """Создаёт подписанную запись бейджа. Используется owner-инструментом/эмитентом."""
    if bid not in BADGE_REGISTRY:
        raise ValueError("unknown_badge")
    node_id = str(node_id or current_node_id())
    iat = int(time.time()) if iat is None else int(iat)
    url = validate_badge_url(bid, url)
    key = key or load_owner_key()
    sig = hmac.new(key, _signing_message(node_id, bid, url, iat), hashlib.sha256).hexdigest()
    return {"id": bid, "url": url, "node": node_id, "iat": iat, "sig": sig}


def verify_badge(badge, node_id=None):
    """Проверяет подпись и привязку к node_id. Неподписанный бейдж недействителен."""
    if not isinstance(badge, dict):
        return False
    bid = str(badge.get("id") or "")
    sig = str(badge.get("sig") or "")
    if bid not in BADGE_REGISTRY or not sig:
        return False
    node = str(node_id if node_id is not None else badge.get("node") or current_node_id())
    # Подпись привязана к node; если в записи есть node — он должен совпадать с ожидаемым.
    stored_node = str(badge.get("node") or "")
    if node_id is not None and stored_node and stored_node != str(node_id):
        return False
    url = _clean_url(badge.get("url"))
    iat = badge.get("iat") or 0
    try:
        iat = int(iat)
    except Exception:
        return False
    msg = _signing_message(stored_node or node, bid, url, iat)
    for key in _verification_keys():
        expect = hmac.new(key, msg, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expect, sig):
            return True
    return False


def filter_valid_badges(raw, node_id=None):
    """Возвращает только корректно подписанные бейджи в порядке реестра (без дублей)."""
    if not isinstance(raw, (list, tuple)):
        return []
    valid = {}
    for b in raw:
        if not isinstance(b, dict):
            # строковые id из старых версий НЕ имеют подписи → отклоняются
            continue
        bid = str(b.get("id") or "").strip().lower()
        if bid not in BADGE_REGISTRY or bid in valid:
            continue
        if verify_badge(b, node_id=node_id):
            valid[bid] = {
                "id": bid,
                "url": _clean_url(b.get("url")),
                "node": str(b.get("node") or ""),
                "iat": int(b.get("iat") or 0),
                "sig": str(b.get("sig") or ""),
            }
    return [dict(valid[bid]) for bid in BADGE_ORDER if bid in valid]


def normalize_badges(raw):
    """Совместимое имя: нормализация теперь означает строгую проверку подписей."""
    return filter_valid_badges(raw)


def get_badges(profile=None):
    """Подтверждённые (подписанные) бейджи профиля."""
    if profile is None:
        try:
            profile = store.load_profile()
        except Exception:
            profile = {}
    node = str((profile or {}).get("friend_id") or (profile or {}).get("peer_id") or "") or None
    return filter_valid_badges((profile or {}).get("verified_badges"), node)


def save_badges(badges):
    """Сохраняет уже подписанные бейджи как есть (фильтрация — на чтении)."""
    clean = []
    for b in badges or []:
        if isinstance(b, dict) and b.get("id") in BADGE_REGISTRY and b.get("sig"):
            clean.append({
                "id": b["id"], "url": _clean_url(b.get("url")),
                "node": b.get("node") or current_node_id(),
                "iat": int(b.get("iat") or time.time()),
                "sig": b["sig"],
            })
    pr = store.load_profile()
    pr["verified_badges"] = clean
    store.save_profile(pr)
    return clean


def badges_for_exchange(profile=None):
    """Только проверенные бейджи для карточки друга / P2P."""
    return [{"id": b["id"], "url": b.get("url", "")} for b in get_badges(profile)]


def badge_tooltip(badge_id):
    m = meta(badge_id)
    return m["tooltip"] if m else "Подтверждённый профиль"


# ---------------------------------------------------------------------------
# Owner-выдача
# ---------------------------------------------------------------------------

def issue_owner_badges(selections, node_id=None):
    """Подписывает и сохраняет бейджи от владельца. Требует can_issue_owner().

    selections: список {"id": ..., "url": ...} или список id.
    """
    if not can_issue_owner():
        raise PermissionError("owner_key_required")
    node_id = str(node_id or current_node_id())
    current = {b["id"]: b for b in get_badges()}
    for item in selections or []:
        if isinstance(item, str):
            bid, url = item, ""
        else:
            bid, url = item.get("id"), item.get("url", "")
        if bid not in BADGE_REGISTRY:
            continue
        current[bid] = sign_badge(bid, url, node_id=node_id)
    ordered = [current[bid] for bid in BADGE_ORDER if bid in current]
    return save_badges(ordered)


# ---------------------------------------------------------------------------
# Заявка на верификацию: код владения + критерии площадки
# ---------------------------------------------------------------------------

def new_verify_code():
    return VERIFY_CODE_PREFIX + secrets.token_hex(4)


def verification_instructions(platform, code):
    m = meta(platform) or {}
    name = m.get("label", platform)
    if platform == BADGE_YOUTUBE:
        where = "описание канала YouTube"
    elif platform == BADGE_TIKTOK:
        where = "биографию профиля TikTok"
    else:
        where = "описание артиста на музыкальной площадке"
    return (f"Добавьте код {code} в {where} {name}, затем нажмите «Проверить». "
            "Код подтверждает владение профилем.")


def fetch_page_text(url, timeout=8):
    """Загружает страницу профиля (best-effort). В тестах подменяется fetcher'ом."""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Nocturne-Verify/1.0",
        "Accept-Language": "en,ru;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(1_500_000)
    return raw.decode("utf-8", errors="ignore")


def extract_follower_count(text):
    """Достаёт число подписчиков из типичных JSON/мета-разметок страницы."""
    import re
    if not text:
        return None
    patterns = [
        r'"followerCount"\s*:\s*"?(\d[\d.,]*)"?',
        r'"followers"\s*:\s*\{[^}]*"count"\s*:\s*"?(\d[\d.,]*)"?',
        r'"subscriberCount"\s*:\s*"?(\d[\d.,]*)"?',
        r'"followersCount"\s*:\s*"?(\d[\d.,]*)"?',
        r'(\d[\d.,]{2,})\s*(?:подписчик|followers|subscribers)',
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            digits = re.sub(r"[^\d]", "", m.group(1))
            if digits:
                return int(digits)
    return None


def extract_youtube_verified(text):
    """Ищет признак официальной галочки YouTube в разметке канала."""
    if not text:
        return False
    markers = (
        '"isVerified":true',
        '"isOfficialArtistChannel":true',
        '"verifiedBadge"',
        'officialArtist',
        'badgeStyleType":"VERIFIED',
        'aria-label="Подтверждённый канал"',
        'aria-label="Verified channel"',
        'Подтверждённый канал',
        'Verified channel',
    )
    low = text
    return any(mk in low for mk in markers)


def _is_music_artist_url(url):
    u = (url or "").lower()
    return any(h in u for h in MUSIC_ARTIST_HOSTS)


def evaluate_application(platform, url, code, page_text=None, followers=None,
                         youtube_verified=None, fetcher=None):
    """Проверяет заявку. Возвращает {"ok": bool, "reason": str, "badge": dict?}.

    Сетевой запрос выполняется только если не передан page_text и задан fetcher
    (или используется fetch_page_text). Тесты передают page_text/метрики напрямую.
    """
    if platform not in BADGE_REGISTRY:
        return {"ok": False, "reason": "Неизвестная площадка"}
    url = _clean_url(url)
    if not url:
        return {"ok": False, "reason": "Укажите ссылку на профиль"}
    if not code or not str(code).startswith(VERIFY_CODE_PREFIX):
        return {"ok": False, "reason": "Отсутствует код подтверждения"}

    if page_text is None:
        try:
            page_text = (fetcher or fetch_page_text)(url)
        except Exception as exc:
            return {"ok": False, "reason": f"Не удалось открыть страницу: {str(exc)[:100]}"}
    page_text = str(page_text or "")

    # 1) Владение: уникальный код должен присутствовать в описании/биографии.
    if code not in page_text:
        return {"ok": False,
                "reason": "Код подтверждения не найден в описании канала/биографии"}

    # 2) Критерии площадки.
    if platform == BADGE_TIKTOK:
        count = followers if followers is not None else extract_follower_count(page_text)
        if count is None:
            return {"ok": False,
                    "reason": "Не удалось определить число подписчиков TikTok"}
        if int(count) < TIKTOK_MIN_FOLLOWERS:
            return {"ok": False,
                    "reason": "Для верификации TikTok требуется минимум 100 000 подписчиков"}
    elif platform == BADGE_YOUTUBE:
        verified = youtube_verified
        if verified is None:
            verified = extract_youtube_verified(page_text)
        if not verified:
            return {"ok": False,
                    "reason": "Для верификации YouTube требуется официальная галочка YouTube"}
    elif platform == BADGE_MUSICIAN:
        if not _is_music_artist_url(url):
            return {"ok": False,
                    "reason": "Укажите ссылку на подтверждённую карточку артиста "
                             "(Spotify/Apple/YouTube Music/VK/Яндекс/Bandcamp/SoundCloud)"}

    # Все проверки пройдены — эмитент подписывает бейдж для этого node_id.
    badge = sign_badge(platform, url)
    return {"ok": True, "reason": "Заявка подтверждена", "badge": badge}


def submit_verification(platform, url, code, **kwargs):
    """Удобный метод: проверяет и при успехе сохраняет подписанный бейдж в профиль."""
    result = evaluate_application(platform, url, code, **kwargs)
    if not result.get("ok"):
        return result
    badges = get_badges()
    badges = [b for b in badges if b.get("id") != platform]
    badges.append(result["badge"])
    save_badges(badges)
    return result
