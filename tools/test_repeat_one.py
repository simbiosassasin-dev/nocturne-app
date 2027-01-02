#!/usr/bin/env python3
"""Тест трёхрежимного повтора off → all → one (Задача 2).

Проверяет:
* core/player.py: цикл и валидацию repeat_mode, единое правило авто-перехода
  advance_after_end (one — повтор текущего, all — круговой список, off — стоп
  в конце очереди), next_track с repeat=all, и что note_ended идёт через это
  правило;
* телефонный UI: кнопка повтора есть в полном плеере и мини-плеере, иконка
  REPEAT_ONE с индикатором «1» в режиме one, обработчик сохраняет режим;
* десктоп: кнопка btn_repeat и repeat-aware ветка авто-перехода присутствуют
  в desktop/app.py (само окно поднимается регрессией Stage 9).

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_repeat \\
    python -u tools/test_repeat_one.py
"""
import os
import shutil
import sys

TEST_HOME = "/tmp/opencode/nocturne_repeat"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft  # noqa: E402
from core import player, store  # noqa: E402

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


# ===========================================================================
# 1. Ядро: режимы и авто-переход
# ===========================================================================

def run_core_checks():
    print("\n=== 1. core repeat state machine ===")
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    check(player.get_repeat() == player.REPEAT_OFF, "по умолчанию repeat=off")
    check(player.cycle_repeat() == player.REPEAT_ALL, "cycle: off → all")
    check(player.cycle_repeat() == player.REPEAT_ONE, "cycle: all → one")
    check(player.cycle_repeat() == player.REPEAT_OFF, "cycle: one → off")
    check(player.set_repeat("bogus") == player.REPEAT_OFF, "неизвестный режим → off")
    player.set_repeat(player.REPEAT_ONE)
    check(store.load_prefs().get(player.REPEAT_KEY) == "one", "one сохраняется в prefs")
    player.set_repeat(player.REPEAT_OFF)

    # Очередь из 3 треков.
    items = [{"id": f"t{i}", "url": f"u{i}", "title": f"T{i}"} for i in range(3)]
    player.save_queue({"index": 0, "items": items})

    calls = []

    def fake_playindex(n):
        calls.append(("play", int(n)))
        q = player.load_queue()
        q["index"] = int(n)
        player.save_queue(q)
        return True

    def fake_stop():
        calls.append(("stop", None))

    player.playindex = fake_playindex
    player.stop_player = fake_stop

    # off, трек 0 → следующий 1
    player.set_repeat(player.REPEAT_OFF)
    player.save_queue({"index": 0, "items": items})
    check(player.advance_after_end() == "next", "off: в середине — next")
    check(calls[-1] == ("play", 1), "off: запускается трек 1")

    # off, последний трек 2 → стоп
    player.save_queue({"index": 2, "items": items})
    check(player.advance_after_end() == "stop", "off: конец очереди — stop")
    check(calls[-1][0] == "stop", "off: вызывается stop_player")

    # all, последний → круговой переход к 0
    player.set_repeat(player.REPEAT_ALL)
    player.save_queue({"index": 2, "items": items})
    check(player.advance_after_end() == "wrap", "all: конец → wrap")
    check(calls[-1] == ("play", 0), "all: повтор списка с первого трека")

    # next_track на последнем при all тоже крутит в начало
    player.save_queue({"index": 2, "items": items})
    calls.clear()
    player.next_track()
    check(calls and calls[-1] == ("play", 0), "next_track при all на конце → 0")

    # one, любой трек → повтор того же индекса
    player.set_repeat(player.REPEAT_ONE)
    player.save_queue({"index": 1, "items": items})
    check(player.advance_after_end() == "one", "one: действие = one")
    check(calls[-1] == ("play", 1), "one: перезапускается текущий трек (index 1)")

    # replay_current перезапускает текущий индекс
    calls.clear()
    player.replay_current()
    check(calls[-1] == ("play", 1), "replay_current → playindex(1)")

    # note_ended проходит через advance_after_end (сбрасываем guard)
    player._END_GUARD = 0.0
    calls.clear()
    check(player.note_ended() is True, "note_ended возвращает True")
    check(calls and calls[-1] == ("play", 1), "note_ended в режиме one повторяет трек")

    # status() отдаёт поле repeat
    st = player.status()
    check(st.get("repeat") == player.REPEAT_ONE, f"status['repeat']='one' ({st.get('repeat')})")
    player.set_repeat(player.REPEAT_OFF)


# ===========================================================================
# 2. Телефонный UI: кнопки и обработчик
# ===========================================================================

class FakePage:
    def __init__(self):
        self.width = 390
        self.height = 844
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


def run_phone_checks():
    print("\n=== 2. phone repeat controls ===")
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None
    app = fui.NocturneApp(FakePage())

    st_one = {"state": "playing", "title": "T", "artist": "A", "repeat": "one",
              "dur": 100, "pos": 10}
    player.set_repeat("one")
    tab = app._tab_player(st_one, {"items": [{"id": "a"}], "index": 0})
    icons = [getattr(x, "icon", None) for x in walk(tab) if isinstance(x, ft.Icon)]
    check(ft.Icons.REPEAT_ONE in icons, "в полном плеере есть иконка REPEAT_ONE (индикатор 1)")

    mini = app._mini_row(st_one)
    mini_icons = [getattr(x, "icon", None) for x in walk(mini) if isinstance(x, ft.Icon)]
    check(ft.Icons.REPEAT_ONE in mini_icons, "в мини-плеере есть кнопка повтора")

    # tooltip с пояснением
    tips = [getattr(x, "tooltip", None) for x in walk(tab) if getattr(x, "tooltip", None)]
    check(any("одного" in str(t) for t in tips), f"есть подсказка repeat-one: {tips}")

    # режим off → обычная иконка REPEAT (не ONE)
    player.set_repeat("off")
    st_off = dict(st_one, repeat="off")
    tab_off = app._tab_player(st_off, {"items": [{"id": "a"}], "index": 0})
    off_icons = [getattr(x, "icon", None) for x in walk(tab_off) if isinstance(x, ft.Icon)]
    check(ft.Icons.REPEAT in off_icons and ft.Icons.REPEAT_ONE not in off_icons,
          "в режиме off показывается REPEAT без индикатора 1")

    # обработчик реально циклит и сохраняет
    before = player.get_repeat()
    app._on_cycle_repeat(None)
    after = player.get_repeat()
    check(after != before and after in player.REPEAT_MODES,
          f"_on_cycle_repeat меняет режим ({before} → {after})")
    check(store.load_prefs().get(player.REPEAT_KEY) == after, "режим сохранён в prefs")
    player.set_repeat("off")


# ===========================================================================
# 3. Десктопная разводка (статическая проверка кода)
# ===========================================================================

def run_desktop_wiring_check():
    print("\n=== 3. desktop repeat wiring ===")
    src = open(os.path.join(ROOT, "desktop", "app.py"), encoding="utf-8").read()
    check("self.btn_repeat = QPushButton" in src, "в плеербаре создаётся btn_repeat")
    check("cycle_repeat_play" in src and "player.cycle_repeat()" in src,
          "кнопка подключена к cycle_repeat_play → player.cycle_repeat")
    check("REPEAT_ONE" in src and "↻1" in src, "для one используется индикатор «↻1»")
    check(src.count("player.playindex(idx)") >= 1,
          "десктопный авто-переход повторяет текущий трек при repeat_one")
    check("player.playindex(0)" in src, "десктопный авто-переход поддерживает repeat_all")


def main():
    os.makedirs(TEST_HOME, exist_ok=True)
    try:
        run_core_checks()
        run_phone_checks()
        run_desktop_wiring_check()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("необработанное исключение в repeat-тесте")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ ПОВТОРА ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
