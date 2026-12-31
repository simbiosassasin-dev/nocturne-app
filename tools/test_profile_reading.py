#!/usr/bin/env python3
"""Тест плавного компактного режима чтения стены в десктопном профиле.

Проверяет требования задачи:
* механика активна только при > 5 постах;
* гистерезис порогов скролла (вход > 320, выход < 160) и защита от дребезга;
* при входе плавно (QPropertyAnimation 240 мс, OutCubic) схлопываются
  верхний блок профиля (обложка/аватар/имя/настройки + форма поста) и правая
  колонка, появляется мини-плашка «Стена (N)» с кнопкой «Наверх»;
* при возврате ничего не остаётся залипшим в maximumHeight=0 / maximumWidth=0;
* удаление постов до <= 5 плавно возвращает полный вид.

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_home_read \\
    python -u tools/test_profile_reading.py
"""
import os
import shutil
import sys

TEST_HOME = "/tmp/opencode/nocturne_home_read"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import SIGNAL                  # noqa: E402
from PySide6.QtWidgets import QApplication          # noqa: E402
from PySide6.QtTest import QTest                    # noqa: E402

from core import store                             # noqa: E402
from desktop.views import ViewSignals              # noqa: E402
from desktop.profile_ui import ProfilePage          # noqa: E402

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def pump(ms=650):
    # 240 мс анимация + 300 мс settle-защита + запас.
    QTest.qWait(int(ms))


def seed_posts(n):
    p = store.load_profile()
    p["first_name"] = "Анна"
    p["last_name"] = "Соколова"
    p["posts"] = [{
        "id": f"read_{i}",
        "ts": 1_700_000_000 + i * 60,
        "text": f"Длинная запись стены номер {i}. " * 14,
    } for i in range(n)]
    store.save_profile(p)


def make_page():
    page = ProfilePage(ViewSignals())
    page.resize(1280, 900)
    page.show()
    QTest.qWait(120)
    page.reload()
    QTest.qWait(350)
    return page


def main():
    os.makedirs("/tmp/opencode", exist_ok=True)
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)
    app = QApplication.instance() or QApplication(sys.argv)  # noqa: F841

    # --- пороги зафиксированы в коде ---
    check(ProfilePage.READ_ENTER == 320, "порог входа в чтение = 320")
    check(ProfilePage.READ_EXIT == 160, "порог выхода (гистерезис) = 160")
    check(ProfilePage.READ_DURATION == 240, "длительность анимации = 240 мс")

    # --- <= 5 постов: режим чтения не включается ---
    print("\n=== Мало постов (<=5): полный вид всегда ===")
    seed_posts(3)
    page = make_page()
    check(page._wall_post_count == 3, "рендер стены насчитал 3 поста")
    check(page.reading_bar.isHidden(), "мини-плашка изначально скрыта")
    page._on_wall_scroll(500)
    QTest.qWait(300)
    check(page._reading_mode is False, "скролл вниз при 3 постах не включает чтение")
    check(page.profile_head.isVisible(), "шапка профиля остаётся видимой")
    check(page.composer_card.isVisible(), "форма поста остаётся видимой")
    check(page.right_col.isVisible(), "правая колонка остаётся видимой")
    check(page.reading_bar.isHidden(), "мини-плашка не появляется")

    # --- > 5 постов: вход в компактный режим ---
    print("\n=== 8 постов: скролл вниз → компактное чтение ===")
    seed_posts(8)
    page = make_page()
    check(page._wall_post_count == 8, "рендер стены насчитал 8 постов")
    bar0 = page.feed_scroll.verticalScrollBar()
    check(bar0.receivers(SIGNAL("valueChanged(int)")) > 0,
          "сигнал valueChanged скроллбара подключён к обработчику")

    page._on_wall_scroll(400)
    pump()
    check(page._reading_mode is True, "value=400 (>320) включает режим чтения")
    check(page.profile_head.isHidden(), "верхний блок профиля скрыт")
    check(page.composer_card.isHidden(), "форма создания поста скрыта")
    rc = page._right_panel()
    check(rc is not None and rc.isHidden(), "правая колонка виджетов скрыта")
    check(page.reading_bar.isVisible(), "мини-плашка появляется")
    check(page.rb_wall.text() == "Стена (8)", f"плашка показывает Стена (8): {page.rb_wall.text()!r}")
    check("Анна" in page.rb_name.text() or "Соколова" in page.rb_name.text(),
          f"плашка содержит имя: {page.rb_name.text()!r}")
    check(page.profile_head.maximumHeight() == 0,
          f"шапка схлопнута по maximumHeight=0 ({page.profile_head.maximumHeight()})")
    check(page.right_col.maximumWidth() == 0,
          f"колонка схлопнута по maximumWidth=0 ({page.right_col.maximumWidth()})")
    check(page.rb_top.text().startswith("↑"), "на плашке есть кнопка «↑ Наверх к профилю»")

    # --- защита от дребезга: события во время busy/settle не ломают состояние ---
    page._chrome_busy = True
    page._on_wall_scroll(10)
    check(page._reading_mode is True, "скролл-сигнал во время анимации не выключает режим")
    page._chrome_busy = False

    # --- возврат наверх: всё восстанавливается без залипших нулей ---
    print("\n=== Скролл наверх → полный вид ===")
    page._on_wall_scroll(100)
    pump()
    check(page._reading_mode is False, "value=100 (<160) выключает режим чтения")
    check(page.profile_head.isVisible(), "шапка профиля снова видна")
    check(page.composer_card.isVisible(), "форма поста снова видна")
    check(page.right_col.isVisible(), "правая колонка снова видна")
    check(page.reading_bar.isHidden(), "мини-плашка скрыта")
    check(page.profile_head.maximumHeight() == page._QWIDGET_MAX,
          f"maximumHeight шапки сброшен ({page.profile_head.maximumHeight()})")
    check(page.composer_card.maximumHeight() == page._QWIDGET_MAX,
          "maximumHeight формы поста сброшен")
    check(page.right_col.maximumWidth() > 100,
          f"maximumWidth колонки восстановлена ({page.right_col.maximumWidth()})")
    check(page.right_col.minimumWidth() > 0,
          f"minimumWidth колонки восстановлен ({page.right_col.minimumWidth()})")

    # --- кнопка «Наверх»: плавный скролл к 0 и возврат шапки ---
    print("\n=== Кнопка «↑ Наверх к профилю» ===")
    page._on_wall_scroll(400)
    pump()
    check(page._reading_mode is True, "повторно вошли в чтение")
    bar = page.feed_scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    QTest.qWait(120)
    page.scroll_wall_to_top()
    QTest.qWait(500)
    check(page._reading_mode is False, "кнопка возвращает полный режим")
    check(bar.value() == 0, f"стена плавно прокручена к началу (value={bar.value()})")
    check(page.profile_head.isVisible(), "шапка видна после кнопки")

    # --- удаление постов до <=5 автоматически возвращает полный вид ---
    print("\n=== Удаление постов до <=5 ===")
    seed_posts(6)
    page = make_page()
    page._on_wall_scroll(400)
    pump()
    check(page._reading_mode is True, "при 6 постах режим чтения активен")
    seed_posts(4)
    page.profile = store.load_profile()
    page.render_feed()
    pump()
    check(page._wall_post_count == 4, "после удаления осталось 4 поста")
    check(page._reading_mode is False, "режим чтения автоматически выключен")
    check(page.profile_head.isVisible(), "шапка автоматически возвращена")
    check(page.right_col.isVisible(), "колонка автоматически возвращена")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ РЕЖИМА ЧТЕНИЯ ПРОФИЛЯ ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
