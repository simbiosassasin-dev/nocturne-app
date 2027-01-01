"""Этап 8: «Лента круга» и «Истории на 24 часа» поверх local-first архитектуры.

Модуль без зависимостей от Qt и Flet — общий для ПК (desktop/), телефона
(phone/) и LAN/P2P-синхронизации (core/sync.py):

- Истории (Stories): TTL 24 часа (STORY_TTL = 86400 с), сжатие картинки через
  Pillow в WebP (или JPEG, если WebP недоступен), макс. сторона 1080 px и вес
  до 500 КБ; автор — Имя/Фамилия, короткий текст, опциональный стикер Hollow
  Smile и только метаданные текущего трека («Слушает сейчас: …», без аудио).
  Не более 3 активных историй на пользователя; стартовая и фоновая автоочистка
  истёкших историй вместе с их файлами.
- Лента круга (Circle Feed): единый хронологический поток постов со стен
  (своей и друзей), из групп и статусов музыкального ритуала. Картинки постов
  сжимаются до 1.2 МБ. Входящие медиафайлы друзей живут в feed_cache/ с жёстким
  лимитом 500 МБ и LRU-очисткой (по времени последнего обращения mtime).
- P2P-обмен: build_sync_packet / ingest_sync_packet обмениваются данными
  только с подтверждёнными друзьями из списка контактов (store.load_friends),
  с жёсткой проверкой размера пакета и каждого медиафайла, проверкой TTL,
  защитой от подделки автора (author_id всегда берётся из аутентифицированного
  отправителя) и tombstone-защитой от воскрешения удалённых записей.
"""
import base64
import copy
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid

from . import paths, store

log = logging.getLogger("nocturne.feed")

# --- Лимиты и TTL (Этап 8) ---
STORY_TTL = 24 * 3600                  # 86400 с = 24 часа
STORY_MAX_BYTES = 490_000              # < 500 КБ (с запасом < 500 000 и < 500 KiB)
STORY_MAX_SIDE = 1080                  # макс. сторона картинки истории
STORY_MAX_PER_USER = 3                 # не более 3 активных историй на пользователя
STORY_MAX_COUNT = STORY_MAX_PER_USER   # алиасы для читаемости вызовов
MAX_STORIES_PER_USER = STORY_MAX_PER_USER
STORY_MAX_TEXT = 220                   # короткий текст истории
STORY_VIEW_MS = 5000                   # длительность показа истории в просмотрщике

# Этап 12, Задача 4: видео-истории. Видео не сжимается через Pillow и не
# встраивается в P2P-пакет (слишком велико) — хранится как локальный медиафайл.
STORY_VIDEO_EXTS = (".mp4", ".mov", ".webm", ".mkv")
STORY_VIDEO_MAX_BYTES = 60 * 1024 * 1024   # локальный лимит ролика ~60 МБ

POST_IMAGE_MAX_BYTES = 1_200_000       # 1.2 МБ (< 1.2*1024*1024 и <= 1 200 000)
POST_MAX_IMAGE_BYTES = POST_IMAGE_MAX_BYTES
POST_IMAGE_MAX_SIDE = 1600
POST_TEXT_MAX = 2000
POST_COMMENT_MAX = 500
POST_TTL = 7 * 24 * 3600               # TTL постов ленты (7 суток) — проверка TTL в P2P

FEED_CACHE_MAX_BYTES = 500_000_000     # 500 МБ (< 500*1024*1024 тоже) входящий кэш
CACHE_MAX_BYTES = FEED_CACHE_MAX_BYTES

MAX_SYNC_PACKET_BYTES = 24 * 1024 * 1024   # макс. размер JSON-пакета P2P (24 МБ)
MAX_SYNC_PACKET = MAX_SYNC_PACKET_BYTES
MAX_STORY_WIRE_B64 = 900_000           # base64 картинки истории не больше ~900 КБ
MAX_POST_WIRE_B64 = 2_400_000          # base64 картинки поста не больше ~2.4 МБ
MAX_STORIES_PER_PACKET = 20
MAX_POSTS_PER_PACKET = 80
CLOCK_SKEW = 300                       # допуск расхождения часов вперёд (5 мин)

MY_AUTHOR_ID = "me"
DEFAULT_STORY_STICKER = {"pack": "hollow_smile_solo", "id": "19_hollow_smile"}
REACTION_EMOJIS = ("❤️", "🔥", "😂", "😭", "👏")

_MAX_IMAGE_PIXELS = 50_000_000         # защита Pillow от decompression bomb

# Фоновая автоочистка (singleton daemon-поток)
_bg_lock = threading.Lock()
_bg_thread = None
_bg_stop = threading.Event()
_startup_lock = threading.Lock()
_startup_done = False


# ---------------------------------------------------------------------------
# Утилиты времени, TTL, путей
# ---------------------------------------------------------------------------

def _now(now=None):
    return int(time.time() if now is None else now)


def story_expires_at(story):
    ts = int((story or {}).get("ts") or 0)
    ttl = min(int((story or {}).get("ttl") or STORY_TTL), STORY_TTL)
    return ts + max(1, ttl)


def is_story_alive(story, now=None):
    if not isinstance(story, dict):
        return False
    now = _now(now)
    ts = int(story.get("ts") or 0)
    if ts <= 0 or ts > now + CLOCK_SKEW:
        return False
    return now < story_expires_at(story)


def is_post_alive(post, now=None):
    if not isinstance(post, dict):
        return False
    now = _now(now)
    ts = int(post.get("ts") or 0)
    if ts <= 0 or ts > now + CLOCK_SKEW:
        return False
    ttl = min(int(post.get("ttl") or POST_TTL), POST_TTL)
    return now - ts < max(60, ttl)


def ensure_dirs():
    os.makedirs(paths.FEED_MEDIA, exist_ok=True)
    os.makedirs(paths.FEED_CACHE, exist_ok=True)


def _managed_dir(path):
    """Путь внутри наших управляемых папок (feed_media / feed_cache), иначе None."""
    if not path or not isinstance(path, str):
        return None
    try:
        rp = os.path.realpath(path)
        for d in (paths.FEED_MEDIA, paths.FEED_CACHE):
            rd = os.path.realpath(d)
            if rp.startswith(rd + os.sep):
                return rp
    except Exception:
        pass
    return None


def _safe_remove_media(path):
    rp = _managed_dir(path)
    if rp and os.path.isfile(rp):
        try:
            os.remove(rp)
            return True
        except OSError:
            return False
    return False


# ---------------------------------------------------------------------------
# Сжатие изображений через Pillow (WebP / JPEG fallback)
# ---------------------------------------------------------------------------

_PIL_WARNED = False


def _pil():
    # Ленивый импорт: на Android Pillow может отсутствовать в сборке или его
    # нативный модуль (_imaging) не подойти по ABI — тогда здесь возникает
    # ImportError/ModuleNotFoundError, который перехватывают публичные обёртки
    # (compress_image/save_compressed/...), чтобы публикация не падала.
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = _MAX_IMAGE_PIXELS
    return Image, ImageOps


def pil_available():
    """True, если Pillow (включая нативный _imaging) реально импортируется."""
    try:
        _pil()
        return True
    except Exception:
        return False


def _warn_no_pil(exc):
    global _PIL_WARNED
    if not _PIL_WARNED:
        _PIL_WARNED = True
        log.warning(
            "Pillow недоступен (%s): сжатие/конвертация изображений отключены, "
            "файл сохраняется в исходном виде.", exc)


def _raw_image_bytes(src):
    """Исходные байты изображения из пути или bytes (без Pillow)."""
    if isinstance(src, (bytes, bytearray)):
        return bytes(src)
    with open(str(src), "rb") as f:
        return f.read()


def _guess_image_ext(data, fallback="jpg"):
    """Расширение по магическим байтам (когда исходник пришёл как bytes)."""
    try:
        head = bytes(data[:16])
    except Exception:
        return fallback
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:3] == b"\xff\xd8\xff":
        return "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return fallback


def _save_original_uncompressed(src, directory, stem):
    """Fallback без Pillow: атомарно копирует исходное изображение в directory.

    Возвращает кортеж той же формы, что и save_compressed:
    (путь, width=0, height=0, размер). Нулевые размеры означают «неизвестны»
    и UI это переносит (картинка показывается по факту).
    """
    os.makedirs(directory, exist_ok=True)
    safe_stem = re.sub(r"[^0-9A-Za-z_.-]", "_", str(stem))[:90] or "img"
    if isinstance(src, (bytes, bytearray)):
        data = bytes(src)
        ext = _guess_image_ext(data)
    else:
        src_path = str(src or "")
        ext = os.path.splitext(src_path)[1].lstrip(".").lower()
        if ext == "jpeg":
            ext = "jpg"
        if ext not in ("jpg", "png", "webp", "gif"):
            # читаем байты и определяем тип по содержимому
            try:
                ext = _guess_image_ext(_raw_image_bytes(src))
            except Exception:
                ext = "jpg"
        data = _raw_image_bytes(src)
    target = os.path.join(directory, f"{safe_stem}.{ext}")
    tmp = target + f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, target)
    now = time.time()
    try:
        os.utime(target, (now, now))
    except OSError:
        pass
    return target, 0, 0, len(data)


def _open_image(src):
    Image, _ = _pil()
    if isinstance(src, (bytes, bytearray)):
        im = Image.open(io.BytesIO(bytes(src)))
        im.load()
        return im
    path = str(src or "")
    if not path or not os.path.isfile(path):
        raise ValueError("Файл изображения не найден: " + path)
    im = Image.open(path)
    im.load()
    return im


def _compress_pil(im, max_side, max_bytes):
    """Возвращает (data, ext, width, height). Сжимает до max_side и <= max_bytes."""
    Image, ImageOps = _pil()
    im = ImageOps.exif_transpose(im)
    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if has_alpha else "RGB")
    w0, h0 = im.size
    try:
        webp_ok = "WEBP" in Image.SAVE
        if not webp_ok:
            # проверим реальную возможность сохранения WEBP
            probe = io.BytesIO()
            Image.new("RGB", (8, 8), (10, 10, 10)).save(probe, format="WEBP")
            webp_ok = True
    except Exception:
        webp_ok = False

    best = None
    for shrink in (1.0, 0.88, 0.76, 0.64, 0.52, 0.40, 0.30, 0.22):
        scale = min(1.0, float(max_side) / max(1, max(w0, h0))) * shrink
        tw = max(16, int(round(w0 * scale)))
        th = max(16, int(round(h0 * scale)))
        if max(tw, th) > int(max_side):
            r = float(max_side) / max(tw, th)
            tw, th = max(1, int(tw * r)), max(1, int(th * r))
        cur = im.resize((tw, th), Image.Resampling.LANCZOS) if (tw, th) != (w0, h0) else im.copy()
        if webp_ok:
            for q in (85, 76, 66, 56, 46, 36, 28, 20):
                buf = io.BytesIO()
                try:
                    cur.save(buf, format="WEBP", quality=q, method=6)
                except Exception:
                    webp_ok = False
                    break
                data = buf.getvalue()
                if best is None or len(data) < len(best[0]):
                    best = (data, "webp", tw, th)
                if len(data) <= max_bytes:
                    return data, "webp", tw, th
        if not webp_ok:
            rgb = Image.new("RGB", (tw, th), (20, 14, 18))
            if cur.mode == "RGBA":
                rgb.paste(cur, mask=cur.split()[3])
            else:
                rgb.paste(cur.convert("RGB"))
            for q in (85, 76, 66, 55, 45, 35, 25, 18):
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=q, optimize=True, progressive=True)
                data = buf.getvalue()
                if best is None or len(data) < len(best[0]):
                    best = (data, "jpg", tw, th)
                if len(data) <= max_bytes:
                    return data, "jpg", tw, th
    if best is None:
        raise ValueError("Не удалось сжать изображение")
    return best


def compress_image(src, max_side=STORY_MAX_SIDE, max_bytes=STORY_MAX_BYTES):
    """Сжимает картинку (путь или bytes) и возвращает bytes (WebP/JPEG).

    Если Pillow недоступен (например, в Android-сборке без нативного Pillow),
    возвращает исходные байты без перекодирования, чтобы вызывающий не падал.
    """
    try:
        im = _open_image(src)
    except ImportError as exc:
        _warn_no_pil(exc)
        return _raw_image_bytes(src)
    try:
        data, _ext, _w, _h = _compress_pil(im, int(max_side), int(max_bytes))
        return data
    except ImportError as exc:
        _warn_no_pil(exc)
        return _raw_image_bytes(src)
    finally:
        try:
            im.close()
        except Exception:
            pass


def compress_post_image(src):
    """Сжатие картинки поста (макс. сторона 1600 px, до 1.2 МБ)."""
    return compress_image(src, POST_IMAGE_MAX_SIDE, POST_IMAGE_MAX_BYTES)


def image_size_limit(src, max_side=STORY_MAX_SIDE, max_bytes=STORY_MAX_BYTES):
    """Удобная проверка: (сжатые bytes, ширина, высота).

    Без Pillow возвращает исходные байты и (0, 0) — размеры неизвестны.
    """
    try:
        im = _open_image(src)
    except ImportError as exc:
        _warn_no_pil(exc)
        return _raw_image_bytes(src), 0, 0
    try:
        data, _ext, w, h = _compress_pil(im, int(max_side), int(max_bytes))
        return data, w, h
    except ImportError as exc:
        _warn_no_pil(exc)
        return _raw_image_bytes(src), 0, 0
    finally:
        try:
            im.close()
        except Exception:
            pass


def save_compressed(src, directory, stem, max_side=STORY_MAX_SIDE,
                    max_bytes=STORY_MAX_BYTES):
    """Сжимает и атомарно сохраняет картинку в directory, возвращает (путь, w, h, вес).

    Если Pillow недоступен (Android без нативного Pillow), исходный файл
    копируется в directory без перекодирования и функция всё равно возвращает
    валидный путь — публикация истории/поста не прерывается.
    """
    try:
        im = _open_image(src)
    except ImportError as exc:
        _warn_no_pil(exc)
        return _save_original_uncompressed(src, directory, stem)
    try:
        try:
            data, ext, w, h = _compress_pil(im, int(max_side), int(max_bytes))
        finally:
            try:
                im.close()
            except Exception:
                pass
    except ImportError as exc:
        _warn_no_pil(exc)
        return _save_original_uncompressed(src, directory, stem)
    os.makedirs(directory, exist_ok=True)
    stem = re.sub(r"[^0-9A-Za-z_.-]", "_", str(stem))[:90] or "img"
    target = os.path.join(directory, f"{stem}.{ext}")
    tmp = target + f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, target)
    for other_ext in ("webp", "jpg", "jpeg", "png"):
        other = os.path.join(directory, f"{stem}.{other_ext}")
        if other != target and os.path.isfile(other):
            try:
                os.remove(other)
            except OSError:
                pass
    now = time.time()
    os.utime(target, (now, now))
    return target, w, h, len(data)


def is_video_path(path):
    """Проверяет расширение видеофайла истории (регистр не важен)."""
    p = str(path or "").split("?", 1)[0]
    return p.lower().endswith(STORY_VIDEO_EXTS)


def save_video_media(src, directory, stem, max_bytes=STORY_VIDEO_MAX_BYTES):
    """Безопасно копирует видеоролик в медиакаталог, сохраняя реальное расширение.

    Видео НЕ проходит через Pillow. Возвращает (path, 0, 0, size) в формате,
    совместимом с save_compressed. Бросает ValueError при отсутствии файла или
    превышении локального лимита размера.
    """
    src_path = str(src or "")
    if not src_path or not os.path.isfile(src_path):
        # возможно bytes-контент — сохраняем с .mp4 по умолчанию
        if isinstance(src, (bytes, bytearray)):
            data = bytes(src)
            ext = _guess_video_ext(data) or ".mp4"
        else:
            raise ValueError("Видеофайл не найден")
    else:
        ext = os.path.splitext(src_path)[1].lower()
        if ext not in STORY_VIDEO_EXTS:
            ext = _guess_video_ext(open(src_path, "rb").read(32)) or ".mp4"
        data = None
    os.makedirs(directory, exist_ok=True)
    safe_stem = re.sub(r"[^0-9A-Za-z_.-]", "_", str(stem))[:90] or "story_video"
    target = os.path.join(directory, f"{safe_stem}{ext}")
    tmp = target + f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}"
    if data is None:
        size = os.path.getsize(src_path)
        if size > max_bytes:
            raise ValueError(f"Видео слишком большое: {size // (1024*1024)} МБ "
                             f"(лимит {max_bytes // (1024*1024)} МБ)")
        with open(src_path, "rb") as fi, open(tmp, "wb") as fo:
            shutil.copyfileobj(fi, fo, length=1024 * 1024)
    else:
        if len(data) > max_bytes:
            raise ValueError("Видео слишком большое")
        with open(tmp, "wb") as fo:
            fo.write(data)
        size = len(data)
    os.replace(tmp, target)
    now = time.time()
    try:
        os.utime(target, (now, now))
    except OSError:
        pass
    return target, 0, 0, size


def _guess_video_ext(head):
    """Определяет видео-контейнер по магическим байтам (минимально)."""
    b = bytes(head or b"")[:32]
    if b[4:12] == b"ftypmp42" or b[4:11] == b"ftypisom" or b[4:8] == b"ftyp":
        # ftyp-бренд может быть mp4/mov; .mov тоже принимается плеерами как mp4.
        brand = b[8:12]
        if brand in (b"qt  ",):
            return ".mov"
        return ".mp4"
    if b[:4] == b"\x1aE\xdf\xa3":
        return ".webm" if b"webm" in b else ".mkv"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return ".webm"
    return None


# ---------------------------------------------------------------------------
# Метаданные трека и стикеры (без аудиофайлов!)
# ---------------------------------------------------------------------------

def _track_label(title, artist=""):
    title = str(title or "").strip()
    artist = str(artist or "").strip()
    if artist and title:
        return f"Слушает сейчас: {artist} — {title}"
    return f"Слушает сейчас: {title or artist}"


def _sanitize_track(track):
    """Оставляет ТОЛЬКО текстовые метаданные (title/artist/label), без url/файлов."""
    if not isinstance(track, dict):
        return None
    title = str(track.get("title") or "").strip()[:120]
    artist = str(track.get("artist") or "").strip()[:120]
    if not title and not artist:
        return None
    return {"title": title, "artist": artist, "label": _track_label(title, artist)}


def current_track():
    """Метаданные текущего трека плеера (только название/исполнитель)."""
    try:
        from . import player
        st = player.read_status() or {}
        return _sanitize_track({"title": st.get("title"), "artist": st.get("artist")})
    except Exception:
        return None


def current_ritual(now=None):
    """Текущий статус музыкального ритуала для ленты и историй."""
    tr = current_track()
    pr = store.load_profile()
    label = tr["label"] if tr else ""
    if not label:
        status = str(pr.get("status") or "В сети")
        label = f"{status} · ритуал Nocturne" if "ритуал" in status.lower() else status
    return {"text": label, "track": tr, "status": str(pr.get("status") or "В сети")}


def _normalize_sticker(sticker):
    if not sticker:
        return None
    if isinstance(sticker, str):
        s = sticker.strip()
        if not s or len(s) > 80 or "/" in s or "\\" in s or ".." in s:
            return None
        if s in ("emoji",) or (len(s) <= 8 and not s.replace("_", "").isalnum()):
            return {"pack": "emoji", "id": s}
        return {"pack": "hollow_smile_solo", "id": s}
    if isinstance(sticker, dict):
        pack = str(sticker.get("pack") or "hollow_smile_solo")[:40]
        sid = str(sticker.get("id") or "")[:80]
        if not sid or "/" in sid or "\\" in sid or ".." in sid or "/" in pack:
            return None
        return {"pack": pack, "id": sid}
    return None


# ---------------------------------------------------------------------------
# Истории (Stories, TTL 24 часа, до 3 на пользователя)
# ---------------------------------------------------------------------------

def active_stories(author_id=None, now=None):
    """Активные (не истёкшие) истории; для одного автора — в порядке показа."""
    now = _now(now)
    items = [copy.deepcopy(s) for s in store.load_feed()["stories"]
             if isinstance(s, dict) and is_story_alive(s, now)]
    if author_id is not None:
        aid = str(author_id)
        items = [s for s in items if str(s.get("author_id")) == aid]
    for s in items:
        s["expires"] = story_expires_at(s)
        s["own"] = str(s.get("author_id")) == MY_AUTHOR_ID
    items.sort(key=lambda s: (int(s.get("ts") or 0), str(s.get("id") or "")))
    return items


def my_stories(now=None):
    return active_stories(MY_AUTHOR_ID, now=now)


def stories_count(author_id=MY_AUTHOR_ID, now=None):
    return len(active_stories(author_id, now=now))


def viewed_story_ids():
    return set(str(x) for x in store.load_feed().get("viewed") or [])


def mark_story_viewed(story_id):
    sid = str(story_id or "")
    if not sid:
        return False
    d = store.load_feed()
    v = [str(x) for x in d.get("viewed") or []]
    if sid not in v:
        v.append(sid)
        d["viewed"] = v[-3000:]
        store.save_feed(d)
        return True
    return False


def stories_by_author(now=None):
    """Группы историй для полосы сверху: свои первыми, затем по свежести.

    Каждый элемент: {author_id, author, stories (по возрастанию ts), count,
    unviewed (есть непросмотренные), cover (последняя история), own}."""
    viewed = viewed_story_ids()
    groups = {}
    for s in active_stories(now=now):
        aid = str(s.get("author_id"))
        # истории неподтверждённых контактов не показываем в круге
        if aid != MY_AUTHOR_ID and not is_confirmed_friend(aid):
            continue
        g = groups.setdefault(aid, {
            "author_id": aid, "author": str(s.get("author") or aid),
            "stories": [], "own": aid == MY_AUTHOR_ID, "_max_ts": 0,
        })
        g["stories"].append(s)
        g["_max_ts"] = max(g["_max_ts"], int(s.get("ts") or 0))
    out = []
    for g in groups.values():
        st = g.pop("_max_ts")
        g["count"] = len(g["stories"])
        g["unviewed"] = any(str(s["id"]) not in viewed for s in g["stories"])
        g["cover"] = g["stories"][-1] if g["stories"] else None
        out.append((0 if g["own"] else 1, -st, g["author_id"], g))
    out.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in out]


def create_story(image_path=None, text="", sticker=None, track=None,
                 include_track=True, author_id=MY_AUTHOR_ID, author=None,
                 now=None, **kw):
    """Создаёт историю на 24 часа. Возвращает dict истории.

    Бросает ValueError, если история пуста, картинка не читается или у автора
    уже 3 активные истории."""
    if image_path is None and kw.get("image") is not None:
        image_path = kw.get("image")
    now = _now(now)
    aid = str(author_id or MY_AUTHOR_ID)
    text_clean = str(text or "").strip()[:STORY_MAX_TEXT]
    st = _normalize_sticker(sticker) if sticker else None
    if not image_path and not text_clean and not st:
        raise ValueError("История пуста — добавь картинку, текст или стикер")

    # Перед подсчётом лимита чистим истёкшие (TTL не должен блокировать лимит 3).
    cleanup(now=now)
    existing = active_stories(aid, now=now)
    if len(existing) >= STORY_MAX_PER_USER:
        raise ValueError(f"Лимит: не более {STORY_MAX_PER_USER} активных историй одновременно")

    sid = uuid.uuid4().hex[:12]
    image_file, w, h, fsize = "", 0, 0, 0
    # Задача 4: видео-история сохраняется как есть (без Pillow). media_type
    # можно передать явно; иначе определяем по расширению/магическим байтам.
    media_type = str(kw.get("media_type") or "").lower()
    if image_path and not media_type:
        media_type = "video" if is_video_path(image_path) else "image"
    if media_type not in ("video", "image"):
        media_type = "image"
    duration_ms = int(kw.get("duration_ms") or 0)
    if image_path:
        directory = paths.FEED_MEDIA if aid == MY_AUTHOR_ID else paths.FEED_CACHE
        if media_type == "video":
            try:
                image_file, w, h, fsize = save_video_media(
                    image_path, directory, f"story_{aid}_{sid}")
            except ValueError as exc:
                raise ValueError("Не удалось сохранить видео истории: " + str(exc)[:140])
        else:
            try:
                image_file, w, h, fsize = save_compressed(
                    image_path, directory, f"story_{aid}_{sid}",
                    STORY_MAX_SIDE, STORY_MAX_BYTES)
            except ValueError as exc:
                raise ValueError("Не удалось сжать картинку истории: " + str(exc)[:120])

    tr = _sanitize_track(track) if track is not None else (
        current_track() if include_track and aid == MY_AUTHOR_ID else None)
    label = tr["label"] if tr else ""
    if author:
        author_name = str(author)[:80]
    elif aid == MY_AUTHOR_ID:
        author_name = store.profile_display_name()
    else:
        author_name = store.friend_display(aid)

    story = {
        "id": sid,
        "author_id": aid,
        "author": author_name,               # Имя/Фамилия
        "ts": now,
        "ttl": STORY_TTL,
        "expires": now + STORY_TTL,
        "text": text_clean,
        "media_type": media_type if image_file else "image",
        "image": image_file,                 # локальный путь к картинке/видео
        "width": w,
        "height": h,
        "duration_ms": duration_ms,
        "image_bytes": fsize,
        "sticker": st,                       # опциональный стикер Hollow Smile
        "track": tr,                         # метаданные трека (без аудиофайла)
        "track_label": label,                # «Слушает сейчас: Исполнитель — Трек»
        "listening": label,
        "reactions": {},
        "replies": [],
        "own": aid == MY_AUTHOR_ID,
        "updated": now,
    }
    d = store.load_feed()
    d["stories"].append(story)
    store.save_feed(d)
    return copy.deepcopy(story)


def add_story(*a, **kw):
    """Алиас create_story."""
    return create_story(*a, **kw)


def delete_story(story_id, now=None):
    now = _now(now)
    sid = str(story_id or "")
    d = store.load_feed()
    removed = 0
    keep = []
    for s in d["stories"]:
        if str(s.get("id")) == sid:
            _safe_remove_media(s.get("image"))
            d["deleted"]["stories"][str(s.get("id"))] = now
            removed += 1
        else:
            keep.append(s)
    if removed:
        d["stories"] = keep
        store.save_feed(d)
    return removed > 0


def react_to_story(story_id, emoji="❤️", sticker=None):
    """Реакция на историю: эмодзи или стикер Hollow Smile.

    Для стикера ключ реакции имеет вид ``sticker:<pack>:<id>`` (до 90 симв.),
    чтобы не обрезаться лимитом эмодзи. Возвращает обновлённый словарь
    реакций или None, если история не найдена.
    """
    if isinstance(sticker, dict) and sticker.get("pack") and sticker.get("id"):
        key = f"sticker:{sticker['pack']}:{sticker['id']}"[:90]
    else:
        key = str(emoji or "❤️").strip()[:16] or "❤️"
    d = store.load_feed()
    for s in d["stories"]:
        if str(s.get("id")) == str(story_id):
            r = dict(s.get("reactions") or {})
            r[key] = int(r.get(key) or 0) + 1
            s["reactions"] = r
            store.save_feed(d)
            return r
    return None


def reply_to_story(story_id, text, now=None):
    text = str(text or "").strip()[:POST_COMMENT_MAX]
    if not text:
        return None
    now = _now(now)
    d = store.load_feed()
    for s in d["stories"]:
        if str(s.get("id")) == str(story_id):
            rep = {"id": uuid.uuid4().hex[:8], "text": text, "ts": now,
                   "from": store.profile_display_name(), "from_id": MY_AUTHOR_ID}
            reps = list(s.get("replies") or [])
            reps.append(rep)
            s["replies"] = reps[-100:]
            store.save_feed(d)
            return rep
    return None


# ---------------------------------------------------------------------------
# Лента круга: посты, реакции, комментарии, агрегация
# ---------------------------------------------------------------------------

def publish_post(text="", image_path=None, sticker=None, track=None,
                 include_track=False, origin="feed", kind="post", now=None):
    """Быстрый пост в «Ленту круга» (или статус ритуала kind='ritual')."""
    now = _now(now)
    text_clean = str(text or "").strip()[:POST_TEXT_MAX]
    st = _normalize_sticker(sticker) if sticker else None
    tr = _sanitize_track(track) if track is not None else (
        current_track() if include_track else None)
    if not text_clean and not image_path and not st and not tr:
        raise ValueError("Пустая запись — введи текст, добавь фото, стикер или трек")
    pid = uuid.uuid4().hex[:12]
    image_file = ""
    if image_path:
        image_file, _w, _h, _sz = save_compressed(
            image_path, paths.FEED_MEDIA, f"post_{pid}",
            POST_IMAGE_MAX_SIDE, POST_IMAGE_MAX_BYTES)
    is_ritual = kind == "ritual" or origin == "ritual"
    ritual_text = ""
    if is_ritual:
        ritual_text = text_clean or (tr["label"] if tr else current_ritual(now)["text"])
        if not text_clean and not tr:
            text_clean = ritual_text
    post = {
        "id": pid,
        "uid": pid,
        "key": f"feed:{pid}",
        "kind": "ritual" if is_ritual else "post",
        "origin": "ritual" if is_ritual else str(origin or "feed"),
        "author_id": MY_AUTHOR_ID,
        "author": store.profile_display_name(),
        "ts": now,
        "ttl": POST_TTL,
        "text": ritual_text if is_ritual and not text_clean else text_clean,
        "image": image_file,
        "sticker": st,
        "track": tr,
        "track_label": tr["label"] if tr else "",
        "ritual": ritual_text,
        "reactions": {},
        "reacted": [],
        "comments": [],
        "own": True,
        "updated": now,
    }
    d = store.load_feed()
    d["posts"].append(post)
    store.save_feed(d)
    return copy.deepcopy(post)


def publish_ritual_status(text=None, now=None):
    """Публикует статус музыкального ритуала («Слушает сейчас: …») в ленту."""
    now = _now(now)
    info = current_ritual(now)
    label = str(text or info["text"]).strip()
    # не дублируем один и тот же статус подряд в течение 5 минут
    for p in store.load_feed()["posts"]:
        if (p.get("kind") == "ritual" and p.get("author_id") == MY_AUTHOR_ID
                and p.get("ritual") == label and now - int(p.get("ts") or 0) < 300):
            return copy.deepcopy(p)
    return publish_post(text=label, track=info.get("track"), kind="ritual",
                        origin="ritual", now=now)


def add_friend_post(author_id, text="", image_path=None, origin="wall",
                    group_name="", sticker=None, track=None, ts=None, now=None):
    """Локальное добавление поста от друга (например, из демо/импорта круга).

    Входящие картинки сохраняются в feed_cache/ с лимитом 1.2 МБ и попадают под
    общий 500 МБ LRU-лимит."""
    aid = str(author_id or "")
    now = _now(now)
    ts = _now(ts if ts is not None else now)
    text_clean = str(text or "").strip()[:POST_TEXT_MAX]
    st = _normalize_sticker(sticker) if sticker else None
    tr = _sanitize_track(track)
    image_file = ""
    if image_path:
        image_file, _w, _h, _sz = save_compressed(
            image_path, paths.FEED_CACHE, f"friend_{aid}_{uuid.uuid4().hex[:8]}",
            POST_IMAGE_MAX_SIDE, POST_IMAGE_MAX_BYTES)
    if not text_clean and not image_file and not st and not tr:
        raise ValueError("Пустой пост друга")
    pid = uuid.uuid4().hex[:12]
    uid = f"{aid}:{pid}"
    post = {
        "id": pid, "uid": uid, "key": f"feed:{uid}",
        "kind": "ritual" if origin == "ritual" else "post",
        "origin": str(origin or "wall"),
        "group_name": str(group_name or "")[:80],
        "author_id": aid,
        "author": str(store.friend_display(aid)) if aid != MY_AUTHOR_ID else store.profile_display_name(),
        "ts": ts, "ttl": POST_TTL, "text": text_clean, "image": image_file,
        "sticker": st, "track": tr, "track_label": tr["label"] if tr else "",
        "ritual": text_clean if origin == "ritual" else "",
        "reactions": {}, "reacted": [], "comments": [], "own": False, "updated": now,
    }
    d = store.load_feed()
    d["posts"].append(post)
    store.save_feed(d)
    enforce_cache_limit()
    return copy.deepcopy(post)


def delete_feed_post(uid, now=None):
    now = _now(now)
    d = store.load_feed()
    keep, removed = [], 0
    for p in d["posts"]:
        if str(p.get("uid") or p.get("id")) == str(uid):
            _safe_remove_media(p.get("image"))
            d["deleted"]["posts"][str(uid)] = now
            removed += 1
        else:
            keep.append(p)
    if removed:
        d["posts"] = keep
        store.save_feed(d)
    return removed > 0


def _display_reactions(reactions):
    """Приводит ключи реакций профиля ('emoji/🔥' или 'pack/id') к чипам."""
    out = {}
    for k, v in (reactions or {}).items():
        if not isinstance(v, int) or v <= 0:
            continue
        ks = str(k)
        if ks.startswith("emoji/"):
            key = ks.split("/", 1)[1] or "☺"
        elif "/" in ks:
            key = "✦"
        else:
            key = ks
        out[key] = out.get(key, 0) + v
    return out


def _apply_social_overlay(item, overlay):
    delta = (overlay or {}).get("delta") or {}
    base = dict(item.get("reactions") or {})
    merged = {}
    for k in set(base) | set(delta):
        val = int(base.get(k) or 0) + int(delta.get(k) or 0)
        if val > 0:
            merged[k] = val
    item["reactions"] = merged
    item["reacted"] = list((overlay or {}).get("reacted") or item.get("reacted") or [])
    extra_c = list((overlay or {}).get("comments") or [])
    item["comments"] = list(item.get("comments") or []) + extra_c
    return item


def circle_feed(now=None, author_id=None):
    """Единый хронологический поток (новые сверху): посты стен, групп и ритуала.

    Источники:
      - стена пользователя (profile['posts']) -> origin='wall', author_id='me';
      - записи локальных групп (profile['groups']) -> origin='group';
      - посты ленты и синхронизированные посты/ритуалы друзей (feed.json).
    """
    now = _now(now)
    d = store.load_feed()
    social = d.get("social") or {}
    items = []

    profile = store.load_profile()
    my_name = store.profile_display_name(profile)
    for p in profile.get("posts") or []:
        if not isinstance(p, dict):
            continue
        ts = int(p.get("ts") or 0)
        if not is_post_alive({"ts": ts, "ttl": POST_TTL}, now):
            continue
        pid = str(p.get("id") or "")
        item = {
            "key": f"wall:{pid}", "id": pid, "uid": f"me:wall:{pid}",
            "kind": "post", "origin": "wall", "origin_label": "Стена",
            "author_id": MY_AUTHOR_ID, "author": my_name, "group_id": "", "group_name": "",
            "ts": ts, "text": str(p.get("text") or ""),
            "image": str(p.get("image") or ""),
            "sticker": _normalize_sticker(p.get("sticker")),
            "track": _sanitize_track(p.get("track")),
            "track_label": "", "ritual": "",
            "reactions": _display_reactions(p.get("reactions")),
            "reacted": [], "comments": list(p.get("comments") or []),
            "own": True,
        }
        if item["track"]:
            item["track_label"] = item["track"]["label"]
        items.append(_apply_social_overlay(item, social.get(item["key"])))

    for g in profile.get("groups") or []:
        if not isinstance(g, dict):
            continue
        gid = str(g.get("id") or "")
        gname = str(g.get("name") or "Группа")
        for p in g.get("posts") or []:
            if not isinstance(p, dict):
                continue
            ts = int(p.get("ts") or 0)
            if not is_post_alive({"ts": ts, "ttl": POST_TTL}, now):
                continue
            pid = str(p.get("id") or "")
            item = {
                "key": f"group:{gid}:{pid}", "id": pid, "uid": f"me:group:{gid}:{pid}",
                "kind": "post", "origin": "group",
                "origin_label": f"Группа · {gname}",
                "author_id": MY_AUTHOR_ID,
                "author": str(p.get("author") or my_name),
                "group_id": gid, "group_name": gname,
                "ts": ts, "text": str(p.get("text") or ""),
                "image": str(p.get("image") or ""),
                "sticker": _normalize_sticker(p.get("sticker")),
                "track": _sanitize_track(p.get("track")),
                "track_label": "", "ritual": "",
                "reactions": _display_reactions(p.get("reactions")),
                "reacted": [], "comments": list(p.get("comments") or []),
                "own": True,
            }
            if item["track"]:
                item["track_label"] = item["track"]["label"]
            items.append(_apply_social_overlay(item, social.get(item["key"])))

    label_by_origin = {"wall": "Стена друга", "friend": "Круг друзей",
                       "group": "Группа", "ritual": "Ритуал", "feed": "Лента круга"}
    for p in d.get("posts") or []:
        if not isinstance(p, dict) or not is_post_alive(p, now):
            continue
        p_aid = str(p.get("author_id") or MY_AUTHOR_ID)
        # посты неподтверждённых контактов не попадают в «Ленту круга»
        if p_aid != MY_AUTHOR_ID and not is_confirmed_friend(p_aid):
            continue
        uid = str(p.get("uid") or f"{p.get('author_id')}:{p.get('id')}")
        key = str(p.get("key") or f"feed:{uid}")
        origin = str(p.get("origin") or "feed")
        group_name = str(p.get("group_name") or "")
        if origin == "group" and group_name:
            olbl = f"Группа · {group_name}"
        else:
            olbl = label_by_origin.get(origin, "Лента круга")
        if p.get("kind") == "ritual":
            olbl = "Музыкальный ритуал"
        item = copy.deepcopy(p)
        item.update({
            "key": key, "uid": uid,
            "origin": origin, "origin_label": olbl,
            "kind": str(p.get("kind") or "post"),
            "author_id": str(p.get("author_id") or MY_AUTHOR_ID),
            "author": str(p.get("author") or "Друг"),
            "group_name": group_name, "group_id": str(p.get("group_id") or ""),
            "text": str(p.get("text") or ""),
            "image": str(p.get("image") or ""),
            "reactions": dict(p.get("reactions") or {}),
            "reacted": list(p.get("reacted") or []),
            "comments": list(p.get("comments") or []),
            "own": str(p.get("author_id") or "") == MY_AUTHOR_ID,
        })
        items.append(item)

    if author_id is not None:
        aid = str(author_id)
        items = [i for i in items if str(i.get("author_id")) == aid]
    items.sort(key=lambda i: (-int(i.get("ts") or 0), str(i.get("key"))))
    return items


def _find_feed_item(d, key_or_id):
    s = str(key_or_id or "")
    for p in d.get("posts") or []:
        uid = str(p.get("uid") or p.get("id"))
        if s in (f"feed:{uid}", uid, str(p.get("id"))):
            return p, f"feed:{uid}"
    return None, s


def _social_entry(d, key):
    soc = d.setdefault("social", {}).setdefault(
        key, {"delta": {}, "reacted": [], "comments": []})
    soc.setdefault("delta", {})
    soc.setdefault("reacted", [])
    soc.setdefault("comments", [])
    return soc


def toggle_reaction(key_or_id, emoji="❤️"):
    """Переключает реакцию текущего пользователя на пост ленты/стены/группы."""
    emoji = str(emoji or "❤️").strip()[:16] or "❤️"
    d = store.load_feed()
    p, key = _find_feed_item(d, key_or_id)
    if p is not None:
        r = dict(p.get("reactions") or {})
        reacted = list(p.get("reacted") or [])
        if emoji in reacted:
            reacted.remove(emoji)
            r[emoji] = max(0, int(r.get(emoji) or 0) - 1)
            if r[emoji] <= 0:
                r.pop(emoji, None)
        else:
            reacted.append(emoji)
            r[emoji] = int(r.get(emoji) or 0) + 1
        p["reactions"] = r
        p["reacted"] = reacted
        store.save_feed(d)
        return dict(r)

    soc = _social_entry(d, key)
    reacted = list(soc["reacted"])
    delta = dict(soc["delta"])
    if emoji in reacted:
        reacted.remove(emoji)
        delta[emoji] = int(delta.get(emoji) or 0) - 1
    else:
        reacted.append(emoji)
        delta[emoji] = int(delta.get(emoji) or 0) + 1
    soc["reacted"] = reacted
    soc["delta"] = delta
    store.save_feed(d)
    for it in circle_feed():
        if it["key"] == key:
            return dict(it["reactions"])
    return {k: v for k, v in delta.items() if v > 0}


def add_comment(key_or_id, text, now=None):
    text = str(text or "").strip()[:POST_COMMENT_MAX]
    if not text:
        return None
    now = _now(now)
    comment = {
        "id": uuid.uuid4().hex[:8], "author_id": MY_AUTHOR_ID,
        "author": store.profile_display_name(), "text": text, "ts": now,
    }
    d = store.load_feed()
    p, key = _find_feed_item(d, key_or_id)
    if p is not None:
        cs = list(p.get("comments") or [])
        cs.append(comment)
        p["comments"] = cs[-200:]
    else:
        soc = _social_entry(d, key)
        soc["comments"] = (list(soc["comments"]) + [comment])[-200:]
    store.save_feed(d)
    return copy.deepcopy(comment)


# ---------------------------------------------------------------------------
# Кэш входящих медиа от друзей (500 МБ, LRU) и автоочистка TTL
# ---------------------------------------------------------------------------

def cache_files(cache_dir=None):
    cdir = cache_dir or paths.FEED_CACHE
    try:
        names = os.listdir(cdir)
    except OSError:
        return []
    out = []
    for n in names:
        fp = os.path.join(cdir, n)
        if os.path.isfile(fp) and not n.endswith(".tmp"):
            out.append(fp)
    return out


def cache_size_bytes(cache_dir=None):
    total = 0
    for fp in cache_files(cache_dir):
        try:
            total += os.path.getsize(fp)
        except OSError:
            pass
    return total


def touch_media(path):
    """Отмечает обращение к медиафайлу входящего кэша (LRU по mtime)."""
    rp = _managed_dir(path)
    if not rp or not os.path.isfile(rp):
        return
    if os.path.realpath(os.path.dirname(rp)) == os.path.realpath(paths.FEED_CACHE):
        try:
            now = time.time()
            os.utime(rp, (now, now))
        except OSError:
            pass


def enforce_cache_limit(max_bytes=FEED_CACHE_MAX_BYTES, cache_dir=None):
    """Жёсткий лимит входящего кэша: удаляет файлы по LRU (сначала сироты,
    затем самые давно не использовавшиеся по mtime), пока размер не станет
    <= max_bytes. У ссылок на удалённые файлы в ленте очищает поле image.

    Возвращает статистику {size, limit, removed, freed}."""
    cdir = cache_dir or paths.FEED_CACHE
    max_bytes = int(max_bytes)
    files = cache_files(cdir)
    sizes = {}
    for fp in files:
        try:
            sizes[fp] = os.path.getsize(fp)
        except OSError:
            sizes[fp] = 0
    total = sum(sizes.values())
    if total <= max_bytes:
        return {"size": total, "limit": max_bytes, "removed": 0, "freed": 0}

    d = store.load_feed()
    referenced = {}
    for coll, field in ((d["stories"], "stories"), (d["posts"], "posts")):
        for it in coll:
            img = it.get("image")
            if not img:
                continue
            rp = os.path.realpath(img)
            if rp not in referenced:
                referenced[rp] = []
            referenced[rp].append((field, it))

    def mtime(fp):
        try:
            return os.path.getmtime(fp)
        except OSError:
            return 0.0

    orphans = sorted((fp for fp in files if os.path.realpath(fp) not in referenced), key=mtime)
    used = sorted((fp for fp in files if os.path.realpath(fp) in referenced), key=mtime)

    removed, freed, cleared_refs = 0, 0, False
    for fp in orphans + used:
        if total <= max_bytes:
            break
        sz = sizes.get(fp, 0)
        try:
            os.remove(fp)
        except OSError:
            continue
        removed += 1
        freed += sz
        total -= sz
        for field, it in referenced.get(os.path.realpath(fp), []):
            it["image"] = ""
            cleared_refs = True

    if cleared_refs:
        store.save_feed(d)
    return {"size": max(0, total), "limit": max_bytes, "removed": removed, "freed": freed}


def cleanup(now=None):
    """Удаляет истёкшие истории (> 24 ч) и их файлы, истёкшие посты ленты,
    избыточные истории сверх 3 на автора и чистит сироты + LRU кэша.

    Безопасно вызывается при старте приложения, в фоне и после приёма пакетов.
    Возвращает статистику удалений."""
    now = _now(now)
    ensure_dirs()
    d = store.load_feed()
    changed = False
    stories_removed = 0
    posts_removed = 0

    keep_s = []
    for s in d["stories"]:
        if not isinstance(s, dict) or not is_story_alive(s, now):
            if isinstance(s, dict):
                _safe_remove_media(s.get("image"))
                sid = str(s.get("id") or "")
                if sid:
                    d["deleted"]["stories"][sid] = now
                stories_removed += 1
            changed = True
        else:
            keep_s.append(s)

    # Лимит ≤ 3 активных историй на автора (оставляем самые свежие).
    by_author = {}
    for s in keep_s:
        by_author.setdefault(str(s.get("author_id") or MY_AUTHOR_ID), []).append(s)
    evicted_ids = set()
    for aid, lst in by_author.items():
        if len(lst) <= STORY_MAX_PER_USER:
            continue
        lst_sorted = sorted(lst, key=lambda s: -int(s.get("ts") or 0))
        for s in lst_sorted[STORY_MAX_PER_USER:]:
            evicted_ids.add(str(s.get("id")))
            _safe_remove_media(s.get("image"))
            d["deleted"]["stories"][str(s.get("id"))] = now
            stories_removed += 1
            changed = True
    d["stories"] = [s for s in keep_s if str(s.get("id")) not in evicted_ids]

    keep_p = []
    for p in d["posts"]:
        if not isinstance(p, dict) or not is_post_alive(p, now):
            if isinstance(p, dict):
                _safe_remove_media(p.get("image"))
                uid = str(p.get("uid") or p.get("id") or "")
                if uid:
                    d["deleted"]["posts"][uid] = now
                posts_removed += 1
            changed = True
        else:
            keep_p.append(p)
    d["posts"] = keep_p

    # Tombstone'ы нужны ровно столько, сколько живёт запись (потом TTL её сам убьёт).
    for k in ("stories", "posts"):
        horizon = STORY_TTL if k == "stories" else POST_TTL
        before = d["deleted"][k]
        after = {kk: vv for kk, vv in before.items() if now - int(vv or 0) < horizon}
        if len(after) != len(before):
            d["deleted"][k] = after
            changed = True

    valid_sids = {str(s.get("id")) for s in d["stories"]}
    v_before = list(d.get("viewed") or [])
    v_after = [x for x in v_before if str(x) in valid_sids]
    if len(v_after) != len(v_before):
        d["viewed"] = v_after
        changed = True

    if changed:
        store.save_feed(d)

    # Удаляем ничейные файлы своих медиа (остановка посреди записи и т.п.).
    referenced_media = set()
    for coll in (d["stories"], d["posts"]):
        for it in coll:
            rp = _managed_dir(it.get("image"))
            if rp:
                referenced_media.add(rp)
    orphan_files = 0
    try:
        names = os.listdir(paths.FEED_MEDIA)
    except OSError:
        names = []
    for n in names:
        fp = os.path.join(paths.FEED_MEDIA, n)
        if os.path.isfile(fp) and n.endswith(".tmp"):
            # старые tmp-файлы старше часа
            try:
                if now - os.path.getmtime(fp) > 3600:
                    os.remove(fp)
            except OSError:
                pass
        elif os.path.isfile(fp) and os.path.realpath(fp) not in referenced_media:
            try:
                os.remove(fp)
                orphan_files += 1
            except OSError:
                pass

    cache_stats = enforce_cache_limit(FEED_CACHE_MAX_BYTES)
    return {
        "stories_removed": stories_removed,
        "posts_removed": posts_removed,
        "removed": stories_removed + posts_removed,
        "orphan_files_removed": orphan_files,
        "cache_size": cache_stats["size"],
        "cache_evicted": cache_stats["removed"],
    }


def startup_cleanup(force=False):
    """Стартовая автоочистка (один раз за запуск процесса, если не force=True)."""
    global _startup_done
    with _startup_lock:
        if _startup_done and not force:
            return {"skipped": True}
        _startup_done = True
    try:
        return cleanup()
    except Exception as exc:  # noqa: BLE001 — фоновая очистка не должна ронять старт
        return {"error": str(exc)[:120]}


def _bg_loop(interval):
    while not _bg_stop.wait(max(1.0, float(interval))):
        try:
            cleanup()
        except Exception:
            pass


def start_background_cleanup(interval=60.0):
    """Запускает фоновую автоочистку историй/кэша раз в interval секунд."""
    global _bg_thread
    with _bg_lock:
        if _bg_thread is not None and _bg_thread.is_alive():
            return False
        _bg_stop.clear()
        _bg_thread = threading.Thread(
            target=_bg_loop, args=(interval,), daemon=True, name="nocturne-feed-gc")
        _bg_thread.start()
        return True


def stop_background_cleanup():
    """Останавливает фоновую автоочистку (используется в тестах/при выходе)."""
    with _bg_lock:
        _bg_stop.set()
        return True


# ---------------------------------------------------------------------------
# P2P-обмен историями и постами ленты (только подтверждённые друзья, TTL, размер)
# ---------------------------------------------------------------------------

def my_peer_id():
    """Мой идентификатор в круге друзей (profile.friend_id или id устройства)."""
    pr = store.load_profile()
    return str(pr.get("friend_id") or pr.get("peer_id") or store.DEVICE_ID)[:60]


def is_confirmed_friend(fid):
    """Подтверждённый друг из списка контактов (никогда не «me»)."""
    fid = str(fid or "")
    if not fid or fid == MY_AUTHOR_ID:
        return False
    return store.is_confirmed_friend(fid)


def confirmed_friend_for_token(token="", friend_id=""):
    return store.confirmed_friend_for_token(token=token, friend_id=friend_id)


def packet_size_bytes(packet):
    try:
        return len(json.dumps(packet, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        return MAX_SYNC_PACKET_BYTES + 1


def _b64e_bytes(raw):
    return base64.b64encode(raw).decode("ascii")


def _b64d_str(text):
    s = str(text or "").strip()
    if not s:
        return b""
    if s.startswith("data:") and "," in s:
        s = s.split(",", 1)[1]
    s = re.sub(r"\s+", "", s)
    pad = "=" * (-len(s) % 4)
    return base64.b64decode(s + pad, validate=True)


def _wire_story(s):
    out = {
        "id": str(s.get("id")),
        "author_id": my_peer_id(),
        "author": str(s.get("author") or "")[:80],
        "ts": int(s.get("ts") or 0),
        "ttl": STORY_TTL,
        "text": str(s.get("text") or "")[:STORY_MAX_TEXT],
        "media_type": "video" if (s.get("media_type") == "video"
                                  or is_video_path(s.get("image"))) else "image",
        "sticker": _normalize_sticker(s.get("sticker")),
        "track": _sanitize_track(s.get("track")),
        "replies": [
            {"id": str(r.get("id") or "")[:16],
             "text": str(r.get("text") or "")[:POST_COMMENT_MAX],
             "ts": int(r.get("ts") or 0),
             "from": str(r.get("from") or "")[:60]}
            for r in (s.get("replies") or [])[:50] if isinstance(r, dict)
        ],
    }
    img = s.get("image")
    # Видео не встраиваем в P2P-пакет (ролики большие): история уходит как
    # текстовая/стикерная метка media_type=video без image_b64.
    is_video = out["media_type"] == "video"
    if img and os.path.isfile(img) and not is_video:
        try:
            raw = open(img, "rb").read()
            if len(raw) > STORY_MAX_BYTES:
                raw = compress_image(raw, STORY_MAX_SIDE, STORY_MAX_BYTES)
            b64 = _b64e_bytes(raw)
            if len(b64) <= MAX_STORY_WIRE_B64:
                out["image_b64"] = b64
                out["image_bytes"] = len(raw)
        except Exception:
            pass
    return out


def _wire_post(item):
    out = {
        "id": str(item.get("id")),
        "origin": str(item.get("origin") or "wall"),
        "kind": str(item.get("kind") or "post"),
        "group_name": str(item.get("group_name") or "")[:80],
        "author": str(item.get("author") or "")[:80],
        "ts": int(item.get("ts") or 0),
        "ttl": POST_TTL,
        "text": str(item.get("text") or "")[:POST_TEXT_MAX],
        "sticker": _normalize_sticker(item.get("sticker")),
        "track": _sanitize_track(item.get("track")),
        "ritual": str(item.get("ritual") or "")[:200],
    }
    img = item.get("image")
    if img and os.path.isfile(img):
        try:
            raw = open(img, "rb").read()
            if len(raw) > POST_IMAGE_MAX_BYTES:
                raw = compress_post_image(raw)
            b64 = _b64e_bytes(raw)
            if len(b64) <= MAX_POST_WIRE_B64:
                out["image_b64"] = b64
                out["image_bytes"] = len(raw)
        except Exception:
            pass
    return out


def build_sync_packet(now=None, max_bytes=MAX_SYNC_PACKET_BYTES, recipient_id=None):
    """Формирует пакет исходящих историй/постов для P2P-обмена.

    - Если явно указан получатель recipient_id и он НЕ подтверждённый друг —
      отдаёт пустой пакет (данные отдаются только подтверждённым друзьям).
    - Содержит только свои активные (не истёкшие по TTL) истории и посты,
      картинки уже сжаты (истории < 500 КБ, посты <= 1.2 МБ), треки — только
      текстовые метаданные, локальные пути файлов не передаются.
    - Итоговый JSON гарантированно <= max_bytes."""
    now = _now(now)
    pid = my_peer_id()
    pkt = {
        "kind": "nocturne.circle_feed",
        "version": 1,
        "from": pid,
        "author": store.profile_display_name(),
        "sent_at": now,
        "stories": [],
        "posts": [],
        "story_replies": [],
    }
    if recipient_id is not None and not is_confirmed_friend(recipient_id):
        pkt["blocked"] = True
        return pkt

    cleanup(now=now)
    for s in active_stories(MY_AUTHOR_ID, now=now)[:STORY_MAX_PER_USER]:
        pkt["stories"].append(_wire_story(s))

    # Исходящие ответы на истории друзей — возвращаем автору истории.
    for s in active_stories(now=now):
        aid = str(s.get("author_id") or "")
        if aid == MY_AUTHOR_ID or not is_confirmed_friend(aid):
            continue
        orig_sid = str(s.get("id") or "")
        prefix = f"{aid}_"
        if orig_sid.startswith(prefix):
            orig_sid = orig_sid[len(prefix):]
        for r in (s.get("replies") or []):
            if isinstance(r, dict) and str(r.get("from_id") or "") == MY_AUTHOR_ID:
                pkt["story_replies"].append({
                    "story_id": orig_sid,
                    "reply": {"id": str(r.get("id") or "")[:16],
                              "text": str(r.get("text") or "")[:POST_COMMENT_MAX],
                              "ts": int(r.get("ts") or 0),
                              "from": str(r.get("from") or "")[:60],
                              "from_id": my_peer_id()},
                })

    own_items = [it for it in circle_feed(now=now)
                 if it.get("author_id") == MY_AUTHOR_ID
                 and is_post_alive({"ts": it.get("ts"), "ttl": POST_TTL}, now)]
    own_items.sort(key=lambda i: -int(i.get("ts") or 0))
    budget_items = own_items[:MAX_POSTS_PER_PACKET]
    for it in budget_items:
        pkt["posts"].append(_wire_post(it))

    max_bytes = int(max_bytes)
    # Жёсткая проверка размера пакета: при превышении отбрасываем самые старые
    # посты, затем самые тяжёлые вложения, пока JSON не уложится в лимит.
    def fits():
        return packet_size_bytes(pkt) <= max_bytes

    while not fits() and pkt["posts"]:
        pkt["posts"].pop()
    if not fits():
        # оставляем только истории с самыми маленькими вложениями
        pkt["stories"].sort(key=lambda s: len(str(s.get("image_b64") or "")))
        while not fits() and len(pkt["stories"]) > 1:
            pkt["stories"].pop()
        while not fits() and pkt["stories"]:
            s = pkt["stories"].pop()
            if not s.get("image_b64"):
                break
    if not fits():
        pkt["stories"], pkt["posts"] = [], []
        pkt["story_replies"] = []
    return pkt


def _incoming_story_image(b64, sender, sid):
    if not b64:
        return "", 0, 0, 0
    s = str(b64)
    if len(s) > MAX_STORY_WIRE_B64 + 1024:
        raise ValueError("story image base64 too large")
    raw = _b64d_str(s)
    if len(raw) > STORY_MAX_BYTES * 2 + 4096:
        raise ValueError("story image bytes too large")
    safe_sender = re.sub(r"[^0-9A-Za-z_-]", "_", str(sender))[:40]
    return save_compressed(raw, paths.FEED_CACHE,
                           f"story_{safe_sender}_{sid}",
                           STORY_MAX_SIDE, STORY_MAX_BYTES)


def _incoming_post_image(b64, sender, pid):
    if not b64:
        return ""
    s = str(b64)
    if len(s) > MAX_POST_WIRE_B64 + 1024:
        raise ValueError("post image base64 too large")
    raw = _b64d_str(s)
    if len(raw) > POST_IMAGE_MAX_BYTES * 2 + 4096:
        raise ValueError("post image bytes too large")
    safe_sender = re.sub(r"[^0-9A-Za-z_-]", "_", str(sender))[:40]
    path, _w, _h, _sz = save_compressed(raw, paths.FEED_CACHE,
                                        f"post_{safe_sender}_{pid}",
                                        POST_IMAGE_MAX_SIDE, POST_IMAGE_MAX_BYTES)
    return path


def _resolve_sender_id(packet, sender_id, friend_id, token, trusted=False):
    token = str(token or "")
    explicit = str(friend_id or sender_id or "").strip()
    if trusted:
        # Вызывающий (sync.py) уже проверил токен и привязку сопряжения.
        return explicit if explicit and is_confirmed_friend(explicit) else ""
    if token:
        # Сетевой режим по токену: токен обязан быть привязан к подтверждённому
        # другу (прямо в карточке друга либо через sync._resolve_feed_friend).
        f = store.confirmed_friend_for_token(token=token)
        if f and str(f.get("token") or "") == token:
            if explicit and explicit != f["id"]:
                return ""
            return f["id"]
        return ""
    if explicit and is_confirmed_friend(explicit):
        return explicit
    pf = str(packet.get("from") or "")
    if pf and is_confirmed_friend(pf):
        return pf
    return ""


def ingest_sync_packet(packet, sender_id=None, token="", friend_id=None,
                       now=None, trusted=False):
    """Принимает пакет историй/постов от друга с проверками прав, размера и TTL.

    Возвращает dict {ok, reason, stories, posts, skipped, sender_id}. Никогда
    не бросает исключение на вредоносных/битых входных данных."""
    now = _now(now)
    result = {"ok": False, "reason": "", "stories": 0, "posts": 0,
              "skipped": 0, "sender_id": ""}
    if not isinstance(packet, dict):
        result["reason"] = "bad_packet"
        return result
    if packet.get("kind") not in (None, "nocturne.circle_feed"):
        result["reason"] = "bad_kind"
        return result

    # 1. Размер пакета целиком — до любой обработки вложений.
    psize = packet_size_bytes(packet)
    if psize > MAX_SYNC_PACKET_BYTES:
        result["reason"] = "packet_too_large"
        result["size"] = psize
        return result

    # 2. Отправитель — только подтверждённый друг из списка контактов.
    sender = _resolve_sender_id(packet, sender_id, friend_id, token, trusted=trusted)
    result["sender_id"] = sender
    if not sender or not is_confirmed_friend(sender):
        result["reason"] = "not_friend"
        return result

    cleanup(now=now)
    d = store.load_feed()
    tomb_s = d["deleted"]["stories"]
    tomb_p = d["deleted"]["posts"]
    sender_author_default = store.friend_display(sender)

    # --- Истории ---
    raw_stories = packet.get("stories") or []
    if isinstance(raw_stories, list):
        if len(raw_stories) > MAX_STORIES_PER_PACKET:
            result["skipped"] += len(raw_stories) - MAX_STORIES_PER_PACKET
        for ws in raw_stories[:MAX_STORIES_PER_PACKET]:
            try:
                if not isinstance(ws, dict):
                    result["skipped"] += 1
                    continue
                orig_id = re.sub(r"[^0-9A-Za-z_-]", "", str(ws.get("id") or ""))[:40]
                if not orig_id:
                    result["skipped"] += 1
                    continue
                ts = int(ws.get("ts") or 0)
                ttl = min(int(ws.get("ttl") or STORY_TTL), STORY_TTL)
                # проверка TTL строго по 24 ч
                if not is_story_alive({"ts": ts, "ttl": ttl}, now):
                    result["skipped"] += 1
                    continue
                local_id = f"{sender}_{orig_id}"[:90]
                tkey = local_id
                if int(tomb_s.get(tkey) or 0) >= ts:
                    result["skipped"] += 1
                    continue

                text = str(ws.get("text") or "").strip()[:STORY_MAX_TEXT]
                st = _normalize_sticker(ws.get("sticker"))
                b64 = ws.get("image_b64")
                img_file, w, h, fsize = "", 0, 0, 0
                if b64:
                    img_file, w, h, fsize = _incoming_story_image(b64, sender, orig_id)
                if not img_file and not text and not st:
                    result["skipped"] += 1
                    continue

                tr = _sanitize_track(ws.get("track"))
                label = tr["label"] if tr else ""
                # author_id — строго аутентифицированный отправитель (не из payload!)
                existing = None
                for s in d["stories"]:
                    if (str(s.get("id")) == local_id
                            or (str(s.get("id")) == orig_id
                                and str(s.get("author_id")) == sender)):
                        existing = s
                        break
                if not img_file and existing and existing.get("image") and "image_b64" not in ws:
                    # обновление только текста/стикера без вложения — фото не затираем
                    img_file = str(existing.get("image") or "")
                    w = int(existing.get("width") or 0)
                    h = int(existing.get("height") or 0)
                    fsize = int(existing.get("image_bytes") or 0)
                rec = {
                    "id": local_id, "author_id": sender,
                    "author": str(ws.get("author") or sender_author_default)[:80],
                    "ts": ts, "ttl": STORY_TTL, "expires": ts + STORY_TTL,
                    "text": text, "image": img_file, "width": w, "height": h,
                    "image_bytes": fsize,
                    "media_type": str(ws.get("media_type") or "image"),
                    "duration_ms": int(ws.get("duration_ms") or 0),
                    "sticker": st, "track": tr,
                    "track_label": label, "listening": label,
                    "reactions": dict(existing.get("reactions") or {}) if existing else {},
                    "replies": list(existing.get("replies") or []) if existing else [],
                    "own": False, "updated": now,
                }
                # ответы (replies) сливаются по id без дублей
                merged_reps = {}
                for r in (list(existing.get("replies") or []) if existing else []) + list(rec.get("replies") or []):
                    rid = str(r.get("id") or "")
                    if rid:
                        merged_reps[rid] = r
                inc_reps = {}
                for r in ws.get("replies") or []:
                    if isinstance(r, dict) and r.get("id"):
                        inc_reps[str(r["id"])[:16]] = {
                            "id": str(r["id"])[:16],
                            "text": str(r.get("text") or "")[:POST_COMMENT_MAX],
                            "ts": int(r.get("ts") or 0),
                            "from": str(r.get("from") or "")[:60],
                        }
                for r in (list(rec["replies"]) + list(inc_reps.values())):
                    rid = str(r.get("id") or "")
                    if rid:
                        merged_reps[rid] = r
                rec["replies"] = sorted(merged_reps.values(), key=lambda r: int(r.get("ts") or 0))[-100:]
                if existing is not None:
                    # файл старой версии под тем же именем перезаписан save_compressed
                    old_img = existing.get("image")
                    if old_img and os.path.realpath(old_img) != os.path.realpath(img_file or ""):
                        _safe_remove_media(old_img)
                    existing.update(rec)
                else:
                    d["stories"].append(rec)
                result["stories"] += 1
            except Exception:
                result["skipped"] += 1

    # Лимит 3 активные истории на автора и для принятых историй друга.
    mine_sender = sorted(
        [s for s in d["stories"] if str(s.get("author_id")) == sender],
        key=lambda s: -int(s.get("ts") or 0))
    for extra in mine_sender[STORY_MAX_PER_USER:]:
        d["stories"].remove(extra)
        _safe_remove_media(extra.get("image"))
        tomb_s[str(extra.get("id"))] = now

    # --- Ответы друга на мои истории (story_replies) ---
    raw_reps = packet.get("story_replies") or []
    replies_applied = 0
    if isinstance(raw_reps, list):
        for item in raw_reps[:200]:
            if not isinstance(item, dict) or not isinstance(item.get("reply"), dict):
                continue
            orig_sid = re.sub(r"[^0-9A-Za-z_-]", "", str(item.get("story_id") or ""))[:40]
            rw = item["reply"]
            txt = str(rw.get("text") or "").strip()[:POST_COMMENT_MAX]
            rid = str(rw.get("id") or "")[:16]
            if not orig_sid or not txt or not rid:
                continue
            target = None
            for s in d["stories"]:
                if str(s.get("author_id")) != MY_AUTHOR_ID:
                    continue
                if str(s.get("id")) == orig_sid:
                    target = s
                    break
            if target is None:
                result["skipped"] += 1
                continue
            reps = list(target.get("replies") or [])
            if any(str(r.get("id")) == rid for r in reps if isinstance(r, dict)):
                continue
            reps.append({"id": rid, "text": txt, "ts": int(rw.get("ts") or now),
                         "from": str(rw.get("from") or sender_author_default)[:60],
                         "from_id": sender})
            target["replies"] = reps[-100:]
            replies_applied += 1
    if replies_applied:
        result["replies"] = replies_applied

    # --- Посты ---
    raw_posts = packet.get("posts") or []
    if isinstance(raw_posts, list):
        if len(raw_posts) > MAX_POSTS_PER_PACKET:
            result["skipped"] += len(raw_posts) - MAX_POSTS_PER_PACKET
        for wp in raw_posts[:MAX_POSTS_PER_PACKET]:
            try:
                if not isinstance(wp, dict):
                    result["skipped"] += 1
                    continue
                orig_id = re.sub(r"[^0-9A-Za-z_-]", "", str(wp.get("id") or ""))[:40]
                if not orig_id:
                    result["skipped"] += 1
                    continue
                ts = int(wp.get("ts") or 0)
                ttl = min(int(wp.get("ttl") or POST_TTL), POST_TTL)
                if not is_post_alive({"ts": ts, "ttl": ttl}, now):
                    result["skipped"] += 1
                    continue
                uid = f"{sender}:{orig_id}"
                if int(tomb_p.get(uid) or 0) >= ts:
                    result["skipped"] += 1
                    continue

                text = str(wp.get("text") or "").strip()[:POST_TEXT_MAX]
                st = _normalize_sticker(wp.get("sticker"))
                b64 = wp.get("image_b64")
                img_file = _incoming_post_image(b64, sender, orig_id) if b64 else ""
                if not img_file and not text and not st:
                    result["skipped"] += 1
                    continue

                origin = str(wp.get("origin") or "wall")
                if origin not in ("wall", "friend", "group", "ritual", "feed"):
                    origin = "friend"
                kind = "ritual" if wp.get("kind") == "ritual" or origin == "ritual" else "post"
                tr = _sanitize_track(wp.get("track"))
                ritual_txt = str(wp.get("ritual") or (text if kind == "ritual" else ""))[:200]
                existing = None
                for p in d["posts"]:
                    if str(p.get("uid")) == uid:
                        existing = p
                        break
                rec = {
                    "id": orig_id, "uid": uid, "key": f"feed:{uid}",
                    "kind": kind, "origin": origin,
                    "group_name": str(wp.get("group_name") or "")[:80],
                    "group_id": "",
                    "author_id": sender,
                    "author": str(wp.get("author") or sender_author_default)[:80],
                    "ts": ts, "ttl": ttl, "text": text, "image": img_file,
                    "sticker": st, "track": tr,
                    "track_label": tr["label"] if tr else "",
                    "ritual": ritual_txt,
                    "reactions": dict(existing.get("reactions") or {}) if existing else {},
                    "reacted": list(existing.get("reacted") or []) if existing else [],
                    "comments": list(existing.get("comments") or []) if existing else [],
                    "own": False, "updated": now,
                }
                if existing is not None:
                    existing.update(rec)
                else:
                    d["posts"].append(rec)
                result["posts"] += 1
            except Exception:
                result["skipped"] += 1

    # Медиа из постов могло перезаписать файл с тем же именем — чистим дубликаты image.
    store.save_feed(d)
    enforce_cache_limit(FEED_CACHE_MAX_BYTES)
    result["ok"] = True
    result["reason"] = "ok"
    return result
