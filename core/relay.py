"""Эфемерный PubSub-релей без регистрации (ntfy) для поиска по Nocturne ID
и доставки заявок в друзья через мобильный интернет и NAT.
"""
import hashlib
import json
import threading
import time
import urllib.request
import uuid

from . import friends, store

RELAY_BASE = "https://" + "ntfy" + chr(46) + "sh"
UA = "NocturneRelay/1.0"

def topic_for_short_id(short_id):
    norm = friends.normalize_short_id(short_id) or str(short_id or "").strip().upper()
    h = hashlib.sha256(("nocturne-ephemeral-v1|" + norm).encode("utf-8")).hexdigest()[:24]
    return "nocturne_r_" + h

def publish(topic, payload, timeout=6.0):
    url = f"{RELAY_BASE}/{topic}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "User-Agent": UA,
            "Content-Type": "application/json",
            "Title": "nocturne",
            "Cache": "no",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()
    return True

def lookup_via_relay(short_id, timeout=6.5):
    """Запрашивает одноразовый инвайт-код по Nocturne ID через эфемерный релей."""
    norm = friends.normalize_short_id(short_id)
    if not norm:
        return None
    if norm == friends.my_short_id():
        return {"error": "self"}

    reply_topic = "nocturne_rep_" + uuid.uuid4().hex[:20]
    target_topic = topic_for_short_id(norm)

    # Сначала открываем поток ожидания ответа на reply_topic, затем шлём lookup.
    # Поток слушателя ограничен жёстким общим дедлайном (не только socket timeout),
    # чтобы keepalive-строки ntfy не удерживали поток бесконечно.
    deadline = time.monotonic() + max(1.0, float(timeout or 6.5))
    result_box = []
    ready_evt = threading.Event()

    def _listen_reply():
        url = f"{RELAY_BASE}/{reply_topic}/json?since=all"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=max(1.0, deadline - time.monotonic())) as resp:
                ready_evt.set()
                for raw_line in resp:
                    if time.monotonic() >= deadline:
                        break
                    line = raw_line.decode("utf-8", "ignore").strip()
                    if not line:
                        continue
                    evt = json.loads(line)
                    if evt.get("event") != "message":
                        continue
                    msg = json.loads(evt.get("message") or "{}")
                    if msg.get("kind") == "lookup_reply" and msg.get("code"):
                        result_box.append(msg)
                        return
        except Exception:
            pass
        finally:
            ready_evt.set()

    t = threading.Thread(target=_listen_reply, daemon=True)
    t.start()
    ready_evt.wait(timeout=min(1.2, max(0.1, deadline - time.monotonic())))
    try:
        if time.monotonic() < deadline:
            publish(target_topic, {
                "kind": "lookup",
                "target_id": norm,
                "reply_to": reply_topic,
                "ts": int(time.time()),
            }, timeout=min(4.0, max(0.5, deadline - time.monotonic())))
    except Exception:
        return None

    t.join(timeout=max(0.0, deadline - time.monotonic()))
    return result_box[0] if result_box else None

def deliver_request_via_relay(target_short_id, envelope, timeout=5.0):
    """Отправляет подписанную заявку в друзья через релей (работает через мобильный интернет)."""
    norm = friends.normalize_short_id(target_short_id)
    if not norm or not isinstance(envelope, dict):
        return False
    target_topic = topic_for_short_id(norm)
    return publish(target_topic, {
        "kind": "friend_request",
        "target_id": norm,
        "envelope": envelope,
        "ts": int(time.time()),
    }, timeout=timeout)

class RelayListener:
    """Фоновый слушатель входящих lookup-запросов и заявок в друзья из интернета."""
    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self._seen_ids = set()

    def start(self):
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _handle_message(self, msg):
        if not isinstance(msg, dict):
            return
        kind = msg.get("kind")
        my_id = friends.my_short_id()
        if str(msg.get("target_id") or "") != my_id:
            return
        if kind == "lookup":
            reply_to = str(msg.get("reply_to") or "").strip()
            if not reply_to.startswith("nocturne_rep_"):
                return
            st = friends.load_state()
            # В качестве адреса указываем специальную метку relay://<my_id>
            code, _link, _inv = friends.create_invite(
                st, addresses=[f"relay://{my_id}"], ttl=600
            )
            friends.save_state(st)
            publish(reply_to, {
                "kind": "lookup_reply",
                "short_id": my_id,
                "name": store.profile_display_name(),
                "code": code,
                "addresses": [f"relay://{my_id}"],
            }, timeout=4.0)
        elif kind == "friend_request":
            env = msg.get("envelope")
            if isinstance(env, dict):
                ledger = friends.load_state()
                res = friends.ingest_request(ledger, env)
                if res.get("ok"):
                    friends.save_state(ledger)

    def _loop(self):
        while not self._stop.is_set():
            try:
                topic = topic_for_short_id(friends.my_short_id())
                url = f"{RELAY_BASE}/{topic}/json?since=10m"
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=45) as resp:
                    for raw_line in resp:
                        if self._stop.is_set():
                            break
                        line = raw_line.decode("utf-8", "ignore").strip()
                        if not line:
                            continue
                        evt = json.loads(line)
                        if evt.get("event") != "message":
                            continue
                        eid = str(evt.get("id") or "")
                        if eid and eid in self._seen_ids:
                            continue
                        if eid:
                            self._seen_ids.add(eid)
                            if len(self._seen_ids) > 200:
                                self._seen_ids.clear()
                        try:
                            payload = json.loads(evt.get("message") or "{}")
                            self._handle_message(payload)
                        except Exception:
                            pass
            except Exception:
                self._stop.wait(3.0)
