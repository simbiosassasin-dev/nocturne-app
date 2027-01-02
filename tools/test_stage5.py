#!/usr/bin/env python3
"""Сценарный прогон: панель сервисов встроена в правую колонку сплиттера.

Проверяет:
- панель скрыта по умолчанию;
- клик по иконке сервиса в левом нижнем меню открывает панель справа;
- ширина панели ~45–50% окна (минимум 600 px), центр не сжат сильнее нормы;
- ширина меняется через разделитель (QSplitter);
- кнопка X скрывает панель и возвращает ширину центру;
- колонка «Друзья» профиля временно скрыта при открытии панели;
- масштаб 0.8 по умолчанию, кнопки −/+ в шапке, сброс по клику;
- страница VK без горизонтального скролла при масштабе 0.8 (если сеть).

Запуск: NOCTURNE_HOME=/tmp/opencode/nocturne_home5 QT_QPA_PLATFORM=wayland \
       venv/bin/python tools/test_stage5.py
"""
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import sys
import json

os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer                       # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel          # noqa: E402

from desktop.app import MainWindow                          # noqa: E402

OUT = "/tmp/opencode"
steps = []
notices = []
fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def shot(name, delay, nxt):
    w.grab().save(os.path.join(OUT, name))
    steps.append(name)
    QTimer.singleShot(delay, nxt)


def main():
    global w
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    w.signals.notify.connect(notices.append)

    def s1_start():
        # детерминированный размер окна (Wayland может открыть другим)
        w.resize(1600, 900)
        QTimer.singleShot(500, s2_default_hidden)

    def s2_default_hidden():
        w.select("profile")
        check(w.services._browser is None,
              "панель сервисов по умолчанию не создана/скрыта")
        card = w.pages["profile"]._friends_card
        check(card.isVisible(), "колонка «Друзья» видна до открытия панели")
        check(isinstance(w.right_splitter, type(w.right_splitter))
              and w.right_splitter.count() == 1,
              f"сплиттер содержит только центр ({w.right_splitter.count()} колонка)")
        # иконка сервиса в левом нижнем меню
        check(bool(w.services._buttons), f"иконки сервисов в левом меню ({len(w.services._buttons)})")
        QTimer.singleShot(200, s3_click_icon)

    def s3_click_icon():
        btn = w.services._buttons.get("vk") or next(iter(w.services._buttons.values()))
        QTest.mouseClick(btn, Qt.LeftButton)
        QTimer.singleShot(2500, s4_geometry)

    def s4_geometry():
        b = w.services._browser
        check(b is not None, "веб-панель создана по клику на иконку")
        check(b.isVisible(), "панель сервисов видна справа")
        check(b.parentWidget() is w.right_splitter,
              "панель — колонка главного сплиттера (не плавающее окно)")
        sizes = w.right_splitter.sizes()
        panel_w = b.width()
        win_w = w.width()
        print(f"   sizes={sizes}, panel={panel_w}, win={win_w}")
        # После развития профиля (HUB, статус, плотные карточки) рабочая
        # область сплиттера = окно минус левая навигация; проверяем долю
        # именно сплиттера, а не всего окна. Панель обязана открываться
        # комфортной ширины (не зажиматься в minimumWidth=320).
        split_w = max(1, w.right_splitter.width())
        check(panel_w >= 600, f"ширина панели ≥ 600 px ({panel_w})")
        check(0.40 * split_w <= panel_w <= 0.62 * split_w,
              f"панель ~половины рабочей области сплиттера "
              f"({panel_w} ≈ {panel_w / split_w:.0%} от {split_w})")
        check(w.center.width() >= 560,
              f"центральная область сохраняет читаемую ширину ({w.center.width()})")
        check(abs(sizes[0] - w.center.width()) <= 2
              and abs(sizes[1] - panel_w) <= 2,
              "sizes сплиттера соответствуют колонкам")
        # разделитель: ширина меняется перетаскиванием (через setSizes)
        check(w.right_splitter.handle(1) is not None,
              "разделитель между центром и панелью присутствует")
        w.right_splitter.setSizes([sizes[0] - 120, sizes[1] + 120])
        QTimer.singleShot(300, s5_after_resize)

    def s5_after_resize():
        b = w.services._browser
        sizes = w.right_splitter.sizes()
        check(abs(b.width() - sizes[1]) <= 2,
              f"панель подчиняется разделителю ({b.width()} == {sizes[1]})")
        # вернуть комфортную ширину
        w.right_splitter.setSizes([w.right_splitter.width() - w._service_panel_width(),
                                   w._service_panel_width()])
        card = w.pages["profile"]._friends_card
        check(not card.isVisible(),
              "колонка «Друзья» временно скрыта при открытой панели")
        shot("stage5_panel_open.png", 250, s6_zoom)

    def s6_zoom():
        b = w.services._browser
        # Актуальный дефолт — 0.65 (десктопный vk.ru влезает целиком).
        check(abs(b._zoom - 0.65) < 0.001, f"масштаб по умолчанию 0.65 ({b._zoom})")
        check(b.zoom_lbl.text() == "65%", f"подпись масштаба в шапке ({b.zoom_lbl.text()})")
        view = b.current_view()
        if view is not None:
            check(abs(view.zoomFactor() - 0.65) < 0.01,
                  f"zoomFactor страницы применён ({view.zoomFactor()})")
        QTest.mouseClick(b.btn_zoom_in, Qt.LeftButton)
        QTimer.singleShot(250, s7_zoom_in)

    def s7_zoom_in():
        b = w.services._browser
        check(abs(b._zoom - 0.75) < 0.001 and b.zoom_lbl.text() == "75%",
              f"кнопка «+»: масштаб 0.75 ({b._zoom}, {b.zoom_lbl.text()})")
        QTest.mouseClick(b.zoom_lbl, Qt.LeftButton)     # сброс к 100%
        QTest.mouseClick(b.btn_zoom_out, Qt.LeftButton)
        QTimer.singleShot(250, s8_zoom_reset)

    def s8_zoom_reset():
        b = w.services._browser
        check(abs(b._zoom - 0.9) < 0.001,
              f"сброс к 100%, затем «−» → 0.9 ({b._zoom})")
        b.zoom_set(0.8)
        QTimer.singleShot(150, s9_close)

    def s9_close():
        b = w.services._browser
        QTest.mouseClick(b.btn_close, Qt.LeftButton)
        QTimer.singleShot(500, s10_after_close)

    def s10_after_close():
        b = w.services._browser
        check(not b.isVisible(), "кнопка X скрыла панель сервисов")
        check(abs(w.center.width() - w.right_splitter.width()) <= 2,
              f"центральная область вернула ширину ({w.center.width()} == {w.right_splitter.width()})")
        card = w.pages["profile"]._friends_card
        check(card.isVisible(), "колонка «Друзья» возвращена после закрытия")
        shot("stage5_panel_closed.png", 300, s11_vk_load)

    def s11_vk_load():
        # повторное открытие: страница VK и проверка горизонтального скролла
        w.services.open_service("vk")
        b = w.services._browser
        QTimer.singleShot(600, lambda: poll_vk(b, 0))

    def poll_vk(b, n):
        view = b.views.get("vk")
        if view is None:
            check(False, "страница VK создана")
            QTimer.singleShot(200, s_final)
            return
        if n > 40:                                # ~20 c на загрузку
            print("[info] VK не загрузилась за отведённое время — пропуск проверки скролла")
            QTimer.singleShot(200, s_final)
            return
        if view.page().isLoading():
            QTimer.singleShot(500, lambda: poll_vk(b, n + 1))
            return
        # QtWebEngine отдаёт JS-массив как пустую строку — через JSON.stringify
        view.page().runJavaScript(
            "(function(){var d=document.documentElement;"
            "return d ? JSON.stringify([d.scrollWidth, window.innerWidth,"
            " location.href]) : '';})()",
            lambda r: vk_result(r))

    def vk_result(r, attempt=0):
        if not r:
            if attempt < 8:
                # страница ещё перестраивается (SPA-редирект vk.com → vk.ru)
                QTimer.singleShot(700, lambda: retry_vk(attempt + 1))
                return
            print("[info] JS не вернул результат — пропуск проверки скролла")
            QTimer.singleShot(200, s_final)
            return
        try:
            sw, iw, href = json.loads(r)
        except Exception:
            if attempt < 8:
                QTimer.singleShot(700, lambda: retry_vk(attempt + 1))
                return
            print(f"[info] неожиданный ответ JS: {r!r} — пропуск")
            QTimer.singleShot(200, s_final)
            return
        print(f"   VK: scrollWidth={sw}, innerWidth={iw}, url={href}")
        check(int(sw) <= int(iw) + 2,
              f"страница VK без горизонтального скролла при zoom 0.8 "
              f"({sw} ≤ {iw})")
        QTimer.singleShot(300, s_final)

    def retry_vk(attempt):
        b = w.services._browser
        view = b.views.get("vk") if b else None
        if view is None:
            s_final()
            return
        view.page().runJavaScript(
            "(function(){var d=document.documentElement;"
            "return d ? JSON.stringify([d.scrollWidth, window.innerWidth,"
            " location.href]) : '';})()",
            lambda r, a=attempt: vk_result(r, a))

    def s_final():
        shot("stage5_vk_panel.png", 150, s_done)

    def s_done():
        print("NOTICES:", notices)
        print("SCREENSHOTS:", steps)
        if fails:
            print(f"\nПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
            for f in fails:
                print("  -", f)
        else:
            print("\nВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
        app.quit()

    QTimer.singleShot(1500, s1_start)
    app.exec()
    print("DONE", "FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
