#!/usr/bin/env python3
"""Автотест Этапа 10 — полный мобильный паритет и готовность APK.

Покрывает:

1. Адаптивные брейкпоинты Android: 360×800 (compact), 390/412×915
   (standard), 800×600 (tablet/альбом), метрики отступов и перестройку
   Flet-разметки; SafeArea и прокрутку (экранная клавиатура).
2. Тёмную/светлую тему Flet с пергаментной палитрой из core/themes.py
   (общий канон с desktop/themes.py) и сохранением theme_mode в prefs.json.
3. Все 9 вкладок Flet, включая новую «Сервисы» (VK / Telegram / YouTube
   в компактном формате без горизонтального скролла), а также Имя/Фамилию,
   Мою Музыку, Группы-блоги и Ленту круга.
4. Мобильный пикер стикеров Hollow Smile + эмодзи для постов/историй.
5. Полноэкранный просмотрщик историй: зоны тапов слева/справа,
   прогресс-бар сверху, быстрые реакции-стикеры и ответ.
6. Целостность APK-сборки: .github/workflows/build-apk.yml, phone/main.py,
   phone/requirements.txt, копирование core/ в phone/core, отсутствие
   PySide6/desktop-зависимостей и реальный импорт собранной структуры.

Запуск (из корня репозитория):
  QT_QPA_PLATFORM=wayland NOCTURNE_HOME=/tmp/opencode/nocturne_home10 \\
    python -u tools/test_stage10.py
"""
import compileall
import json
import os
import shutil
import subprocess
import sys
import time

TEST_HOME = "/tmp/opencode/nocturne_home10"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "wayland")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft                                      # noqa: E402

from core import feed, layout as layout_mod, paths, store, themes  # noqa: E402
from phone import profile_cards, ui as fui             # noqa: E402

OUT = "/tmp/opencode"
fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def walk(c):
    if isinstance(c, (list, tuple)):
        for item in c:
            yield from walk(item)
        return
    stack = [c]
    seen = set()
    while stack:
        x = stack.pop()
        if x is None or id(x) in seen:
            continue
        seen.add(id(x))
        yield x
        content = getattr(x, "content", None)
        if content is not None:
            stack.append(content)
        for attr in ("controls", "actions", "destinations"):
            v = getattr(x, attr, None)
            if isinstance(v, (list, tuple)):
                stack.extend(v)


def all_text(c):
    return " ".join(str(x.value) for x in walk(c)
                    if isinstance(x, ft.Text) and x.value)


# ===========================================================================
# 1. Адаптивные брейкпоинты и метрики
# ===========================================================================

def run_layout_checks():
    print("\n=== 1. Мобильная адаптивность: 360 / 390–412 / ≥700 ===")
    # 360×800 — узкие Android
    check(layout_mod.phone_width_class(360) == "compact", "360 dp → compact")
    check(layout_mod.flet_mode(360) == "mobile", "360 dp → mobile-навигация")
    m360 = layout_mod.phone_metrics(360)
    check(m360["gutter"] <= 8 and m360["card_pad"] <= 11,
          f"compact: ужаты отступы (gutter={m360['gutter']}, pad={m360['card_pad']})")
    check(m360["story_ring"] <= 52, "compact: кольца историй уменьшены")

    # 390×844 и 412×915 — стандартные смартфоны
    for w in (390, 412):
        check(layout_mod.phone_width_class(w) == "standard", f"{w} dp → standard")
        check(layout_mod.flet_mode(w) == "mobile", f"{w} dp → mobile")
        mw = layout_mod.phone_metrics(w)
        check(mw["gutter"] == 12 and mw["columns"] == 1,
              f"{w}: стандартные отступы и одна колонка")

    # 800×600 — планшет / альбомный режим
    check(layout_mod.phone_width_class(800) == "tablet", "800 dp → tablet")
    check(layout_mod.flet_mode(800) == "tablet", "800 dp → tablet-раскладка")
    m800 = layout_mod.phone_metrics(800)
    check(m800["columns"] == 2 and m800["feed_columns"] == 2,
          "tablet: две колонки ленты/сервисов")
    check(layout_mod.phone_width_class(700) == "tablet", "порог 700 dp включительно")


# ===========================================================================
# 2. Целостность APK-сборки
# ===========================================================================

def run_apk_checks():
    print("\n=== 2. APK: workflow, main.py, requirements, структура пакета ===")
    wf_path = os.path.join(ROOT, ".github", "workflows", "build-apk.yml")
    check(os.path.isfile(wf_path), ".github/workflows/build-apk.yml существует")
    wf = open(wf_path, encoding="utf-8").read() if os.path.isfile(wf_path) else ""
    check("cp -r core phone/core" in wf, "workflow копирует core/ в phone/core")
    check("flet build apk" in wf, "workflow собирает APK через flet build apk")
    check("phone/requirements.txt" in wf, "workflow ставит phone/requirements.txt")

    main_py = os.path.join(ROOT, "phone", "main.py")
    req = os.path.join(ROOT, "phone", "requirements.txt")
    check(os.path.isfile(main_py), "phone/main.py на месте")
    check(os.path.isfile(req), "phone/requirements.txt на месте")
    req_txt = open(req, encoding="utf-8").read()
    check("flet" in req_txt.lower(), "requirements содержит flet")
    main_txt = open(main_py, encoding="utf-8").read()
    check("NocturneApp" in main_txt and "FLET_APP_STORAGE_DATA" in main_txt,
          "main.py создаёт NocturneApp и учитывает Android-хранилище")

    # --- симуляция шага workflow: rm -rf phone/core; cp -r core phone/core ---
    bundle = os.path.join(OUT, "s10_apk_bundle")
    phone_dst = os.path.join(bundle, "phone")
    shutil.rmtree(bundle, ignore_errors=True)
    os.makedirs(phone_dst, exist_ok=True)

    def ignore_pycache(dir_, names):
        return {n for n in names if n == "__pycache__" or n.endswith(".pyc") or n == ".flet"}

    shutil.copytree(os.path.join(ROOT, "phone"), phone_dst,
                    dirs_exist_ok=True, ignore=ignore_pycache)
    shutil.copytree(os.path.join(ROOT, "core"), os.path.join(phone_dst, "core"),
                    dirs_exist_ok=True, ignore=ignore_pycache)

    required_core = ("layout.py", "feed.py", "store.py", "sync.py", "themes.py",
                     "paths.py", "player.py", "assets_registry.py", "emoji.py")
    for mod in required_core:
        check(os.path.isfile(os.path.join(phone_dst, "core", mod)),
              f"core/{mod} попадает в пакет")

    # никаких PySide6 / desktop-зависимостей в мобильном пакете
    bad = []
    py_files = []
    for base, _dirs, files in os.walk(phone_dst):
        for fn in files:
            if fn.endswith(".py"):
                fp = os.path.join(base, fn)
                py_files.append(fp)
                txt = open(fp, encoding="utf-8", errors="ignore").read()
                if "PySide6" in txt or "from desktop" in txt or "import desktop" in txt:
                    bad.append(os.path.relpath(fp, phone_dst))
    check(not bad, f"мобильный пакет не зависит от PySide6/desktop ({bad[:3]})")
    check(len(py_files) >= 15, f"в пакете скопировано {len(py_files)} .py файлов")

    # компиляция всей структуры пакета
    ok_compile = compileall.compile_dir(phone_dst, quiet=1, maxlevels=12)
    check(ok_compile, "вся структура phone/ + core/ компилируется")

    # реальный импорт собранной структуры в свежем процессе (как на Android)
    apk_home = os.path.join(OUT, "s10_apk_home")
    shutil.rmtree(apk_home, ignore_errors=True)
    os.makedirs(apk_home, exist_ok=True)
    env = dict(os.environ)
    env["NOCTURNE_HOME"] = apk_home
    env["PYTHONIOENCODING"] = "utf-8"
    code = ("import ui; from core import feed, layout, themes; "
            "print('BUNDLE_IMPORT_OK', len(ui.TABS), hasattr(ui, 'NocturneApp'), "
            "themes.active_mode())")
    proc = subprocess.run([sys.executable, "-c", code], cwd=phone_dst,
                          env=env, capture_output=True, text=True, timeout=120)
    check(proc.returncode == 0 and "BUNDLE_IMPORT_OK" in proc.stdout,
          f"собранный пакет импортируется без PySide6 "
          f"(rc={proc.returncode}, {proc.stdout.strip()[-120:]} {proc.stderr.strip()[-200:]})")


# ===========================================================================
# 3. Полное Flet-приложение на FakePage
# ===========================================================================

class FakePage:
    """Минимальный стенд Flet Page: контролы строятся как в реальном приложении."""

    def __init__(self, width=390, height=844):
        self.width = width
        self.height = height
        self.title = ""
        self.padding = 0
        self.spacing = 0
        self.bgcolor = ""
        self.theme_mode = None
        self.theme = None
        self.overlay = []
        self.services = []
        self.on_resize = None
        self.on_resized = None
        self.dialogs = []
        self.added = []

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
        import threading
        threading.Thread(target=fn, daemon=True).start()

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        pass


def _make_app(width=390):
    page = FakePage(width=width)
    app = fui.NocturneApp(page)
    return app, page


def run_app_checks():
    print("\n=== 3. Flet: темы, все вкладки, сервисы, стикеры, истории ===")
    app, page = _make_app(390)
    st = player_status()
    q = player_queue()

    # --- SafeArea / прокрутка / клавиатура ---
    check(isinstance(app.root, ft.SafeArea), "корень приложения — SafeArea (вырезы Android)")
    check(app.body.scroll == ft.ScrollMode.AUTO,
          "тело вкладок прокручивается (поля ввода видны над клавиатурой)")

    # --- тема по умолчанию тёмная ---
    check(themes.active_mode() == "dark" and app._theme_mode == "dark",
          "по умолчанию активна тёмная тема")
    check(app.theme_mode_btn is not None, "кнопка переключения темы в шапке")
    check("☀️" in str(app.theme_mode_btn.content.value), "в тёмной теме кнопка показывает ☀️")

    # --- все 9 вкладок собираются ---
    built = {}
    for tid, _label, _mark in fui.TABS:
        app.tab = tid
        try:
            if tid == "player":
                c = app._tab_player(st, q)
            elif tid == "search":
                c = app._tab_search(st)
            elif tid == "history":
                c = app._tab_history(st)
            elif tid == "prefs":
                c = app._tab_prefs()
            elif tid == "playlists":
                app.profile_section = "playlists"
                c = app._tab_profile(st, q)
            elif tid == "profile":
                app.profile_section = "profile"
                c = app._tab_profile(st, q)
            elif tid == "feed":
                c = app._tab_feed(st, q)
            elif tid == "services":
                c = app._tab_services()
            else:
                c = app._tab_sync()
            built[tid] = c
            check(bool(c), f"вкладка «{tid}» собирается ({len(c) if isinstance(c, list) else 1} блок)")
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, f"вкладка «{tid}» упала: {exc!r}")
    # Навигация: Плеер переехал в Профиль; друзья вынесены отдельной вкладкой.
    # Актуальный нижний бар — 6 вкладок; для каждой задана иконка (в TAB_ICONS
    # остаются и иконки скрытых маршрутов, поэтому сравниваем покрытие).
    check(len(fui.TABS) == 6, f"в нижнем меню 6 вкладок ({len(fui.TABS)})")
    check(all(t[0] in fui.TAB_ICONS for t in fui.TABS),
          "для каждой вкладки задана иконка")
    check(not any(t[0] == "player" for t in fui.TABS), "пункта player нет в нижнем меню")

    # --- сервисы ---
    svc = built["services"]
    svc_text = all_text(svc)
    for name in ("ВКонтакте", "Telegram", "YouTube"):
        check(name in svc_text, f"в сервисах есть {name}")
    urls = []
    for x in walk(svc):
        u = getattr(x, "url", None)
        if u:
            urls.append(u)
    check(any("vk.com" in u for u in urls), "карточка VK ведёт на vk.com")
    check(any("telegram" in u for u in urls), "карточка Telegram ведёт на telegram")
    check(any("youtube" in u for u in urls), "карточка YouTube ведёт на youtube")
    check(len(urls) >= 4, f"не менее 4 сервисных ссылок ({len(urls)})")

    # --- переключение на светлую тему ---
    mode = app.toggle_theme()
    check(mode == "light", "toggle_theme переключает в light")
    check(themes.active_mode() == "light", "core.themes.active_mode() = light")
    check(store.load_prefs().get("theme_mode") == "light",
          "theme_mode=light сохранён в prefs.json")
    check(app._colors()["ink"].upper() == themes.LIGHT_NEUTRAL["ink"].upper(),
          "Flet-палитра стала пергаментной")
    check("🌙" in str(app.theme_mode_btn.content.value), "в светлой теме кнопка показывает 🌙")
    app.redraw()
    # все вкладки должны собираться и в светлой теме (ключи палитры полные)
    for tid in ("player", "search", "prefs", "profile", "feed", "services", "sync"):
        app.tab = tid
        try:
            if tid == "player":
                app._tab_player(st, q)
            elif tid == "search":
                app._tab_search(st)
            elif tid == "prefs":
                app._tab_prefs()
            elif tid == "profile":
                app.profile_section = "profile"
                app._tab_profile(st, q)
            elif tid == "feed":
                app._tab_feed(st, q)
            elif tid == "services":
                app._tab_services()
            else:
                app._tab_sync()
            check(True, f"светлая тема: вкладка «{tid}» без ошибок")
        except Exception as exc:  # noqa: BLE001
            check(False, f"светлая тема: вкладка «{tid}» упала: {exc!r}")
    # карточка темы в настройках
    prefs_txt = all_text(app._tab_prefs())
    check("Оформление" in prefs_txt and "Тёмная" in prefs_txt,
          "во вкладке «Вкусы» есть карточка переключения темы")
    app.set_theme_mode("dark")
    check(store.load_prefs().get("theme_mode") == "dark", "возврат в dark сохраняется")
    app.redraw()

    # --- адаптив: применение compact-метрик к реальным отступам ---
    app.layout_mode = "mobile"
    app._phone_metrics = layout_mod.phone_metrics(360)
    app._apply_layout()
    check(int(app.body_box.padding.left) == 8, "на 360 dp боковой отступ тела = 8 dp")
    check(app.nav_bar.label_behavior == ft.NavigationBarLabelBehavior.ONLY_SHOW_SELECTED,
          "подписи нижней навигации показываются только у выбранной вкладки")
    app._phone_metrics = layout_mod.phone_metrics(412)
    app._apply_layout()
    check(int(app.body_box.padding.left) == 12, "на 412 dp отступ = 12 dp")

    # --- Имя/Фамилия ---
    profile_cards.save_name("Анна", "Соколова")
    check("Анна" in profile_cards.display_name() and "Соколова" in profile_cards.display_name(),
          f"Имя/Фамилия сохраняются ({profile_cards.display_name()!r})")
    friends = app._card_friends()
    check("Анна" in all_text(friends), "карточка Друзей показывает Имя/Фамилию")

    # --- Моя музыка ---
    mp3 = os.path.join(OUT, "stage10_fake_track.mp3")
    with open(mp3, "wb") as f:
        f.write(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 512)
    profile_cards.add_music_files([mp3])
    check(len(profile_cards.music_tracks()) >= 1, "трек добавлен в «Мою музыку»")
    music_card = app._card_music()
    check(music_card is not None and "stage10" in all_text(music_card).lower(),
          "карточка «Моя музыка» отображает трек")

    # --- Группы-блоги ---
    gid = profile_cards.create_group("Ночной дневник", "Готический блог")
    check(bool(gid), "группа-блог создана")
    profile_cards.publish_post(gid, "Пост группы Stage 10")
    app.group_view = gid
    gv = app._group_view_ui()
    check(gv is not None and "Пост группы Stage 10" in all_text(gv),
          "блог группы открывается и показывает запись")
    app.group_view = None

    # --- Лента круга: данные + вкладка ---
    feed.create_story(text="История Stage 10", include_track=False)
    feed.publish_post("Пост ленты Stage 10")
    app.tab = "feed"
    feed_controls = app._tab_feed(st, q)
    feed_txt = all_text(feed_controls)
    check("Лента круга" in feed_txt or "Stage 10" in feed_txt,
          "вкладка Ленты круга собирается с данными")

    # --- мобильный пикер стикеров для поста ---
    app.sticker_picker_target = "feed"
    app.sticker_picker_tab = "hollow_smile_solo"
    panel = app._sticker_picker_panel()
    check(panel is not None, "панель пикера стикеров собирается")
    imgs = [x for x in walk(panel) if isinstance(x, ft.Image)]
    check(len(imgs) >= 10, f"в пикере Соло видны стикеры-картинки ({len(imgs)})")
    app._pick_sticker_item("hollow_smile_solo", "01_privet")
    check(app.feed_sticker == {"pack": "hollow_smile_solo", "id": "01_privet"},
          "выбор стикера заполняет композер поста")
    check(app.sticker_picker_target is None, "пикер закрывается после выбора")

    # эмодзи-режим пикера для истории
    app.sticker_picker_target = "story"
    app.sticker_picker_tab = "emoji"
    epanel = app._sticker_picker_panel()
    emoji_texts = [x.value for x in walk(epanel) if isinstance(x, ft.Text) and x.value and len(x.value) <= 4]
    check(len(emoji_texts) >= 100, f"во вкладке Эмодзи ≥100 символов ({len(emoji_texts)})")
    before = app.story_text_draft or ""
    app._pick_sticker_item(emoji="😀")
    check("😀" in (app.story_text_draft or "") and app.story_text_draft != before,
          "эмодзи вставляется в текст истории")

    # --- полноэкранный просмотрщик историй ---
    # две истории для проверки тапов вперёд/назад
    feed.create_story(text="Вторая Stage 10", include_track=False)
    app._feed_open_story_view("me", 0)
    check(app.story_view is not None and app.story_view["index"] == 0,
          "просмотрщик открыт на первой истории")
    check(app._story_overlay is not None and app._story_overlay.visible,
          "полноэкранный оверлей показан поверх страницы")
    fs = app._story_fullscreen_flet()
    check(fs is not None, "полноэкранный просмотрщик собран")
    gds = [x for x in walk(fs) if isinstance(x, ft.GestureDetector)]
    check(len(gds) >= 2, f"есть зоны тапов слева/справа ({len(gds)})")
    pbs = [x for x in walk(fs) if isinstance(x, ft.ProgressBar)]
    check(len(pbs) >= 1, "сверху есть прогресс-бар историй")
    check(any(isinstance(x, ft.TextField) for x in walk(fs)),
          "в просмотрщике есть поле ответа")
    # быстрые стикер-реакции: в дереве есть картинки стикеров
    check(len([x for x in walk(fs) if isinstance(x, ft.Image)]) >= 2,
          "быстрые реакции включают стикеры Hollow Smile")

    def ordered_tap_zones(root):
        # зоны лежат в одном Row в порядке [левая (назад), правая (вперёд)]
        for row in walk(root):
            if isinstance(row, ft.Row):
                kids = [k for k in (getattr(row, "controls", None) or [])
                        if isinstance(k, ft.GestureDetector)]
                if len(kids) == 2:
                    return kids
        return gds[:2]

    # тап правой зоны → следующая история
    left_zone, right_zone = ordered_tap_zones(fs)
    right_zone.on_tap(None)
    check(app.story_view is not None and app.story_view["index"] == 1,
          "тап по правой части экрана листает вперёд")
    fs2 = app._story_overlay.content
    left2, right2 = ordered_tap_zones(fs2)
    left2.on_tap(None)
    check(app.story_view["index"] == 0, "тап по левой части возвращает назад")

    # стикер-реакция и ответ
    sid = feed.active_stories("me")[0]["id"]
    app._feed_story_sticker_react(sid, "hollow_smile_solo", "19_hollow_smile")
    reactions = feed.active_stories("me")[0]["reactions"]
    check(any(k.startswith("sticker:") for k in reactions),
          "быстрая реакция-стикер сохраняется")
    app.comment_drafts[f"reply:{sid}"] = "Ответ с телефона"
    rep = app._feed_story_reply(sid)
    check(rep and rep["text"] == "Ответ с телефона", "ответ из мобильного просмотрщика сохранён")

    # встроенная карточка просмотрщика (паритет Этапа 8) тоже содержит прогресс
    inline = app._story_viewer_flet()
    check(inline is not None and any(isinstance(x, ft.ProgressBar) for x in walk(inline)),
          "встроенный просмотрщик ленты по-прежнему содержит прогресс-бар")

    app._feed_close_story_view()
    check(app.story_view is None, "просмотрщик закрыт")
    check(app._story_overlay is not None and not app._story_overlay.visible,
          "полноэкранный оверлей скрыт")


def player_status():
    from core import player
    try:
        return player.status()
    except Exception:
        return {}


def player_queue():
    from core import player
    try:
        return player.load_queue()
    except Exception:
        return {"items": [], "index": -1}


def main():
    os.makedirs(OUT, exist_ok=True)
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)
    try:
        run_layout_checks()
        run_apk_checks()
        run_app_checks()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("необработанное исключение в сценарии Stage 10")

    if fails:
        print(f"\nПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("\nВСЕ ПРОВЕРКИ ЭТАПА 10 ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
