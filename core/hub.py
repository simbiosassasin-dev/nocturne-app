"""Настраиваемый HUB быстрого запуска: 5 слотов (ядро без Qt).

Слот — либо веб-ссылка (открывается во встроенном браузере/хабе),
либо локальное приложение/игра (запускается по пути на ПК).

Модель и логика полностью в ядре, поэтому её легко переиспользовать
в мобильной Flet-версии: там тот же load_slots/save_slot/launch_cmd,
меняется только слой отображения.

Все данные — локально в ~/.local/share/nocturne/hub.json (Local-First).
"""
import os
import shlex

from . import paths
from .store import load_json, save_json

SLOT_COUNT = 5
TYPES = ("web", "app")

# Встроенные иконки: SVG в assets/ui/hub/<name>.svg
BUILTIN_ICONS = [
    ("globe", "Сайт"),
    ("chat", "Чат"),
    ("music", "Музыка"),
    ("gamepad", "Игры"),
    ("terminal", "Терминал"),
    ("folder", "Папка"),
    ("star", "Звезда"),
    ("flame", "Пламя"),
]


def hub_icons_dir():
    return os.path.join(paths.home_dir(), "hub_icons")


def builtin_icon_path(name):
    """Путь к встроенной SVG-иконке (assets/ui/hub/<name>.svg)."""
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    return os.path.join(root, "assets", "ui", "hub", f"{name}.svg")


def default_slot(index):
    return {"type": "", "title": "", "url": "", "path": "", "icon": "star",
            "index": int(index)}


def normalize_slot(s, index=0):
    """Валидация слота: лишние поля и мусор отбрасываются."""
    if not isinstance(s, dict):
        return default_slot(index)
    typ = s.get("type") if s.get("type") in TYPES else ""
    icon = str(s.get("icon") or "star")[:120]
    return {
        "type": typ,
        "title": str(s.get("title") or "")[:40],
        "url": str(s.get("url") or "")[:500] if typ == "web" else "",
        "path": str(s.get("path") or "")[:500] if typ == "app" else "",
        "icon": icon or "star",
        "index": int(index),
    }


def load_slots():
    """Список из SLOT_COUNT слотов (пустые — с значениями по умолчанию)."""
    data = load_json(paths.HUB, [])
    out = []
    for i in range(SLOT_COUNT):
        raw = data[i] if isinstance(data, list) and i < len(data) else {}
        out.append(normalize_slot(raw, i))
    return out


def save_slots(slots):
    clean = [normalize_slot(s, i) for i, s in enumerate(slots[:SLOT_COUNT])]
    while len(clean) < SLOT_COUNT:
        clean.append(default_slot(len(clean)))
    save_json(paths.HUB, clean)
    return clean


def save_slot(index, slot):
    """Записать один слот (0..SLOT_COUNT-1) и вернуть его нормализованную форму."""
    if not (0 <= int(index) < SLOT_COUNT):
        return None
    slots = load_slots()
    slots[int(index)] = normalize_slot(slot, int(index))
    save_slots(slots)
    return slots[int(index)]


def clear_slot(index):
    if not (0 <= int(index) < SLOT_COUNT):
        return None
    slots = load_slots()
    slots[int(index)] = default_slot(int(index))
    save_slots(slots)
    return slots[int(index)]


def is_set(slot):
    """Настроен ли слот (есть что запускать)."""
    s = normalize_slot(slot, slot.get("index", 0) if isinstance(slot, dict) else 0)
    if s["type"] == "web":
        return bool(s["url"])
    if s["type"] == "app":
        return bool(s["path"])
    return False


def normalize_url(url):
    """https:// добавляется автоматически, если схемы нет."""
    url = str(url or "").strip()
    if not url:
        return ""
    if "://" not in url and not url.startswith(("about:", "file:")):
        url = "https://" + url
    return url


def slot_action(slot):
    """Что делать со слотом: ("web", url) | ("app", путь) | (None, None)."""
    s = normalize_slot(slot, slot.get("index", 0) if isinstance(slot, dict) else 0)
    if not is_set(s):
        return None, None
    if s["type"] == "web":
        return "web", normalize_url(s["url"])
    return "app", s["path"]


def launch_cmd(slot):
    """(программа, аргументы) для запуска локального приложения/игры.

    Путь может содержать аргументы: «/opt/game/run.sh --fullscreen».
    """
    _kind, target = slot_action(slot)
    if _kind != "app":
        return None, []
    try:
        parts = shlex.split(target)
    except ValueError:
        parts = [target]
    if not parts:
        return None, []
    return parts[0], parts[1:]


def icon_source(icon):
    """Путь к иконке слота: своя картинка (file:) либо встроенная."""
    icon = str(icon or "star")
    if icon.startswith("file:"):
        return icon[5:]
    return builtin_icon_path(icon.split("/")[-1])


def set_custom_icon(index, image_path):
    """Скопировать свою картинку в ~/.local/share/nocturne/hub_icons/
    и вернуть значение icon для слота (Local-First: копия, а не ссылка)."""
    if not image_path or not os.path.isfile(image_path):
        return None
    os.makedirs(hub_icons_dir(), exist_ok=True)
    ext = os.path.splitext(image_path)[1].lower() or ".png"
    dst = os.path.join(hub_icons_dir(), f"slot_{int(index)}{ext}")
    try:
        with open(image_path, "rb") as src, open(dst, "wb") as out:
            out.write(src.read())
    except Exception:
        return None
    return "file:" + dst
