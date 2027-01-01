"""Карточки профиля Flet (Этап 6/7): Имя/Фамилия, «Моя музыка», «Группы».

Только данные — поверх общих хелперов core/store.py, без зависимостей
от flet и Qt: логику можно проверять автотестом tools/test_stage7.py
и переиспользовать из любой версии интерфейса.
"""
import time
import uuid

from core import store

# Тест-контакты локального чата (как в desktop/contacts.py, но без Qt).
CONTACTS = [
    {"id": "me", "state": "online", "note": "В сети"},
    {"id": "guide", "name": "Hollow Guide", "state": "game",
     "note": "В игре: Hollow Smile"},
]
MY_CONTACT_NOTE = "Личные заметки"       # подпись карточки «я сам»


def fmt_date(ts):
    try:
        return time.strftime("%d.%m %H:%M", time.localtime(int(ts or 0)))
    except Exception:
        return ""


# --- Имя / Фамилия (Этап 6/7) ---

def display_name(profile=None):
    """Имя/Фамилия → ник → «Мой профиль» (карточка контакта «me»)."""
    return store.profile_display_name(profile)


def save_name(first, last):
    """Сохранение Имени и Фамилии в локальный профиль. Возвращает кортеж."""
    pr = store.load_profile()
    first = str(first or "").strip()[:30]
    last = str(last or "").strip()[:40]
    pr["first_name"] = first
    pr["last_name"] = last
    store.save_profile(pr)
    return first, last


# --- Контакты карточки «Друзья» ---

def friend_name(fid, profile=None):
    """Имя контакта: у «me» — Имя/Фамилия из profile.json (Этап 7)."""
    if fid == "me":
        return display_name(profile)
    for c in CONTACTS:
        if c["id"] == fid:
            return str(c.get("name") or fid)
    extra = store.friend_by_id(fid)
    if extra and extra.get("name"):
        return str(extra["name"])
    return str(fid)


def friend_note(fid, profile=None):
    """Подпись контакта: у «me» — «Личные заметки», иначе статус."""
    if fid == "me":
        return MY_CONTACT_NOTE
    for c in CONTACTS:
        if c["id"] == fid:
            return str(c.get("note") or "")
    extra = store.friend_by_id(fid)
    if extra:
        if not extra.get("confirmed", True):
            return "Заявка отправлена"
        state = str(extra.get("state") or "online")
        return {"online": "В сети", "game": "В игре",
                "offline": "Не в сети"}.get(state, str(extra.get("note") or "Друг Nocturne"))
    return ""


def contacts(profile=None):
    """Список контактов для карточки «Друзья» [(id, имя, подпись)].

    Статические встроенные контакты + реальные друзья, принятые по коду
    приглашения (хранятся в profile.json → friends).
    """
    out = [(c["id"], friend_name(c["id"], profile), friend_note(c["id"], profile))
           for c in CONTACTS]
    known = {fid for fid, _n, _note in out}
    try:
        for f in store.load_friends(profile):
            fid = str(f.get("id") or "")
            if not fid or fid in known:
                continue
            known.add(fid)
            out.append((fid, friend_name(fid, profile), friend_note(fid, profile)))
    except Exception:
        pass
    return out


# --- «Моя музыка» (Этап 6/7) ---

def music_tracks(profile=None):
    pr = profile if isinstance(profile, dict) else store.load_profile()
    return [t for t in (pr.get("music") or []) if isinstance(t, dict)]


def music_preview(profile=None, limit=3):
    """Компактное превью треков для карточки «Моя музыка»."""
    out = []
    for t in music_tracks(profile)[:max(0, int(limit))]:
        out.append({
            "id": str(t.get("id") or ""),
            "title": str(t.get("title") or "Без названия"),
            "artist": str(t.get("artist") or ""),
            "alive": store.profile_music_alive(t),
            "track": t,
        })
    return out


def add_music_files(paths):
    """Копия аудиофайлов (.mp3/.flac/.ogg/.wav) в папку профиля
    и запись в profile['music']. Возвращает добавленные треки."""
    pr = store.load_profile()
    added = store.profile_add_music(pr, [p for p in (paths or []) if p])
    store.save_profile(pr)
    return added


def remove_music(track_id):
    pr = store.load_profile()
    pr["music"] = [t for t in (pr.get("music") or [])
                   if str(t.get("id") or "") != str(track_id or "")]
    store.save_profile(pr)


# --- «Группы» / блог (Этап 6/7) ---

def groups(profile=None):
    pr = profile if isinstance(profile, dict) else store.load_profile()
    return [g for g in (pr.get("groups") or []) if isinstance(g, dict)]


def group(gid, profile=None):
    return store.profile_group(
        profile if isinstance(profile, dict) else store.load_profile(), gid)


def groups_preview(profile=None, limit=None):
    """Список групп для карточки «Группы»."""
    out = []
    gs = groups(profile)
    if limit:
        gs = gs[:max(0, int(limit))]
    for g in gs:
        out.append({
            "id": str(g.get("id") or ""),
            "name": str(g.get("name") or "Группа"),
            "desc": str(g.get("desc") or ""),
            "avatar": str(g.get("avatar") or ""),
            "post_count": len(g.get("posts") or []),
        })
    return out


def create_group(name, desc="", avatar=""):
    """Создание локальной группы; аватар копируется в profile_groups/.
    Возвращает id группы."""
    pr = store.load_profile()
    gid = store.profile_create_group(pr, str(name or "").strip(),
                                     str(desc or "").strip(),
                                     str(avatar or ""))
    store.save_profile(pr)
    return gid


def group_image(gid, path):
    """Картинка записи блога — копия в папку группы."""
    return store.profile_group_image(gid, path)


def group_posts(gid, profile=None):
    g = group(gid, profile)
    return list(g.get("posts") or []) if g else []


def publish_post(gid, text, image=None, track=None, author=None):
    """Публикация записи в блоге группы. Возвращает запись."""
    pr = store.load_profile()
    post = {
        "id": uuid.uuid4().hex[:12],
        "ts": int(time.time()),
        "text": str(text or "")[:2000],
        "image": str(image or ""),
        "track": dict(track) if isinstance(track, dict) else None,
        "author": str(author or store.profile_display_name(pr)),
    }
    if not store.profile_group_add_post(pr, gid, post):
        return None
    store.save_profile(pr)
    return post


def delete_post(gid, pid):
    pr = store.load_profile()
    ok = store.profile_group_delete_post(pr, gid, pid)
    if ok:
        store.save_profile(pr)
    return ok
