"""Реестр стикер-паков Nocturne.

Паки лежат в assets/packs/<pack_id>/ и состоят из pack.json (метаданные)
и PNG-файлов 256x256 с прозрачным фоном. Реестр отдаёт пути к стикерам
и умеет строить кэш миниатюр в ~/.local/share/nocturne/assets_cache/
(если доступен Pillow; без него возвращается оригинал — UI масштабирует через Qt).
"""
import copy
import json
import os

from . import paths

_pack_cache = None


def repo_root():
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def packs_dir():
    return os.path.join(repo_root(), "assets", "packs")


def ui_dir():
    return os.path.join(repo_root(), "assets", "ui")


def sidebar_art_path():
    return os.path.join(ui_dir(), "sidebar_hollow_smile.png")


def load_packs(force=False):
    """Список паков: [{"id","name","stickers":[{id,file,title,path}]}]."""
    global _pack_cache
    if _pack_cache is not None and not force:
        return copy.deepcopy(_pack_cache)
    packs = []
    base = packs_dir()
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            meta_path = os.path.join(base, name, "pack.json")
            if not os.path.isfile(meta_path):
                continue
            try:
                with open(meta_path, encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                continue
            stickers = []
            for s in (meta.get("stickers") or []):
                if not isinstance(s, dict):
                    continue
                sid = str(s.get("id") or "")
                fname = str(s.get("file") or (sid + ".png"))
                path = os.path.join(base, name, fname)
                if not sid or not os.path.isfile(path):
                    continue
                stickers.append({
                    "id": sid,
                    "file": fname,
                    "title": str(s.get("title") or sid),
                    "path": path,
                })
            if not stickers:
                continue
            packs.append({
                "id": str(meta.get("id") or name),
                "name": str(meta.get("name") or name),
                "count": len(stickers),
                "stickers": stickers,
            })
    _pack_cache = packs
    return copy.deepcopy(packs)


def all_stickers():
    """Плоский список всех стикеров с путями и именем пака."""
    out = []
    for p in load_packs():
        for s in p["stickers"]:
            out.append({
                "pack": p["id"],
                "packName": p["name"],
                "id": s["id"],
                "title": s["title"],
                "path": s["path"],
            })
    return out


def sticker_path(pack_id, sticker_id):
    for p in load_packs():
        if p["id"] == pack_id:
            for s in p["stickers"]:
                if s["id"] == sticker_id:
                    return s["path"]
    return None


def find_sticker(pack_id, sticker_id):
    for s in all_stickers():
        if s["pack"] == pack_id and s["id"] == sticker_id:
            return s
    return None


def sticker_key(pack_id, sticker_id):
    return f"{pack_id}/{sticker_id}"


def parse_key(key):
    pack_id, _, sid = str(key or "").partition("/")
    return pack_id, sid


def thumb_path(pack_id, sticker_id, size=64):
    """Путь к миниатюре size x size (кэш в assets_cache/), либо оригинал."""
    src = sticker_path(pack_id, sticker_id)
    if not src:
        return None
    try:
        from PIL import Image, ImageDraw  # noqa: F401  (Pillow есть не везде)
    except Exception:
        return src
    out_dir = os.path.join(paths.home_dir(), "assets_cache", str(int(size)))
    out = os.path.join(out_dir, f"{pack_id}__{sticker_id}.png")
    try:
        if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(src):
            return out
        os.makedirs(out_dir, exist_ok=True)
        im = Image.open(src).convert("RGBA")
        im.thumbnail((size, size), Image.LANCZOS)
        tmp = out + ".tmp.png"
        im.save(tmp, format="PNG")
        os.replace(tmp, out)
        return out
    except Exception:
        return src
