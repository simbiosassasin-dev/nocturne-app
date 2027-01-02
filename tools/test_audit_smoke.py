#!/usr/bin/env python3
"""Комплексный интеграционный смоук-аудит Nocturne (Этап 2 аудита).

Один прогон в offscreen-режиме и изолированном NOCTURNE_HOME проверяет
сквозные пользовательские пути и устойчивость к частым сбоям:

A. Повреждённый/пустой/обрезанный JSON локальных кэшей — загрузчики не падают.
B. Профиль/темы: сохранение, восстановление после «перезапуска».
C. Чаты: спецсимволы, emoji, длинные строки; потокобезопасный append без потерь.
D. Друзья: NCT-ID, инвайты с emoji/CJK (регрессия UTF-8 truncate), self-invite,
   дубли заявок, accept/reject/block, офлайн-ветка реле.
E. Магазин: бесплатные/платные паки, материализация в реестр и мобильный
   стикер-пикер, голосование 1..5, кабинет автора.
F. ИИ-гид: офлайн-фолбэк, пустые/сломанные ответы API, отсутствие исключений.
G. Desktop: все страницы QStackedWidget (включая Магазин) переключаются без падений.
H. Phone: все вкладки и shop-оверлей/пикер собираются в FakePage.

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/audit_smoke \\
    python -u tools/test_audit_smoke.py
"""
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import shutil
import sys
import threading

TEST_HOME = "/tmp/opencode/audit_smoke"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


class FakePage:
    """Минимальный Flet-page для сборки контролов без окна/сети."""

    def __init__(self):
        for k, v in dict(width=390, height=844, title="", padding=0, spacing=0,
                         bgcolor="", theme_mode=None, theme=None, overlay=[],
                         services=[], on_resize=None, on_resized=None,
                         dialogs=[], added=[], controls=[], data={}).items():
            setattr(self, k, v)
        self.snackbars = []

    def add(self, c):
        self.added.append(c)

    def update(self, *a, **k):
        pass

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        pass

    def register_service(self, s):
        self.services.append(s)

    def run_task(self, coro, *a, **k):
        # В тестах не крутим asyncio: просто закрываем корутину, чтобы не было
        # warning; синхронные действия тест вызывает напрямую.
        try:
            coro.close()
        except Exception:
            pass

    def run_thread(self, fn, *a, **k):
        pass


def section(name):
    print("\n" + "=" * 8 + " " + name + " " + "=" * 8)


def main():
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    from core import (assets_registry as ar, friends, guide, paths, relay,
                      shop, store, themes)

    # ------------------------------------------------------------------ A
    section("A. повреждённый JSON")
    corrupt_targets = [
        paths.PROFILE, paths.PREFS, paths.FRIENDS_LEDGER, shop.state_path(),
        paths.FEED, paths.HISTORY, paths.PLAYLISTS, paths.SOURCES,
        paths.SYNC_CFG,
    ]
    garbage_variants = ["{это не json", "", '{"a": ', "[1,2,"]
    for i, fp in enumerate(corrupt_targets):
        try:
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, "w", encoding="utf-8") as f:
                f.write(garbage_variants[i % len(garbage_variants)])
        except Exception as exc:
            check(False, f"запись повреждённого {os.path.basename(fp)}: {exc!r}")
    # Ни один загрузчик не должен бросать.
    try:
        pr = store.load_profile()
        check(isinstance(pr, dict) and isinstance(pr.get("chats"), dict),
              "повреждённый profile.json → профиль по умолчанию")
        prefs = store.load_prefs()
        check(isinstance(prefs, dict), "повреждённый prefs.json → дефолты")
        fs = friends.load_state()
        check(isinstance(fs.get("requests"), dict) and isinstance(fs.get("blocks"), list),
              "повреждённый friends.json → валидное состояние")
        ss = shop.load_state()
        check(isinstance(ss.get("proposals"), list) and len(ss["proposals"]) >= 10,
              "повреждённый shop.json → каталог Мастерской восстановлен")
    except Exception as exc:
        check(False, f"загрузчик упал на битом JSON: {exc!r}")

    # Чистый дом для функциональных сценариев.
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)
    ar._pack_cache = None
    try:
        themes.set_mode("dark", persist=False)
    except Exception:
        pass

    # ------------------------------------------------------------------ B
    section("B. профиль и темы")
    pr = store.load_profile()
    pr["first_name"] = "Тест"
    pr["last_name"] = "Аудит"
    store.save_profile(pr)
    store.save_prefs({"theme_mode": "light", "accent": "#D4AF37"})
    pr2 = store.load_profile()
    check(pr2.get("first_name") == "Тест" and pr2.get("last_name") == "Аудит",
          "имя/фамилия сохраняются и читаются")
    check(store.load_prefs().get("theme_mode") == "light", "тема сохраняется в prefs")
    store.save_prefs({"theme_mode": "dark"})

    # ------------------------------------------------------------------ C
    section("C. чаты: unicode, длинные строки, потоки")
    fid = "audit_chat"
    nasty = "Привет! 😈🔥 日本語 · спецсимволы <>&\"'`\\n\t" + ("Я" * 4800)
    check(store.append_chat_message(fid, {"id": "m1", "text": nasty, "me": True}),
          "длинное unicode-сообщение записано")
    back = [m for m in store.load_profile()["chats"][fid] if m["id"] == "m1"]
    check(bool(back) and back[0]["text"] == nasty,
          "emoji/CJK/спецсимволы/5000 символов пережили save/load без потерь")

    # Конкурентные потоки: 16×10 сообщений, ни одно не теряется.
    race_fid = "race_chat"
    total = 160

    def writer(n):
        for i in range(10):
            store.append_chat_message(
                race_fid, {"id": f"t{n}_{i}", "text": f"msg {n}-{i}", "me": False})

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    race_msgs = store.load_profile()["chats"][race_fid]
    check(len(race_msgs) == total,
          f"потокобезопасный append: все {total} сообщений на месте ({len(race_msgs)})")
    check(len({m["id"] for m in race_msgs}) == total, "id сообщений уникальны (нет перезаписи)")

    # ------------------------------------------------------------------ D
    section("D. друзья")
    sid = friends.my_short_id()
    check(isinstance(sid, str) and sid.startswith("NCT-") and sid.count("-") >= 2,
          f"короткий NCT-ID создан: {sid}")
    norm = friends.normalize_short_id("  " + sid.lower().replace("nct", "nct") + " ")
    check(bool(norm) and "-" in norm, f"нормализация NCT-ID работает ({norm})")

    # Инвайты с тяжёлыми unicode-именами не должны становиться bad_encoding.
    for name in ["😈" * 24, "Иван Тестов", "日本語の長い名前" * 8, "A" * 200, ""]:
        st_i = friends.load_state()
        code, _link, _rec = friends.create_invite(st_i, name=name, addresses=[])
        friends.save_state(st_i)
        try:
            parsed = friends.parse_invite(code)
            check(bool(parsed.get("claims", {}).get("inv")),
                  f"инвайт с именем {name[:14]!r}… парсится (UTF-8 truncate)")
        except Exception as exc:
            check(False, f"инвайт с именем {name[:14]!r}… не парсится: {exc!r}")

    # Self-invite запрещён по умолчанию.
    st_s = friends.load_state()
    own_code, _, _ = friends.create_invite(st_s, name="Я", addresses=[])
    friends.save_state(st_s)
    try:
        friends.create_outgoing_request(friends.default_state(), own_code,
                                        message="self")
        check(False, "self-invite отклоняется")
    except ValueError:
        check(True, "self-invite отклоняется ValueError")

    # Полный цикл заявки в одном хранилище (allow_self — тестовая симуляция).
    st = friends.load_state()
    code, _, _ = friends.create_invite(st, name="Друг Аудит", addresses=[])
    env = friends.build_request_envelope(code, from_name="Друг Аудит",
                                         message="Привет! 😈")
    ing = friends.ingest_request(st, env)
    check(ing.get("ok"), "входящая заявка принята и проверена HMAC")
    rid = ing["request"]["request_id"]
    ing2 = friends.ingest_request(st, env)
    check(ing2.get("duplicate"), "повторный envelope идемпотентен (duplicate)")
    acc = friends.accept_request(st, rid)
    check(acc.get("ok") and acc["request"]["state"] == "accepted", "заявка принята")
    check(any(str(f.get("id")) == env["frm"] and f.get("confirmed")
              for f in store.load_profile().get("friends", [])),
          "подтверждённый друг появился в profile.json")

    # Отклонение второй заявки.
    code2, _, _ = friends.create_invite(st, name="Второй", addresses=[])
    env2 = friends.build_request_envelope(code2, from_name="Второй")
    ing3 = friends.ingest_request(st, env2)
    rid2 = ing3["request"]["request_id"]
    rej = friends.reject_request(st, rid2)
    check(rej.get("ok") and rej["request"]["state"] == "rejected",
          "заявка отклонена")

    # Блокировка: блокируем frm первой заявки; новые envelope от него отклоняются.
    frm = env["frm"]
    _st, br = friends.block_node(st, frm)
    check(br.get("ok") and friends.is_blocked(st, frm), "узел добавлен в блокировки")
    code3, _, _ = friends.create_invite(st, name="Третий", addresses=[])
    env3 = friends.build_request_envelope(code3, from_name="Третий")
    # Третий инвайт принадлежит тому же node (одно хранилище), поэтому меняем frm
    # на заблокированный узел вручную и пересчитываем поля достаточно для проверки
    # блокировки до проверки подписи.
    env3["frm"] = frm
    blocked = friends.ingest_request(st, env3)
    check(not blocked.get("ok") and blocked.get("error") == "blocked",
          "заявка от заблокированного узла отклоняется")
    friends.unblock_node(st, frm)
    check(not friends.is_blocked(st, frm), "разблокировка работает")
    friends.save_state(st)

    # Офлайн-ветка реле: свой ID → error self без сети; мусор → None.
    check(relay.lookup_via_relay(sid, timeout=0.5) == {"error": "self"},
          "relay: поиск собственного ID не уходит в сеть")
    check(relay.lookup_via_relay("???", timeout=0.5) is None,
          "relay: невалидный ID → None без исключений")
    check(relay.topic_for_short_id(sid).startswith("nocturne_r_"),
          "детерминированный топик реле")

    # ------------------------------------------------------------------ E
    section("E. магазин")
    packs = shop.list_packs()
    check(len(packs) >= 9, f"каталог: {len(packs)} паков")
    st_sh = shop.load_state()
    st_sh, r1 = shop.obtain_pack(st_sh, "hollow_smile_solo")
    check(r1.get("ok"), "бесплатный пак получен")
    st_sh, r1b = shop.obtain_pack(st_sh, "hollow_smile_solo")
    check(r1b.get("already"), "повторное получение бесплатно пака идемпотентно")
    cid = "shop_neon_nights"
    st_sh, r2 = shop.obtain_pack(st_sh, cid)
    check(r2.get("ok") and os.path.isfile(os.path.join(r2["path"], "pack.json")),
          "платный пак материализован (pack.json + PNG)")
    shop.save_state(st_sh)
    ar._pack_cache = None
    check(cid in {p["id"] for p in ar.load_packs(force=True)},
          "купленный пак виден assets_registry")

    # Голосование.
    st_v = shop.load_state()
    props = shop.list_proposals(st_v)
    for p in props[:5]:
        st_v, rv = shop.toggle_vote(st_v, p["id"])
        check(rv.get("ok"), f"голос за {p['id']} принят")
    _st, rv6 = shop.toggle_vote(st_v, props[5]["id"])
    check(not rv6.get("ok") and rv6.get("error") == "limit", "лимит 5 голосов работает")
    st_v, rv_off = shop.toggle_vote(st_v, props[0]["id"])
    check(rv_off.get("voted") is False and len(st_v["my_votes"]) == 4,
          "повторный тап снимает голос")
    top = shop.top_proposals(st_v, 5)
    check(len(top) == 5, "топ-5 формируется")

    # Авторская подача.
    st_a = shop.load_state()
    _st, bad = shop.submit_pack(st_a, "x", "a")
    check(not bad.get("ok"), "короткое название пака отклонено")
    _st, ok_sub = shop.submit_pack(st_a, "Смоук-пак", "Автор", "описание")
    check(ok_sub.get("ok"), "валидный пак отправлен в Мастерскую")

    # ------------------------------------------------------------------ F
    section("F. ИИ-гид")
    guide._check_online = lambda *a, **k: False  # детерминированный офлайн
    for q in ["привет", "как дела?", "расскажи про Nocturne", "музыка",
              "", "😈😈😈", "а" * 3000]:
        try:
            res = guide.generate_reply(q, history=[], idx=0)
            check(isinstance(res, dict) and "text" in res,
                  f"офлайн-ответ на {q[:18]!r}… получен")
        except Exception as exc:
            check(False, f"гид упал на {q[:18]!r}…: {exc!r}")
    # Онлайн-ветка сломалась → обязан сработать фолбэк.
    guide._check_online = lambda *a, **k: True

    def _boom(*a, **k):
        raise RuntimeError("simulated API outage")
    guide._online_conversational_reply = _boom
    res = guide.generate_reply("привет", history=[], idx=1)
    check(res.get("online") is False and bool(res.get("text")),
          "исключение онлайн-поиска → офлайн-фолбэк с текстом")
    # Пустые ответы API не роняют поисковики.
    guide._http_json = lambda *a, **k: {}
    check(guide._search_wikidata("кот") == "", "пустой Wikidata → пустая строка")
    check(guide._weather_reply("погода в НьюКузнецке") == "", "пустой гео-ответ погоды → ''")

    # ------------------------------------------------------------------ G
    section("G. desktop-страницы")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication(sys.argv)
    from desktop.app import MainWindow
    win = MainWindow()
    win.resize(1500, 950)
    win.show()
    QTest.qWait(500)
    page_keys = list(win.pages.keys())
    check("shop" in page_keys and "queue" in page_keys,
          f"shop и queue зарегистрированы ({len(page_keys)} стр.)")
    for key in page_keys:
        try:
            win.select(key)
            QTest.qWait(60)
            cur = win.stack.currentWidget()
            check(cur is win.pages[key], f"desktop: страница «{key}» открывается")
        except Exception as exc:
            check(False, f"desktop: страница «{key}» упала: {exc!r}")
    # Двукратное переключение темы не должно падать.
    try:
        m1 = win.toggle_theme()
        QTest.qWait(120)
        m2 = win.toggle_theme()
        QTest.qWait(120)
        check(m1 != m2, f"тема переключается ({m1} ↔ {m2})")
    except Exception as exc:
        check(False, f"переключение темы упало: {exc!r}")
    win.close()

    # ------------------------------------------------------------------ H
    section("H. phone-вкладки и магазин")
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None
    phone = fui.NocturneApp(FakePage())
    st_prof = store.load_profile()
    for tid, _label, _mark in fui.TABS:
        try:
            phone.tab = tid
            if tid == "search":
                c = phone._tab_search(st_prof)
            elif tid == "history":
                c = phone._tab_history(st_prof)
            elif tid == "friends":
                c = phone._friends_hub_panel()
            elif tid == "profile":
                c = phone._tab_profile(st_prof, {})
            elif tid == "feed":
                c = phone._tab_feed(st_prof, {})
            elif tid == "services":
                c = phone._tab_services()
            else:
                c = phone._tab_sync()
            check(bool(c), f"phone: вкладка «{tid}» собирается")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            check(False, f"phone: вкладка «{tid}» упала: {exc!r}")

    # Shop overlay + все три вью.
    phone._open_shop()
    check(getattr(phone, "_shop_overlay", None) is not None, "phone: shop overlay открыт")
    for tab in ("store", "vote", "author"):
        phone.shop_tab = tab
        try:
            view = phone._shop_screen()
            check(view is not None, f"phone: shop-вкладка «{tab}» строится")
        except Exception as exc:
            check(False, f"phone shop «{tab}» упал: {exc!r}")
    phone._shop_obtain("shop_cozy_cats")
    check("shop_cozy_cats" in shop.owned_ids(shop.load_state()),
          "phone: покупка пака сохраняется")
    # Купленный пак — в мобильном стикер-пикере.
    ar._pack_cache = None
    tabs = phone._sticker_tabs()
    tab_ids = {tid for tid, _lbl in tabs}
    check("shop_neon_nights" in tab_ids and "shop_cozy_cats" in tab_ids,
          f"купленные shop-паки есть во вкладках пикера ({sorted(tab_ids)})")
    phone.sticker_picker_tab = "shop_neon_nights"
    phone._open_sticker_picker("feed")
    panel = phone._sticker_picker_panel()
    check(panel is not None, "phone: панель стикер-пикера с shop-паком строится")
    phone._close_shop()

    # ---------------------------------------------------------------- итог
    section("ИТОГ")
    print(f"Проверок провалено: {len(fails)}")
    for f in fails:
        print("  -", f)
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
