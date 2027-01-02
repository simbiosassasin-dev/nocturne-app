"""Магазин стикеров и Мастерская сообщества (Этап 14, Задача 3).

Локально-персистентная модель (local-first, без сервера покупок):

* :data:`CATALOG` — витрина: бесплатные фирменные паки Nocturne (они уже лежат
  в assets/ и просто «получаются») и платные авторские наборы сообщества;
* :data:`PROPOSALS` — пул из 10 наборов Мастерской для отбора;
* голосование: пользователь может отметить **от 1 до 5** паков за период,
  топ-5 по голосам попадают в производство/продажу;
* покупка/получение пака идемпотентно записывается в ``shop.json``; авторский
  пак материализуется как настоящий стикер-пак в
  ``<home>/assets/stickers/<pack_id>/`` (PNG + pack.json), поэтому он сразу
  обнаруживается :mod:`core.assets_registry` и попадает в панель стикеров.

Модуль чистый (Qt/Flet не импортирует); Pillow используется лениво.
"""
import json
import os
import time
import uuid

from . import paths, store

SHOP_FILE = "shop.json"
MAX_VOTES = 5
AUTHOR_SHARE = "50% автору с каждой продажи"

# Фирменные бесплатные паки (файлы уже в репозитории).
FIRST_PARTY_PACKS = [
    {"id": "hollow_smile_solo", "title": "Hollow Smile · Соло",
     "author": "Nocturne Studio", "price": 0, "currency": "✦",
     "real_pack": "hollow_smile_solo", "glyph": "☾", "color": "#7A1F2E",
     "stickers": 20, "kind": "free",
     "desc": "20 фирменных готических стикеров Hollow Smile."},
    {"id": "hollow_smile_duo", "title": "Hollow Smile · Дуэт",
     "author": "Nocturne Studio", "price": 0, "currency": "✦",
     "real_pack": "hollow_smile_duo", "glyph": "☽", "color": "#2E2440",
     "stickers": 12, "kind": "free",
     "desc": "12 парных стикеров для диалогов."},
    {"id": "smile_play", "title": "Smile Play",
     "author": "Nocturne Studio", "price": 0, "currency": "✦",
     "real_pack": "smile_play", "glyph": "▶", "color": "#B3261E",
     "stickers": 15, "kind": "free",
     "desc": "15 игровых стикеров: игры, победы, эмоции."},
]

# Платные авторские наборы сообщества (витрина). Стикеры материализуются
# из символьных глифов в реальные PNG, чтобы пак сразу работал в чате.
COMMUNITY_PACKS = [
    {"id": "shop_neon_nights", "title": "Neon Nights", "author": "kira.exe",
     "price": 149, "currency": "✦", "glyph": "✦", "color": "#7A2EA0",
     "stickers": ["✦", "☾", "★", "♪", "♥", "✧"],
     "desc": "Неоновые ночи: блеск, музыка и ночной город."},
    {"id": "shop_dark_tarot", "title": "Dark Tarot", "author": "Mortis Art",
     "price": 199, "currency": "✦", "glyph": "☽", "color": "#3A2A55",
     "stickers": ["☽", "☾", "★", "✦", "♛", "♆"],
     "desc": "Мистическое таро и тёмная магия."},
    {"id": "shop_pixel_pals", "title": "Pixel Pals", "author": "8bit_den",
     "price": 99, "currency": "✦", "glyph": "▣", "color": "#1F6F5C",
     "stickers": ["▣", "★", "♥", "♫", "✦", "☺"],
     "desc": "Пиксельные друзья из старых игр."},
    {"id": "shop_cozy_cats", "title": "Cozy Cats", "author": "muro",
     "price": 129, "currency": "✦", "glyph": "♡", "color": "#B5764A",
     "stickers": ["♥", "☕", "✿", "★", "♡", "☾"],
     "desc": "Уютные котики для тёплых перепиcок."},
    {"id": "shop_cyber_run", "title": "Cyber Run", "author": "V0LT",
     "price": 179, "currency": "✦", "glyph": "⚡", "color": "#1F4E8C",
     "stickers": ["⚡", "✦", "▶", "★", "♫", "⛨"],
     "desc": "Киберпанк, скорость и неон."},
    {"id": "shop_garden", "title": "Midnight Garden", "author": "flora",
     "price": 119, "currency": "✦", "glyph": "✿", "color": "#2F6B3F",
     "stickers": ["✿", "❀", "♥", "☾", "✦", "★"],
     "desc": "Полуночный сад и тихая природа."},
]

CATALOG = FIRST_PARTY_PACKS + COMMUNITY_PACKS
CATALOG_BY_ID = {p["id"]: p for p in CATALOG}

# Стартовый пул Мастерской: ровно 10 предложенных художниками наборов.
_PROPOSAL_SEED = [
    ("w1", "Neon Nights", "kira.exe", "✦", "#7A2EA0", 312),
    ("w2", "Dark Tarot", "Mortis Art", "☽", "#3A2A55", 287),
    ("w3", "Pixel Pals", "8bit_den", "▣", "#1F6F5C", 264),
    ("w4", "Cozy Cats", "muro", "♡", "#B5764A", 241),
    ("w5", "Cyber Run", "V0LT", "⚡", "#1F4E8C", 219),
    ("w6", "Midnight Garden", "flora", "✿", "#2F6B3F", 198),
    ("w7", "Void Orchestra", "Requiem", "♫", "#5A1F3D", 176),
    ("w8", "Sticker Bombs", "bomba", "★", "#B3261E", 154),
    ("w9", "Arctic Runes", "norna", "ᚱ", "#2E5E7A", 132),
    ("w10", "Sweet Chaos", "mochi", "♥", "#C0507A", 109),
]


def seed_proposals():
    return [{
        "id": pid, "title": title, "author": author, "glyph": glyph,
        "color": color, "base_votes": votes, "status": "vote",
        "desc": f"Набор «{title}» от {author}",
    } for pid, title, author, glyph, color, votes in _PROPOSAL_SEED]


def default_state():
    return {
        "version": 1,
        "owned": {},                 # pack_id -> {"ts":..,"price":..}
        "my_votes": [],              # proposal_id (1..5)
        "vote_delta": {},            # proposal_id -> смещение голосов этого пользователя
        "proposals": seed_proposals(),
        "submissions": [],
    }


def state_path():
    return os.path.join(paths.home_dir(), SHOP_FILE)


def load_state():
    data = store.load_json(state_path(), None)
    if not isinstance(data, dict):
        data = default_state()
    base = default_state()
    base.update(data)
    if not isinstance(base.get("owned"), dict):
        base["owned"] = {}

    # Предложения: выбрасываем битые элементы (не dict / без id), сохраняем
    # пользовательские подачи и доставляем недостающие стартовые наборы.
    raw_props = base.get("proposals")
    valid_props = []
    seen_pids = set()
    if isinstance(raw_props, list):
        for p in raw_props:
            if isinstance(p, dict) and p.get("id") and p["id"] not in seen_pids:
                p.setdefault("title", "Набор")
                p.setdefault("author", "Художник")
                seen_pids.add(p["id"])
                valid_props.append(p)
    for seed in seed_proposals():
        if seed["id"] not in seen_pids:
            valid_props.append(seed)
            seen_pids.add(seed["id"])
    base["proposals"] = valid_props

    # Голоса: только строковые id существующих предложений, дельты — целые.
    raw_votes = base.get("my_votes")
    if isinstance(raw_votes, list):
        base["my_votes"] = [str(v) for v in raw_votes
                            if isinstance(v, str) and v in seen_pids]
    else:
        base["my_votes"] = []
    raw_delta = base.get("vote_delta")
    clean_delta = {}
    if isinstance(raw_delta, dict):
        for k, v in raw_delta.items():
            try:
                iv = int(v)
            except (TypeError, ValueError):
                continue
            if k in seen_pids and iv:
                clean_delta[str(k)] = iv
    base["vote_delta"] = clean_delta

    if not isinstance(base.get("submissions"), list):
        base["submissions"] = []
    return base


def save_state(st):
    store.save_json(state_path(), st)
    return st


# ---------------------------------------------------------------------------
# Каталог / покупки
# ---------------------------------------------------------------------------

def list_packs():
    return list(CATALOG)


def get_pack(pack_id):
    return CATALOG_BY_ID.get(str(pack_id or ""))


def is_owned(st, pack_id):
    return str(pack_id) in (st.get("owned") or {})


def owned_ids(st):
    return list((st.get("owned") or {}).keys())


def obtain_pack(st, pack_id, now=None):
    """Получить/купить пак. Идемпотентно. Возвращает (state, result_dict)."""
    import time
    pack = get_pack(pack_id)
    if pack is None:
        return st, {"ok": False, "error": "unknown_pack"}
    if is_owned(st, pack_id):
        return st, {"ok": True, "already": True, "pack": pack_id}
    path = None
    warning = ""
    if not pack.get("real_pack"):
        # Авторский набор материализуем в реальный стикер-пак. Сбой рендера
        # (нет Pillow/места/прав) не должен откатывать покупку или ронять UI:
        # владение сохраняется, пак можно материализовать повторно позже.
        try:
            path = materialize_community_pack(pack)
        except Exception as exc:  # noqa: BLE001
            warning = f"pack_materialize_failed: {type(exc).__name__}"
    st.setdefault("owned", {})[pack_id] = {
        "ts": int(time.time()) if now is None else int(now),
        "price": int(pack.get("price") or 0),
        "path": path,
    }
    save_state(st)
    _refresh_sticker_registry()
    return st, {"ok": True, "pack": pack_id, "path": path,
                "price": pack.get("price", 0), "warning": warning}


def _refresh_sticker_registry():
    try:
        from . import assets_registry as ar
        ar._pack_cache = None
    except Exception:
        pass


def shop_sticker_root():
    root = os.path.join(paths.home_dir(), "assets", "stickers")
    os.makedirs(root, exist_ok=True)
    return root


def materialize_community_pack(pack):
    """Создаёт валидный file-based стикер-пак из глифов (PNG + pack.json)."""
    from PIL import Image, ImageDraw, ImageFont
    pack_id = pack["id"]
    dest = os.path.join(shop_sticker_root(), pack_id)
    os.makedirs(dest, exist_ok=True)
    glyphs = pack.get("stickers") or ["★"]
    color = pack.get("color") or "#7A2EA0"
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 120)
    except Exception:
        font = ImageFont.load_default()
    stickers = []
    for i, g in enumerate(glyphs):
        img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        try:
            d.rounded_rectangle((10, 10, 246, 246), radius=46, fill=color + "FF")
        except Exception:
            d.rectangle((10, 10, 246, 246), fill=color)
        # центрируем глиф
        try:
            bb = d.textbbox((0, 0), g, font=font)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            d.text(((256 - tw) / 2 - bb[0], (256 - th) / 2 - bb[1] - 6),
                   g, font=font, fill=(255, 255, 255, 255))
        except Exception:
            d.text((96, 96), g, fill=(255, 255, 255, 255))
        fname = f"{i + 1:02d}_{_slug(g)}.png"
        img.save(os.path.join(dest, fname), "PNG")
        stickers.append({"id": f"{i + 1:02d}_{_slug(g)}",
                         "file": fname, "title": f"{pack['title']} · {g}",
                         "tags": [pack["title"], g]})
    meta = {
        "id": pack_id, "name": pack["title"], "author": pack.get("author"),
        "price": pack.get("price", 0), "currency": pack.get("currency", "✦"),
        "free": False, "shop": True, "count": len(stickers),
        "stickers": stickers,
    }
    with open(os.path.join(dest, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return dest


def _slug(text):
    out = "".join(ch if ch.isalnum() else "_" for ch in str(text)).strip("_")
    return (out or "sticker")[:24]


# ---------------------------------------------------------------------------
# Мастерская: голосование 1..5 и подача набора
# ---------------------------------------------------------------------------

def proposal_votes(st, proposal):
    base = int(proposal.get("base_votes") or 0)
    delta = int((st.get("vote_delta") or {}).get(proposal["id"], 0))
    return max(0, base + delta)


def list_proposals(st):
    ps = list(st.get("proposals") or [])
    for p in ps:
        p["votes"] = proposal_votes(st, p)
    return ps


def top_proposals(st, limit=5):
    return sorted(list_proposals(st), key=lambda p: p["votes"], reverse=True)[:limit]


def toggle_vote(st, proposal_id):
    """Отмечает/снимает отметку голосования. Максимум 5 одновременно.

    Возвращает (state, result). result["error"]=="limit" при попытке выбрать >5.
    """
    ids = st.setdefault("my_votes", [])
    delta = st.setdefault("vote_delta", {})
    if proposal_id in ids:
        ids.remove(proposal_id)
        delta[proposal_id] = int(delta.get(proposal_id, 0)) - 1
        save_state(st)
        return st, {"ok": True, "voted": False, "count": len(ids)}
    if len(ids) >= MAX_VOTES:
        return st, {"ok": False, "error": "limit",
                    "message": f"Можно выбрать не более {MAX_VOTES} наборов"}
    # предложение должно существовать (защита от повреждённых элементов)
    if not any(isinstance(p, dict) and p.get("id") == proposal_id
               for p in st.get("proposals", [])):
        return st, {"ok": False, "error": "unknown_proposal"}
    ids.append(proposal_id)
    delta[proposal_id] = int(delta.get(proposal_id, 0)) + 1
    save_state(st)
    return st, {"ok": True, "voted": True, "count": len(ids)}


def submit_pack(st, title, author, description="", archive_name="", glyph="★",
                color="#7A2EA0"):
    """Подача авторского пака в Мастерскую (модерация/голосование)."""
    title = str(title or "").strip()
    author = str(author or "").strip() or "Анонимный художник"
    if len(title) < 2:
        return st, {"ok": False, "error": "title_too_short"}
    now_ts = int(time.time())
    # Двойной быстрый клик по «Отправить»: не плодим одинаковые подачи.
    for sub in st.get("submissions", []):
        if (isinstance(sub, dict) and sub.get("title") == title
                and sub.get("author") == author
                and now_ts - int(sub.get("ts") or 0) <= 10):
            existing = next((p for p in st.get("proposals", [])
                             if isinstance(p, dict) and p.get("id") == sub.get("id")),
                            None)
            return st, {"ok": True, "duplicate": True, "proposal": existing}
    pid = "sub_" + uuid.uuid4().hex[:10]
    proposal = {
        "id": pid, "title": title[:60], "author": author[:40],
        "glyph": (glyph or "★")[:4], "color": color,
        "base_votes": 0, "status": "moderation",
        "desc": str(description or "")[:240],
        "archive": str(archive_name or "")[:160],
        "revenue": AUTHOR_SHARE,
    }
    st.setdefault("proposals", []).append(proposal)
    st.setdefault("submissions", []).append({
        "id": pid, "title": proposal["title"], "author": proposal["author"],
        "archive": proposal["archive"], "ts": now_ts,
        "status": "moderation",
    })
    save_state(st)
    return st, {"ok": True, "proposal": proposal}
