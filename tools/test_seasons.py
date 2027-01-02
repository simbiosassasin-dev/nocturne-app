#!/usr/bin/env python3
"""Автотест сезонных эффектов (Новый год / Хэллоуин), Этап 11 (возврат фичи).

Проверяет:

1. core/seasons.py — чистая логика дат (окна 20 дек–14 янв и 24 окт–3 ноя,
   включая переход через год), режимы auto/none/new_year/halloween,
   валидацию и сохранение season_mode в prefs.json.
2. desktop/season_ui.py — лёгкий оверлей: прозрачен для мыши
   (WA_TransparentForMouseEvents), без фона, таймер анимации активен,
   частицы реально рисуются (непустой grab).
3. desktop/app.py + desktop/views.py — бейдж в шапке, создание/переключение/
   остановка оверлея через MainWindow.set_season_mode и карточка из 4 кнопок
   в Настройках, которая через sig.theme_changed применяет сезон к окну.
4. phone/ui.py — Flet-карточка сезона во вкладке «Вкусы»: 4 режима,
   сохранение season_mode и строка текущего статуса.

Запуск (из корня репозитория):
  QT_QPA_PLATFORM=wayland NOCTURNE_HOME=/tmp/opencode/nocturne_home_seasons \\
    python -u tools/test_seasons.py
"""
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import shutil
import sys
import time

TEST_HOME = "/tmp/opencode/nocturne_home_seasons"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "wayland")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

import flet as ft                                      # noqa: E402
from PySide6.QtCore import Qt                          # noqa: E402
from PySide6.QtGui import QImage                       # noqa: E402
from PySide6.QtTest import QTest                       # noqa: E402
from PySide6.QtWidgets import QApplication             # noqa: E402

from core import seasons, store                        # noqa: E402

OUT = "/tmp/opencode"
fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def pump(ms=200):
    QTest.qWait(int(ms))


# ===========================================================================
# 1. Даты, режимы, prefs
# ===========================================================================

def run_date_mode_checks():
    print("\n=== 1. Даты сезонов и режимы ===")
    # окна дат строго по ТЗ
    check(seasons.NEW_YEAR_START == (12, 20), "Новый год начинается 20 декабря")
    check(seasons.NEW_YEAR_END == (1, 14), "Новый год заканчивается 14 января")
    check(seasons.HALLOWEEN_START == (10, 24), "Хэллоуин начинается 24 октября")
    check(seasons.HALLOWEEN_END == (11, 3), "Хэллоуин заканчивается 3 ноября")

    # границы Нового года (переход через год)
    ny_dates = [(12, 20), (12, 31), (1, 1), (1, 14)]
    for m, d in ny_dates:
        check(seasons.season_for_date(m, d) == "new_year",
              f"{d:02d}.{m:02d} — Новый год")
    check(seasons.season_for_date(12, 19) is None, "19.12 — ещё не сезон")
    check(seasons.season_for_date(1, 15) is None, "15.01 — сезон закончился")

    # границы Хэллоуина
    hw_dates = [(10, 24), (10, 31), (11, 3)]
    for m, d in hw_dates:
        check(seasons.season_for_date(m, d) == "halloween",
              f"{d:02d}.{m:02d} — Хэллоуин")
    check(seasons.season_for_date(10, 23) is None, "23.10 — ещё не Хэллоуин")
    check(seasons.season_for_date(11, 4) is None, "04.11 — Хэллоуин закончился")

    # лето — пусто
    check(seasons.season_for_date(7, 1) is None, "01.07 — вне сезонов")
    check(seasons.season_for_date("bad", None) is None, "невалидная дата → None")

    # ручные режимы детерминированы в любую дату
    check(seasons.active_season(mode=seasons.MODE_NONE) is None,
          "mode=none → сезона нет")
    ny = seasons.active_season(mode=seasons.MODE_NEW_YEAR)
    check(ny and ny["id"] == "new_year" and ny.get("effect") == "snow",
          "mode=new_year → снег")
    hw = seasons.active_season(mode=seasons.MODE_HALLOWEEN)
    check(hw and hw["id"] == "halloween" and hw.get("effect") == "sparks",
          "mode=halloween → искры")

    # auto по явной дате (epoch локального календаря)
    summer = time.mktime((2026, 7, 1, 12, 0, 0, 0, 0, -1))
    winter = time.mktime((2026, 12, 31, 12, 0, 0, 0, 0, -1))
    check(seasons.active_season(now=summer, mode=seasons.MODE_AUTO) is None,
          "auto летом → None")
    check(seasons.active_season(now=winter, mode=seasons.MODE_AUTO)["id"] == "new_year",
          "auto 31 декабря → Новый год")

    # prefs: сохранение/чтение/валидация
    for mode in ("auto", "none", "new_year", "halloween"):
        saved = seasons.save_mode(mode)
        check(saved == mode, f"save_mode({mode!r}) возвращает {mode}")
        check(store.load_prefs().get(seasons.SEASON_MODE_KEY) == mode,
              f"{mode!r} реально записан в prefs.json")
        check(seasons.get_mode() == mode, f"get_mode() читает {mode}")
    check(seasons.get_mode({seasons.SEASON_MODE_KEY: "weird"}) == seasons.MODE_AUTO,
          "неизвестный режим в prefs трактуется как auto")
    check(seasons.get_mode({seasons.SEASON_MODE_KEY: "none"}) == "none",
          "get_mode(prefs) принимает переданный словарь")
    seasons.save_mode("new_year")  # детерминируем состояние для desktop-теста


# ===========================================================================
# 2–3. Desktop: оверлей, MainWindow, карточка настроек
# ===========================================================================

def run_desktop_checks():
    print("\n=== 2. Desktop: SeasonOverlay и MainWindow ===")
    from desktop.season_ui import SeasonOverlay

    # изолированный виджет оверлея
    ov = SeasonOverlay(None, "new_year")
    ov.resize(1200, 800)
    ov.set_season("new_year")
    ov.show()
    ov.start()
    pump(220)
    check(ov.testAttribute(Qt.WA_TransparentForMouseEvents) is True,
          "оверлей прозрачен для мыши (WA_TransparentForMouseEvents)")
    check(ov.focusPolicy() == Qt.NoFocus, "оверлей не забирает фокус")
    check(ov.is_animating() is True, "таймер анимации снега активен")
    check(ov.meta.get("effect") == "snow", "метаданные снега")
    img = ov.grab().toImage()
    check(not img.isNull() and img.width() == 1200, "grab оверлея валиден")
    ov.stop()
    check(ov.is_animating() is False, "stop() останавливает таймер")
    ov.close()

    # реальное главное окно
    from desktop.app import MainWindow
    w = MainWindow()
    w.show()
    w.resize(1400, 900)
    pump(500)

    w.set_season_mode("new_year")
    pump(350)
    check(w.season_badge.isVisible() and "Новый год" in w.season_badge.text(),
          "бейдж Нового года виден в шапке")
    o = getattr(w, "season_overlay", None)
    check(o is not None and o.isVisible() and o.is_animating(),
          "снежный оверлей создан, виден и анимируется")
    check(o.testAttribute(Qt.WA_TransparentForMouseEvents) is True,
          "оверлей окна прозрачен для мыши")
    check(o.parent() is w, "оверлей — дочерний виджет MainWindow")
    check(o.width() == w.width() and o.height() == w.height(),
          f"оверлей покрывает окно ({o.width()}x{o.height()} vs {w.width()}x{w.height()})")

    snow_shot = os.path.join(OUT, "stage_seasons_snow.png")
    win_shot = os.path.join(OUT, "stage_seasons_window.png")
    o.grab().save(snow_shot)
    w.grab().save(win_shot)
    snow_img = QImage(snow_shot)
    check(not snow_img.isNull() and snow_img.width() >= 1000,
          f"скриншот снежного оверлея сохранён ({snow_shot})")
    # на оверлее есть закрашенные частицы (прозрачный фон + снежинки)
    from PIL import Image
    alpha = Image.open(snow_shot).convert("RGBA").getchannel("A")
    painted = sum(1 for a in alpha.getdata() if a > 12)
    check(painted > 120, f"снежинки реально отрисованы ({painted} px)")
    check(os.path.getsize(win_shot) > 40_000, "полный скриншот окна сохранён")

    # Хэллоуин переконфигурирует тот же оверлей
    w.set_season_mode("halloween")
    pump(220)
    check("Хэллоуин" in w.season_badge.text(), "бейдж Хэллоуина")
    check(w.season_overlay.season_id == "halloween"
          and w.season_overlay.meta.get("effect") == "sparks",
          "оверлей переключён на искры Хэллоуина")

    # выключение останавливает и прячет
    w.set_season_mode("none")
    pump(180)
    check(not w.season_badge.isVisible(), "бейдж скрыт в режиме none")
    check(not w.season_overlay.isVisible() and not w.season_overlay.is_animating(),
          "оверлей скрыт и остановлен в режиме none")

    # карточка настроек: 4 кнопки и применение через сигнал
    sp = w.pages["settings"]
    check(hasattr(sp, "season_buttons") and len(sp.season_buttons) == 4,
          "в Настройках есть 4 сезонные кнопки")
    check(set(sp.season_buttons) == {"auto", "none", "new_year", "halloween"},
          "режимы кнопок совпадают с core.seasons")
    sp.set_season_mode("halloween")
    pump(260)
    check(store.load_prefs().get("season_mode") == "halloween",
          "кнопка настроек сохраняет halloween")
    check(sp.season_buttons["halloween"].isChecked()
          and not sp.season_buttons["new_year"].isChecked(),
          "кнопки настроек показывают выбранный режим")
    check(w.season_overlay.season_id == "halloween" and w.season_overlay.is_animating(),
          "сигнал theme_changed применил сезон к MainWindow")
    # вернём снег для итогового состояния/скриншота
    sp.set_season_mode("new_year")
    pump(200)
    check(w.season_overlay.season_id == "new_year", "можно вернуться к Новому году")


# ===========================================================================
# 4. Flet-карточка сезона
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
        content = getattr(x, "content", None)
        if content is not None:
            stack.append(content)
        for attr in ("controls", "actions", "destinations"):
            v = getattr(x, attr, None)
            if isinstance(v, (list, tuple)):
                stack.extend(v)


def run_flet_checks():
    print("\n=== 3. Flet: карточка сезона во вкладке «Вкусы» ===")
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None

    page = FakePage()
    app = fui.NocturneApp(page)

    prefs = app._tab_prefs()
    text = " ".join(str(x.value) for x in _walk(prefs)
                    if isinstance(x, ft.Text) and x.value)
    for needle in ("Сезонное оформление", "Авто по дате", "Выкл",
                   "❄ Новый год", "🎃 Хэллоуин", "20 дек", "24 окт"):
        check(needle in text, f"Flet-карточка содержит «{needle}»")

    season_label_set = {"Авто по дате", "Выкл", "❄ Новый год", "🎃 Хэллоуин"}
    # считаем именно кликабельные Container-кнопки (_btn), а не текст статуса,
    # который может совпадать с подписью активного режима.
    season_btns = []
    for c in _walk(prefs):
        if not isinstance(c, ft.Container) or getattr(c, "on_click", None) is None:
            continue
        inner = [x.value for x in _walk(c) if isinstance(x, ft.Text) and x.value]
        if inner and inner[0] in season_label_set:
            season_btns.append(inner[0])
    check(len(season_btns) == 4 and set(season_btns) == season_label_set,
          f"ровно 4 сезонные Flet-кнопки ({season_btns})")

    mode = app.set_season_mode("halloween")
    check(mode == "halloween"
          and store.load_prefs().get("season_mode") == "halloween",
          "Flet set_season_mode сохраняет halloween")
    rebuilt = " ".join(str(x.value) for x in _walk(app._tab_prefs())
                       if isinstance(x, ft.Text) and x.value)
    check("🎃 Хэллоуин" in rebuilt, "после выбора карточка перестраивается")

    app.set_season_mode("none")
    check(store.load_prefs().get("season_mode") == "none", "Flet выключает сезон")
    app.set_season_mode("auto")
    check(store.load_prefs().get("season_mode") == "auto", "Flet возвращает авто")


def main():
    os.makedirs(OUT, exist_ok=True)
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)
    qapp = QApplication.instance() or QApplication(sys.argv)  # noqa: F841
    try:
        run_date_mode_checks()
        run_desktop_checks()
        run_flet_checks()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("необработанное исключение в сценарии сезонов")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ СЕЗОНОВ ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
