"""Хранилище данных Nocturne: история, плейлисты, источники, настройки, статистика.

Все записи имеют uid / updated / device для безопасного объединения
между ПК и телефоном. Статистика всегда пересчитывается из истории,
поэтому после синхронизации она совпадает на обоих устройствах.
"""
import copy
import hashlib
import json
import os
import re
import socket
import threading
import time
import uuid

from . import paths

# Профиль (profile.json) — общий read-modify-write для UI и фоновых потоков
# (ответы ИИ-гида на телефоне). Блокировка исключает потерю сообщений при
# нескольких одновременных append.
_PROFILE_RW_LOCK = threading.RLock()
CHAT_HISTORY_LIMIT = 200

DEVICE_ID = os.environ.get("NOCTURNE_DEVICE") or socket.gethostname() or "device"
DEVICE_NAME = os.environ.get("NOCTURNE_DEVICE_NAME") or socket.gethostname() or "Устройство"


def b64d(b):
    import base64
    try:
        pad = "=" * (-len(b) % 4)
        try:
            return base64.urlsafe_b64decode(b + pad).decode("utf-8", "ignore")
        except Exception:
            return base64.b64decode(b + pad).decode("utf-8", "ignore")
    except Exception:
        return ""


def b64e(text):
    import base64
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode().rstrip("=")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return copy.deepcopy(default)


def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except Exception:
        pass
    tmp = path + ".tmp." + str(os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def text_write(path, text):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except Exception:
        pass
    tmp = path + ".tmp." + str(os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(str(text or ""))
    os.replace(tmp, path)


def text_read(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return default


def track_key(track):
    tid = str((track or {}).get("id") or "").strip()
    if tid:
        return tid
    url = str((track or {}).get("url") or "").strip()
    if url:
        return hashlib.sha1(url.encode("utf-8", "ignore")).hexdigest()[:16]
    return "t_" + uuid.uuid4().hex[:12]


def _stable_uid(*parts):
    raw = "|".join(str(x or "") for x in parts)
    return hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:20]


def norm_track(t):
    if not isinstance(t, dict):
        return {}
    key = track_key(t)
    return {
        "uid": str(t.get("uid") or _stable_uid("track", key, t.get("title"), t.get("artist"))),
        "id": str(t.get("id") or key),
        "title": str(t.get("title") or "Без названия"),
        "artist": str(t.get("artist") or ""),
        "url": str(t.get("url") or ""),
        "source": str(t.get("source") or ""),
        "page": str(t.get("page") or ""),
        "dur": int(t.get("dur") or 0),
        "thumb": str(t.get("thumb") or ""),
    }


def norm_history_item(it):
    if not isinstance(it, dict):
        return None
    key = track_key(it)
    ts = it.get("ts") or 0
    try:
        ts = int(ts)
    except Exception:
        ts = 0
    return {
        "uid": str(it.get("uid") or _stable_uid("hist", key, ts, it.get("title"))),
        "id": str(it.get("id") or key),
        "title": str(it.get("title") or "Без названия"),
        "artist": str(it.get("artist") or ""),
        "url": str(it.get("url") or ""),
        "source": str(it.get("source") or ""),
        "page": str(it.get("page") or ""),
        "dur": int(it.get("dur") or 0),
        "thumb": str(it.get("thumb") or ""),
        "ts": ts,
        "cached": bool(it.get("cached")),
        "cache_path": str(it.get("cache_path") or ""),
        "device": str(it.get("device") or DEVICE_ID),
        "updated": int(it.get("updated") or ts or int(time.time())),
    }


# --- История ---

def load_history():
    items = load_json(paths.HISTORY, None)
    if not isinstance(items, list):
        items = []
    out = []
    seen = set()
    for it in items:
        n = norm_history_item(it)
        if n and n["uid"] not in seen:
            seen.add(n["uid"])
            out.append(n)
    return out


def save_history(items):
    save_json(paths.HISTORY, items)
    # совместимость для телефона: дублируем в /tmp, если OWL ещё читает оттуда
    try:
        save_json(os.path.join(paths.LEGACY_TMP, "omusic-history.json"), items)
    except Exception:
        pass
    compute_analysis()


def add_history(track):
    items = load_history()
    key = track_key(track)
    now = int(time.time())
    entry = norm_history_item({
        **track,
        "ts": now,
        "updated": now,
        "device": DEVICE_ID,
        "cached": bool(track.get("cached")),
        "cache_path": str(track.get("cache_path") or ""),
    })
    out = [entry] + [it for it in items if it["id"] != key and _stable_uid("hist", key, it["ts"], it["title"]) != entry["uid"]]
    save_history(out[:paths.MAX_HISTORY])
    return entry


def clear_history():
    deleted = load_deleted()
    for it in load_history():
        deleted["history"].append(it["uid"])
    save_deleted(deleted)
    save_history([])


def del_history_item(key):
    items = load_history()
    kept = []
    for it in items:
        if str(it.get("id")) == key or it["uid"] == key or track_key(it) == key:
            load_deleted()["history"].append(it["uid"])
            continue
        kept.append(it)
    save_history(kept)


def compute_analysis():
    items = load_history()
    now = time.time()
    total = 0
    secs = 0
    today = 0
    week = 0
    cached_count = 0
    ac, asc, sc = {}, {}, {}
    for it in items:
        total += 1
        d = int(it.get("dur") or 0)
        secs += d
        ts = float(it.get("ts") or 0)
        if ts >= now - 86400:
            today += 1
        if ts >= now - 7 * 86400:
            week += 1
        if it.get("cached"):
            cached_count += 1
        a = str(it.get("artist") or "").strip() or "Неизвестный"
        ac[a] = ac.get(a, 0) + 1
        asc[a] = asc.get(a, 0) + d
        src = str(it.get("source") or "").strip() or "другое"
        sc[src] = sc.get(src, 0) + 1
    top = sorted(ac.items(), key=lambda x: (-x[1], x[0].lower()))[:10]
    data = {
        "total": total,
        "uniqueArtists": len(ac),
        "totalSeconds": secs,
        "today": today,
        "week": week,
        "cached": cached_count,
        "topArtists": [{"name": a, "count": c, "seconds": asc.get(a, 0)} for a, c in top],
        "topSources": [{"name": k, "count": v} for k, v in sorted(sc.items(), key=lambda x: -x[1])[:6]],
        "updated": int(now),
    }
    save_json(paths.ANALYSIS, data)
    try:
        save_json(os.path.join(paths.LEGACY_TMP, "omusic-analysis.json"), data)
    except Exception:
        pass
    return data


def analysis():
    return compute_analysis()


# --- Плейлисты ---

def load_playlists():
    items = load_json(paths.PLAYLISTS, None)
    if not isinstance(items, list):
        items = []
    out = []
    for p in items:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "")
        if not pid:
            continue
        its = [norm_track(t) for t in (p.get("items") or []) if isinstance(t, dict)]
        out.append({
            "uid": str(p.get("uid") or _stable_uid("pl", pid)),
            "id": pid,
            "name": str(p.get("name") or "Плейлист"),
            "items": its,
            "updated": int(p.get("updated") or 0),
            "deletedItems": list(p.get("deletedItems") or []),
            "isSmart": bool(p.get("isSmart")),
        })
    return out


def save_playlists(items):
    save_json(paths.PLAYLISTS, items)
    try:
        save_json(os.path.join(paths.LEGACY_TMP, "omusic-playlists.json"), items)
    except Exception:
        pass


def pl_create(name):
    pls = load_playlists()
    pid = "pl_" + uuid.uuid4().hex[:10]
    now = int(time.time())
    pls.insert(0, {"uid": _stable_uid("pl", pid), "id": pid, "name": (name or "Новый плейлист")[:60],
                   "items": [], "updated": now, "deletedItems": [], "isSmart": False})
    save_playlists(pls)
    return pid


def pl_delete(pid):
    deleted = load_deleted()
    for p in load_playlists():
        if str(p.get("id")) == str(pid):
            deleted["playlists"].append(p["uid"])
    save_deleted(deleted)
    save_playlists([p for p in load_playlists() if str(p.get("id")) != str(pid)])


def pl_rename(pid, name):
    pls = load_playlists()
    for p in pls:
        if str(p.get("id")) == str(pid):
            p["name"] = str(name or "")[:60]
            p["updated"] = int(time.time())
    save_playlists(pls)


def pl_add(pid, item):
    t = norm_track(item)
    if not t["url"] and not t["title"]:
        return False
    pls = load_playlists()
    for p in pls:
        if str(p.get("id")) == str(pid):
            if any(track_key(x) == track_key(t) for x in p["items"]):
                return False
            p["items"].append(t)
            p["updated"] = int(time.time())
            break
    save_playlists(pls)
    return True


def pl_remove(pid, key=None, index=None):
    pls = load_playlists()
    for p in pls:
        if str(p.get("id")) == str(pid):
            items = p["items"]
            idx = None
            if index is not None and str(index).isdigit():
                i = int(index)
                if 0 <= i < len(items):
                    idx = i
            if idx is None and key is not None:
                for i, x in enumerate(items):
                    if track_key(x) == str(key) or x["uid"] == str(key) or x["id"] == str(key):
                        idx = i
                        break
            if idx is not None:
                removed = items.pop(idx)
                p["deletedItems"].append(removed["uid"])
                p["updated"] = int(time.time())
            break
    save_playlists(pls)


def upsert_smart_playlist(pid, name, items):
    pls = [p for p in load_playlists() if p["id"] != pid]
    now = int(time.time())
    pls.insert(0, {"uid": _stable_uid("pl", pid), "id": pid, "name": name,
                   "items": [norm_track(t) for t in items if isinstance(t, dict)],
                   "updated": now, "deletedItems": [], "isSmart": True})
    save_playlists(pls)
    return len(pls[0]["items"])


# --- Источники ---

def load_sources():
    items = load_json(paths.SOURCES, None)
    if not isinstance(items, list):
        items = []
    out = []
    for s in items:
        if not isinstance(s, dict):
            continue
        out.append({
            "id": str(s.get("id") or _stable_uid("src", s.get("url"))),
            "url": str(s.get("url") or ""),
            "label": str(s.get("label") or ""),
            "count": int(s.get("count") or 0),
            "preview": list(s.get("preview") or []),
            "items": [norm_track(t) for t in (s.get("items") or []) if isinstance(t, dict)],
            "ts": int(s.get("ts") or 0),
            "updated": int(s.get("updated") or s.get("ts") or 0),
        })
    return out


def save_sources(items):
    save_json(paths.SOURCES, items)
    try:
        save_json(os.path.join(paths.LEGACY_TMP, "omusic-sources.json"), items)
    except Exception:
        pass


# --- Настройки и томбстоуны ---

DEFAULT_PREFS = {
    "theme": "gothic",
    "rune": "✦",
    "favGenres": "",
    "favArtists": "",
    "queueLimit": 12,
    "volume": 100,
    "sidebarBg": "hollow",               # hollow | custom | off
    "sidebarBgPath": "",                 # путь своей картинки фона сайдбара
    "adblock": True,                     # AdBlock в мини-браузере сервисов
}


def load_prefs():
    return {**DEFAULT_PREFS, **load_json(paths.PREFS, {})}


def save_prefs(prefs):
    save_json(paths.PREFS, {**load_prefs(), **prefs})


# --- Профиль (обложка, аватар, рамка, стена, чаты, имя, музыка, группы) ---

ABOUT_MAX_LEN = 5000

PROFILE_STATUSES = [
    {"id": "online", "label": "В сети", "icon": "●", "color": "#4ade80"},
    {"id": "dnd", "label": "Не беспокоить", "icon": "⛔", "color": "#f87171"},
    {"id": "away", "icon": "☾", "label": "Отошёл", "color": "#fbbf24"},
    {"id": "gaming", "icon": "🎮", "label": "В игре", "color": "#60a5fa"},
    {"id": "music", "icon": "♫", "label": "Слушаю музыку", "color": "#c084fc"},
    {"id": "invisible", "icon": "○", "label": "Невидимка", "color": "#9ca3af"},
]

PROFILE_EMBLEMS = {
    "none": {"id": "none", "title": "Без значка", "icon": "", "tier": "free"},
    "star": {"id": "star", "title": "Ночная звезда", "icon": "✦", "tier": "free"},
    "moon": {"id": "moon", "title": "Полумесяц", "icon": "☾", "tier": "free"},
    "vinyl": {"id": "vinyl", "title": "Винил", "icon": "◉", "tier": "free"},
    "crown": {"id": "crown", "title": "Корона", "icon": "♛", "tier": "free"},
    "hollow_smile": {
        "id": "hollow_smile",
        "title": "Hollow Smile (Персонаж)",
        "icon": "😈",
        "sticker_pack": "hollow_smile_solo",
        "sticker_id": "19_hollow_smile",
        "tier": "character",
    },
    "hollow_ritual": {
        "id": "hollow_ritual",
        "title": "Hollow Smile: Ритуал",
        "icon": "🕷",
        "sticker_pack": "hollow_smile_solo",
        "sticker_id": "01_hollow_smile",
        "tier": "character",
    },
}


def get_profile_emblem(emblem_id):
    eid = str(emblem_id or "none").strip()
    return PROFILE_EMBLEMS.get(eid) or PROFILE_EMBLEMS["none"]


DEFAULT_PROFILE = {
    "nick": "Избранное",
    "first_name": "",                    # Имя/Фамилия — Этап 6
    "last_name": "",
    "status": "В сети",
    "status_kind": "online",
    "about": "",
    "emblem": "none",                    # Значок профиля (бесплатный / с персонажем)
    "cover": {"kind": "gradient", "value": "blood"},
    "avatar": {"kind": "sticker", "pack": "hollow_smile_solo", "id": "19_hollow_smile"},
    "frame": "blood",
    "posts": [],
    "chats": {},
    "music": [],                         # личный плейлист профиля (Этап 6)
    "groups": [],                        # локальные группы/блоги (Этап 6)
    "friends": [],                       # друзья круга / P2P-контакты (Этап 8)
    "verified_badges": [],               # Этап 13: youtube/tiktok/musician + ссылки
}


def load_profile():
    data = load_json(paths.PROFILE, {})
    if not isinstance(data, dict):
        data = {}
    out = copy.deepcopy(DEFAULT_PROFILE)
    out.update(data)
    for key in ("cover", "avatar"):
        if not isinstance(out.get(key), dict):
            out[key] = copy.deepcopy(DEFAULT_PROFILE[key])
    if not isinstance(out.get("posts"), list):
        out["posts"] = []
    if not isinstance(out.get("chats"), dict):
        out["chats"] = {}
    # Этап 6: Имя/Фамилия, личная музыка, локальные группы
    out["first_name"] = str(out.get("first_name") or "")
    out["last_name"] = str(out.get("last_name") or "")
    if not isinstance(out.get("music"), list):
        out["music"] = []
    else:
        out["music"] = [norm_track(t) for t in out["music"] if isinstance(t, dict)]
    groups = []
    for g in out.get("groups") or []:
        if not isinstance(g, dict) or not g.get("id"):
            continue
        if not isinstance(g.get("posts"), list):
            g["posts"] = []
        g["name"] = str(g.get("name") or "Группа")
        g["desc"] = str(g.get("desc") or "")
        g["avatar"] = str(g.get("avatar") or "")
        g["posts"] = [p for p in g["posts"] if isinstance(p, dict)]
        groups.append(g)
    out["groups"] = groups
    friends = []
    for f in out.get("friends") or []:
        if not isinstance(f, dict) or not f.get("id") or str(f["id"]) == "me":
            continue
        rec = dict(f)
        rec["id"] = str(f["id"])
        rec["name"] = str(f.get("name") or f["id"])
        rec["confirmed"] = bool(f.get("confirmed"))
        rec["token"] = str(f.get("token") or "")
        rec["device"] = str(f.get("device") or "")
        friends.append(rec)
    out["friends"] = friends
    raw_badges = out.get("verified_badges")
    if not isinstance(raw_badges, list):
        out["verified_badges"] = []
    else:
        clean_badges = []
        for b in raw_badges:
            if isinstance(b, str) and b:
                # Старый формат без подписи: сохраняем как есть, но проверка
                # подлинности в core.badges всё равно его отклонит.
                clean_badges.append({"id": str(b), "url": ""})
            elif isinstance(b, dict) and b.get("id"):
                rec = dict(b)  # сохраняем sig/node/iat для HMAC-проверки
                rec["id"] = str(b["id"])
                rec["url"] = str(b.get("url") or "")[:240]
                clean_badges.append(rec)
        out["verified_badges"] = clean_badges
    out["about"] = str(out.get("about") or "")[:ABOUT_MAX_LEN]
    out["status"] = str(out.get("status") or "В сети")[:80]
    sk = str(out.get("status_kind") or "online").strip()
    valid_sk = {s["id"] for s in PROFILE_STATUSES}
    out["status_kind"] = sk if sk in valid_sk else "online"
    em = str(out.get("emblem") or "none").strip()
    out["emblem"] = em if em in PROFILE_EMBLEMS else "none"
    return out


def save_profile(data):
    with _PROFILE_RW_LOCK:
        if isinstance(data, dict):
            data = dict(data)
            if "about" in data:
                data["about"] = str(data.get("about") or "")[:ABOUT_MAX_LEN]
            if "status" in data:
                data["status"] = str(data.get("status") or "В сети")[:80]
            if "emblem" in data and str(data["emblem"]) not in PROFILE_EMBLEMS:
                data["emblem"] = "none"
        save_json(paths.PROFILE, data)


def append_chat_message(fid, msg, limit=CHAT_HISTORY_LIMIT):
    """Атомарно добавляет сообщение в чат профиля (под общей блокировкой).

    Возвращает True. Используется и desktop, и mobile, где ответ гида
    приходит из фонового потока: несколько потоков не перезапишут историю
    друг друга при read-modify-write profile.json."""
    fid = str(fid or "")
    if not fid or not isinstance(msg, dict):
        return False
    with _PROFILE_RW_LOCK:
        pr = load_profile()
        chats = pr.get("chats")
        if not isinstance(chats, dict):
            chats = {}
        thread = chats.get(fid)
        if not isinstance(thread, list):
            thread = []
        thread.append(msg)
        if limit and len(thread) > limit:
            thread = thread[-int(limit):]
        chats[fid] = thread
        pr["chats"] = chats
        save_profile(pr)
    return True


def profile_display_name(profile=None):
    """Имя и Фамилия из профиля; если не заданы — ник; иначе «Мой профиль».

    Общий хелпер (Этап 7): карточка «Друзья» на десктопе и Flet-версия
    показывают одно и то же имя вместо заглушки «Избранное / Я»."""
    pr = profile if isinstance(profile, dict) else load_profile()
    first = str(pr.get("first_name") or "").strip()
    last = str(pr.get("last_name") or "").strip()
    full = (first + " " + last).strip()
    if full:
        return full
    nick = str(pr.get("nick") or "").strip()
    # legacy-заглушки старой карточки больше не показываем
    if nick in ("Избранное", "Избранное / Я"):
        return "Мой профиль"
    return nick or "Мой профиль"


# --- Этап 6: личная музыка профиля ---

MUSIC_EXTS = (".mp3", ".flac", ".ogg", ".wav", ".m4a", ".opus", ".aac", ".mp4", ".webm")


def profile_music_dir():
    """Локальная папка личной музыки профиля (копии аудиофайлов)."""
    return paths.PROFILE_MUSIC


def _unique_path(directory, name):
    """Путь вида name.ext / name (2).ext — без перезаписи существующего."""
    base, ext = os.path.splitext(name)
    cand = os.path.join(directory, name)
    n = 1
    while os.path.exists(cand):
        n += 1
        cand = os.path.join(directory, f"{base} ({n}){ext}")
    return cand


def profile_add_music(profile, files):
    """Копирует аудиофайлы (.mp3/.flac/.ogg/.wav) в папку профиля
    и дописывает их в profile['music']. Возвращает добавленные треки."""
    import shutil
    dest_dir = profile_music_dir()
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except Exception:
        return []
    music = profile.setdefault("music", [])
    if not isinstance(music, list):
        music = profile["music"] = []
    have_names = {os.path.basename(str(t.get("url") or "")).lower()
                  for t in music if isinstance(t, dict)}
    added = []
    for src in files or []:
        src = str(src)
        if not os.path.isfile(src):
            continue
        if os.path.splitext(src)[1].lower() not in MUSIC_EXTS:
            continue
        base = os.path.basename(src)
        if base.lower() in have_names:       # уже добавлен — не дублируем
            continue
        try:
            target = _unique_path(dest_dir, base)
            shutil.copy2(src, target)
        except Exception:
            continue
        stem = os.path.splitext(os.path.basename(target))[0]
        artist, title = "", stem
        if " - " in stem:                    # «Исполнитель - Название»
            artist, title = (s.strip() for s in stem.split(" - ", 1))
        t = norm_track({
            "id": "pm_" + hashlib.sha1(target.encode("utf-8", "ignore")).hexdigest()[:14],
            "title": title or stem,
            "artist": artist,
            "url": target,
            "source": "Локальная папка",
        })
        music.append(t)
        have_names.add(base.lower())
        added.append(t)
    return added


def profile_music_alive(track):
    """Доступность трека: локальный файл должен существовать,
    http-ссылка считается доступной (проверяется при воспроизведении)."""
    url = str((track or {}).get("url") or "")
    if not url:
        return False
    if re.match(r"^https?://", url, re.I):
        return True
    return os.path.isfile(url)


# --- Этап 6: локальные группы (блоги/сообщества) ---

def profile_groups_dir():
    return paths.PROFILE_GROUPS


def profile_group_dir(gid):
    return os.path.join(paths.PROFILE_GROUPS, str(gid))


def profile_create_group(profile, name, desc="", avatar=""):
    """Создаёт локальную группу в профиле; аватар копируется
    в папку группы (profile_groups/<gid>/). Возвращает id."""
    gid = "g_" + uuid.uuid4().hex[:10]
    rec = {
        "id": gid,
        "name": str(name or "Новая группа")[:60],
        "desc": str(desc or "")[:300],
        "avatar": "",
        "cover": "",
        "subscribers": ["me"],
        "created": int(time.time()),
        "posts": [],
    }
    if avatar and os.path.isfile(avatar):
        try:
            import shutil
            dst_dir = profile_group_dir(gid)
            os.makedirs(dst_dir, exist_ok=True)
            rec["avatar"] = _copy_unique(dst_dir, avatar)
        except Exception:
            rec["avatar"] = ""
    profile.setdefault("groups", []).insert(0, rec)
    return gid


def _copy_unique(dst_dir, src):
    import shutil
    target = _unique_path(dst_dir, os.path.basename(src))
    shutil.copy2(src, target)
    return target


def profile_group(profile, gid):
    for g in profile.get("groups") or []:
        if str(g.get("id")) == str(gid):
            return g
    return None


def profile_group_delete(profile, gid):
    profile["groups"] = [g for g in profile.get("groups") or []
                         if str(g.get("id")) != str(gid)]


def profile_group_image(gid, src):
    """Картинка записи блога — копия в папку группы."""
    dst_dir = profile_group_dir(gid)
    os.makedirs(dst_dir, exist_ok=True)
    return _copy_unique(dst_dir, src)


def profile_group_set_media(profile, gid, avatar=None, cover=None):
    """Обновляет аватарку и/или обложку группы с копированием в profile_groups/<gid>/."""
    g = profile_group(profile, gid)
    if not g:
        return False
    dst_dir = profile_group_dir(gid)
    os.makedirs(dst_dir, exist_ok=True)
    if avatar is not None:
        g["avatar"] = _copy_unique(dst_dir, avatar) if (avatar and os.path.isfile(avatar)) else ""
    if cover is not None:
        g["cover"] = _copy_unique(dst_dir, cover) if (cover and os.path.isfile(cover)) else ""
    return True


def profile_group_subscribers(profile, gid):
    """Возвращает список ID подписчиков группы (минимум создатель 'me')."""
    g = profile_group(profile, gid)
    if not g:
        return []
    subs = g.get("subscribers")
    if not isinstance(subs, list):
        subs = ["me"]
        g["subscribers"] = subs
    return subs


def profile_group_toggle_sub(profile, gid, uid="me"):
    """Переключает подписку пользователя uid на группу. Возвращает (подписан_ли, всего)."""
    g = profile_group(profile, gid)
    if not g:
        return False, 0
    subs = list(profile_group_subscribers(profile, gid))
    uid = str(uid or "me")
    if uid in subs:
        subs.remove(uid)
        subscribed = False
    else:
        subs.append(uid)
        subscribed = True
    g["subscribers"] = subs
    return subscribed, len(subs)


def profile_group_add_post(profile, gid, post):
    g = profile_group(profile, gid)
    if not g:
        return None
    g.setdefault("posts", []).insert(0, post)
    return post


def profile_group_edit_post(profile, gid, pid, changes):
    g = profile_group(profile, gid)
    if not g:
        return False
    for p in g.get("posts") or []:
        if str(p.get("id")) == str(pid):
            p.update(changes)
            p["edited"] = int(time.time())
            return True
    return False


def profile_group_delete_post(profile, gid, pid):
    g = profile_group(profile, gid)
    if not g:
        return False
    before = len(g.get("posts") or [])
    g["posts"] = [p for p in g.get("posts") or [] if str(p.get("id")) != str(pid)]
    return len(g["posts"]) != before


# --- Этап 8: друзья круга и состояние «Ленты круга» / Историй ---

# Встроенные контакты круга (guide из локального чата — подтверждённый друг).
# Записи в profile["friends"] с тем же id переопределяют встроенные поля
# (например, можно снять confirmed или привязать token сопряжённого устройства).
BUILTIN_FRIENDS = [
    {"id": "guide", "name": "Hollow Guide", "confirmed": True,
     "builtin": True, "state": "game", "note": "В игре: Hollow Smile",
     "token": "", "device": ""},
]

DEFAULT_FEED = {
    "stories": [],          # активные истории (свои + друзей), TTL 24 ч
    "posts": [],            # посты ленты и синхронизированные посты/статусы друзей
    "viewed": [],           # id просмотренных историй
    "social": {},           # реакции/комментарии к постам стены/групп в контексте ленты
    "deleted": {"stories": {}, "posts": {}},   # tombstones id/uid -> ts удаления
}


def load_friends(profile=None):
    """Все друзья/контакты круга (без «me»): встроенные + из profile.json."""
    pr = profile if isinstance(profile, dict) else load_profile()
    custom = {str(f["id"]): f for f in (pr.get("friends") or [])
              if isinstance(f, dict) and f.get("id") and str(f["id"]) != "me"}
    out = []
    seen = set()
    for b in BUILTIN_FRIENDS:
        rec = dict(b)
        rec.update(custom.get(rec["id"], {}))
        rec["id"] = str(rec["id"])
        rec["confirmed"] = bool(rec.get("confirmed"))
        out.append(rec)
        seen.add(rec["id"])
    for fid, f in custom.items():
        if fid in seen:
            continue
        rec = dict(f)
        rec["id"] = fid
        rec["confirmed"] = bool(f.get("confirmed"))
        out.append(rec)
    return out


def friend_by_id(fid, profile=None):
    fid = str(fid or "")
    for f in load_friends(profile):
        if f["id"] == fid:
            return f
    return None


def friend_display(fid, profile=None):
    f = friend_by_id(fid, profile)
    if f and f.get("name"):
        return str(f["name"])
    return str(fid or "Друг")


def confirmed_friend_ids(profile=None):
    """Множество id подтверждённых друзей (только confirmed=True)."""
    return {f["id"] for f in load_friends(profile) if f.get("confirmed")}


def is_confirmed_friend(fid, profile=None):
    f = friend_by_id(fid, profile)
    return bool(f and f.get("confirmed"))


def upsert_friend(fid, name="", confirmed=None, token="", device="", state="", note=""):
    """Добавляет или обновляет контакт круга в profile.json."""
    fid = str(fid or "").strip()
    if not fid or fid == "me":
        raise ValueError("Некорректный id друга")
    pr = load_profile()
    existing = None
    for f in pr.get("friends") or []:
        if str(f.get("id")) == fid:
            existing = f
            break
    base = friend_by_id(fid, pr) or {}
    if existing is None:
        existing = {"id": fid}
        pr.setdefault("friends", []).append(existing)
    existing["name"] = str(name or existing.get("name") or base.get("name") or fid)[:60]
    if confirmed is not None:
        existing["confirmed"] = bool(confirmed)
    elif "confirmed" not in existing:
        existing["confirmed"] = bool(base.get("confirmed", False))
    if token or "token" in base:
        existing["token"] = str(token or existing.get("token") or base.get("token") or "")
    if device or "device" in base:
        existing["device"] = str(device or existing.get("device") or base.get("device") or "")
    if state:
        existing["state"] = str(state)[:30]
    if note:
        existing["note"] = str(note)[:120]
    save_profile(pr)
    return friend_by_id(fid)


def confirm_friend(fid, name="", token="", device=""):
    """Подтверждает друга из списка контактов (разрешает P2P истории/ленту)."""
    return upsert_friend(fid, name=name, confirmed=True, token=token, device=device)


def set_friend_confirmed(fid, confirmed):
    return upsert_friend(fid, confirmed=bool(confirmed))


def confirmed_friend_for_token(token="", friend_id="", profile=None):
    """Находит подтверждённого друга по id контакта и/или токену сопряжения.

    Если у контакта задан token — токен запроса обязан совпадать. Без friend_id
    ищет по самому токену (token / id / device)."""
    token = str(token or "")
    friend_id = str(friend_id or "")
    if friend_id:
        f = friend_by_id(friend_id, profile)
        if not f or not f.get("confirmed"):
            return None
        ftok = str(f.get("token") or "")
        if token and ftok and ftok != token:
            return None
        return f
    if not token:
        return None
    for f in load_friends(profile):
        if not f.get("confirmed"):
            continue
        if (str(f.get("token") or "") == token
                or str(f.get("id")) == token
                or (f.get("device") and str(f.get("device")) == token)):
            return f
    return None


def load_feed():
    data = load_json(paths.FEED, {})
    if not isinstance(data, dict):
        data = {}
    out = {k: copy.deepcopy(v) for k, v in DEFAULT_FEED.items()}
    out.update(data)
    for k in ("stories", "posts", "viewed"):
        if not isinstance(out.get(k), list):
            out[k] = []
    if not isinstance(out.get("social"), dict):
        out["social"] = {}
    if not isinstance(out.get("deleted"), dict):
        out["deleted"] = {"stories": {}, "posts": {}}
    for k in ("stories", "posts"):
        if not isinstance(out["deleted"].get(k), dict):
            out["deleted"][k] = {}
    return out


def save_feed(data):
    save_json(paths.FEED, data)


def load_stories():
    """Сырые записи историй из feed.json (фильтрация TTL — в core/feed.py)."""
    return load_feed()["stories"]


def save_stories(stories):
    d = load_feed()
    d["stories"] = list(stories or [])
    save_feed(d)


def load_deleted():
    d = load_json(paths.DELETED, {})
    if not isinstance(d, dict):
        d = {}
    for k in ("history", "playlists", "sources"):
        if not isinstance(d.get(k), list):
            d[k] = []
    return d


def save_deleted(d):
    save_json(paths.DELETED, d)


def sync_snapshot():
    """Коллекции, которые синхронизируются между устройствами."""
    return {
        "history": load_history(),
        "playlists": load_playlists(),
        "sources": load_sources(),
        "prefs": load_prefs(),
        "deleted": load_deleted(),
    }


def merge_collections(mine, theirs):
    """Идемпотентное объединение двух снимков состояния.

    История: объединение по uid, более свежая запись побеждает, томбстоуны удаляют.
    Плейлисты: объединение по uid; элементы плейлиста объединяются по uid
    с учётом deletedItems.
    """
    def deleted_set(d, key):
        return set(str(x) for x in (d.get(key) or []))

    del_mine = deleted_set(mine.get("deleted", {}), "history")
    del_theirs = deleted_set(theirs.get("deleted", {}), "history")
    del_hist = del_mine | del_theirs

    # История
    h = {}
    for it in list(mine.get("history") or []) + list(theirs.get("history") or []):
        n = norm_history_item(it)
        if not n or n["uid"] in del_hist:
            continue
        old = h.get(n["uid"])
        if not old or n["updated"] >= old["updated"]:
            h[n["uid"]] = n
    history = sorted(h.values(), key=lambda x: -x["ts"])[:paths.MAX_HISTORY]

    # Удаления плейлистов и источников
    del_pl = deleted_set(mine.get("deleted", {}), "playlists") | deleted_set(theirs.get("deleted", {}), "playlists")
    del_src = deleted_set(mine.get("deleted", {}), "sources") | deleted_set(theirs.get("deleted", {}), "sources")

    # Плейлисты
    p = {}
    for pl in list(mine.get("playlists") or []) + list(theirs.get("playlists") or []):
        if not isinstance(pl, dict):
            continue
        uid = str(pl.get("uid") or _stable_uid("pl", pl.get("id")))
        if uid in del_pl:
            p.pop(uid, None)
            continue
        rec = {
            "uid": uid,
            "id": str(pl.get("id") or ""),
            "name": str(pl.get("name") or "Плейлист"),
            "items": [norm_track(t) for t in (pl.get("items") or []) if isinstance(t, dict)],
            "updated": int(pl.get("updated") or 0),
            "deletedItems": set(str(x) for x in (pl.get("deletedItems") or [])),
            "isSmart": bool(pl.get("isSmart")),
        }
        old = p.get(uid)
        if old:
            # объединяем элементы и удаления, имя берём от более свежей записи
            rec["items"] = old["items"] + rec["items"]
            rec["deletedItems"] = old["deletedItems"] | rec["deletedItems"]
            if old["updated"] > rec["updated"]:
                rec["name"] = old["name"]
            rec["updated"] = max(old["updated"], rec["updated"])
            rec["isSmart"] = rec["isSmart"] or old["isSmart"]
            p[uid] = rec
        else:
            p[uid] = rec
    playlists = []
    for rec in p.values():
        items = {}
        for t in rec["items"]:
            if t["uid"] not in rec["deletedItems"]:
                items[t["uid"]] = t
        playlists.append({**rec, "items": list(items.values()), "deletedItems": sorted(rec["deletedItems"])})

    # Источники
    s = {}
    for src in list(mine.get("sources") or []) + list(theirs.get("sources") or []):
        if not isinstance(src, dict):
            continue
        sid = str(src.get("id") or _stable_uid("src", src.get("url")))
        if sid in del_src:
            s.pop(sid, None)
            continue
        rec = dict(src)
        rec["id"] = sid
        rec["updated"] = int(rec.get("updated") or rec.get("ts") or 0)
        old = s.get(sid)
        if not old or rec["updated"] >= old["updated"]:
            s[sid] = rec
    sources = sorted(s.values(), key=lambda x: -x.get("updated", 0))[:paths.MAX_SOURCES]

    # Настройки: общие предпочтения (локальные параметры синхронизации не затрагиваются)
    prefs = {**DEFAULT_PREFS, **(theirs.get("prefs") or {}), **(mine.get("prefs") or {})}

    deleted = {
        "history": sorted(del_hist),
        "playlists": sorted(del_pl),
        "sources": sorted(del_src),
    }
    return {
        "history": history,
        "playlists": playlists,
        "sources": sources,
        "prefs": prefs,
        "deleted": deleted,
    }


def apply_snapshot(snap):
    save_history(snap["history"])
    save_playlists(snap["playlists"])
    save_sources(snap["sources"])
    save_prefs(snap["prefs"])
    save_deleted(snap["deleted"])
    compute_analysis()


def merge_and_apply(theirs):
    merged = merge_collections(sync_snapshot(), theirs)
    apply_snapshot(merged)
    return merged


# --- Миграция со старых путей ---

def import_legacy_dir(legacy_dir, mark_history=False):
    """Импорт истории/плейлистов/источников из старого каталога omusic."""
    if not os.path.isdir(legacy_dir):
        return {"history": 0, "playlists": 0, "sources": 0}
    added = {"history": 0, "playlists": 0, "sources": 0}
    old_hist = load_json(os.path.join(legacy_dir, "history.json"), [])
    if isinstance(old_hist, list):
        normed = [norm_history_item(x) for x in old_hist if isinstance(x, dict)]
        normed = [x for x in normed if x]
        merged = merge_collections({"history": normed}, {"history": load_history()})
        save_history(merged["history"])
        added["history"] = len(normed)
    old_pl = load_json(os.path.join(legacy_dir, "playlists.json"), [])
    if isinstance(old_pl, list):
        cur = load_playlists()
        for p in old_pl:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id") or "")
            if not any(x["id"] == pid for x in cur):
                cur.append({"uid": _stable_uid("pl", pid), "id": pid,
                            "name": str(p.get("name") or "Плейлист"),
                            "items": [norm_track(t) for t in (p.get("items") or []) if isinstance(t, dict)],
                            "updated": int(time.time()), "deletedItems": [], "isSmart": False})
        save_playlists(cur)
        added["playlists"] = len(old_pl)
    old_src = load_json(os.path.join(legacy_dir, "sources.json"), [])
    if isinstance(old_src, list):
        cur = load_sources()
        ids = {x["id"] for x in cur}
        for s in old_src:
            if isinstance(s, dict) and str(s.get("id")) not in ids:
                cur.append({**s, "id": str(s.get("id") or _stable_uid("src", s.get("url"))),
                            "updated": int(s.get("ts") or time.time())})
        save_sources(cur[:paths.MAX_SOURCES])
        added["sources"] = len(old_src)
    # Переносим уже скачанные файлы в offline_cache/
    legacy_cache = os.path.join(legacy_dir, "cache")
    if os.path.isdir(legacy_cache):
        import shutil
        os.makedirs(paths.cache_dir(), exist_ok=True)
        for name in os.listdir(legacy_cache):
            src = os.path.join(legacy_cache, name)
            dst = os.path.join(paths.cache_dir(), name)
            if os.path.isfile(src) and not os.path.exists(dst):
                try:
                    shutil.copy2(src, dst)
                except Exception:
                    pass
    compute_analysis()
    return added
