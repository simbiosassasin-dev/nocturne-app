"""Локально-первый обмен заявками в друзья Nocturne (Этап 12, Задача 1).

Архитектура без центральной базы пользователей:

* у каждой локальной установки есть стабильный node_id и секрет в журнале
  ``friends.json``;
* приглашение — это подписанный HMAC-SHA256 код-возможность (capability):
  ``NOCTURNE-FRIEND-<payload>`` или диплинк ``nocturne://friend?c=<payload>``,
  внутри — claims (кто/когда/адреса) и одноразовый ключ приглашения;
* заявка подписывается ключом приглашения, идемпотентна (детерминированный
  request_id) и проверяется на стороне пригласившего;
* принятие создаёт обычного подтверждённого друга в ``profile.json``
  (``store.upsert_friend(..., confirmed=True)``), поэтому существующая
  авторизация P2P-ленты и виджеты друзей продолжают работать;
* presence (онлайн/офлайн/ник/аватар) хранится в том же журнале и переносится
  пакетом ``nocturne.friends_v1`` поверх существующего транспорта.

Модуль намеренно не импортирует Qt/Flet и не делает сетевых запросов — вся
логика чистая и покрывается автотестом без сети. Транспорт — тонкие маршруты
в ``core/sync.py`` и UI вызывает их в фоне.
"""
import hashlib
import hmac
import json
import os
import re
import struct
import time
import uuid
import zlib

from . import badges as badges_mod
from . import paths, store

INVITE_TTL_SEC = 7 * 24 * 3600          # код приглашения живёт неделю
PRESENCE_TTL_SEC = 120                  # старше 2 минут без heartbeat → offline
CODE_PREFIX = "NOCTURNE-FRIEND-"
DEEPLINK_SCHEME = "nocturne://friend"
FRIEND_REQUEST_KIND = "nocturne.friend_request"
FRIEND_ACCEPT_KIND = "nocturne.friend_accept"
FRIEND_REJECT_KIND = "nocturne.friend_reject"
FRIENDS_PACKET_KIND = "nocturne.friends_v1"
PROTOCOL_VERSION = 1


# ---------------------------------------------------------------------------
# Базовые помощники кодирования (urlsafe base64 без паддинга)
# ---------------------------------------------------------------------------

def _b64e(raw):
    import base64
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text):
    import base64
    s = str(text or "")
    s += "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s.encode("ascii"))


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _fit_utf8(text, max_bytes):
    """Обрезает строку так, чтобы её UTF-8 размер был ≤ max_bytes, не разрезая
    многобайтовый символ (иначе инвайт с emoji/CJK получал битое имя и
    отклонялся парсером как bad_encoding)."""
    s = str(text or "")
    if len(s.encode("utf-8")) <= max_bytes:
        return s
    out, used = [], 0
    for ch in s:
        cb = len(ch.encode("utf-8"))
        if used + cb > max_bytes:
            break
        out.append(ch)
        used += cb
    return "".join(out)


def _hmac_hex(key_bytes, message):
    return hmac.new(key_bytes, message, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# Журнал friends.json
# ---------------------------------------------------------------------------

def default_state():
    return {
        "version": PROTOCOL_VERSION,
        "identity": {"node_id": "", "secret_hex": ""},
        "invites": {},
        "requests": {},
        "presence": {},
        "seen": [],
        "outbox": [],
        "blocks": [],
    }


def load_state():
    data = store.load_json(paths.FRIENDS_LEDGER, None)
    if not isinstance(data, dict):
        data = default_state()
    base = default_state()
    base.update(data)
    if not isinstance(base.get("invites"), dict):
        base["invites"] = {}
    if not isinstance(base.get("requests"), dict):
        base["requests"] = {}
    if not isinstance(base.get("presence"), dict):
        base["presence"] = {}
    if not isinstance(base.get("seen"), list):
        base["seen"] = []
    if not isinstance(base.get("outbox"), list):
        base["outbox"] = []
    if not isinstance(base.get("blocks"), list):
        base["blocks"] = []
    else:
        base["blocks"] = [str(x) for x in base["blocks"] if x]
    if not isinstance(base.get("identity"), dict):
        base["identity"] = {"node_id": "", "secret_hex": ""}
    return base


def list_blocks(state):
    """Заблокированные node_id (идемпотентный список)."""
    return [str(x) for x in (state or {}).get("blocks", []) if x]


def is_blocked(state, node_id):
    nid = str(node_id or "")
    return bool(nid) and nid in set(list_blocks(state))


def block_node(state, node_id, now=None):
    """Блокирует узел: добавляет в blocks и отклоняет его активные заявки.

    Идемпотентно. Возвращает (state, result)."""
    nid = str(node_id or "").strip()
    if not nid:
        return state, {"ok": False, "error": "bad_node"}
    blocks = state.setdefault("blocks", [])
    if nid not in blocks:
        blocks.append(nid)
    changed_requests = 0
    for req in (state.get("requests") or {}).values():
        if not isinstance(req, dict):
            continue
        if str(req.get("from_node") or "") == nid and req.get("state") == "pending":
            req["state"] = "blocked"
            req["updated_ts"] = int(now or time.time())
            changed_requests += 1
    return state, {"ok": True, "node_id": nid, "requests_blocked": changed_requests}


def unblock_node(state, node_id):
    nid = str(node_id or "").strip()
    before = len(state.get("blocks") or [])
    state["blocks"] = [x for x in (state.get("blocks") or []) if str(x) != nid]
    return state, {"ok": True, "removed": len(state["blocks"]) < before}


def save_state(state):
    store.save_json(paths.FRIENDS_LEDGER, state)
    try:
        os.chmod(paths.FRIENDS_LEDGER, 0o600)
    except OSError:
        pass
    return state


def load_or_create_identity(state=None):
    """Возвращает (node_id, secret_hex), создавая стабильную личность."""
    own = state is None
    if own:
        state = load_state()
    ident = state.setdefault("identity", {"node_id": "", "secret_hex": ""})
    changed = False
    if not ident.get("node_id"):
        ident["node_id"] = "n_" + uuid.uuid4().hex[:16]
        changed = True
    if not ident.get("secret_hex"):
        ident["secret_hex"] = os.urandom(32).hex()
        changed = True
    # Продублируем node_id в профиль, чтобы feed.my_peer_id() его видел.
    try:
        pr = store.load_profile()
        if pr.get("friend_id") != ident["node_id"]:
            pr["friend_id"] = ident["node_id"]
            store.save_profile(pr)
    except Exception:
        pass
    if own and changed:
        save_state(state)
    return ident["node_id"], ident["secret_hex"]


def my_node_id():
    return load_or_create_identity()[0]

SHORT_ID_PREFIX = "NCT-"
_SHORT_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def node_to_short_id(node_id):
    """Детерминированный короткий Nocturne ID (NCT-XXXX-XXXX) из node_id."""
    raw = str(node_id or "").strip() or my_node_id()
    digest = hashlib.sha256(("nocturne-short-id|" + raw).encode("utf-8")).digest()
    val = int.from_bytes(digest[:6], "big")
    chars = []
    for _ in range(8):
        chars.append(_SHORT_ALPHABET[val % len(_SHORT_ALPHABET)])
        val //= len(_SHORT_ALPHABET)
    code = "".join(reversed(chars))
    return f"{SHORT_ID_PREFIX}{code[:4]}-{code[4:]}"


def my_short_id():
    return node_to_short_id(my_node_id())


_SHORT_HOMOGLYPHS = str.maketrans({
    "С": "C", "с": "C", "Т": "T", "т": "T", "К": "K", "к": "K",
    "Е": "E", "е": "E", "А": "A", "а": "A", "В": "B", "в": "B",
    "Н": "H", "н": "H", "М": "M", "м": "M", "Р": "P", "р": "P",
    "Х": "X", "х": "X",
})


def normalize_short_id(text):
    """Нормализует ввод в формат NCT-XXXX-XXXX или возвращает '' если это не короткий ID.

    Поддерживает пробелы по краям, нижний/верхний регистр, дефисы, пробелы и
    подчёркивания между группами, префикс ``NCT`` с разделителем и без него
    (``NCT-WTKD-LJZD``, ``nctwtkdljzd``, ``wtkd_ljzd``). Недопустимые символы
    (например ``0``/``O``/``1``/``I`` вне алфавита) не выкидываются молча,
    а приводят к пустому результату, чтобы опечатка не превратилась в чужой ID.
    """
    s = str(text or "").strip().upper()
    if not s or "NOCTURNE-FRIEND" in s or "://" in s or len(s) > 24:
        return ""
    s = s.translate(_SHORT_HOMOGLYPHS)
    s = re.sub(r"[\s_]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    if s.startswith("NCT-"):
        body = s[4:]
    elif s.startswith("NCT") and len(s) in (11, 12):
        # Слитный ввод без разделителя после префикса: NCT + XXXXXXXX / NCT + XXXX-XXXX.
        body = s[3:].lstrip("-")
    else:
        body = s
    compact = body.replace("-", "")
    if len(compact) != 8 or any(ch not in _SHORT_ALPHABET for ch in compact):
        return ""
    return f"{SHORT_ID_PREFIX}{compact[:4]}-{compact[4:]}"



# ---------------------------------------------------------------------------
# Пригласительный код / диплинк
# ---------------------------------------------------------------------------

def _display_name():
    try:
        return store.profile_display_name() or "Nocturne"
    except Exception:
        return "Nocturne"


def create_invite(state=None, name=None, addresses=None, ttl=INVITE_TTL_SEC,
                  now=None):
    """Создаёт компактный код приглашения и сохраняет запись-возможность в журнал."""
    own = state is None
    if own:
        state = load_state()
    node_id, _secret = load_or_create_identity(state)
    now = int(time.time()) if now is None else int(now)
    invite_id = "inv_" + uuid.uuid4().hex[:12]
    invite_key = os.urandom(16)
    disp_name = str(name or _display_name())[:28]
    exp_ts = now + int(ttl)
    raw_addrs = [str(a).replace("http://", "").strip() for a in (addresses or []) if str(a).strip()]
    rel_addr = "relay://" + node_to_short_id(node_id)
    if rel_addr not in raw_addrs:
        raw_addrs.append(rel_addr)
    clean_addrs = raw_addrs[:3]

    # Компактная бинарная упаковка: v(1B) + exp(4B) + iid_hex(6B) + key(16B) + len_node + node + len_name + name + addr
    # Все текстовые поля заранее подогнаны по UTF-8 байтам без разрыва символа.
    nid_b = _fit_utf8(node_id, 64).encode("utf-8")
    name_b = _fit_utf8(disp_name, 64).encode("utf-8")
    addr_b = _fit_utf8("|".join(clean_addrs), 96).encode("utf-8")
    iid_raw = bytes.fromhex(invite_id.replace("inv_", ""))
    body = (
        struct.pack("!BI6s16sBBB", PROTOCOL_VERSION, exp_ts, iid_raw, invite_key, len(nid_b), len(name_b), len(addr_b))
        + nid_b + name_b + addr_b
    )
    sig_raw = hmac.new(invite_key, body, hashlib.sha256).digest()[:8]
    token = "b." + _b64e(body + sig_raw)
    code = CODE_PREFIX + token
    link = DEEPLINK_SCHEME + "?c=" + token

    state["invites"][invite_id] = {
        "key_hex": invite_key.hex(),
        "key_hash": hashlib.sha256(invite_key).hexdigest(),
        "node_id": node_id,
        "name": disp_name,
        "created_ts": now,
        "expires_ts": exp_ts,
        "uses": 0,
        "max_uses": 20,
        "revoked": False,
    }
    if own:
        save_state(state)
    return code, link, state["invites"][invite_id]


def _extract_token(text):
    raw = str(text or "").strip()
    if not raw:
        return ""
    if raw.startswith(DEEPLINK_SCHEME):
        # nocturne://friend?c=XXXX  (возможны &другие параметры)
        q = raw.split("?", 1)[1] if "?" in raw else ""
        for part in q.split("&"):
            if part.startswith("c="):
                return part[2:]
        return ""
    if CODE_PREFIX in raw:
        raw = raw.split(CODE_PREFIX, 1)[1]
    return raw.strip()


def parse_invite(text, now=None):
    """Расшифровывает и проверяет целостность кода (поддерживает компактный b. и старый JSON-форматы)."""
    token = _extract_token(text)
    if not token:
        raise ValueError("bad_format")
    now = int(time.time()) if now is None else int(now)

    if token.startswith("b."):
        try:
            raw = _b64d(token[2:])
            if len(raw) < 38:
                raise ValueError("bad_encoding")
            body, sig_raw = raw[:-8], raw[-8:]
            ver, exp_ts, iid_raw, key, ln_nid, ln_name, ln_addr = struct.unpack("!BI6s16sBBB", body[:30])
            pos = 30
            # Сигнатура уже защищает целостность; декодируем с заменой
            # отдельных битых байт, чтобы повреждённое поле не роняло парсер.
            node_id = body[pos:pos + ln_nid].decode("utf-8", "replace")
            pos += ln_nid
            disp_name = body[pos:pos + ln_name].decode("utf-8", "replace")
            pos += ln_name
            addr_str = body[pos:pos + ln_addr].decode("utf-8", "replace")
            addrs = [
                ("http://" + a if not a.startswith(("http://", "https://", "relay://")) else a)
                for a in addr_str.split("|") if a
            ]
            invite_id = "inv_" + iid_raw.hex()
        except Exception:
            raise ValueError("bad_encoding")
        expected_sig = hmac.new(key, body, hashlib.sha256).digest()[:8]
        if not hmac.compare_digest(expected_sig, sig_raw):
            raise ValueError("bad_signature")
        if exp_ts < now:
            raise ValueError("expired")
        claims = {
            "v": ver,
            "inv": node_id,
            "name": disp_name,
            "exp": exp_ts,
            "iid": invite_id,
            "addr": addrs,
        }
        return {"claims": claims, "key": key, "invite_id": invite_id}

    try:
        raw_bytes = zlib.decompress(_b64d(token[2:])) if token.startswith("z.") else _b64d(token)
        payload = json.loads(raw_bytes.decode("utf-8"))
        claims = payload["c"]
        key = bytes.fromhex(payload["k"])
        sig = str(payload["s"])
    except Exception:
        raise ValueError("bad_encoding")
    expected = _hmac_hex(key, _canonical(claims))[:len(sig)]
    if not sig or not hmac.compare_digest(expected, sig):
        raise ValueError("bad_signature")
    if int(claims.get("exp") or 0) < now:
        raise ValueError("expired")
    return {"claims": claims, "key": key, "invite_id": claims.get("iid")}


def invite_summary(text):
    """Безопасное краткое описание кода для UI (или None при ошибке)."""
    try:
        parsed = parse_invite(text)
        c = parsed["claims"]
        return {"name": c.get("name"), "node_id": c.get("inv"),
                "addresses": c.get("addr") or [], "expires_ts": c.get("exp"),
                "invite_id": parsed["invite_id"]}
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Заявки: создание (отправитель) и приём (получатель)
# ---------------------------------------------------------------------------

def _request_core(invite_id, to_node, from_node, name, message, addresses, ts):
    return {
        "rid": None,  # заполняется ниже после вычисления
        "iid": invite_id,
        "to": to_node,
        "frm": from_node,
        "name": str(name or "")[:60],
        "msg": str(message or "")[:240],
        "addr": list(addresses or []),
        "ts": int(ts),
    }


def build_request_envelope(code, from_name=None, message="", addresses=None,
                           avatar=None, frame=None, badges=None, now=None):
    """Формирует подписанную заявку для отправки пригласившему."""
    parsed = parse_invite(code, now=now)
    claims, key = parsed["claims"], parsed["key"]
    now = int(time.time()) if now is None else int(now)
    from_node, _ = load_or_create_identity()
    invite_id = claims["iid"]
    rid = "freq_" + hashlib.sha256(
        (invite_id + "|" + from_node).encode("utf-8")).hexdigest()[:16]
    core = _request_core(invite_id, claims["inv"], from_node,
                         from_name or _display_name(), message,
                         addresses or [], now)
    core["rid"] = rid
    core["avatar"] = avatar
    core["frame"] = frame or "none"
    auth = _hmac_hex(key, _canonical({k: core[k] for k in
                                      ("rid", "iid", "to", "frm", "name",
                                       "msg", "addr", "ts")}))
    envelope = dict(core)
    envelope["kind"] = FRIEND_REQUEST_KIND
    envelope["v"] = PROTOCOL_VERSION
    envelope["auth"] = auth
    # Тематические бейджи профиля передаются в карточке друга.
    envelope["badges"] = badges if badges is not None else badges_mod.badges_for_exchange()
    return envelope


def create_outgoing_request(state, code, message="", addresses=None,
                            avatar=None, frame=None, now=None, allow_self=False):
    """Сохраняет исходящую заявку и возвращает подписанный envelope.

    ``allow_self`` используется только протокольными/HTTP-тестами, где две
    стороны нарочно живут в одном хранилище; в приложении само-добавление
    всегда запрещено."""
    env = build_request_envelope(code, message=message, addresses=addresses,
                                 avatar=avatar, frame=frame, now=now)
    # Нельзя добавить самого себя по собственному инвайту/ID.
    if (not allow_self and env.get("to") and env.get("frm")
            and env["to"] == env["frm"]):
        raise ValueError("Это ваш собственный код приглашения — добавить самого себя нельзя")
    rid = env["rid"]
    # Двойной клик по «Отправить заявку»: для того же инвайта и отправителя
    # rid детерминирован; если свежая pending-заявка уже создана, не плодоим
    # повторные записи (возвращаем существующий envelope).
    existing = state.get("requests", {}).get(rid)
    if (existing and existing.get("dir") == "out"
            and existing.get("state") == "pending"
            and abs(int(time.time()) - int(existing.get("updated_ts") or 0)) < 3):
        dup_env = dict(existing.get("envelope") or env)
        dup_env["_recent_duplicate"] = True
        return dup_env
    parsed_claims = parse_invite(code, now=now)["claims"]
    target_name = str(parsed_claims.get("name") or env["to"])[:60]
    state["requests"][rid] = {
        "request_id": rid,
        "dir": "out",
        "invite_id": env["iid"],
        "from_node": env["frm"],
        "to_node": env["to"],
        "name": target_name,
        "message": env["msg"],
        "addr": (env.get("addr") or ["relay://" + node_to_short_id(env["to"])]),
        "avatar": env.get("avatar"),
        "frame": env.get("frame"),
        "state": "pending",
        "ts": env["ts"],
        "updated_ts": env["ts"],
        "envelope": env,
    }
    try:
        store.upsert_friend(
            env["to"], name=target_name, confirmed=False,
            device=env["to"], state="offline", note="Заявка отправлена")
    except Exception:
        pass
    return env


def _invite_key(state, invite_id):
    rec = state.get("invites", {}).get(invite_id)
    if not rec or rec.get("revoked"):
        return None, None
    if int(rec.get("expires_ts") or 0) < int(time.time()):
        return None, rec
    try:
        return bytes.fromhex(rec.get("key_hex") or ""), rec
    except Exception:
        return None, rec


def ingest_request(state, envelope, now=None):
    """Проверяет и кладёт входящую заявку. Идемпотентно по request_id.

    Никогда не бросает: возвращает {"ok": bool, "error"?: ..., "request"?: ...}.
    """
    now = int(time.time()) if now is None else int(now)
    if not isinstance(envelope, dict):
        return {"ok": False, "error": "bad_envelope"}
    if envelope.get("kind") != FRIEND_REQUEST_KIND:
        return {"ok": False, "error": "bad_kind"}
    rid = str(envelope.get("rid") or "")
    iid = str(envelope.get("iid") or "")
    frm = str(envelope.get("frm") or "")
    if not rid or not iid or not frm:
        return {"ok": False, "error": "bad_fields"}
    if is_blocked(state, frm):
        return {"ok": False, "error": "blocked"}
    if rid in state.get("seen", []):
        existing = state["requests"].get(rid)
        return {"ok": True, "duplicate": True, "request": existing}
    key, invite_rec = _invite_key(state, iid)
    if key is None:
        return {"ok": False, "error": "invite_invalid_or_expired"}
    core = {k: envelope.get(k) for k in
            ("rid", "iid", "to", "frm", "name", "msg", "addr", "ts")}
    expected = _hmac_hex(key, _canonical(core))
    if not hmac.compare_digest(expected, str(envelope.get("auth") or "")):
        return {"ok": False, "error": "bad_auth"}
    # Реигра: фиксируем rid до сохранения.
    state.setdefault("seen", []).append(rid)
    if len(state["seen"]) > 2000:
        state["seen"] = state["seen"][-2000:]
    req = {
        "request_id": rid,
        "dir": "in",
        "invite_id": iid,
        "from_node": frm,
        "to_node": envelope.get("to"),
        "name": str(envelope.get("name") or frm)[:60],
        "message": str(envelope.get("msg") or "")[:240],
        "addr": envelope.get("addr") or [],
        "avatar": envelope.get("avatar"),
        "frame": envelope.get("frame") or "none",
        # Неподписанные/чужие бейджи отбрасываются и не отображаются.
        "badges": badges_mod.filter_valid_badges(envelope.get("badges"), frm),
        "state": "pending",
        "ts": int(envelope.get("ts") or now),
        "updated_ts": now,
        "envelope": envelope,
    }
    state["requests"][rid] = req
    if invite_rec is not None:
        invite_rec["uses"] = int(invite_rec.get("uses") or 0) + 1
    return {"ok": True, "request": req}


def list_requests(state, direction=None, status=None):
    out = list(state.get("requests", {}).values())
    if direction:
        out = [r for r in out if r.get("dir") == direction]
    if status:
        out = [r for r in out if r.get("state") == status]
    out.sort(key=lambda r: r.get("updated_ts") or r.get("ts") or 0, reverse=True)
    return out


def pending_incoming_count(state):
    return len([r for r in list_requests(state, "in", "pending")])


def _store_friend_extra(fid, **extra):
    try:
        pr = store.load_profile()
        friends = pr.setdefault("friends", [])
        for f in friends:
            if str(f.get("id")) == str(fid):
                f.update(extra)
                break
        else:
            base = {"id": fid, "name": extra.pop("name", fid),
                    "confirmed": True, "token": "", "device": fid}
            base.update(extra)
            friends.append(base)
        store.save_profile(pr)
    except Exception:
        pass


def accept_request(state, request_id, now=None):
    """Принимает входящую заявку: создаёт подтверждённого друга в profile.json."""
    req = state.get("requests", {}).get(request_id)
    if req is None or req.get("dir") != "in":
        return {"ok": False, "error": "not_found"}
    if req.get("state") == "accepted":
        return {"ok": True, "request": req, "duplicate": True}
    fid = str(req.get("from_node") or request_id)
    secret = os.urandom(24).hex()
    try:
        store.upsert_friend(
            fid, name=req.get("name") or fid, confirmed=True, token=secret,
            device=fid, state="online", note="Друг Nocturne")
    except Exception:
        pass
    _store_friend_extra(fid, node_id=fid,
                        avatar=req.get("avatar"), frame=req.get("frame") or "none",
                        verified_badges=req.get("badges") or [],
                        accepted_ts=int(time.time()))
    req["state"] = "accepted"
    req["friend_id"] = fid
    req["updated_ts"] = int(time.time()) if now is None else int(now)
    # Готовим ответ для отправителя (store-and-forward через outbox/транспорт).
    req["accept_envelope"] = {
        "kind": FRIEND_ACCEPT_KIND,
        "rid": req["request_id"],
        "iid": req.get("invite_id"),
        "to": fid,
        "friend_id": fid,
        "secret": secret,
        "ts": req["updated_ts"],
    }
    state.setdefault("outbox", []).append(req["accept_envelope"])
    return {"ok": True, "request": req}


def reject_request(state, request_id, now=None):
    req = state.get("requests", {}).get(request_id)
    if req is None:
        return {"ok": False, "error": "not_found"}
    req["state"] = "rejected"
    req["updated_ts"] = int(time.time()) if now is None else int(now)
    req["reject_envelope"] = {
        "kind": FRIEND_REJECT_KIND, "rid": req["request_id"],
        "iid": req.get("invite_id"), "to": req.get("from_node"),
        "ts": req["updated_ts"],
    }
    state.setdefault("outbox", []).append(req["reject_envelope"])
    return {"ok": True, "request": req}


# ---------------------------------------------------------------------------
# Presence
# ---------------------------------------------------------------------------

def apply_presence(state, records, now=None):
    """Применяет presence-записи (last-ts-wins)."""
    now = int(time.time()) if now is None else int(now)
    changed = 0
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        node = str(rec.get("node") or rec.get("node_id") or "")
        if not node:
            continue
        ts = int(rec.get("ts") or 0)
        old = state.get("presence", {}).get(node) or {}
        if ts >= int(old.get("ts") or 0):
            state.setdefault("presence", {})[node] = {
                "node": node,
                "state": str(rec.get("state") or "online")[:20],
                "note": str(rec.get("note") or "")[:120],
                "name": str(rec.get("name") or "")[:60],
                "avatar": rec.get("avatar"),
                "frame": rec.get("frame") or "none",
                "badges": badges_mod.filter_valid_badges(rec.get("badges"), node),
                "ts": ts or now,
            }
            changed += 1
    return changed


def presence_view(state, node_id, now=None):
    """Возвращает state/note с учётом TTL (свежий online → иначе offline)."""
    now = int(time.time()) if now is None else int(now)
    rec = (state.get("presence") or {}).get(node_id)
    if not rec:
        return {"state": "offline", "note": "Не в сети"}
    age = now - int(rec.get("ts") or 0)
    if age > PRESENCE_TTL_SEC and rec.get("state") != "offline":
        return {"state": "offline", "note": "Давно не в сети",
                "name": rec.get("name"), "avatar": rec.get("avatar"),
                "frame": rec.get("frame")}
    return rec


# ---------------------------------------------------------------------------
# Пакет для синхронизации между устройствами/пирами
# ---------------------------------------------------------------------------

def build_friends_packet(state, now=None):
    now = int(time.time()) if now is None else int(now)
    node_id, _ = load_or_create_identity(state)
    try:
        pr = store.load_profile()
        name = store.profile_display_name()
        avatar = pr.get("avatar")
        frame = pr.get("frame") or "none"
        status = str(pr.get("status") or "В сети")
    except Exception:
        name, avatar, frame, status = "Nocturne", None, "none", "В сети"
    return {
        "kind": FRIENDS_PACKET_KIND,
        "v": PROTOCOL_VERSION,
        "from": node_id,
        "ts": now,
        "presence": [{
            "node": node_id, "state": "online", "note": status,
            "name": name, "avatar": avatar, "frame": frame,
            "badges": badges_mod.badges_for_exchange(pr), "ts": now,
        }],
        "requests": [r.get("envelope") for r in list_requests(state, "out", "pending")
                     if r.get("envelope")],
        "outbox": list(state.get("outbox") or [])[-50:],
    }


def ingest_friends_packet(state, packet, now=None):
    """Применяет входящий friends-пакет. Возвращает счётчики.

    Удалённый пакет НИКОГДА не подтверждает дружбу напрямую: подтверждение —
    локальное действие accept_request (или корректный accept-конверт на мою
    исходящую заявку).
    """
    now = int(time.time()) if now is None else int(now)
    if not isinstance(packet, dict) or packet.get("kind") != FRIENDS_PACKET_KIND:
        return {"ok": False, "error": "bad_kind"}
    result = {"ok": True, "requests": 0, "presence": 0, "accepted": 0}
    result["presence"] = apply_presence(state, packet.get("presence"), now)
    for env in packet.get("requests") or []:
        r = ingest_request(state, env, now=now)
        if r.get("ok") and not r.get("duplicate"):
            result["requests"] += 1
    for env in packet.get("outbox") or []:
        if not isinstance(env, dict):
            continue
        if env.get("kind") == FRIEND_ACCEPT_KIND:
            rid = env.get("rid")
            req = state.get("requests", {}).get(rid)
            if req and req.get("dir") == "out" and req.get("state") == "pending":
                req["state"] = "accepted"
                req["friend_id"] = env.get("friend_id") or req.get("to_node")
                req["updated_ts"] = now
                try:
                    fid = str(req.get("to_node") or req["friend_id"])
                    store.upsert_friend(
                        fid, name=req.get("name") or fid, confirmed=True,
                        token=str(env.get("secret") or ""), device=fid,
                        state="online", note="В сети")
                except Exception:
                    pass
                result["accepted"] += 1
    return result
