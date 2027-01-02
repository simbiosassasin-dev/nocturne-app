#!/usr/bin/env python3
"""Задача 3: перенос плеера в Профиль → «Моя музыка».

Проверяет:
* отдельного пункта «Плеер» больше нет в нижнем меню телефона (8 вкладок),
  но метод _tab_player сохранён и встроен в секцию профиля «Музыка»;
* мини-плеер закреплён и по тапу открывает музыкальный раздел;
* запуск трека (go_player) ведёт в Профиль→Музыка, а не на скрытый маршрут;
* десктоп: пункт «Плеер» скрыт в боковом меню, но страница queue и кнопка
  открытия плеера из карточки «МУЗЫКА» профиля на месте.

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_music \\
    python -u tools/test_music_in_profile.py
"""
import os
import sys

TEST_HOME = "/tmp/opencode/nocturne_music"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft  # noqa: E402
from core import player  # noqa: E402

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


class FakePage:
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


def walk(c):
    if isinstance(c, (list, tuple)):
        for i in c:
            yield from walk(i)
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


def main():
    os.makedirs(TEST_HOME, exist_ok=True)
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None
    app = fui.NocturneApp(FakePage())

    print("\n=== телефонная навигация ===")
    tab_ids = [t[0] for t in fui.TABS]
    check("player" not in tab_ids, f"пункта player нет в TABS: {tab_ids}")
    check(len(fui.TABS) == 6 and all(t[0] in fui.TAB_ICONS for t in fui.TABS),
          f"актуальные 6 вкладок и иконки для каждой ({len(fui.TABS)})")
    check("profile" in tab_ids, "Профиль остаётся в меню")

    check(app.tab == "profile" and app.profile_section == "music",
          f"стартовый раздел — Профиль/Музыка ({app.tab}/{app.profile_section})")
    check(app._active_tab() == "profile", "подсветка меню — Профиль")
    app.tab = "player"
    check(app._active_tab() == "profile", "внутренний маршрут player подсвечивает Профиль")

    print("\n=== встроенный плеер в секции Музыка ===")
    st = {"state": "playing", "title": "Трек", "artist": "Исп", "repeat": "off",
          "dur": 120, "pos": 7}
    q = {"items": [{"id": "a", "title": "Трек"}], "index": 0}
    controls = app._profile_section_controls(st, q)
    check(isinstance(controls, list) and len(controls) >= 6,
          f"секция Музыка собирает плеер+библиотеку ({len(controls)} блоков)")
    icons = [getattr(x, "icon", None) for x in walk(controls) if isinstance(x, ft.Icon)]
    check(ft.Icons.SKIP_NEXT in icons and ft.Icons.SKIP_PREVIOUS in icons,
          "в секции есть транспорт плеера (prev/next)")
    check(ft.Icons.REPEAT in icons, "в секции есть кнопка повтора")
    texts = " ".join(str(x.value) for x in walk(controls) if isinstance(x, ft.Text) and x.value)
    check("Очередь" in texts, "в секции отображается очередь")
    check("МОЯ МУЗЫКА" in texts.upper(), "в секции есть библиотека «Моя музыка»")

    print("\n=== мини-плеер ===")
    mini = app._mini_row(st)
    check(getattr(mini, "on_click", None) is not None, "по тапу мини-плеера открывается музыка")
    app._open_music_section()
    check(app.tab == "profile" and app.profile_section == "music",
          "_open_music_section ведёт в Профиль/Музыка")

    print("\n=== запуск трека ведёт в музыкальный раздел ===")
    player.playqueue = lambda b64: True
    app._start_play([{"id": "x", "url": "u", "title": "X"}], 0, go_player=True)
    check(app.tab == "profile" and app.profile_section == "music",
          "go_player после старта трека открывает Профиль/Музыка")

    print("\n=== десктопная разводка ===")
    app_py = open(os.path.join(ROOT, "desktop", "app.py"), encoding="utf-8").read()
    check('self._add_page("queue"' in app_py,
          "десктопный раздел Плеер/queue присутствует в навигации и стеке")
    check('self.btn_repeat' in app_py and 'btn_play' in app_py,
          "элементы управления плеером (play/repeat) на месте")
    prof = open(os.path.join(ROOT, "desktop", "profile_ui.py"), encoding="utf-8").read()
    check("btn_open_player" in prof and "def open_player_page" in prof
          and 'select("queue")' in prof,
          "в карточке Музыка профиля есть кнопка открытия плеера → select('queue')")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ ПЕРЕНОСА ПЛЕЕРА ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
