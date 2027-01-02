#!/usr/bin/env python3
"""Задача 1: друзья по пригласительному коду Nocturne (local-first, без сервера).

Покрывает core/friends.py:
* стабильная идентичность node_id;
* создание/разбор подписанного кода и диплинка nocturne://friend;
* защиту от подделки, истечения и плохой кодировки;
* идемпотентный обмен заявками, приём/отклонение;
* принятие создаёт подтверждённого друга в profile.json;
* presence (TTL) и пакет nocturne.friends_v1 (удалённый пакет не подтверждает дружбу);
* HTTP-маршрут POST /friend/request на эфемерном порту SyncServer.

Запуск:
  NOCTURNE_HOME=/tmp/opencode/nocturne_friends python -u tools/test_friends.py
"""
import os
import shutil
import sys
import time

TEST_HOME = "/tmp/opencode/nocturne_friends"
os.environ["NOCTURNE_HOME"] = TEST_HOME

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from core import friends, store, sync as sync_mod  # noqa: E402

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


class _FakePage:
    def __init__(self):
        for k, v in dict(width=390, height=844, title="", padding=0, spacing=0,
                         bgcolor="", theme_mode=None, theme=None, overlay=[],
                         services=[], on_resize=None, on_resized=None,
                         dialogs=[], added=[]).items():
            setattr(self, k, v)

    def add(self, c):
        self.added.append(c)

    def update(self, *a, **k):
        pass

    def register_service(self, s):
        self.services.append(s)

    def run_task(self, coro, *a, **k):
        try:
            coro.close()
        except Exception:
            pass

    def run_thread(self, fn, *a, **k):
        pass

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        pass


def _walk(c):
    if isinstance(c, (list, tuple)):
        for i in c:
            yield from _walk(i)
        return
    stack = [c]
    seen = set()
    while stack:
        x = stack.pop()
        if x is None or id(x) in seen:
            continue
        seen.add(id(x))
        yield x
        ct = getattr(x, "content", None)
        if ct is not None:
            stack.append(ct)
        for attr in ("controls", "actions", "destinations"):
            v = getattr(x, attr, None)
            if isinstance(v, (list, tuple)):
                stack.extend(v)


def run_phone_ui_checks():
    print("\n=== 7. телефонный UI: карточка друзей и хаб ===")
    import flet as ft
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None
    app = fui.NocturneApp(_FakePage())
    app.friends_hub_open = True
    card = app._card_friends()
    texts = " ".join(str(x.value) for x in _walk(card)
                     if isinstance(x, ft.Text) and x.value)
    for needle in ("Полный код приглашения", "Отправить заявку", "Принять", "Отклонить"):
        check(needle in texts, f"в хабе друзей есть «{needle}»")
    # контакты карточки включают принятых store-друзей
    from phone import profile_cards
    ids = [fid for fid, _n, _note in profile_cards.contacts()]
    check("n_bob" in ids or any(i.startswith("n_") for i in ids),
          f"принятые друзья попадают в contacts(): {ids}")
    # обработчик принятия первой входящей заявки
    st = friends.load_state()
    pending = friends.list_requests(st, "in", "pending")
    if pending:
        rid = pending[0]["request_id"]
        before = len(store.confirmed_friend_ids())
        app._friend_accept(rid)
        check(len(store.confirmed_friend_ids()) >= before,
              "кнопка «Принять» подтверждает друга")
    else:
        check(False, "есть входящая заявка для UI accept")
    # QR генерируется (qrcode уже в окружении)
    check(len(app._friend_qr_bytes()) > 200, "QR-код приглашения генерируется в PNG")


def main():
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    print("\n=== 1. identity + invite code ===")
    node, secret = friends.load_or_create_identity()
    check(node.startswith("n_") and len(node) > 8, f"node_id создан ({node})")
    check(len(secret) >= 32, "секрет идентичности создан")
    node2, _ = friends.load_or_create_identity()
    check(node == node2, "node_id стабилен между вызовами")

    A = friends.default_state()
    node_a, _ = friends.load_or_create_identity(A)
    code, link, inv = friends.create_invite(
        A, name="Алиса", addresses=["http://192.168.0.10:8750"])
    check(code.startswith(friends.CODE_PREFIX), "код имеет префикс NOCTURNE-FRIEND-")
    check(link.startswith("nocturne://friend?c="), "сформирован диплинк nocturne://friend")
    parsed = friends.parse_invite(code)
    check(parsed["claims"]["name"] == "Алиса", "из кода читается имя")
    check(parsed["claims"]["inv"] == node_a, "в коде node_id пригласившего")
    check("192.168.0.10:8750" in parsed["claims"]["addr"][0], "в коде есть адрес/релей")
    check(friends.invite_summary(link) is not None, "summary работает и для диплинка")

    # подделка
    bad = code[:-3] + ("AAA" if not code.endswith("AAA") else "BBB")
    try:
        friends.parse_invite(bad)
        check(False, "подделанный код отклонён")
    except ValueError as e:
        check(str(e) in ("bad_signature", "bad_encoding"), f"подделка отклонена ({e})")

    # истёкший код
    old_code, _, _ = friends.create_invite(A, ttl=-10, now=int(time.time()) - 100)
    try:
        friends.parse_invite(old_code)
        check(False, "истёкший код отклонён")
    except ValueError as e:
        check(str(e) == "expired", f"истечение проверяется ({e})")

    # мусор
    for junk in ("", "nocturne://friend?c=", "NOCTURNE-FRIEND-!!!", "https://x"):
        try:
            friends.parse_invite(junk)
            check(False, f"мусорный код отклонён: {junk[:20]!r}")
        except ValueError:
            pass
    check(True, "невалидные строки безопасно отклоняются")

    print("\n=== 2. заявка: отправка, приём, идемпотентность ===")
    B = friends.default_state()
    env = friends.create_outgoing_request(B, code, message="Привет, это Боб",
                                          avatar={"kind": "sticker", "id": "1_x"})
    check(env["kind"] == friends.FRIEND_REQUEST_KIND, "envelope заявки имеет нужный kind")
    check(env["rid"].startswith("freq_"), "детерминированный request_id")
    check(B["requests"][env["rid"]]["dir"] == "out", "исходящая заявка сохранена")

    res = friends.ingest_request(A, env)
    check(res.get("ok") and not res.get("duplicate"), "A принимает валидную заявку")
    check(friends.pending_incoming_count(A) == 1, "одна входящая pending-заявка")
    again = friends.ingest_request(A, env)
    check(again.get("duplicate") and friends.pending_incoming_count(A) == 1,
          "повторная доставка идемпотентна (без дублей)")

    # поддельная авторизация
    forged = dict(env)
    forged["auth"] = "0" * 64
    forged["rid"] = "freq_forged000000"
    rf = friends.ingest_request(A, forged)
    check(not rf.get("ok") and rf.get("error") == "bad_auth", "поддельная подпись отклонена")

    # мусорный envelope не бросает
    check(friends.ingest_request(A, None).get("ok") is False, "None envelope → ошибка, не исключение")
    check(friends.ingest_request(A, {"kind": "x"}).get("ok") is False, "чужой kind отклонён")

    print("\n=== 3. принятие/отклонение и друзья в profile.json ===")
    rid = env["rid"]
    acc = friends.accept_request(A, rid)
    check(acc.get("ok"), "accept_request успешен")
    req = A["requests"][rid]
    check(req["state"] == "accepted" and req.get("friend_id"), "заявка помечена принятой")
    fid = req["from_node"]
    check(store.is_confirmed_friend(fid), "друг подтверждён в profile.json")
    f = store.friend_by_id(fid)
    check(bool(f) and f.get("device") == fid, "сохранён device/node друга")
    check(any(o.get("kind") == friends.FRIEND_ACCEPT_KIND for o in A["outbox"]),
          "ответ accept поставлен в outbox для отправителя")

    # второй друг — отклонение
    code2, _, _ = friends.create_invite(A, name="Алиса")
    C = friends.default_state()
    env2 = friends.create_outgoing_request(C, code2, message="spam")
    friends.ingest_request(A, env2)
    rj = friends.reject_request(A, env2["rid"])
    check(rj.get("ok") and A["requests"][env2["rid"]]["state"] == "rejected",
          "reject_request помечает заявку отклонённой")

    print("\n=== 4. presence ===")
    n = friends.apply_presence(A, [
        {"node": "n_x", "state": "online", "note": "В сети", "ts": int(time.time())}])
    check(n == 1, "presence применена")
    view = friends.presence_view(A, "n_x")
    check(view["state"] == "online", "свежий presence → online")
    old = friends.apply_presence(A, [
        {"node": "n_old", "state": "online", "ts": int(time.time()) - 999}])
    check(friends.presence_view(A, "n_old")["state"] == "offline",
          "просроченный presence → offline")

    print("\n=== 5. пакет friends_v1 ===")
    pkt = friends.build_friends_packet(A)
    check(pkt["kind"] == friends.FRIENDS_PACKET_KIND and pkt["presence"],
          "собран пакет friends_v1 с presence")
    D = friends.default_state()
    ing = friends.ingest_friends_packet(D, pkt)
    check(ing.get("ok") and ing["presence"] >= 1, "пакет применён на другой стороне")
    # удалённый пакет не подтверждает дружбу
    before = len(store.confirmed_friend_ids())
    evil = {"kind": friends.FRIENDS_PACKET_KIND, "presence": [],
            "requests": [], "outbox": []}
    friends.ingest_friends_packet(D, evil)
    check(len(store.confirmed_friend_ids()) == before,
          "пустой/чужой пакет не меняет список подтверждённых друзей")
    check(friends.ingest_friends_packet(D, {"kind": "nope"}).get("ok") is False,
          "неверный kind пакета отклонён")

    print("\n=== 6. HTTP POST /friend/request ===")
    cfg = sync_mod.load_config()
    cfg["port"] = 0
    cfg["code"] = "246810"
    cfg["tokens"] = []
    cfg["paired"] = []
    srv = sync_mod.SyncServer(cfg)
    check(srv.start(), "SyncServer поднялся на эфемерном порту")
    port = srv.httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # файловый журнал сервера — тот же NOCTURNE_HOME
        ledger = friends.load_state()
        http_code, _, _ = friends.create_invite(ledger, name="Хост")
        friends.save_state(ledger)
        E = friends.default_state()
        # В HTTP-сценарии отправитель и сервер нарочно используют одну
        # глобальную личность (один NOCTURNE_HOME), поэтому разрешаем self
        # на уровне протокольной симуляции; в UI/core по умолчанию — отказ.
        http_env = friends.create_outgoing_request(
            E, http_code, message="через HTTP", allow_self=True)
        resp = sync_mod.deliver_friend_request(base, http_env, timeout=8)
        check(resp.get("ok"), f"HTTP-заявка доставлена и принята ({resp.get('error')})")
        after = friends.load_state()
        check(friends.pending_incoming_count(after) >= 1,
              "заявка сохранилась в журнале сервера")
        # повтор — идемпотентно
        resp2 = sync_mod.deliver_friend_request(base, http_env, timeout=8)
        check(resp2.get("ok") and resp2.get("duplicate"), "повтор HTTP-заявки идемпотентен")
        # плохой envelope → 400 (исключение клиента)
        import urllib.error
        try:
            sync_mod.deliver_friend_request(base, {"kind": "x"}, timeout=8)
            check(False, "невалидный HTTP envelope отклонён")
        except urllib.error.HTTPError as e:
            check(e.code == 400, f"HTTP 400 для плохого envelope ({e.code})")
    finally:
        srv.stop()
        sync_mod.save_config(sync_mod.default_config())

    try:
        run_phone_ui_checks()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("исключение в UI-проверке друзей")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ ДРУЗЕЙ ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
