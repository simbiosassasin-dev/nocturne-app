#!/usr/bin/env python3
"""Сценарный автотест Этапа 7.

Умное заполнение под любую диагональ (ПК + Flet) и Имя/Фамилия вместо
заглушки «Избранное / Я»:

1. Чистые брейкпоинты core.layout (desktop 1920/1280/850, Flet 700).
2. Имя/Фамилия: store.profile_display_name, phone.profile_cards,
   карточка контакта FriendRow и список диалогов; «Избранное» остаётся
   только в шапке открытого чата личных заметок.
3. Desktop: реальный клик мышью по «+ Добавить» в карточке МУЗЫКА
   (регрессия сигнала clicked(bool) → files), ресайз 1920×1080 /
   1280×720 / 850×700 с перестроением колонок и проверкой отсутствия
   наложений; скриншоты.
4. Эмодзи-вкладка (131): EmojiCellButton с цветным эмодзи-шрифтом.
4b. Встроенный AdBlock: домены, перехватчик запросов, косметический скрипт
    и кнопка-переключатель 🛡 (по умолчанию включена, сохраняется в prefs).
5. Flet: импорт phone.ui, сборка карточек/NavigationBar и чистые
   функции Stage 6 (музыка, группы, посты).

Запуск:
  NOCTURNE_HOME=/tmp/opencode/nocturne_home7 QT_QPA_PLATFORM=wayland \\
    venv/bin/python -u tools/test_stage7.py
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
# Тест никогда не пишет в реальный профиль пользователя.
os.environ.setdefault("NOCTURNE_HOME", "/tmp/opencode/nocturne_home7")
os.environ["NOCTURNE_DISABLE_AUTO_UPDATE"] = "1"
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer, QUrl                 # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel         # noqa: E402

from core import layout, paths, store                       # noqa: E402
from desktop.app import MainWindow                          # noqa: E402
from desktop.profile_ui import FriendRow                    # noqa: E402
from desktop.sticker_ui import (EMOJI_TAB, EmojiCellButton,  # noqa: E402
                                emoji_font_family)

OUT = "/tmp/opencode"
FAKE_MP3_CLICK = os.path.join(OUT, "Qt Click - Button Test.mp3")
FAKE_MP3_PURE = os.path.join(OUT, "Stage Seven - Pure Track.mp3")

fails = []
shots = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def write_fake_mp3(path):
    with open(path, "wb") as f:
        f.write(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 512)


# ---------------------------------------------------------------------------
# 1. Чистые функции: брейкпоинты и имена
# ---------------------------------------------------------------------------

def run_pure_checks():
    print("\n=== core.layout: брейкпоинты ===")
    check(layout.desktop_mode(1920) == "wide", "1920 → wide (3 колонки)")
    check(layout.desktop_mode(1320) == "wide", "1320 → wide (порог включительно)")
    check(layout.desktop_mode(1319) == "compact", "1319 → compact")
    check(layout.desktop_mode(1280) == "compact", "1280 → compact")
    check(layout.desktop_mode(1000) == "compact", "1000 → compact (порог)")
    check(layout.desktop_mode(999) == "narrow", "999 → narrow")
    check(layout.desktop_mode(850) == "narrow", "850 → narrow (колонка в ленте)")
    check(layout.desktop_column_width("wide") == layout.WIDE_COL_WIDTH == 260,
          "wide: колонка 260 px (диапазон 250–280)")
    check(layout.desktop_column_width("compact") == layout.COMPACT_COL_WIDTH == 230,
          "compact: колонка 230 px (диапазон 220–240)")
    check(layout.desktop_column_width("narrow") == 0,
          "narrow: отдельной колонки нет (0)")
    check(layout.flet_mode(699) == "mobile", "Flet 699 → mobile (< 700)")
    check(layout.flet_mode(700) == "tablet", "Flet 700 → tablet (≥ 700)")
    check(layout.flet_mode(1280) == "tablet", "Flet 1280 → tablet")

    print("\n=== AdBlock: домены и перехватчик ===")
    from desktop import adblock
    for bad in (
        "https://an.yandex.ru/meta/123",
        "https://adfox.ru/getcode.php",
        "https://ads.adfox.ru/123/banners.js",
        "https://doubleclick.net/pagead/",
        "https://sub.doubleclick.net/ad",
        "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js",
        "https://mc.yandex.ru/watch/999",
        "https://top-fwz1.mail.ru/js/code.js",
    ):
        check(adblock.is_ad_url(bad), f"AdBlock блокирует {bad}")
    for good in (
        "https://vk.ru/feed",
        "https://vk.ru/im",
        "https://id.vk.ru/auth",
        "https://web.telegram.org/k/",
        "https://discord.com/channels/@me",
        "https://yandex.ru/",
        "https://ya.ru/",
        "https://music.yandex.ru/",
    ):
        check(not adblock.is_ad_url(good), f"AdBlock НЕ трогает {good}")

    from PySide6.QtCore import QUrl

    class FakeReqInfo:
        def __init__(self, url):
            self._url = url
            self.blocked = None

        def requestUrl(self):
            return QUrl(self._url)

        def block(self, flag):
            self.blocked = bool(flag)

    ic = adblock.adblock_interceptor_class()()
    info_ad = FakeReqInfo("https://an.yandex.ru/ad")
    ic.interceptRequest(info_ad)
    check(info_ad.blocked is True, "перехватчик вызывает info.block(True) для рекламы")
    info_ok = FakeReqInfo("https://vk.ru/feed")
    ic.interceptRequest(info_ok)
    check(info_ok.blocked is None, "перехватчик не блокирует основной контент vk.ru")

    scr = adblock.build_adblock_script()
    src = scr.sourceCode()
    check(scr.name() == adblock.ADBLOCK_SCRIPT_NAME and bool(src),
          "косметический QWebEngineScript собран с именем")
    check("ads_left" in src and "ads_ads_box" in src and "data-ad-view" in src,
          "косметический скрипт содержит селекторы VK (#ads_left, .ads_ads_box, [data-ad-view])")
    check("РЕКЛАМА" in src, "косметический скрипт скрывает блоки с пометкой РЕКЛАМА")

    print("\n=== store.profile_display_name ===")
    check(store.profile_display_name(
        {"first_name": "Иван", "last_name": "Петров"}) == "Иван Петров",
        "Имя + Фамилия → полное имя")
    check(store.profile_display_name(
        {"first_name": "Иван", "last_name": ""}) == "Иван",
        "только Имя → Имя")
    check(store.profile_display_name(
        {"first_name": "", "last_name": "Петров"}) == "Петров",
        "только Фамилия → Фамилия")
    check(store.profile_display_name({"nick": "Neo"}) == "Neo",
          "без Имени/Фамилии → ник")
    check(store.profile_display_name({"nick": "Избранное"}) == "Мой профиль",
          "legacy-ник «Избранное» не показываем → «Мой профиль»")
    check(store.profile_display_name({}) == "Мой профиль",
          "пустой профиль → «Мой профиль»")

    print("\n=== phone.profile_cards: имена и CRUD Stage 6 ===")
    from phone import profile_cards as pc
    pr = {"first_name": "Анна", "last_name": "Соколова", "nick": "A"}
    check(pc.friend_name("me", pr) == "Анна Соколова",
          "Flet карточка «me» → Имя Фамилия")
    check(pc.friend_note("me", pr) == "Личные заметки",
          "Flet подпись «me» → Личные заметки")
    check(pc.friend_name("guide", pr) == "Hollow Guide",
          "Flet карточка guide → Hollow Guide")
    check(pc.friend_note("guide", pr) == "В игре: Hollow Smile",
          "Flet подпись guide → статус")

    paths.ensure_dirs()
    first, last = pc.save_name("Чистый", "Тест")
    check((first, last) == ("Чистый", "Тест"), "save_name сохраняет Имя/Фамилию")
    check(pc.display_name() == "Чистый Тест", "display_name читает сохранённое")

    write_fake_mp3(FAKE_MP3_PURE)
    added = pc.add_music_files([FAKE_MP3_PURE])
    check(len(added) == 1, f"add_music_files добавляет трек ({len(added)})")
    tracks = pc.music_tracks()
    check(len(tracks) >= 1, "music_tracks возвращает треки профиля")
    prev = pc.music_preview(limit=3)
    check(bool(prev) and prev[0]["alive"] is True,
          "music_preview: трек живой (файл скопирован)")

    gid = pc.create_group("Чистая группа", "Описание для теста")
    check(bool(gid), "create_group возвращает id")
    post = pc.publish_post(gid, "Чистая запись блога", author="Чистый Тест")
    check(post is not None and post.get("author") == "Чистый Тест",
          "publish_post: запись с автором")
    check(len(pc.group_posts(gid)) == 1, "group_posts: одна запись")
    check(pc.delete_post(gid, post["id"]) is True, "delete_post удаляет запись")
    check(len(pc.group_posts(gid)) == 0, "после удаления записей нет")
    return pc


# ---------------------------------------------------------------------------
# 2. Flet: импорт и сборка контролов без реального Page
# ---------------------------------------------------------------------------

def run_flet_checks():
    print("\n=== Flet (phone/ui.py): структура и сборка ===")
    try:
        from phone import ui as fui
        from core import themes
    except Exception as exc:  # noqa: BLE001
        check(False, f"импорт phone.ui с flet: {exc!r}")
        return
    check(hasattr(fui, "NocturneApp"), "NocturneApp импортируется")
    check(len(fui.TABS) >= 6 and all(t[0] in fui.TAB_ICONS for t in fui.TABS),
          f"иконки NavigationBar заданы для всех {len(fui.TABS)} вкладок "
          "(друзья вынесены отдельной вкладкой, плеер/настройки — в Профиль)")
    check(fui.PROFILE_SIDE_WIDTH >= 280,
          f"ширина боковой колонки Flet {fui.PROFILE_SIDE_WIDTH} ≥ 280")
    check(hasattr(fui.NocturneApp, "_on_resize"), "есть обработчик page resize")
    check(hasattr(fui.NocturneApp, "_apply_layout"), "есть переключение раскладки")

    app = fui.NocturneApp.__new__(fui.NocturneApp)
    app._palette = themes.theme("cathedral")
    app.layout_mode = "mobile"
    app._expanded_card = None
    app.group_form_open = False
    app.group_view = None
    app.group_name_draft = ""
    app.group_desc_draft = ""
    app.post_draft = ""
    app._post_image = None
    app._post_track = None
    app.track_picker_open = False
    app._editing_post = None
    app.first_name = ""
    app.last_name = ""
    app.profile_rune = "☥"
    app._st = {}
    for mode in ("mobile", "tablet"):
        app.layout_mode = mode
        for meth in ("_card_friends", "_card_music", "_card_groups"):
            try:
                wgt = getattr(app, meth)()
                check(wgt is not None, f"Flet {mode}: {meth} собирается")
            except Exception as exc:  # noqa: BLE001
                check(False, f"Flet {mode}: {meth} упал: {exc!r}")
    try:
        nav = app._build_nav_bar()
        check(len(nav.destinations) == len(fui.TABS),
              f"NavigationBar содержит {len(fui.TABS)} назначений")
        mini = app._mini_row({"state": "playing", "title": "Трек",
                              "artist": "Исполнитель"})
        check(mini is not None, "мини-плеер собирается")
    except Exception as exc:  # noqa: BLE001
        check(False, f"NavigationBar/мини-плеер: {exc!r}")


# ---------------------------------------------------------------------------
# 3. Desktop-сценарий
# ---------------------------------------------------------------------------

def main():
    global w, pc_mod, adblock_mod
    # QApplication создаётся ДО любых объектов Qt (QPixmap в проверке шрифта,
    # QWebEngineScript, QWebEngineUrlRequestInterceptor): иначе QtWebEngine
    # инициализирует C++-состояние до event loop и процесс тихо завершается.
    app = QApplication(sys.argv)
    pc_mod = run_pure_checks()
    from desktop import adblock as adblock_mod
    run_flet_checks()

    w = MainWindow()
    w.show()
    write_fake_mp3(FAKE_MP3_CLICK)

    def shot(name):
        QApplication.processEvents()
        path = os.path.join(OUT, name)
        w.grab().save(path)
        shots.append(path)
        print("  shot:", path)

    # --- старт: широкое окно, профиль ---
    def s_start():
        w.resize(1600, 900)
        w.select("profile")
        QTimer.singleShot(700, s_name)

    def s_name():
        p = w.pages["profile"]
        # Имя/Фамилия через публичный API страницы (как диалог, но без модалки)
        p.set_name("Анна", "Соколова")
        QApplication.processEvents()
        check(p.header_title.text() == "Анна Соколова",
              f"крупный заголовок профиля = Имя Фамилия ({p.header_title.text()!r})")
        check("Избранное" not in p.header_title.text(),
              "в крупном заголовке больше нет «Избранное»")

        rows = p.findChildren(FriendRow)
        me_rows = [r for r in rows if r._fid == "me"]
        check(len(me_rows) == 1, f"ровно одна карточка «me» ({len(me_rows)})")
        if me_rows:
            r = me_rows[0]
            check(r.name_lbl.text() == "Анна Соколова",
                  f"карточка контакта: Имя Фамилия ({r.name_lbl.text()!r})")
            check(r.note_lbl.text() == "Личные заметки",
                  f"карточка контакта: подпись ({r.note_lbl.text()!r})")
        guide = [r for r in rows if r._fid == "guide"]
        check(bool(guide) and guide[0].name_lbl.text() == "Hollow Guide",
              "остальные контакты сохраняют имена")

        # --- реальный клик мышью по «+ Добавить» в МУЗЫКА ---
        import desktop.profile_ui as pui
        calls = []

        class FakeFileDialog:
            @staticmethod
            def getOpenFileNames(parent, title, directory, filt=""):
                calls.append(title)
                return ([FAKE_MP3_CLICK], filt)

            @staticmethod
            def getOpenFileName(*a, **k):
                return ("", "")

        orig_fd = pui.QFileDialog
        pui.QFileDialog = FakeFileDialog
        before = p.music_list.count()
        try:
            check(p.btn_music_add.isVisible(),
                  "кнопка «+ Добавить» видна в правой колонке")
            check(p.btn_music_add.width() > 40 and p.btn_music_add.height() > 20,
                  "кнопка имеет ненулевую геометрию")
            QTest.mouseClick(p.btn_music_add, Qt.LeftButton)
            QApplication.processEvents()
        finally:
            pui.QFileDialog = orig_fd
        check(len(calls) == 1,
              f"реальный клик по «+ Добавить» открывает диалог ({len(calls)} вызов)")
        after = p.music_list.count()
        check(after == before + 1,
              f"после клика трек добавлен в список ({before} → {after})")
        music = p.profile.get("music") or []
        check(any("Button Test" in str(t.get("title")) for t in music),
              "добавленный кликом трек записан в профиль")
        shot("stage7_profile_header.png")
        QTimer.singleShot(350, s_chat)

    # --- чат: «Избранное» только в шапке диалога с собой ---
    def s_chat():
        w._open_chat("me")
        QTimer.singleShot(500, s_chat_check)

    def s_chat_check():
        chat = w.pages["chat"]
        check(chat.thread_title.text() == "Избранное",
              f"шапка чата с собой = «Избранное» ({chat.thread_title.text()!r})")
        me_item = None
        for i in range(chat.dialogs.count()):
            it = chat.dialogs.item(i)
            if it.data(Qt.UserRole) == "me":
                me_item = it
        check(me_item is not None, "диалог с собой есть в списке")
        if me_item is not None:
            check("Анна Соколова" in me_item.text(),
                  f"в списке диалогов — Имя Фамилия ({me_item.text()!r})")
            check("Избранное / Я" not in me_item.text(),
                  "в списке диалогов нет старой заглушки «Избранное / Я»")
        shot("stage7_chat_favorites.png")
        # --- эмодзи-поповер ---
        chat.show_popover()
        QTimer.singleShot(650, s_emoji)

    def s_emoji():
        chat = w.pages["chat"]
        pop = chat.popover
        check(pop.isVisible(), "поповер стикеров открыт")
        pop.grid.show_pack(EMOJI_TAB)
        QApplication.processEvents()
        QTimer.singleShot(500, s_emoji_check)

    def s_emoji_check():
        chat = w.pages["chat"]
        pop = chat.popover
        btns = pop.findChildren(EmojiCellButton)
        check(len(btns) == 131, f"вкладка Эмодзи содержит 131 кнопку ({len(btns)})")
        if btns:
            b0 = btns[0]
            check(bool(b0.text().strip()), "у эмодзи-кнопки есть символ")
            check(b0.font().pixelSize() >= 18 or b0.font().pointSize() >= 12,
                  "крупный кегль эмодзи (≈20 px)")
            check(emoji_font_family() in ("Twemoji", "Noto Color Emoji",
                                          "Segoe UI Emoji", "Apple Color Emoji",
                                          "Noto Emoji"),
                  f"выбран рабочий эмодзи-шрифт ({emoji_font_family()})")
        pop.grab().save(os.path.join(OUT, "stage7_emoji_grid.png"))
        shots.append(os.path.join(OUT, "stage7_emoji_grid.png"))
        shot("stage7_emoji_popover.png")
        chat.hide_popover()

        # --- AdBlock в мини-браузере сервисов ---
        check(w.services.adblock_enabled is True,
              "AdBlock по умолчанию включён")
        w.services.open_service("vk")
        QTimer.singleShot(1800, s_adblock_ui)

    def s_adblock_ui():
        b = w.services._browser
        check(b is not None, "панель браузера сервисов создана")
        if b is None:
            w.select("profile")
            QTimer.singleShot(300, s_wide)
            return
        prof = w.services._profile
        names = [s.name() for s in prof.scripts().toList()]
        check(adblock_mod.ADBLOCK_SCRIPT_NAME in names,
              "косметический скрипт AdBlock добавлен в QWebEngineProfile")
        check(b.btn_adblock.isChecked(),
              "кнопка 🛡 в шапке браузера включена по умолчанию")
        check(w.services.btn_adblock_side is not None
              and w.services.btn_adblock_side.isChecked(),
              "кнопка 🛡 в шапке боковой панели «СЕРВИСЫ» включена")

        # реальный клик по 🛡 — выключает AdBlock
        QTest.mouseClick(b.btn_adblock, Qt.LeftButton)
        QApplication.processEvents()
        check(w.services.adblock_enabled is False,
              "клик по 🛡 выключает AdBlock")
        check(not b.btn_adblock.isChecked()
              and not w.services.btn_adblock_side.isChecked(),
              "обе кнопки 🛡 синхронно показывают выключенное состояние")
        names_off = [s.name() for s in prof.scripts().toList()]
        check(adblock_mod.ADBLOCK_SCRIPT_NAME not in names_off,
              "при выключении скрипт удаляется из профиля")
        check(store.load_prefs().get("adblock") is False,
              "выключенное состояние AdBlock сохранено в prefs.json")

        # реальный клик по боковой кнопке 🛡 — включает обратно
        QTest.mouseClick(w.services.btn_adblock_side, Qt.LeftButton)
        QApplication.processEvents()
        check(w.services.adblock_enabled is True and b.btn_adblock.isChecked(),
              "клик по боковой 🛡 снова включает AdBlock")
        names_on = [s.name() for s in prof.scripts().toList()]
        check(adblock_mod.ADBLOCK_SCRIPT_NAME in names_on,
              "скрипт снова добавлен в профиль")

        # проверяем, что косметический JS реально скрывает рекламу в Chromium
        import json as _json
        from PySide6.QtWebEngineCore import QWebEnginePage
        test_page = QWebEnginePage(prof)
        html = (
            "<html><head></head><body>"
            "<div id='ads_left'>left ad</div>"
            "<div class='ads_ads_box'>box ad</div>"
            "<div data-ad-view='1'>data ad</div>"
            "<div class='post' id='promo'><span>РЕКЛАМА</span><p>текст</p></div>"
            "<div class='post' id='normal_post'>обычный пост</div>"
            "</body></html>"
        )
        probe_js = (
            adblock_mod.ADBLOCK_JS.replace("\n", " ") +
            "JSON.stringify(['ads_left','promo'].map(function(id){"
            "var e=document.getElementById(id);return e?getComputedStyle(e).display:'';})"
            ".concat([getComputedStyle(document.querySelector('.ads_ads_box')).display,"
            "getComputedStyle(document.querySelector('[data-ad-view]')).display,"
            "getComputedStyle(document.getElementById('normal_post')).display,"
            "!!document.getElementById('" + adblock_mod.STYLE_ID + "')]));"
        )
        state = {"done": False}

        def finish_adblock():
            shot("stage7_adblock_button.png")
            QTest.mouseClick(b.btn_close, Qt.LeftButton)
            QTimer.singleShot(350, s_after_adblock)

        def js_done(res):
            if state["done"]:
                return
            state["done"] = True
            test_page.deleteLater()
            try:
                disp = _json.loads(res or "[]")
            except Exception:
                disp = []
            print("   AdBlock DOM probe displays:", disp)
            # порядок: ads_left, promo(«РЕКЛАМА»), ads_ads_box, data-ad-view,
            #          normal_post (контроль), наличие <style>
            check(len(disp) == 6 and all(d == "none" for d in disp[:4])
                  and disp[4] != "none" and disp[5] is True,
                  "Chromium скрывает #ads_left, .ads_ads_box, [data-ad-view], «РЕКЛАМА» "
                  "и не трогает обычный пост")
            finish_adblock()

        def on_test_loaded(_ok):
            test_page.runJavaScript(probe_js, js_done)

        test_page.loadFinished.connect(on_test_loaded)
        QTimer.singleShot(3000, lambda: _adblock_fallback(state, finish_adblock))
        test_page.setHtml(html, QUrl("https://vk.ru/"))

    def _adblock_fallback(state, finish):
        """Страховка, если setHtml в отдельной странице не вернул loadFinished."""
        if not state["done"]:
            check(False, "Chromium не вернул результат косметического JS AdBlock")
            state["done"] = True
            finish()

    def s_after_adblock():
        check(not w.services._browser.isVisible(),
              "панель сервисов закрыта после проверки AdBlock")
        w.select("profile")
        QTimer.singleShot(500, s_wide)

    # --- ресайз с ожиданием configure от Wayland-композитора ---
    def do_resize(width, height, on_done, expected_bp):
        state = {"n": 0}

        def tick():
            state["n"] += 1
            # повторяем запрос, пока композитор не подтвердит размер
            if abs(w.width() - width) > 2:
                w.resize(width, height)
            p = w.pages["profile"]
            ready = (abs(w.width() - width) <= 2 and p._bp_mode == expected_bp)
            if ready and state["n"] >= 3:
                QTimer.singleShot(150, on_done)
                return
            if state["n"] < 30:              # до ~5 с на медленный Wayland
                QTimer.singleShot(160, tick)
            else:
                print(f"   WARN resize timeout: w.width={w.width()} "
                      f"bp={p._bp_mode} expected={expected_bp}")
                on_done()

        tick()

    # --- ресайз: 1920 ---
    def s_wide():
        do_resize(1920, 1080, s_wide_check, "wide")

    def s_wide_check():
        p = w.pages["profile"]
        check(p._bp_mode == "wide", f"1920: режим wide ({p._bp_mode})")
        check(p.right_col.isVisible(), "wide: правая колонка видна")
        check(abs(p.right_col.width() - layout.WIDE_COL_WIDTH) <= 1,
              f"wide: ширина колонки {p.right_col.width()} ≈ 260")
        check(p.feed.indexOf(p._friends_card) == -1,
              "wide: карточки живут в правой колонке, не в ленте")
        rc = p.right_col.geometry()
        fs = p.feed_scroll.geometry()
        check(not rc.intersects(fs),
              "wide: правая колонка и лента не пересекаются")
        check(w.minimumWidth() <= 850,
              f"минимальная ширина окна {w.minimumWidth()} ≤ 850 (узкие экраны)")
        shot("stage7_desktop_1920.png")
        do_resize(1280, 720, s_mid_check, "compact")

    # --- ресайз: 1280 ---
    def s_mid_check():
        p = w.pages["profile"]
        check(p._bp_mode == "compact", f"1280: режим compact ({p._bp_mode})")
        check(p.right_col.isVisible(), "compact: правая колонка видна")
        check(abs(p.right_col.width() - layout.COMPACT_COL_WIDTH) <= 1,
              f"compact: ширина колонки {p.right_col.width()} ≈ 230")
        check(p.feed.indexOf(p._friends_card) == -1,
              "compact: карточки в колонке")
        rc = p.right_col.geometry()
        fs = p.feed_scroll.geometry()
        check(not rc.intersects(fs),
              "compact: колонка и лента не пересекаются")
        shot("stage7_desktop_1280.png")
        do_resize(850, 700, s_narrow_check, "narrow")

    # --- ресайз: 850 (колонка перетекает в ленту) ---
    def s_narrow_check():
        p = w.pages["profile"]
        check(p._bp_mode == "narrow",
              f"850: режим narrow ({p._bp_mode}, ширина окна {w.width()})")
        check(p.right_col.isHidden(), "narrow: отдельная правая колонка скрыта")
        for c in p._col_cards:
            check(p.feed.indexOf(c) >= 0,
                  f"narrow: карточка «{c.objectName() or c.__class__.__name__}» "
                  f"переехала в ленту")
            check(c.isVisible(), "narrow: карточка в ленте видима")
        # центр не сжат в узкую полосу
        check(p.feed_scroll.width() >= 320,
              f"narrow: лента сохраняет ширину {p.feed_scroll.width()} ≥ 320")
        # карточки не пересекаются друг с другом и не выходят за вьюпорт
        host = p.feed_host
        rects = [c.geometry() for c in p._col_cards]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                inter = rects[i].intersected(rects[j])
                check(inter.width() <= 1 or inter.height() <= 1,
                      f"narrow: карточки {i}/{j} не накладываются")
        vp_w = p.feed_scroll.viewport().width()
        for c in p._col_cards:
            check(c.width() <= vp_w + 4,
                  f"narrow: карточка {c.width()}px не шире вьюпорта {vp_w}px")
        # скрытие колонки при ВК по-прежнему работает на narrow
        p.set_friends_visible(False)
        QApplication.processEvents()
        check(all(not c.isVisible() for c in p._col_cards),
              "narrow: панель ВК скрывает карточки в ленте")
        p.set_friends_visible(True)
        QApplication.processEvents()
        check(all(c.isVisible() for c in p._col_cards),
              "narrow: карточки возвращаются после закрытия ВК")
        shot("stage7_desktop_850.png")
        QTimer.singleShot(300, s_done)

    def s_done():
        print("\nSCREENSHOTS:", shots)
        if fails:
            print(f"\nПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
            for f in fails:
                print("  -", f)
        else:
            print("\nВСЕ ПРОВЕРКИ ЭТАПА 7 ПРОЙДЕНЫ")
        app.quit()

    QTimer.singleShot(1300, s_start)
    app.exec()
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
