"""Синхронизация Nocturne по домашней сети (LAN).

Один экземпляр (обычно ПК) поднимает HTTP-сервер с кодом сопряжения,
второй (телефон или другой ПК) подключается по IP/автообнаружению.
Объединение идемпотентное: история и плейлисты slug-объединяются по uid,
статистика пересчитывается из общей истории.
"""
import hashlib
import json
import logging
import os
import queue
import random
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import feed, friends, paths, relay, store

DEFAULT_PORT = 8750
DISCOVER_PORT = 8751
DISCOVER_MAGIC = b"NOCTURNE_DISCOVER_V1"
SYNC_INTERVAL = 12
log = logging.getLogger("nocturne.sync")
MAX_HTTP_BODY_BYTES = feed.MAX_SYNC_PACKET_BYTES + 131072


def _resolve_feed_friend(cfg, token, friend_id=""):
    """Возвращает подтверждённого друга, которому принадлежит токен, или None.

    Токен должен быть в cfg['tokens'] (сопряжённое устройство) И быть привязан
    к подтверждённому другу из списка контактов (friend['token'] или
    paired[].friend_id). Явно переданный friend_id не может подменять владельца
    токена. Все остальные (не сопряжённые, не привязанные, неподтверждённые)
    получают None — доступ к историям/ленте запрещён.
    """
    token = str(token or "")
    friend_id = str(friend_id or "")
    if not token or token not in (cfg.get("tokens") or []):
        return None
    for f in store.load_friends():
        if f.get("confirmed") and str(f.get("token") or "") == token:
            if friend_id and friend_id != f["id"]:
                return None
            return f
    for entry in cfg.get("paired") or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("token") or "") == token and entry.get("friend_id"):
            fid = str(entry["friend_id"])
            if friend_id and friend_id != fid:
                return None
            f = store.friend_by_id(fid)
            if f and f.get("confirmed"):
                return f
    return None


def default_config():
    return {
        "server_enabled": True,
        "port": DEFAULT_PORT,
        "code": "".join(str(random.randint(0, 9)) for _ in range(6)),
        "tokens": [],
        "paired": [],
        "client_enabled": False,
        "server_url": "",
        "token": "",
        "device_name": store.DEVICE_NAME,
    }


def load_config():
    cfg = default_config()
    saved = store.load_json(paths.SYNC_CFG, {})
    if isinstance(saved, dict):
        cfg.update(saved)
    if not cfg.get("code"):
        cfg["code"] = default_config()["code"]
    return cfg


def save_config(cfg):
    store.save_json(paths.SYNC_CFG, cfg)


def snap_signature(snap):
    raw = json.dumps(snap, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"
    finally:
        s.close()


def deliver_friend_request(base_url, envelope, timeout=8):
    """Отправляет подписанную заявку на узел пригласившего (LAN HTTP или relay://)."""
    b = str(base_url or "").strip()
    if b.startswith("relay://"):
        sid = b[8:]
        ok = relay.deliver_request_via_relay(sid, envelope, timeout=timeout)
        return {"ok": bool(ok), "via": "relay"}
    url = b.rstrip("/") + "/friend/request"
    body = json.dumps({"envelope": envelope}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))



def _subnet_candidate_urls(ports):
    """Формирует список http://IP:PORT для текущей /24 подсети."""
    urls = []
    try:
        lip = local_ip()
        parts = lip.split(".")
        if len(parts) == 4 and parts[0] != "127":
            prefix = ".".join(parts[:3])
            for i in range(1, 255):
                host = f"{prefix}.{i}"
                if host == lip:
                    continue
                for pt in ports:
                    urls.append(f"http://{host}:{pt}")
    except Exception:
        pass
    return urls


def lookup_friend_by_short_id(short_id, extra_urls=None, timeout=1.5, overall_timeout=14.0):
    """Ищет узел по короткому Nocturne ID (NCT-XXXX-XXXX) в LAN и через relay параллельно.

    Возвращает dict с ``code``/``name``/``short_id`` (или ``{"error": "self"}``)
    либо ``None``. Функция НИКОГДА не работает дольше ``overall_timeout`` секунд
    и не бросает исключений наружу: все сетевые ошибки логируются и обрабатываются.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    try:
        norm = friends.normalize_short_id(short_id)
    except Exception as exc:
        log.warning("normalize_short_id failed: %r", exc)
        return None
    if not norm:
        return None
    try:
        if norm == friends.my_short_id():
            return {"error": "self"}
    except Exception as exc:
        log.warning("my_short_id failed: %r", exc)

    try:
        budget_total = float(overall_timeout or 14.0)
    except Exception:
        budget_total = 14.0
    deadline = time.monotonic() + max(2.0, min(budget_total, 60.0))

    def _rem():
        return max(0.0, deadline - time.monotonic())

    def _probe(base, t_out):
        left = _rem()
        if left <= 0.05:
            return None
        try:
            eff_timeout = max(0.15, min(float(t_out or timeout), left))
            q = urllib.parse.urlencode({"id": norm})
            req = urllib.request.Request(f"{base}/friend/lookup?{q}", method="GET")
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict) and data.get("ok") and data.get("code"):
                    data.setdefault("short_id", norm)
                    return data
        except Exception as exc:
            log.debug("probe %s failed: %r", base, exc)
        return None

    def _lan_worker(out_q):
        pool = None
        try:
            cfg = {}
            try:
                cfg = load_config() or {}
            except Exception as exc:
                log.debug("load_config failed: %r", exc)
            my_port = int(cfg.get("port") or DEFAULT_PORT)
            ports = []
            for pt in (my_port, DEFAULT_PORT, 18751, 8750):
                try:
                    pt = int(pt)
                except Exception:
                    continue
                if pt not in ports:
                    ports.append(pt)

            priority_urls = []
            for u in (extra_urls or []):
                u = str(u or "").strip().rstrip("/")
                if u and u not in priority_urls:
                    priority_urls.append(u)
            su = str(cfg.get("server_url") or "").rstrip("/")
            if su and su not in priority_urls:
                priority_urls.append(su)
            if _rem() > 1.0:
                try:
                    for item in discover(timeout=min(0.6, _rem())):
                        u = str(item.get("url") or "").rstrip("/")
                        if u and u not in priority_urls:
                            priority_urls.append(u)
                except Exception as exc:
                    log.debug("discover failed: %r", exc)

            # 1. Приоритетные адреса — параллельно и с жёстким бюджетом времени.
            if priority_urls and _rem() > 0.2:
                pri_budget = min(2.5, max(0.3, _rem() - 0.5))
                pool = ThreadPoolExecutor(max_workers=min(16, len(priority_urls)))
                try:
                    futs = [pool.submit(_probe, u, min(timeout, 1.2)) for u in priority_urls]
                    try:
                        for fut in as_completed(futs, timeout=pri_budget):
                            res = fut.result()
                            if res:
                                out_q.put(("result", res))
                                return
                    except Exception:
                        pass
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                    pool = None

            # 2. Быстрый скан /24 подсети — ограничен по времени, без блокирующего
            #    ожидания завершения всех сокетов при выходе или таймауте.
            candidates = [u for u in _subnet_candidate_urls(ports) if u not in priority_urls]
            if candidates and _rem() > 0.8:
                scan_budget = min(4.5, max(0.5, _rem() - 0.5))
                pool = ThreadPoolExecutor(max_workers=128)
                try:
                    futs = [pool.submit(_probe, u, min(0.45, timeout)) for u in candidates]
                    try:
                        for fut in as_completed(futs, timeout=scan_budget):
                            res = fut.result()
                            if res:
                                out_q.put(("result", res))
                                return
                    except Exception:
                        pass
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                    pool = None
        except Exception as exc:
            log.warning("LAN friend lookup error: %r", exc)
        finally:
            out_q.put(("done", None))

    def _relay_worker(out_q):
        try:
            rel_res = relay.lookup_via_relay(norm, timeout=min(7.0, max(2.0, _rem())))
            if isinstance(rel_res, dict) and rel_res.get("code"):
                out_q.put(("result", rel_res))
        except Exception as exc:
            log.warning("relay friend lookup error: %r", exc)
        finally:
            out_q.put(("done", None))

    out_q = queue.Queue()
    try:
        threading.Thread(target=_lan_worker, args=(out_q,), daemon=True).start()
        threading.Thread(target=_relay_worker, args=(out_q,), daemon=True).start()
        done_count = 0
        while done_count < 2:
            left = _rem()
            if left <= 0:
                break
            try:
                kind, payload = out_q.get(timeout=min(left, 0.4))
            except queue.Empty:
                continue
            if kind == "result" and isinstance(payload, dict) and payload.get("code"):
                return payload
            if kind == "done":
                done_count += 1
    except Exception as exc:
        log.exception("lookup_friend_by_short_id unexpected error: %r", exc)
    return None

class SyncServer:
    def __init__(self, cfg=None):
        self.cfg = cfg if cfg is not None else load_config()
        self.httpd = None
        self.udp = None
        self.thread = None
        self.udp_thread = None
        self.lock = threading.Lock()
        self.running = False

    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, code, obj):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self):
                self._body_error = ""
                try:
                    n = int(self.headers.get("Content-Length", "0"))
                except Exception:
                    self._body_error = "bad_length"
                    return {}
                if n < 0 or n > MAX_HTTP_BODY_BYTES:
                    self._body_error = "too_large"
                    return {}
                try:
                    raw = self.rfile.read(n) if n else b"{}"
                    if len(raw) > MAX_HTTP_BODY_BYTES:
                        self._body_error = "too_large"
                        return {}
                    return json.loads(raw.decode("utf-8", "ignore"))
                except Exception:
                    self._body_error = "bad_json"
                    return {}

            def _authorized(self):
                tok = self.headers.get("X-Nocturne-Token", "")
                with server.lock:
                    return bool(tok) and tok in server.cfg.get("tokens", [])

            def _feed_friend(self, data=None):
                tok = self.headers.get("X-Nocturne-Token", "")
                fid = self.headers.get("X-Nocturne-Friend", "")
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if not fid:
                    fid = (qs.get("friend_id") or [""])[0]
                if isinstance(data, dict) and data.get("friend_id") and not fid:
                    fid = str(data.get("friend_id") or "")
                with server.lock:
                    cfg_copy = {"tokens": list(server.cfg.get("tokens") or []),
                                "paired": list(server.cfg.get("paired") or [])}
                return _resolve_feed_friend(cfg_copy, tok, fid)

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path == "/hello":
                    return self._send(200, {"app": "nocturne", "version": 1,
                                            "device": server.cfg.get("device_name")})
                if path == "/friend/lookup":
                    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                    qid = friends.normalize_short_id((qs.get("id") or [""])[0])
                    if not qid or qid != friends.my_short_id():
                        return self._send(404, {"ok": False, "error": "not_found"})
                    try:
                        port = int(server.cfg.get("port") or DEFAULT_PORT)
                        addrs = [f"http://{local_ip()}:{port}"]
                        st = friends.load_state()
                        code, _link, _inv = friends.create_invite(st, addresses=addrs, ttl=600)
                        friends.save_state(st)
                        return self._send(200, {
                            "ok": True,
                            "short_id": qid,
                            "name": store.profile_display_name(),
                            "code": code,
                            "addresses": addrs,
                        })
                    except Exception as exc:
                        return self._send(500, {"ok": False, "error": str(exc)[:100]})
                if not self._authorized():
                    return self._send(401, {"error": "not paired"})
                if path == "/pull":
                    return self._send(200, {"state": store.sync_snapshot(),
                                            "signature": snap_signature(store.sync_snapshot())})
                if path == "/feed/pull":
                    friend = self._feed_friend()
                    if not friend:
                        return self._send(403, {"ok": False, "error": "feed_for_friends_only",
                                                "reason": "not_friend"})
                    pkt = feed.build_sync_packet(recipient_id=friend["id"])
                    return self._send(200, {"ok": True, "friend_id": friend["id"],
                                            "sender_id": feed.my_peer_id(), "packet": pkt})
                if path == "/status":
                    with server.lock:
                        return self._send(200, {"paired": len(server.cfg.get("tokens", [])),
                                                "code": server.cfg.get("code"),
                                                "device": server.cfg.get("device_name")})
                return self._send(404, {"error": "not found"})

            def do_POST(self):
                path = self.path.split("?", 1)[0]
                data = self._read_json()
                if getattr(self, "_body_error", "") == "too_large":
                    return self._send(413, {"ok": False, "error": "packet_too_large"})
                if path == "/pair":
                    code = str(data.get("code") or "").strip()
                    friend_id = str(data.get("friend_id") or "").strip()[:60]
                    with server.lock:
                        if code != str(server.cfg.get("code") or ""):
                            return self._send(403, {"error": "Неверный код сопряжения"})
                        tok = hashlib.sha256(os.urandom(24)).hexdigest()[:32]
                        server.cfg.setdefault("tokens", []).append(tok)
                        name = str(data.get("device_name") or "Устройство")[:60]
                        entries = server.cfg.setdefault("paired", [])
                        if not any(isinstance(x, dict) and x.get("token") == tok for x in entries):
                            entries.append({"name": name, "token": tok, "friend_id": friend_id,
                                            "ts": int(time.time())})
                        save_config(server.cfg)
                    return self._send(200, {"ok": True, "token": tok,
                                            "device": server.cfg.get("device_name"),
                                            "peer_friend_id": feed.my_peer_id()})
                if path == "/friend/request":
                    # Открытый (как /pair) маршрут доставки заявки: подлинность
                    # проверяется HMAC подписи приглашения внутри friends.
                    envelope = data.get("envelope")
                    if not isinstance(envelope, dict):
                        envelope = data if isinstance(data, dict) else None
                    try:
                        ledger = friends.load_state()
                        res = friends.ingest_request(ledger, envelope)
                        if res.get("ok"):
                            friends.save_state(ledger)
                        return self._send(200 if res.get("ok") else 400, res)
                    except Exception as exc:
                        return self._send(400, {"ok": False, "error": "bad_request",
                                                "detail": str(exc)[:120]})
                if not self._authorized():
                    return self._send(401, {"error": "not paired"})
                if path == "/push":
                    theirs = data.get("state")
                    if not isinstance(theirs, dict):
                        return self._send(400, {"error": "bad state"})
                    merged = store.merge_and_apply(theirs)
                    return self._send(200, {"state": merged, "signature": snap_signature(merged)})
                if path in ("/feed/push", "/feed/sync"):
                    friend = self._feed_friend(data)
                    if not friend:
                        return self._send(403, {"ok": False, "error": "feed_for_friends_only",
                                                "reason": "not_friend"})
                    pkt = data.get("packet")
                    if not isinstance(pkt, dict):
                        pkt = data if data.get("kind") == "nocturne.circle_feed" else None
                    if pkt is None:
                        return self._send(400, {"ok": False, "reason": "bad_packet"})
                    res = feed.ingest_sync_packet(pkt, friend_id=friend["id"], trusted=True)
                    if not res.get("ok"):
                        return self._send(400, res)
                    if path == "/feed/sync":
                        out = feed.build_sync_packet(recipient_id=friend["id"])
                        return self._send(200, {"ok": True, "result": res,
                                                "friend_id": friend["id"],
                                                "sender_id": feed.my_peer_id(),
                                                "packet": out})
                    return self._send(200, res)
                return self._send(404, {"error": "not found"})

        return Handler

    def _udp_loop(self):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", DISCOVER_PORT))
        except Exception:
            return
        self.udp = sock
        while self.running:
            try:
                sock.settimeout(1.0)
                data, addr = sock.recvfrom(256)
                if data == DISCOVER_MAGIC:
                    reply = json.dumps({"app": "nocturne", "port": int(self.cfg.get("port") or DEFAULT_PORT),
                                        "device": self.cfg.get("device_name") or "Nocturne"}).encode("utf-8")
                    sock.sendto(reply, addr)
            except socket.timeout:
                continue
            except Exception:
                break
        try:
            sock.close()
        except Exception:
            pass

    def start(self):
        if self.running:
            return True
        try:
            port_cfg = self.cfg.get("port")
            port = DEFAULT_PORT if port_cfg is None or port_cfg == "" else int(port_cfg)
            self.httpd = ThreadingHTTPServer(("0.0.0.0", port),
                                             self._make_handler())
            self.httpd.daemon_threads = True
            self.running = True
            self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="nocturne-sync-http")
            self.thread.start()
            self.udp_thread = threading.Thread(target=self._udp_loop, daemon=True, name="nocturne-sync-udp")
            self.udp_thread.start()
            return True
        except Exception:
            self.running = False
            return False

    def stop(self):
        self.running = False
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        if self.udp:
            try:
                self.udp.close()
            except Exception:
                pass
            self.udp = None


def discover(timeout=1.2):
    """Ищет серверы Nocturne в локальной сети по UDP-широковещанию."""
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.settimeout(0.3)
        end = time.time() + timeout
        s.sendto(DISCOVER_MAGIC, ("255.255.255.255", DISCOVER_PORT))
        while time.time() < end:
            try:
                data, addr = s.recvfrom(512)
                d = json.loads(data.decode("utf-8", "ignore"))
                if d.get("app") == "nocturne":
                    url = "http://" + addr[0] + ":" + str(d.get("port") or DEFAULT_PORT)
                    if url not in [x["url"] for x in found]:
                        found.append({"url": url, "device": d.get("device") or addr[0]})
            except socket.timeout:
                continue
            except Exception:
                break
        s.close()
    except Exception:
        pass
    return found


class SyncClient:
    def __init__(self, url="", token="", on_update=None, friend_id=""):
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.friend_id = friend_id or str(load_config().get("friend_id") or "")
        self.peer_friend_id = str(load_config().get("peer_friend_id") or "")
        self.on_update = on_update
        self.last_error = ""
        self.last_feed_error = ""
        self.last_sync = 0
        self.running = False
        self._wake = threading.Event()
        self._thread = None

    def _request(self, method, path, payload=None):
        if not self.url:
            raise RuntimeError("Адрес сервера не задан")
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        if data is not None and len(data) > MAX_HTTP_BODY_BYTES:
            raise ValueError("Пакет синхронизации превышает лимит размера")
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json; charset=utf-8",
                                              "X-Nocturne-Token": self.token,
                                              "X-Nocturne-Friend": self.friend_id or "",
                                              "User-Agent": "Nocturne/3.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode("utf-8", "ignore"))

    def pair(self, code, device_name=None, friend_id=""):
        if friend_id:
            self.friend_id = str(friend_id)
        res = self._request("POST", "/pair", {"code": str(code).strip(),
                                              "device_name": device_name or store.DEVICE_NAME,
                                              "friend_id": self.friend_id})
        self.token = res.get("token", "")
        if res.get("peer_friend_id"):
            self.peer_friend_id = str(res.get("peer_friend_id"))
        cfg = load_config()
        cfg["server_url"] = self.url
        cfg["token"] = self.token
        cfg["friend_id"] = self.friend_id
        cfg["peer_friend_id"] = self.peer_friend_id
        cfg["client_enabled"] = True
        save_config(cfg)
        return res

    def feed_sync_once(self):
        """Обмен историями и постами «Ленты круга» с сервером (только друзья)."""
        if not self.url or not self.token:
            return False
        pkt = feed.build_sync_packet()
        res = self._request("POST", "/feed/sync", {
            "friend_id": self.friend_id,
            "packet": pkt,
        })
        their = res.get("packet")
        sender = str(self.peer_friend_id or res.get("sender_id") or "")
        if isinstance(their, dict):
            r = feed.ingest_sync_packet(their, sender_id=sender, trusted=True)
            if not r.get("ok"):
                self.last_feed_error = str(r.get("reason") or "rejected")
                return False
            changed = bool(r.get("stories") or r.get("posts"))
            self.last_feed_error = ""
            if changed and self.on_update:
                try:
                    self.on_update()
                except Exception:
                    pass
        return True

    def sync_once(self):
        if not self.url or not self.token:
            return False
        before = snap_signature(store.sync_snapshot())
        res = self._request("POST", "/push", {"state": store.sync_snapshot()})
        theirs = res.get("state")
        if isinstance(theirs, dict):
            store.apply_snapshot(theirs)
        after = snap_signature(store.sync_snapshot())
        self.last_sync = int(time.time())
        self.last_error = ""
        try:
            self.feed_sync_once()
        except urllib.error.HTTPError as e:
            # 403 (не друг) не роняет синхронизацию истории/плейлистов
            self.last_feed_error = "feed http " + str(e.code)
        except Exception as e:
            self.last_feed_error = str(e)[:120]
        if after != before and self.on_update:
            try:
                self.on_update()
            except Exception:
                pass
        return True

    def _loop(self):
        while self.running:
            self._wake.wait(SYNC_INTERVAL)
            self._wake.clear()
            if not self.running:
                break
            try:
                self.sync_once()
            except urllib.error.HTTPError as e:
                self.last_error = "Сервер: " + str(e.code)
                if e.code == 401:
                    self.running = False
                    break
            except Exception as e:
                self.last_error = str(e)[:120]

    def start(self):
        if self.running or not self.url or not self.token:
            return False
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="nocturne-sync-client")
        self._thread.start()
        return True

    def trigger(self):
        self._wake.set()

    def stop(self):
        self.running = False
        self._wake.set()


class SyncManager:
    """Объединяет сервер и клиент, запускает фоновую синхронизацию."""

    def __init__(self, on_update=None):
        cfg = load_config()
        self.on_update = on_update
        self.server = SyncServer(cfg) if cfg.get("server_enabled") else None
        client_cfg = load_config()
        self.client = SyncClient(client_cfg.get("server_url", ""), client_cfg.get("token", ""), on_update,
                                 friend_id=client_cfg.get("friend_id", "")) \
            if client_cfg.get("client_enabled") else None
        if self.client:
            player_hook = lambda: self.client.trigger()
        else:
            player_hook = None
        from . import player
        player.set_sync_hook(player_hook)
        self.server_up = False
        self.client_up = False
        self.relay_listener = relay.RelayListener()

    def start(self):
        try:
            feed.startup_cleanup()
            feed.start_background_cleanup()
        except Exception:
            pass
        try:
            self.relay_listener.start()
        except Exception:
            pass
        if self.server:
            self.server_up = self.server.start()
        if self.client:
            try:
                self.client.sync_once()
            except Exception:
                pass
            self.client_up = self.client.start()
        return self

    def stop(self):
        try:
            self.relay_listener.stop()
        except Exception:
            pass
        if self.client:
            self.client.stop()
        if self.server:
            self.server.stop()

    def status(self):
        cfg = load_config()
        return {
            "server": self.server_up,
            "address": local_ip() if self.server_up else "",
            "port": int(cfg.get("port") or DEFAULT_PORT),
            "code": cfg.get("code", ""),
            "paired": len(cfg.get("paired") or []),
            "client": bool(self.client),
            "client_url": cfg.get("server_url", ""),
            "client_up": self.client_up,
            "last_sync": self.client.last_sync if self.client else 0,
            "last_error": self.client.last_error if self.client else "",
        }

    def reload_client(self):
        cfg = load_config()
        if self.client:
            self.client.stop()
        self.client = SyncClient(cfg.get("server_url", ""), cfg.get("token", ""), self.on_update) \
            if cfg.get("client_enabled") and cfg.get("server_url") and cfg.get("token") else None
        if self.client:
            self.client_up = self.client.start()
        else:
            self.client_up = False
        return self.client
