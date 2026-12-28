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
    return {"id": fid, "name": str(fid), "note": ""}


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
