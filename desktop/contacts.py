"""Тест-контакты локального чата Nocturne (Local-First: без сети).

Диалоги и аватары собеседников живут только в ~/.local/share/nocturne/profile.json.
"""
from core import store

FRIENDS = [
    {"id": "me", "name": "Избранное / Я", "state": "online", "note": "В сети"},
    {"id": "guide", "name": "Hollow Guide", "state": "game",
     "note": "В игре: Hollow Smile"},
]

# Аватар собеседника (спека как в profile.json). У «Избранное / Я» аватар
# берётся из профиля самого пользователя (см. friend_avatar / my_avatar).
FRIEND_AVATARS = {
    "guide": {"kind": "sticker", "pack": "hollow_smile_solo",
              "id": "19_hollow_smile"},
}
FRIEND_FRAMES = {"guide": "none"}

# Стикеры, которыми Hollow Guide отвечает на сообщения.
GUIDE_STICKERS = [
    ("hollow_smile_solo", "01_privet"),
    ("hollow_smile_solo", "16_ulybnis"),
    ("hollow_smile_solo", "19_hollow_smile"),
    ("hollow_smile_duo", "01_nu_privet"),
]


def friend(fid):
    for f in FRIENDS:
        if f["id"] == fid:
            return f
    extra = store.friend_by_id(fid)
    if extra:
        return {"id": fid, "name": extra.get("name") or fid,
                "state": extra.get("state") or "online",
                "note": extra.get("note") or "Друг круга"}
    return {"id": fid, "name": str(fid), "note": ""}


# --- Этап 7: отображаемые имена вместо заглушки «Избранное / Я» ---

MY_CONTACT_NOTE = "Личные заметки"      # подпись карточки «я сам»
MY_CHAT_TITLE = "Избранное"             # только в шапке диалога с собой


def friend_display(fid, profile=None):
    """Имя контакта в колонке «Друзья» и списке диалогов.

    У «me» вместо «Избранное / Я» — Имя и Фамилия из profile.json
    (если не заданы — ник, иначе «Мой профиль»)."""
    if fid == "me":
        return store.profile_display_name(profile)
    return str(friend(fid).get("name") or fid)


def friend_note(fid, profile=None):
    """Подпись контакта: у «me» — «Личные заметки», у других — статус."""
    if fid == "me":
        return MY_CONTACT_NOTE
    extra = store.friend_by_id(fid, profile)
    if extra and fid != "guide":
        return str(extra.get("note") or ("В круге" if extra.get("confirmed") else "Не подтверждён"))
    return str(friend(fid).get("note") or "")


def chat_title(fid):
    """Заголовок шапки открытого диалога: с самим собой — «Избранное»
    (единственное место, где заглушка остаётся)."""
    if fid == "me":
        return MY_CHAT_TITLE
    return str(friend(fid).get("name") or fid)


def my_avatar():
    """(спека, рамка) аватара пользователя из profile.json."""
    pr = store.load_profile()
    return dict(pr.get("avatar") or {}), str(pr.get("frame") or "none")


def friend_avatar(fid):
    """(спека, рамка) аватара для шапки диалога и сообщений собеседника."""
    if fid == "me":
        return my_avatar()
    spec = dict(FRIEND_AVATARS.get(fid) or
                {"kind": "sticker", "pack": "hollow_smile_solo",
                 "id": "19_hollow_smile"})
    return spec, str(FRIEND_FRAMES.get(fid, "none"))
