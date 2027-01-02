#!/usr/bin/env python3
"""Автотест Этапа 11 — Android-фиксы и стикерпак «Smile Play».

По результатам живого тестирования APK на Android-планшете (HarmonyOS) этап
проверяет:

1. FilePicker больше не обрывается искусственным 10-секундным таймаутом:
   основной путь — клиентское действие ``ft.PickFiles`` + нативный колбэк
   ``on_result`` (результат приходит событием и не зависит от времени жизни
   invoke-вызова); императивный вызов ограничен широким таймаутом 300 c.
   FilePicker в Flet 1.2 — сервис и регистрируется в ``page.services``,
   а не в ``page.overlay`` (иначе Android-клиент рисует «Unknown control»).
2. В визуальном дереве Flet нет сервисов/внешних расширений и контролов,
   требующих отдельных Flutter-пакетов: FilePicker/Audio не попадают в
   виджетное дерево, BottomSheet/GridView не используются, GestureDetector
   остаётся штатным core-контролом (его требует регрессия Stage 10).
3. UX: счётчик ``0/220`` вынесен из тесного TextField под поле подписи
   истории (и больше не накладывается на текст); формы добавления музыки и
   создания группы получают ScrollKey и автоматически прокручиваются в вид.
4. Единый пак Smile Play: ровно 15 PNG 256×256 RGBA с прозрачными углами и
   белой вырубной обводкой, pack.json, регистрация в core-реестре, на ПК
   (desktop/sticker_ui) и в мобильном Flet-пикере; ассеты копируются в
   phone/assets при сборке APK и реально находятся реестром в собранном
   макете бандла.

Запуск (из корня репозитория):
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_home11 \\
    python -u tools/test_stage11.py
"""
import compileall
import json
import os
import re
import shutil
import subprocess
import sys

TEST_HOME = "/tmp/opencode/nocturne_home11"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft                                      # noqa: E402
from PIL import Image                                  # noqa: E402

from core import assets_registry as ar, feed, paths, store  # noqa: E402
from phone import profile_cards, ui as fui           # noqa: E402

OUT = "/tmp/opencode"
PACK_DIR = os.path.join(ROOT, "assets", "stickers", "smile_play")
fails = []
notes = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def note(text):
    print("  · " + text)
    notes.append(text)


# ===========================================================================
# 1. Нарезка Smile Play: 15 PNG 256×256 RGBA, прозрачные углы, обводка
# ===========================================================================

def run_sticker_files():
    print("\n=== 1. Smile Play: файлы, альфа-канал, белая обводка ===")
    check(os.path.isdir(PACK_DIR), "каталог assets/stickers/smile_play существует")
    pngs = sorted(f for f in os.listdir(PACK_DIR) if f.lower().endswith(".png"))
    check(len(pngs) == 15, f"ровно 15 PNG в паке ({len(pngs)})")

    meta_path = os.path.join(PACK_DIR, "pack.json")
    check(os.path.isfile(meta_path), "pack.json на месте")
    meta = json.load(open(meta_path, encoding="utf-8"))
    check(meta.get("id") == "smile_play", "pack.json id=smile_play")
    check(meta.get("name") == "Smile Play", "pack.json name=Smile Play")
    check(meta.get("count") == 15 and len(meta.get("stickers") or []) == 15,
          "pack.json count=15 и 15 записей stickers")
    check(meta.get("grid", {}).get("cols") == 5
          and meta.get("grid", {}).get("rows") == 3,
          "сетка листа зафиксирована как 5×3 (по реальному изображению 1536×1024)")
    check(bool(meta.get("free")), "пак помечен как free")

    ids = []
    for entry in meta.get("stickers") or []:
        sid = entry.get("id")
        ids.append(sid)
        fp = os.path.join(PACK_DIR, entry.get("file") or (sid + ".png"))
        check(os.path.isfile(fp), f"файл стикера {sid} существует")
        if not os.path.isfile(fp):
            continue
        with Image.open(fp) as im:
            check(im.size == (256, 256), f"{sid}: размер 256×256 ({im.size})")
            check(im.mode == "RGBA", f"{sid}: режим RGBA ({im.mode})")
            rgba = im.convert("RGBA")
            w, h = rgba.size
            a = rgba.getchannel("A")
            ap = a.load()
            corners = [ap[0, 0], ap[w - 1, 0], ap[0, h - 1], ap[w - 1, h - 1]]
            check(max(corners) <= 6, f"{sid}: углы прозрачны {corners}")
            op = rgba.load()
            opaque = 0
            white = 0
            for y in range(0, h, 2):
                for x in range(0, w, 2):
                    al = ap[x, y]
                    if al > 200:
                        opaque += 1
                        r, g, b, _ = op[x, y]
                        if r > 232 and g > 232 and b > 232:
                            white += 1
            check(opaque > 3500, f"{sid}: есть крупная непрозрачная область ({opaque})")
            check(white > 180, f"{sid}: видна белая вырубная обводка/блики ({white})")
    check(len(set(ids)) == 15, "id стикеров уникальны")

    # Контактный лист — артефакт визуальной проверки нарезки.
    try:
        cell = 200
        sheet = Image.new("RGBA", (5 * cell, 3 * cell), (34, 24, 30, 255))
        for i, fn in enumerate(pngs[:15]):
            with Image.open(os.path.join(PACK_DIR, fn)) as im:
                thumb = im.convert("RGBA").resize((184, 184), Image.LANCZOS)
            r, c = divmod(i, 5)
            sheet.alpha_composite(thumb, (c * cell + 8, r * cell + 8))
        contact = os.path.join(OUT, "stage11_smile_play_pack.png")
        sheet.convert("RGB").save(contact)
        check(os.path.isfile(contact) and os.path.getsize(contact) > 20000,
              f"контактный лист пака сохранён ({contact})")
    except Exception as exc:  # noqa: BLE001
        check(False, f"не удалось собрать контактный лист: {exc!r}")


# ===========================================================================
# 2. Реестр и десктоп-вкладка
# ===========================================================================

def run_registry_and_desktop():
    print("\n=== 2. Реестр стикеров и десктоп-вкладка ===")
    ar._pack_cache = None
    packs = {p["id"]: p for p in ar.load_packs(force=True)}
    check("smile_play" in packs, "реестр видит пак smile_play")
    sp = packs.get("smile_play") or {}
    check(sp.get("count") == 15 and len(sp.get("stickers") or []) == 15,
          f"реестр отдаёт 15 стикеров Smile Play ({sp.get('count')})")
    check(bool(sp.get("free")), "реестр сохранил флаг free")
    sample = ar.sticker_path("smile_play", "08_tactical")
    check(bool(sample) and os.path.isfile(sample),
          f"sticker_path('smile_play','08_tactical') → файл ({sample})")
    all_sp = [s for s in ar.all_stickers() if s.get("pack") == "smile_play"]
    check(len(all_sp) == 15, f"all_stickers содержит 15 Smile Play ({len(all_sp)})")

    # Десктоп: вкладка рядом с базовыми паками.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
        qapp = QApplication.instance() or QApplication([])  # noqa: F841
        from desktop import sticker_ui as sui
        check(("smile_play", "Smile Play") in sui.PACK_TABS,
              "Smile Play добавлен в desktop PACK_TABS")
        tabs = sui.packs_for_tabs()
        tab_ids = [t[0] for t in tabs]
        check("smile_play" in tab_ids, f"packs_for_tabs содержит smile_play: {tab_ids}")
        row = next((t for t in tabs if t[0] == "smile_play"), None)
        check(row is not None and row[1] == "Smile Play" and row[2] == 15,
              f"десктоп-вкладка Smile Play с счётчиком 15: {row}")
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check(False, f"десктоп-регистрация пака упала: {exc!r}")


# ===========================================================================
# 3. Статический аудит phone/ui.py: таймауты, Unknown control, UX
# ===========================================================================

PHONE_UI = os.path.join(ROOT, "phone", "ui.py")
PHONE_AUDIO = os.path.join(ROOT, "phone", "audio.py")


def run_source_audit():
    print("\n=== 3. Исходники: таймаут FilePicker и риск Unknown control ===")
    src = open(PHONE_UI, encoding="utf-8").read()

    # --- таймауты ---
    check("timeout=10" not in src and "timeout = 10" not in src,
          "в phone/ui.py нет искусственного timeout=10")
    check(not re.search(r"wait_for\([^)]*timeout\s*=\s*10(?:\.0)?\b", src, re.S),
          "нет asyncio.wait_for(..., timeout=10) вокруг выбора файла")
    check("FILE_PICK_TIMEOUT_SEC = 300" in src,
          "императивный таймаут выбора файла увеличен до 300 c")
    check("on_result=" in src and "ft.PickFiles(" in src,
          "используется нативный колбэк on_result и действие ft.PickFiles")
    check("page.overlay.append(self._file_picker)" not in src
          and "overlay.append(picker)" not in src,
          "FilePicker больше не добавляется в page.overlay")
    check("register_service" in src and "page.services" in src,
          "FilePicker регистрируется как сервис page.services")

    # --- Unknown control: подозрительные/внешние контролы ---
    check("BottomSheet" not in src,
          "ft.BottomSheet не используется (нет риска вынесенного расширения)")
    check("GridView" not in src,
          "ft.GridView не используется (сетка стикеров — Row(wrap=True))")
    check("ft.Audio" not in src,
          "ft.Audio не добавляется в дерево phone/ui.py (звук — через flet_audio service)")
    check("ft.GestureDetector" in src,
          "GestureDetector используется для зон тапов историй")
    check(issubclass(ft.GestureDetector, ft.Control)
          and ft.GestureDetector.__module__.startswith("flet.controls.core"),
          "GestureDetector — штатный core-контрол Flet 1.2 (не внешнее расширение)")

    audio_src = open(PHONE_AUDIO, encoding="utf-8").read()
    check("from flet_audio import" in audio_src and "Audio(" in audio_src,
          "Audio берётся из расширения flet_audio")
    check("register_service" in audio_src or "page.services" in audio_src,
          "Audio регистрируется как сервис, а не как виджет")
    check(src.count("ft.Clipboard()") <= 1 and "_clipboard_service" in src,
          "Clipboard-сервис создаётся через общий регистратор (без сирот в дереве)")

    # --- UX: счётчик и прокрутка ---
    check("max_length=feed.STORY_MAX_TEXT" not in src,
          "встроенный счётчик max_length убран с поля подписи истории")
    check("_story_counter_text" in src and "_on_story_text_change" in src,
          "добавлен отдельный счётчик символов и его живой обработчик")
    check('scroll_key="nocturne_group_form"' in src
          or "scroll_key='nocturne_group_form'" in src
          or '"nocturne_group_form"' in src,
          "форма группы получает ScrollKey nocturne_group_form")
    check('"nocturne_music_add_form"' in src,
          "форма добавления музыки получает ScrollKey nocturne_music_add_form")
    check("self.body.scroll_to" in src and "_scroll_to_form" in src,
          "открытие форм прокручивает тело страницы через scroll_to")
    check("_open_music_add_form" in src and "_music_add_form" in src,
          "добавлена форма «Добавить музыку» в «Моей музыке»")


# ===========================================================================
# 4. APK: workflow, pyproject, макет бандла и реальный импорт реестра
# ===========================================================================

def run_apk_packaging():
    print("\n=== 4. APK: сборка, ассеты стикеров, расширения ===")
    wf_path = os.path.join(ROOT, ".github", "workflows", "build-apk.yml")
    wf = open(wf_path, encoding="utf-8").read()
    check("flet build apk" in wf, "workflow собирает APK через flet build apk")
    check("cp -r core phone/core" in wf, "core копируется в phone/core")
    check("cp -r assets/stickers phone/assets/" in wf,
          "assets/stickers копируется в phone/assets/stickers")
    check("cp -r assets/packs phone/assets/" in wf,
          "assets/packs копируется в phone/assets/packs")
    check('"assets/**"' in wf or "assets/**" in wf,
          "изменения assets/ тоже запускают сборку APK")
    check("flet_audio" in wf, "workflow проверяет/ставит flet-audio")

    req = open(os.path.join(ROOT, "phone", "requirements.txt"), encoding="utf-8").read()
    pyproject = open(os.path.join(ROOT, "phone", "pyproject.toml"), encoding="utf-8").read()
    check("flet-audio" in req and "flet==" in req.replace(" ", ""),
          "requirements.txt содержит flet и flet-audio")
    check("flet-audio" in pyproject and "flet==" in pyproject.replace(" ", ""),
          "pyproject.toml объявляет flet и flet-audio")

    # --- симуляция шагов workflow на чистом макете бандла ---
    bundle = os.path.join(OUT, "s11_apk_bundle")
    phone_dst = os.path.join(bundle, "phone")
    shutil.rmtree(bundle, ignore_errors=True)
    os.makedirs(phone_dst, exist_ok=True)

    def ignore_pycache(_d, names):
        return {n for n in names if n == "__pycache__" or n.endswith(".pyc") or n == ".flet"}

    shutil.copytree(os.path.join(ROOT, "phone"), phone_dst,
                    dirs_exist_ok=True, ignore=ignore_pycache)
    shutil.copytree(os.path.join(ROOT, "core"), os.path.join(phone_dst, "core"),
                    dirs_exist_ok=True, ignore=ignore_pycache)
    # ровно новые шаги workflow:
    os.makedirs(os.path.join(phone_dst, "assets"), exist_ok=True)
    shutil.copytree(os.path.join(ROOT, "assets", "stickers"),
                    os.path.join(phone_dst, "assets", "stickers"), dirs_exist_ok=True)
    shutil.copytree(os.path.join(ROOT, "assets", "packs"),
                    os.path.join(phone_dst, "assets", "packs"), dirs_exist_ok=True)

    bundled = os.path.join(phone_dst, "assets", "stickers", "smile_play")
    check(os.path.isdir(bundled) and len([f for f in os.listdir(bundled)
                                          if f.endswith(".png")]) == 15,
          "в макете APK phone/assets/stickers/smile_play лежат 15 PNG")

    bad = []
    py_files = []
    for base, _dirs, files in os.walk(phone_dst):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            fp = os.path.join(base, fn)
            py_files.append(fp)
            txt = open(fp, encoding="utf-8", errors="ignore").read()
            if "PySide6" in txt or "from desktop" in txt or "import desktop" in txt:
                bad.append(os.path.relpath(fp, phone_dst))
    check(not bad, f"мобильный бандл не зависит от PySide6/desktop ({bad[:3]})")
    check(compileall.compile_dir(phone_dst, quiet=1, maxlevels=12),
          "весь скопированный phone/+core компилируется")

    apk_home = os.path.join(OUT, "s11_apk_home")
    shutil.rmtree(apk_home, ignore_errors=True)
    os.makedirs(apk_home, exist_ok=True)
    env = dict(os.environ)
    env["NOCTURNE_HOME"] = apk_home
    env["PYTHONIOENCODING"] = "utf-8"
    code = (
        "from core import assets_registry as ar;"
        "ps={p['id']: p['count'] for p in ar.load_packs(force=True)};"
        "print('BUNDLE_PACKS', ps);"
        "assert ps.get('smile_play') == 15, ps;"
        "assert ar.sticker_path('smile_play','15_shush_moon');"
        "print('BUNDLE_REGISTRY_OK', ar.repo_root())"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=phone_dst,
                          env=env, capture_output=True, text=True, timeout=120)
    check(proc.returncode == 0 and "BUNDLE_REGISTRY_OK" in proc.stdout,
          "реестр в макете APK находит Smile Play по phone/assets "
          f"(rc={proc.returncode}, {proc.stdout.strip()[-160:]} "
          f"{proc.stderr.strip()[-200:]})")


# ===========================================================================
# 5. Живое Flet-дерево на FakePage: Unknown control, пикер, UX, стикеры
# ===========================================================================

class FakePage:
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
        for attr in ("controls", "actions", "destinations", "tabs"):
            v = getattr(x, attr, None)
            if isinstance(v, (list, tuple)):
                stack.extend(v)


def _status():
    from core import player
    try:
        return player.status()
    except Exception:
        return {}


def _queue():
    from core import player
    try:
        return player.load_queue()
    except Exception:
        return {"items": [], "index": -1}


def run_flet_tree():
    print("\n=== 5. Flet-дерево: Unknown control, FilePicker-сервис, UX ===")
    # Не запускаем фоновый поиск ПК — тест герметичен.
    fui.NocturneApp._start_sync_client = lambda self: None

    page = FakePage(390)
    app = fui.NocturneApp(page)
    st, q = _status(), _queue()

    # --- все вкладки и все разделы профиля ---
    roots = [app.root]
    for tid, _label, _mark in fui.TABS:
        app.tab = tid
        try:
            if tid == "player":
                roots.append(app._tab_player(st, q))
            elif tid == "search":
                roots.append(app._tab_search(st))
            elif tid == "history":
                roots.append(app._tab_history(st))
            elif tid == "prefs":
                roots.append(app._tab_prefs())
            elif tid == "playlists":
                app.profile_section = "playlists"
                roots.append(app._tab_profile(st, q))
            elif tid == "profile":
                for sec in ("profile", "playlists", "analysis", "music"):
                    app.profile_section = sec
                    roots.append(app._tab_profile(st, q))
            elif tid == "feed":
                roots.append(app._tab_feed(st, q))
            elif tid == "services":
                roots.append(app._tab_services())
            else:
                roots.append(app._tab_sync())
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(False, f"вкладка/раздел {tid} собрался: {exc!r}")

    # --- формы и панели ---
    app.story_form_open = True
    story_form = app._story_form_flet()
    roots.append(story_form)

    app.group_form_open = True
    roots.append(app._group_form())

    app.music_add_open = True
    roots.append(app._music_add_form())

    for tab in ("hollow_smile_solo", "hollow_smile_duo", "smile_play", "emoji"):
        app.sticker_picker_target = "story"
        app.sticker_picker_tab = tab
        roots.append(app._sticker_picker_panel())

    # --- полноэкранный просмотр историй (GestureDetector + overlay) ---
    feed.create_story(text="Stage11 проверка истории", include_track=False)
    app._feed_open_story_view("me", 0)
    if app._story_overlay is not None:
        roots.append(app._story_overlay)
    fs = app._story_fullscreen_flet()
    if fs is not None:
        roots.append(fs)

    # --- блог группы с композером картинки ---
    gid = profile_cards.create_group("Stage11 группа", "проверка")
    app.group_view = gid
    roots.append(app._group_view_ui())

    # =======================================================================
    # 5a. Unknown control audit
    # =======================================================================
    visual = list(walk(roots))
    service_in_visual = sorted({type(x).__name__ for x in visual
                                if isinstance(x, ft.Service)})
    check(not service_in_visual,
          f"в визуальном дереве нет сервисов (FilePicker/Audio): {service_in_visual}")

    non_core = sorted({f"{type(x).__module__}.{type(x).__name__}" for x in visual
                       if not (type(x).__module__ or "").startswith("flet.")})
    check(not non_core, f"в дереве только контролы flet core: {non_core[:5]}")

    not_exported = sorted({type(x).__name__ for x in visual
                          if getattr(ft, type(x).__name__, None) is not type(x)})
    check(not not_exported,
          f"все типы дерева экспортированы публичным flet: {not_exported[:6]}")

    wire_types = {getattr(x, "_c", None) for x in visual}
    for forbidden in ("FilePicker", "Audio", "BottomSheet", "GridView"):
        check(forbidden not in wire_types,
              f"тип {forbidden} отсутствует в виджетном дереве")
    check("GestureDetector" in wire_types,
          "GestureDetector присутствует в просмотрщике историй (core, безопасно)")

    # Сервисы страницы: FilePicker-каналы (4 основных + возможный QR-фото) + Audio.
    svc_names = [type(s).__name__ for s in page.services]
    check(svc_names.count("FilePicker") >= 4,
          f"зарегистрированы FilePicker-сервисы каналов (≥4): {svc_names}")
    check(any((type(s).__module__ or "").startswith("flet_audio") for s in page.services),
          "flet_audio.Audio зарегистрирован как сервис")
    check(not any(isinstance(c, ft.FilePicker) for c in page.overlay),
          "page.overlay не содержит FilePicker")

    # Ленивый Clipboard тоже сервис и прикрепляется к странице.
    clip = app._clipboard_service()
    check(isinstance(clip, ft.Clipboard), "Clipboard создаётся как ft.Clipboard-сервис")
    check(any(s is clip for s in page.services), "Clipboard прикреплён к page.services")
    check(not any(isinstance(c, ft.Clipboard) for c in walk([app.root] + list(page.overlay))),
          "Clipboard отсутствует в виджетном дереве")

    # =======================================================================
    # 5b. PickFiles action + on_result маршрутизация
    # =======================================================================
    expected = {
        "story_image": (ft.FilePickerFileType.MEDIA, False, True),
        "feed_image": (ft.FilePickerFileType.IMAGE, False, True),
        "post_image": (ft.FilePickerFileType.IMAGE, False, True),
        "music": (ft.FilePickerFileType.AUDIO, True, False),
    }
    for ch, (ftype, multi, with_data) in expected.items():
        picker = app._file_picker_for(ch)
        check(isinstance(picker, ft.FilePicker), f"{ch}: FilePicker-сервис")
        check(callable(getattr(picker, "on_result", None)), f"{ch}: задан on_result")
        action = app._pick_action(ch)
        check(isinstance(action, ft.PickFiles), f"{ch}: кнопка несёт ft.PickFiles")
        check(action.args.get("file_type") == ftype, f"{ch}: правильный file_type")
        check(bool(action.args.get("allow_multiple")) == multi,
              f"{ch}: allow_multiple={multi}")
        check(bool(action.args.get("with_data")) == with_data,
              f"{ch}: with_data={with_data} (байты для content:// на Android)")
        check(action.service_id == picker._i,
              f"{ch}: action привязан к id своего пикера ({action.service_id})")

    # Изолируем обработчики от UI-обновлений.
    app.toast = lambda *a, **k: None
    app.request_redraw = lambda *a, **k: None
    app._safe_redraw = lambda *a, **k: None

    class _File:
        def __init__(self, path=None, name="f.bin", data=None):
            self.path = path
            self.name = name
            self.bytes = data

    class _Event:
        def __init__(self, files):
            self.files = files

    # story: обычный путь
    png_path = os.path.join(OUT, "s11_pick_story.png")
    Image.new("RGBA", (8, 8), (200, 40, 60, 255)).save(png_path)
    app.story_image = None
    app._file_picker_for("story_image").on_result(_Event([_File(path=png_path)]))
    check(app.story_image == png_path, "on_result истории подставляет выбранный путь")

    # story: Android content:// без path, но с bytes → материализация в HOME
    app.story_image = None
    buf = os.path.join(OUT, "s11_pick_bytes.png")
    Image.new("RGBA", (12, 12), (40, 120, 200, 255)).save(buf)
    raw = open(buf, "rb").read()
    app._file_picker_for("story_image").on_result(
        _Event([_File(path=None, name="gallery_photo.png", data=raw)]))
    check(bool(app.story_image) and os.path.isfile(app.story_image or ""),
          "выбранный файл без path (content://) сохраняется из bytes и используется")
    if app.story_image:
        check(os.path.realpath(app.story_image).startswith(os.path.realpath(TEST_HOME)),
              "материализованный файл лежит в NOCTURNE_HOME/picked")

    # feed + post
    app.feed_image = None
    app._file_picker_for("feed_image").on_result(_Event([_File(path=png_path)]))
    check(app.feed_image == png_path, "on_result ленты подставляет картинку поста")
    app._post_image = None
    app._file_picker_for("post_image").on_result(_Event([_File(path=png_path)]))
    check(app._post_image == png_path, "on_result поста группы подставляет картинку")

    # music: добавление файлов
    before = len(profile_cards.music_tracks())
    mp3 = os.path.join(OUT, "s11_pick_track.mp3")
    with open(mp3, "wb") as fh:
        fh.write(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 700)
    app.music_add_open = True
    app._file_picker_for("music").on_result(_Event([_File(path=mp3), _File(path=mp3)]))
    after = len(profile_cards.music_tracks())
    check(after >= before + 1, f"on_result музыки добавляет треки ({before}→{after})")
    check(app.music_add_open is False, "форма музыки закрывается после добавления")

    # =======================================================================
    # 5c. Счётчик символов истории
    # =======================================================================
    app.story_text_draft = ""
    app._story_counter_text()
    check(app._story_counter is not None and app._story_counter.value == "0/220",
          f"счётчик истории по умолчанию 0/220 ({app._story_counter.value if app._story_counter else None})")

    class _Ctrl:
        def __init__(self, v):
            self.value = v

    class _Change:
        def __init__(self, v):
            self.control = _Ctrl(v)

    app._on_story_text_change(_Change("а" * 250))
    check(len(app.story_text_draft) == 220, "подпись истории ограничена 220 символами")
    check(app._story_counter.value == "220/220",
          f"счётчик обновился до 220/220 ({app._story_counter.value})")
    app._on_story_text_change(_Change("привет"))
    check(app.story_text_draft == "привет" and app._story_counter.value == "6/220",
          "счётчик показывает актуальную длину (6/220)")

    # В самом поле истории больше нет встроенного max_length-счётчика.
    story_fields = [x for x in walk(story_form) if isinstance(x, ft.TextField)]
    check(story_fields and all(getattr(tf, "max_length", None) in (None, 0)
                               for tf in story_fields),
          f"поле подписи истории без встроенного max_length ({len(story_fields)} полей)")

    # =======================================================================
    # 5d. Автопрокрутка к формам
    # =======================================================================
    calls = []
    app._scroll_to_form = lambda key: calls.append(key)
    app.group_form_open = False
    app._toggle_group_form()
    check(app.group_form_open is True and calls[-1] == "nocturne_group_form",
          "открытие формы группы вызывает scroll_to к nocturne_group_form")
    app._open_music_add_form()
    check(app.music_add_open is True and calls[-1] == "nocturne_music_add_form",
          "открытие формы музыки вызывает scroll_to к nocturne_music_add_form")

    app.group_form_open = True
    app.music_add_open = True
    overlays = app._profile_overlays()
    key_values = []
    for c in walk(overlays):
        k = getattr(c, "key", None)
        if k is not None:
            key_values.append(getattr(k, "value", k))
    check("nocturne_group_form" in key_values, "форма группы имеет ScrollKey")
    check("nocturne_music_add_form" in key_values, "форма музыки имеет ScrollKey")
    check(app.body.scroll == ft.ScrollMode.AUTO and callable(app.body.scroll_to),
          "тело вкладки — прокручиваемая Column с методом scroll_to")

    # Сам асинхронный помощник не должен пробрасывать исключение даже без страницы.
    import asyncio
    try:
        asyncio.run(app._scroll_to_key("nocturne_group_form"))
        scroll_helper_ok = True
    except Exception:
        scroll_helper_ok = False
    check(scroll_helper_ok, "_scroll_to_key устойчив к отсутствию реальной страницы")

    # =======================================================================
    # 5e. Flet-пикер Smile Play: 15 картинок
    # =======================================================================
    app.sticker_picker_target = "feed"
    app.sticker_picker_tab = "smile_play"
    panel = app._sticker_picker_panel()
    imgs = [x for x in walk(panel) if isinstance(x, ft.Image)]
    check(len(imgs) >= 15, f"в Flet-пикере Smile Play ≥15 картинок ({len(imgs)})")
    panel_text = " ".join(str(x.value) for x in walk(panel)
                          if isinstance(x, ft.Text) and x.value)
    check("Smile Play" in panel_text, "в пикере видна вкладка/подпись Smile Play")


# ===========================================================================
# 6. Pillow: зависимость для Android и безопасный fallback без PIL
# ===========================================================================

def run_pillow_dependency_and_fallback():
    print("\n=== 6. Pillow: зависимость и fallback при отсутствии PIL ===")
    req = open(os.path.join(ROOT, "phone", "requirements.txt"), encoding="utf-8").read()
    pyproject = open(os.path.join(ROOT, "phone", "pyproject.toml"), encoding="utf-8").read()
    check(re.search(r"^Pillow\s*==", req, re.M | re.I) is not None,
          "Pillow явно добавлен в phone/requirements.txt")
    check(re.search(r"[\"']Pillow\s*==", pyproject, re.I) is not None,
          "Pillow явно добавлен в phone/pyproject.toml (попадает в сборку Flet)")

    # На Android-код не должен импортировать PIL на верхнем уровне модуля:
    # иначе отсутствие Pillow роняло бы всё приложение при старте.
    import ast
    bad = []
    for sub in ("core", "phone"):
        base = os.path.join(ROOT, sub)
        for fn in os.listdir(base):
            if not fn.endswith(".py"):
                continue
            fp = os.path.join(base, fn)
            try:
                tree = ast.parse(open(fp, encoding="utf-8").read(), filename=fp)
            except Exception:
                continue
            for node in tree.body:  # только верхний уровень модуля
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                else:
                    continue
                if any(n == "PIL" or n.startswith("PIL.") for n in names):
                    bad.append(os.path.relpath(fp, ROOT))
    check(not bad, f"нет жёстких top-level импортов PIL в core/phone ({bad})")

    # --- функциональная проверка fallback в core.feed ---
    from PIL import Image
    img_path = os.path.join(OUT, "s11_pil_story.png")
    Image.new("RGBA", (1200, 900), (180, 30, 50, 255)).save(img_path)
    raw_png = open(img_path, "rb").read()

    # штатный путь с установленным Pillow
    data = feed.compress_image(img_path, 1080, 490_000)
    check(isinstance(data, (bytes, bytearray)) and len(data) > 100,
          "со установленным Pillow изображение сжимается в bytes")
    check(data[:4] == b"RIFF" or data[:2] == b"\xff\xd8",
          "сжатый результат — WebP или JPEG")
    p, w, h, sz = feed.save_compressed(img_path, paths.FEED_MEDIA, "s11_pil_ok")
    check(os.path.isfile(p) and w > 0 and h > 0 and sz > 0,
          f"save_compressed с Pillow возвращает размеры ({w}x{h})")

    # имитируем отсутствие Pillow (как в Android без нативного модуля)
    orig_pil = feed._pil
    feed._PIL_WARNED = False

    def _no_pil():
        raise ModuleNotFoundError("No module named 'PIL'")

    feed._pil = _no_pil
    try:
        check(feed.pil_available() is False,
              "pil_available() == False при отсутствующем PIL")
        fb = feed.compress_image(img_path)
        check(bytes(fb) == raw_png,
              "compress_image без PIL возвращает исходные байты без исключения")
        p2, w2, h2, sz2 = feed.save_compressed(
            img_path, paths.FEED_MEDIA, "s11_pil_fallback")
        check(os.path.isfile(p2) and p2.lower().endswith(".png")
              and w2 == 0 and h2 == 0 and sz2 == len(raw_png),
              "save_compressed без PIL копирует оригинал (.png, размеры 0)")
        # bytes-вход (входящие по сети картинки) тоже не должен падать
        p3, _w3, _h3, sz3 = feed.save_compressed(
            raw_png, paths.FEED_CACHE, "s11_pil_bytes_fb")
        check(os.path.isfile(p3) and sz3 == len(raw_png),
              "save_compressed(bytes) без PIL сохраняет данные")
        # главное: публикация истории завершается успешно
        story = feed.create_story(
            text="История без Pillow (fallback)",
            image_path=img_path, include_track=False,
            author_id="pil_fallback_user")
        check(bool(story and story.get("id")),
              "create_story успешна без Pillow")
        check(bool(story.get("image")) and os.path.isfile(story["image"]),
              "файл истории существует после fallback-копирования")
    finally:
        feed._pil = orig_pil
        feed._PIL_WARNED = False
    check(feed.pil_available() is True, "после восстановления Pillow снова доступен")


# ===========================================================================
# main
# ===========================================================================

def main():
    os.makedirs(OUT, exist_ok=True)
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)
    try:
        run_sticker_files()
        run_registry_and_desktop()
        run_source_audit()
        run_pillow_dependency_and_fallback()
        run_apk_packaging()
        run_flet_tree()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("необработанное исключение в сценарии Stage 11")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ ЭТАПА 11 ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
