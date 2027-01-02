"""Самодиагностика Nocturne (local-first, privacy-safe).

Собирает обезличенный технический снимок, маскирует приватные данные,
даёт локальный триаж понятных ошибок пользователя/среды и создаёт тикет
только при реальном исключении/повреждённом кэше. Приватные данные
(имена, тексты чатов, ключи, инвайты, NCT-ID) наружу не выходят.
"""
from __future__ import annotations

import json
import os
import platform
import re
import socket
import sys
import time
import uuid
from typing import Any

from . import paths, store


MAX_LOG_LINES = 50
TICKET_PREFIX = "TKT-"


# --- Санитайзер -------------------------------------------------------------

_RE_HOME_POSIX = re.compile(r"/(?:home|Users|var/home)/[^/\s]+")
_RE_HOME_WIN = re.compile(r"[A-Za-z]:\\Users\\[^\\\s]+")
_RE_INVITE = re.compile(r"\bnocturne:invite:[A-Za-z0-9_\-=.]+", re.IGNORECASE)
_RE_INVITE_CODE = re.compile(r"\bNOCTURNE-FRIEND-[A-Za-z0-9_\-.=]+", re.IGNORECASE)
_RE_INVITE_TOKEN = re.compile(r"\bb\.[A-Za-z0-9_\-=]{20,}\b")
_RE_RELAY = re.compile(r"\brelay://[^\s'\"<>]+")
_RE_NOCTURNE_URL = re.compile(r"\bnocturne://[^\s'\"<>]+")
_RE_NCT = re.compile(r"\bNCT-[A-Z0-9]{4}-[A-Z0-9]{4}\b", re.IGNORECASE)
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d \-()]{8,}\d)")
_RE_TOKEN = re.compile(r"\b(?:Bearer\s+)?[A-Za-z0-9_\-]{14,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")
_RE_API_KEY = re.compile(r"\b(?:gh[pousr]|sk|xox[baprs])[-_][A-Za-z0-9_\-]{14,}\b")
_RE_HEX_SECRET = re.compile(r"\b[A-Fa-f0-9]{40,}\b")
_RE_SECRET_KV = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[_-]?key|private[_-]?key|authorization)"
    r"\b\s*[:=]\s*[^\s,;\"']+"
)


def sanitize_text(text: Any) -> str:
    """Маскирует пути/идентификаторы/секреты, сохраняя суть ошибки."""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""
    s = _RE_HOME_WIN.sub("~", s)
    s = _RE_HOME_POSIX.sub("~", s)
    s = _RE_INVITE.sub("[REDACTED_INVITE]", s)
    s = _RE_INVITE_CODE.sub("[REDACTED_INVITE]", s)
    s = _RE_INVITE_TOKEN.sub("[REDACTED_INVITE]", s)
    s = _RE_RELAY.sub("[REDACTED_RELAY]", s)
    s = _RE_NOCTURNE_URL.sub("[REDACTED_LINK]", s)
    s = _RE_NCT.sub("[REDACTED_NCT]", s)
    s = _RE_EMAIL.sub("[REDACTED_EMAIL]", s)
    s = _RE_TOKEN.sub("[REDACTED_TOKEN]", s)
    s = _RE_API_KEY.sub("[REDACTED_TOKEN]", s)
    s = _RE_HEX_SECRET.sub("[REDACTED_TOKEN]", s)
    s = _RE_SECRET_KV.sub(lambda m: f"{m.group(1)}=[REDACTED]", s)
    # Телефоны маскируем последними, чтобы не трогать короткие числа/версии.
    s = _RE_PHONE.sub("[REDACTED_PHONE]", s)
    return s


# --- Диагностика ------------------------------------------------------------

def _platform_name() -> str:
    if hasattr(sys, "getandroidapilevel") or "ANDROID_ROOT" in os.environ:
        return "android"
    return platform.system().lower() or "unknown"


def _runtime_mode() -> str:
    return "frozen" if getattr(sys, "frozen", False) else "source"


def _json_summary(path: str, *, count_keys: list[str] | None = None) -> dict:
    info: dict[str, Any] = {"exists": os.path.exists(path)}
    if not info["exists"]:
        info["valid"] = None
        return info
    try:
        size = os.path.getsize(path)
        info["size_bytes"] = size
    except Exception:
        info["size_bytes"] = None
    try:
        data = store.load_json(path, None)
    except Exception:
        data = None
    if data is None:
        # Файл есть, но не читается как JSON — это повреждение/не JSON.
        info["valid"] = False
        return info
    info["valid"] = True
    info["type"] = type(data).__name__
    if isinstance(data, dict):
        info["keys_count"] = len(data)
        for k in (count_keys or []):
            v = data.get(k)
            if isinstance(v, list):
                info[f"{k}_count"] = len(v)
            elif isinstance(v, dict):
                info[f"{k}_count"] = len(v)
            elif v is None:
                info[f"{k}_count"] = 0
    elif isinstance(data, list):
        info["items_count"] = len(data)
    return info


def _ping_host(host: str, port: int, timeout: float = 1.2) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


RELAY_HOST = "ntfy" + chr(46) + "sh"   # публичный транспорт core/relay.py


def network_probe() -> dict:
    """Быстрый обезличенный пинг сети и транспорта relay (параллельно, ≤1 с).

    Никакие приватные данные не передаются — только TCP-handshake.
    """
    from concurrent.futures import ThreadPoolExecutor
    net_targets = [("1.1.1.1", 53), ("8.8.8.8", 53), ("77.88.8.8", 53)]
    all_targets = net_targets + [(RELAY_HOST, 443)]
    with ThreadPoolExecutor(max_workers=len(all_targets)) as pool:
        results = list(pool.map(lambda hp: _ping_host(hp[0], hp[1], timeout=0.8), all_targets))
    per = [{"host": h, "port": p, "ok": bool(r)} for (h, p), r in zip(all_targets, results)]
    ok_any = any(r for r in results[:3])
    relay_ok = bool(results[3])
    return {"online": ok_any, "relay_ok": relay_ok, "targets": per}


def _safe_tail_lines(path: str, limit: int = MAX_LOG_LINES) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.read().splitlines()
        return [sanitize_text(x) for x in lines[-limit:]]
    except Exception:
        return []


def error_log_path() -> str:
    return os.path.join(paths.home_dir(), "logs", "errors.log")


def record_exception(exc_info=None, context: str = "") -> str:
    """Записывает обезличенный traceback в локальный <home>/logs/errors.log.

    Хранит не больше 64 КБ (обрезает старый хвост). Ничего никуда не отправляет.
    """
    import traceback
    if exc_info is None:
        exc_info = sys.exc_info()
    try:
        tb = "".join(traceback.format_exception(*exc_info))
    except Exception:
        tb = str(exc_info)
    clean = sanitize_text(tb).strip()
    entry = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {sanitize_text(context)}\n{clean}\n"
    p = error_log_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        prev = ""
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 48000))
                prev = f.read()
        with open(p, "w", encoding="utf-8") as f:
            f.write(prev[-48000:] + entry)
    except Exception:
        pass
    return clean


def install_excepthook() -> None:
    """Подключает локальную запись необработанных исключений (без отправки наружу)."""
    import threading
    prev_hook = sys.excepthook
    prev_thread_hook = getattr(threading, "excepthook", None)

    def _hook(exc_type, exc, tb):
        try:
            record_exception((exc_type, exc, tb), context="unhandled-main")
        finally:
            prev_hook(exc_type, exc, tb)

    sys.excepthook = _hook
    if prev_thread_hook is not None:
        def _thook(args):
            try:
                record_exception((args.exc_type, args.exc_value, args.exc_traceback),
                                 context=f"thread:{getattr(args.thread, 'name', '?')}")
            finally:
                prev_thread_hook(args)
        threading.excepthook = _thook


def collect_error_logs(limit: int = MAX_LOG_LINES) -> dict:
    """Последние строки локальных логов ошибок (санитизированные)."""
    candidates = [
        ("error_log", error_log_path()),
        ("mpv_log", paths.r("mpv.log")),
        ("runtime_log", paths.r("nocturne.log")),
        ("app_log", os.path.join(paths.home_dir(), "nocturne.log")),
    ]
    out = []
    for name, p in candidates:
        if os.path.exists(p):
            tail = _safe_tail_lines(p, limit=limit)
            if tail:
                out.append({"name": name, "lines": tail[-limit:]})
    return {"sources": out, "count": sum(len(s["lines"]) for s in out)}


def collect_diagnostics(*, include_network: bool = True, include_logs: bool = True) -> dict:
    """Обезличенный снимок состояния (без имён, сообщений, ключей, инвайтов)."""
    home = paths.home_dir()
    profile_path = os.path.join(home, "profile.json")
    friends_path = os.path.join(home, "friends.json")
    shop_path = os.path.join(home, "shop.json")
    profile = store.load_json(profile_path, {}) if os.path.exists(profile_path) else {}
    friends = store.load_json(friends_path, {}) if os.path.exists(friends_path) else {}
    shop = store.load_json(shop_path, {}) if os.path.exists(shop_path) else {}

    # Только счётчики/валидность — никаких персональных полей.
    profile_info = _json_summary(profile_path)
    if isinstance(profile, dict):
        chats = profile.get("chats") if isinstance(profile.get("chats"), dict) else {}
        profile_info.update({
            "chats_count": len(chats),
            "stories_count": len(profile.get("stories") or []) if isinstance(profile.get("stories"), list) else 0,
            "badges_count": len(profile.get("badges") or []) if isinstance(profile.get("badges"), list) else 0,
            "has_name": bool(str(profile.get("name") or "").strip()),
        })

    friends_info = _json_summary(friends_path)
    if isinstance(friends, dict):
        friends_info.update({
            "friends_count": len(friends.get("friends") or []),
            "incoming_count": len(friends.get("incoming") or []),
            "outgoing_count": len(friends.get("outgoing") or []),
            "blocked_count": len(friends.get("blocks") or []),
        })

    shop_info = _json_summary(shop_path)
    if isinstance(shop, dict):
        shop_info.update({
            "owned_count": len(shop.get("owned") or {}),
            "votes_count": len(shop.get("my_votes") or []),
            "proposals_count": len(shop.get("proposals") or []),
            "submissions_count": len(shop.get("submissions") or []),
        })

    diag: dict[str, Any] = {
        "ts": int(time.time()),
        "app": {
            "name": "Nocturne",
            "version": paths.VERSION,
            "platform": _platform_name(),
            "python": platform.python_version(),
            "runtime": _runtime_mode(),
        },
        "storage": {
            "home_exists": os.path.isdir(home),
            "profile": profile_info,
            "friends": friends_info,
            "shop": shop_info,
        },
    }
    if include_network:
        try:
            diag["network"] = network_probe()
        except Exception as exc:
            diag["network"] = {"online": False, "error": sanitize_text(exc)}
    if include_logs:
        diag["logs"] = collect_error_logs()
    return diag


# --- Триаж и тикеты ---------------------------------------------------------

def _contains_any(text: str, needles: list[str]) -> bool:
    t = (text or "").lower()
    return any(n.lower() in t for n in needles)


def _log_has_traceback(logs: dict) -> bool:
    for src in logs.get("sources") or []:
        for line in src.get("lines") or []:
            if "Traceback" in line or "Error:" in line or "Exception" in line:
                return True
    return False


def _broken_cache_files() -> list[str]:
    broken = []
    for name in ("shop.json", "friends.json", "profile.json", "sync.json", "prefs.json"):
        p = os.path.join(paths.home_dir(), name)
        if not os.path.exists(p):
            continue
        try:
            data = store.load_json(p, None)
        except Exception:
            data = None
        if data is None:
            broken.append(name)
    return broken


def safe_recover_caches() -> dict:
    """Безопасно восстанавливает повреждённые JSON-кэши (backup + сброс в дефолт)."""
    repaired = []
    for name in _broken_cache_files():
        path = os.path.join(paths.home_dir(), name)
        backup = path + ".broken-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(path, backup)
            repaired.append({"file": name, "backup": os.path.basename(backup)})
        except Exception:
            # Если не удалось переместить — не трогаем дальше.
            continue
    # Пересоздаём только безопасные дефолты (без пользовательского контента).
    if any(r["file"] == "shop.json" for r in repaired):
        try:
            from . import shop as shop_mod
            shop_mod.save_state(shop_mod.default_state())
        except Exception:
            pass
    if any(r["file"] == "friends.json" for r in repaired):
        try:
            from . import friends as friends_mod
            friends_mod.save_state(friends_mod.default_state())
        except Exception:
            pass
    return {"repaired": repaired}


def _new_ticket_id() -> str:
    return TICKET_PREFIX + uuid.uuid4().hex[:8].upper()


def _ticket_dir() -> str:
    d = os.path.join(paths.home_dir(), "diagnostics")
    os.makedirs(d, exist_ok=True)
    return d


def save_ticket(report: dict) -> str:
    tid = report.get("ticket_id") or _new_ticket_id()
    report["ticket_id"] = tid
    path = os.path.join(_ticket_dir(), f"ticket_{tid}.json")
    store.save_json(path, report)
    return tid


def diagnose_issue(user_description: str = "", *, include_diagnostics: bool = True) -> dict:
    """Локальный триаж: совет пользователю или подтверждённый баг-тикет."""
    desc = sanitize_text((user_description or "").strip())[:1000]
    # Локальные проверки выполняются всегда; флаг include_diagnostics лишь
    # регулирует, прикладывать ли технический снимок к ответу и тикету.
    diag_full = collect_diagnostics(include_network=True, include_logs=True)
    logs = diag_full.get("logs") or {}
    network = diag_full.get("network") or {}
    broken = _broken_cache_files()

    # 1) Понятные пользовательские/средовые ситуации — без тикета.
    hints = []
    text = desc.lower()
    if _contains_any(text, ["добавить себя", "добавить самого", "сам себя", "себе в друзья",
                            "свой id", "собственный id", "собственный код", "свой код"]):
        hints.append(
            "Нельзя добавить себя в друзья — Nocturne специально защищает от этого. "
            "Попросите у друга его NCT-ID или инвайт-код и отправьте ему."
        )
    if not network.get("online", True) or _contains_any(text, ["нет сети", "offline", "без интернета", "не грузит"]):
        hints.append(
            "Похоже на проблему сети. Проверьте подключение к интернету/Wi-Fi. "
            "Локальные функции Nocturne (профиль, библиотека, плеер) продолжат работать офлайн."
        )
    if not network.get("relay_ok", True) and _contains_any(text, ["relay", "реле", "relay://", "не доставляется", "не доходит"]):
        hints.append(
            "Транспорт relay сейчас недоступен (ограничение сети/VPN или блокировка). "
            "Попробуйте отправить инвайт в одной Wi-Fi сети или включите/смените VPN."
        )
    if _contains_any(text, ["инвайт", "invite", "код", "nct-", "qr", "диплинк", "deep link"]):
        hints.append(
            "Проверьте инвайт-код (код приглашения): он должен быть актуальным и без лишних пробелов. "
            "Если добавляете себя — это запрещено. Для связи по сети оба устройства должны быть онлайн/в одной сети или через relay."
        )
    if _contains_any(text, ["голос", "vote", "мастерская", "5 пак", "лимит"]):
        hints.append(
            "В Мастерской можно выбрать от 1 до 5 паков за период. Снимите один голос, чтобы выбрать другой набор."
        )
    if _contains_any(text, ["автор", "author", "название", "пуст", "отправить набор", "мастерскую"]):
        hints.append(
            "Для отправки авторского набора заполните название (минимум 2 символа) и описание."
        )
    if broken:
        hints.append(
            "Обнаружены повреждённые локальные файлы кэша: "
            + ", ".join(broken)
            + ". Их можно безопасно восстановить (будет создана резервная копия .broken-*)."
        )

    has_traceback = _log_has_traceback(logs)

    # Реальный баг/повреждение — создаём тикет и (для кэша) лечим.
    if has_traceback or broken:
        recovery = safe_recover_caches() if broken else {"repaired": []}
        # После восстановления собираем свежий снимок (без приватных данных).
        fresh_diag = collect_diagnostics(include_network=True, include_logs=True)
        ticket = {
            "ticket_id": _new_ticket_id(),
            "created_at": int(time.time()),
            "status": "bug_confirmed",
            "summary": sanitize_text(desc)[:300] or "Автоматически обнаружена ошибка",
            "kind": "cache_corruption" if broken and not has_traceback else "exception",
            "recovery": recovery,
        }
        if include_diagnostics:
            ticket["diagnostics"] = fresh_diag
        else:
            ticket["storage_validity"] = fresh_diag.get("storage")
        save_ticket(ticket)
        advice = (
            "Похоже на техническую ошибку. Я сохранил локальный обезличенный тикет "
            f"{ticket['ticket_id']} в папке diagnostics. "
        )
        if recovery.get("repaired"):
            advice += "Повреждённый кэш восстановлен безопасно (резервная копия сохранена). "
        advice += "Если проблема повторится — отправьте номер тикета и описание шагов."
        out_bug = {
            "ok": True,
            "status": "bug_confirmed",
            "ticket_id": ticket["ticket_id"],
            "message": advice,
            "recovery": recovery,
        }
        if include_diagnostics:
            out_bug["diagnostics"] = fresh_diag
        return out_bug

    # Нет исключения — понятный ответ/совет.
    if hints:
        # Уникализируем, сохраняя порядок.
        seen = set()
        uniq = []
        for h in hints:
            if h not in seen:
                seen.add(h)
                uniq.append(h)
        out_adv = {
            "ok": True,
            "status": "advice",
            "ticket_id": None,
            "message": " ".join(uniq),
        }
        if include_diagnostics:
            out_adv["diagnostics"] = diag_full
        return out_adv

    out_ok = {
        "ok": True,
        "status": "ok",
        "ticket_id": None,
        "message": (
            "Критических ошибок в локальных логах не найдено. "
            "Опишите, что именно не работает (экран/кнопка/шаги), и я помогу разобраться. "
            "Технический отчёт остаётся локальным и обезличенным."
        ),
    }
    if include_diagnostics:
        out_ok["diagnostics"] = diag_full
    return out_ok
