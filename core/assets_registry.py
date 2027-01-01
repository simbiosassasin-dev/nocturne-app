"""Реестр стикер-паков Nocturne.

Паки лежат в assets/packs/<pack_id>/ и состоят из pack.json (метаданные)
и PNG-файлов 256x256 с прозрачным фоном. Реестр отдаёт пути к стикерам
и умеет строить кэш миниатюр в ~/.local/share/nocturne/assets_cache/
(если доступен Pillow; без него возвращается оригинал — UI масштабирует через Qt).
"""
import copy
import json
import os
import sys

from . import paths

_pack_cache = None


def _candidate_roots():
    roots = []
    env_root = os.environ.get("NOCTURNE_RESOURCE_ROOT")
    if env_root:
        roots.append(os.path.abspath(os.path.expanduser(env_root)))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        meipass = str(getattr(sys, "_MEIPASS", "") or "")
        # PyInstaller 6 onedir: данные лежат в _internal; старые/onefile — в _MEIPASS.
        roots.extend([
            os.path.join(exe_dir, "_internal"),
            exe_dir,
            meipass,
            os.path.join(meipass, "_internal"),
        ])
    # Обычный запуск из исходников: корень репозитория (родитель core/).
    roots.append(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    return roots


def repo_root():
    """Корень ресурсов (каталог с assets/). Учитывает PyInstaller и NOCTURNE_RESOURCE_ROOT."""
    for cand in _candidate_roots():
        if cand and os.path.isdir(os.path.join(cand, "assets")):
            return cand
    return os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def packs_dir():
    return os.path.join(repo_root(), "assets", "packs")


def stickers_dir():
    """Этап 11: единый каталог стикерпаков с исходными нарезками
    (например, assets/stickers/smile_play/). Старые паки живут в assets/packs/."""
    return os.path.join(repo_root(), "assets", "stickers")


def pack_roots():
    """Каталоги, в которых реестр ищет <pack_id>/pack.json."""
    roots = [packs_dir(), stickers_dir()]
    # в собранном APK/кастомном NOCTURNE_HOME assets могут лежать рядом с данными
    extra = os.path.join(paths.home_dir(), "assets", "stickers")
    if os.path.isdir(extra) and extra not in roots:
        roots.append(extra)
    return roots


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
    seen_ids = set()
    # Сначала классические assets/packs, затем assets/stickers (Этап 11).
    for base in pack_roots():
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            pack_dir = os.path.join(base, name)
            meta_path = os.path.join(pack_dir, "pack.json")
            if not os.path.isfile(meta_path):
                continue
            try:
                with open(meta_path, encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                continue
            pack_id = str(meta.get("id") or name)
            if pack_id in seen_ids:
                continue
            stickers = []
            for s in (meta.get("stickers") or []):
                if not isinstance(s, dict):
                    continue
                sid = str(s.get("id") or "")
                fname = str(s.get("file") or (sid + ".png"))
                path = os.path.join(pack_dir, fname)
                if not sid or not os.path.isfile(path):
                    continue
                stickers.append({
                    "id": sid,
                    "file": fname,
                    "title": str(s.get("title") or sid),
                    "path": path,
                    "tags": [str(t) for t in (s.get("tags") or []) if str(t).strip()],
                })
            if not stickers:
                continue
            seen_ids.add(pack_id)
            packs.append({
                "id": pack_id,
                "name": str(meta.get("name") or name),
                "count": len(stickers),
                "free": bool(meta.get("free", False)),
                "stickers": stickers,
            })
    _pack_cache = packs
    return copy.deepcopy(packs)


def all_stickers():
    """Плоский список всех стикеров с путями, именем пака и тегами."""
    out = []
    for p in load_packs():
        for s in p["stickers"]:
            out.append({
                "pack": p["id"],
                "packName": p["name"],
                "id": s["id"],
                "title": s["title"],
                "path": s["path"],
                "tags": list(s.get("tags") or []),
            })
    return out


_WORD_RE = None


def suggest_stickers(text, limit=8):
    """Умные подсказки: последнее введённое слово (от 2 символов) против
    тегов/названий всех паков (русские и английские синонимы из pack.json).

    Возвращает список стикеров, отсортированных по точности совпадения:
    точное совпадение тега > начало слова > вхождение.
    """
    global _WORD_RE
    if _WORD_RE is None:
        import re
        _WORD_RE = re.compile(r"[a-zA-Zа-яёА-ЯЁ0-9]+")
    words = _WORD_RE.findall(str(text or "").lower())
    if not words:
        return []
    word = words[-1]
    if len(word) < 2:
        return []
    scored = []
    for i, s in enumerate(all_stickers()):
        best = None
        candidates = [s["title"].lower(), s["id"].lower().replace("_", " ")]
        candidates += [t.lower() for t in s["tags"]]
        for cand in candidates:
            if cand == word:
                rank = 0
            elif cand.startswith(word):
                rank = 1
            elif word in cand.split():
                rank = 2
            elif word in cand:
                rank = 3
            else:
                continue
            if best is None or rank < best:
                best = rank
        if best is not None:
            scored.append((best, i, s))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [s for _, _, s in scored[:limit]]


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
