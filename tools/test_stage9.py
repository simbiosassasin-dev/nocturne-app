#!/usr/bin/env python3
"""Сценарный автотест Этапа 9.

Плавное закрытие окна + переключатель тёмной/светлой темы + готическая
стилизация эмодзи в тёмной теме:

1. Темы (desktop/themes.py): две полноценные палитры — фирменная тёмная
   Nocturne и светлая «пергамент/алебастр» с тёмным текстом и
   бордово-золотыми акцентами; режим сохраняется в prefs.json
   (theme_mode), QSS мгновенно применяется ко всему окну.
2. Эмодзи (EmojiCellButton): в light — стандартный яркий цветной глиф
   шрифта; в dark — постобработка (насыщенность ~70% + холодный
   готический оттенок). Проверяется и чистая функция стилизации, и
   реальные грабы ячеек поповера в обеих темах.
3. Плавное закрытие (MainWindow.closeEvent): первое событие
   перехватывается, звук останавливается сразу, windowOpacity анимируется
   1.0 → 0.0 за 200 мс с OutCubic, по finished окно закрывается
   по-настоящему; _is_closing защищает от двойного клика; фоновые потоки
   синхронизации останавливаются, зависания нет.
4. Скриншоты обеих тем и вкладки эмодзи + программная проверка
   яркости/размеров/непустоты.

Запуск (из корня репозитория):
  QT_QPA_PLATFORM=wayland NOCTURNE_HOME=/tmp/opencode/nocturne_home9 \\
    python -u tools/test_stage9.py
"""
import json
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import shutil
import sys
import time

# --- Изолированный NOCTURNE_HOME: тест никогда не пишет в реальный профиль ---
TEST_HOME = "/tmp/opencode/nocturne_home9"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "wayland")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEasingCurve, Qt               # noqa: E402
from PySide6.QtGui import QImage                          # noqa: E402
from PySide6.QtTest import QTest                          # noqa: E402
from PySide6.QtWidgets import QApplication               # noqa: E402

from core import feed, paths, store                      # noqa: E402
from desktop import themes as dthemes                    # noqa: E402
from desktop.sticker_ui import (EMOJI_TAB, EmojiCellButton,  # noqa: E402
                                dark_emoji_pixmap,
                                image_mean_saturation,
                                stylize_emoji_image, emoji_glyph_image)

OUT = "/tmp/opencode"
SHOTS = []

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def pump(ms=120):
    QTest.qWait(int(ms))


def luma_of_png(path):
    from PIL import Image, ImageStat
    im = Image.open(path).convert("L").resize((160, 100))
    return float(ImageStat.Stat(im).mean[0])


# ===========================================================================
# 1. Палитры и переключение режима
# ===========================================================================

def run_theme_checks():
    print("\n=== 1. Тёмная и светлая темы: палитры, QSS, prefs ===")
    # свежий дом → режим по умолчанию тёмный
    check(dthemes.active_mode() == dthemes.DARK_MODE,
          f"режим по умолчанию — dark ({dthemes.active_mode()})")

    dark = dthemes.active_palette("gothic")
    for key in ("ink", "panel", "panel2", "gold", "blood", "bone", "ash", "glow"):
        check(bool(dark.get(key)), f"тёмная палитра содержит {key}")
    check(int(dark["ink"][1:3], 16) < 40, "тёмный фон действительно тёмный")
    check(int(dark["bone"][1:3], 16) > 180, "тёмный текст — светлый")

    dark_qss = dthemes.qss("gothic", mode="dark")
    check(dark["ink"].lower() in dark_qss.lower(), "QSS dark содержит цвет фона")
    check("QMenu" in dark_qss and "QCheckBox" in dark_qss,
          "QSS включает меню и чекбоксы (светлая тема не ломает их)")

    # --- переключение в светлую ---
    mode = dthemes.set_mode("light")
    check(mode == "light", "set_mode('light') возвращает light")
    check(store.load_prefs().get("theme_mode") == "light",
          "theme_mode='light' сохранён в prefs (через store)")
    with open(paths.PREFS, "r", encoding="utf-8") as f:
        on_disk = json.load(f)
    check(on_disk.get("theme_mode") == "light",
          "theme_mode='light' реально записан в prefs.json на диске")

    light = dthemes.active_palette("gothic")
    for key in ("ink", "panel", "panel2", "gold", "blood", "bone", "ash",
                "glow", "on_accent"):
        check(bool(light.get(key)), f"светлая палитра содержит {key}")

    def lum(hexcolor):
        r = int(hexcolor[1:3], 16); g = int(hexcolor[3:5], 16); b = int(hexcolor[5:7], 16)
        return 0.299 * r + 0.587 * g + 0.114 * b

    # Актуальная светлая тема — мягкий дымчато-лавандовый slate (коммит редизайна);
    # пороги снижены с пергаментных 200/220 до значений, гарантирующих светлый фон.
    check(lum(light["ink"]) > 180, f"светлый фон — slate ({light['ink']}, яркость {lum(light['ink']):.0f})")
    check(lum(light["panel"]) > 195, f"карточки — светлый туман ({light['panel']}, яркость {lum(light['panel']):.0f})")
    check(lum(light["bone"]) < 90, f"основной текст — тёмный ({light['bone']}, яркость {lum(light['bone']):.0f})")
    check(light["panel"].upper() != "#FFFFFF" and light["ink"].upper() != "#FFFFFF",
          "нет резкого чисто-белого фона (пергамент/алебастр)")
    check(lum(light["blood"]) < 110, f"акцент blood — тёмное бордо ({light['blood']})")
    check(lum(light["gold"]) < 150, f"акцент gold — античное тёмное золото ({light['gold']})")
    check(lum(light["on_accent"]) > 220, "текст на бордовых кнопках — светлый")
    check(light["ink"] != dark["ink"] and light["bone"] != dark["bone"],
          "светлая палитра отличается от тёмной")

    light_qss = dthemes.qss("gothic")
    check(light["ink"].lower() in light_qss.lower(), "QSS light содержит пергаментный фон")
    check(light["bone"].lower() in light_qss.lower(), "QSS light содержит тёмный текст")
    check(light["on_accent"].lower() in light_qss.lower(),
          "QSS light использует контрастный текст на акцентных кнопках")

    # остальные акцентные схемы тоже получают светлые варианты
    for tid in ("cathedral", "velvet", "emerald"):
        p = dthemes.active_palette(tid)
        check(lum(p["ink"]) > 180 and lum(p["bone"]) < 90,
              f"светлый вариант схемы {tid} читаем (фон светлый, текст тёмный)")

    # возврат в тёмную + сохранение
    dthemes.set_mode("dark")
    check(store.load_prefs().get("theme_mode") == "dark",
          "возврат в dark сохраняется в prefs.json")
    check(dthemes.active_mode() == "dark", "активный режим снова dark")


# ===========================================================================
# 2. Готическая стилизация эмодзи (чистые функции)
# ===========================================================================

def run_emoji_core_checks():
    print("\n=== 2. Эмодзи: постобработка тёмной темы ===")
    ch = "🔥"
    raw = emoji_glyph_image(ch, 96)
    check(not raw.isNull() and raw.width() == 96, "глиф эмодзи отрендерен в QImage")

    styled = stylize_emoji_image(raw)
    check(not styled.isNull() and styled.size() == raw.size(),
          "стилизованное изображение того же размера")

    raw_bits = bytes(raw.constBits())
    st_bits = bytes(styled.constBits())
    check(raw_bits != st_bits, "пиксели стилизованного эмодзи отличаются от исходных")

    s_raw = image_mean_saturation(raw)
    s_styled = image_mean_saturation(styled)
    check(s_raw > 0.4, f"исходный эмодзи насыщенный ({s_raw:.3f})")
    check(s_styled < s_raw * 0.85,
          f"насыщенность снижена до ~70% ({s_raw:.3f} → {s_styled:.3f})")
    check(0.55 <= s_styled / max(s_raw, 1e-6) <= 0.85,
          f"фактор насыщенности около 0.70 ({s_styled / max(s_raw, 1e-6):.2f})")

    # альфа-канал не должен пострадать (читаемость/контуры сохраняются)
    check(len(raw_bits) == len(st_bits), "размер буфера не изменился")
    alpha_raw = raw_bits[3::4]
    alpha_st = st_bits[3::4]
    check(alpha_raw == alpha_st, "альфа-канал сохранён полностью (контуры глифа целы)")

    # холодный сдвиг: у стилизованного красный канал в среднем ниже синего
    def mean_rgb(bits):
        r = g = b = n = 0
        for i in range(0, len(bits), 4):
            if bits[i + 3] < 24:
                continue
            r += bits[i]; g += bits[i + 1]; b += bits[i + 2]; n += 1
        return (r / n, g / n, b / n) if n else (0, 0, 0)
    rr, rg, rb = mean_rgb(raw_bits)
    sr, sg, sb = mean_rgb(st_bits)
    check((sb - sr) > (rb - rr) + 2.0,
          f"добавлен холодный сине-стальной оттенок (R-B: {rr-rb:.1f} → {sr-sb:.1f})")

    pm = dark_emoji_pixmap("😀", 64)
    check(not pm.isNull() and pm.width() == 64, "кэшированный dark-полимап эмодзи готов")


# ===========================================================================
# 3. Desktop: переключатель, скриншоты, эмодзи-поповер, плавное закрытие
# ===========================================================================

def seed_demo_data():
    pr = store.load_profile()
    pr["first_name"] = "Анна"
    pr["last_name"] = "Соколова"
    store.save_profile(pr)
    feed.create_story(text="Ночной ритуал Stage 9",
                      sticker={"pack": "hollow_smile_solo", "id": "19_hollow_smile"},
                      include_track=False)
    feed.publish_post("Пост для скриншота темы: Лента круга",
                      sticker={"pack": "hollow_smile_solo", "id": "01_privet"})
    pr = store.load_profile()
    pr.setdefault("posts", []).append(
        {"id": "wall9_1", "ts": int(time.time()) - 100,
         "text": "Запись на стене для проверки светлой темы",
         "reactions": {"emoji/🔥": 1}, "comments": []})
    store.save_profile(pr)


def run_desktop_checks():
    global SHOTS
    print("\n=== 3. Desktop: темы, эмодзи-вкладка, плавное закрытие ===")
    from desktop.app import MainWindow

    seed_demo_data()

    w = MainWindow()
    w.show()
    w.resize(1500, 940)
    pump(900)

    # кнопка-переключатель в шапке
    check(hasattr(w, "btn_theme"), "кнопка переключения темы добавлена в шапку")
    check(w.btn_theme.text() in ("🌙", "☀️"), f"на кнопке иконка темы ({w.btn_theme.text()!r})")
    check(dthemes.active_mode() == "dark", "перед сценарием активна тёмная тема")
    check(w.btn_theme.text() == "☀️", "в тёмной теме кнопка показывает ☀️ (переключение на свет)")

    # --- тёмная тема: Лента ---
    w.select("feed")
    pump(700)
    dark_main = os.path.join(OUT, "stage9_dark_theme.png")
    w.grab().save(dark_main)
    SHOTS.append(dark_main)

    # --- эмодзи-поповер в тёмной теме ---
    chat = w.pages["chat"]
    w.select("chat")
    pump(300)
    chat.show_popover()
    pump(700)
    pop = chat.popover
    pop.grid.show_pack(EMOJI_TAB)
    pump(800)
    btns_dark = pop.findChildren(EmojiCellButton)
    check(len(btns_dark) == 131, f"во вкладке Эмодзи 131 кнопка ({len(btns_dark)})")
    dark_cell_sats = []
    for b in btns_dark[:12]:
        dark_cell_sats.append(image_mean_saturation(b.grab().toImage()))
    dark_cell_mean = sum(dark_cell_sats) / len(dark_cell_sats)
    check(dark_cell_mean < 0.62,
          f"тёмные ячейки приглушены постобработкой (средняя насыщенность {dark_cell_mean:.3f})")

    dark_emoji = os.path.join(OUT, "stage9_dark_emoji.png")
    dark_emoji_win = os.path.join(OUT, "stage9_dark_emoji_window.png")
    pop.grab().save(dark_emoji)
    w.grab().save(dark_emoji_win)
    SHOTS += [dark_emoji, dark_emoji_win]

    # --- переключение на светлую через реальный клик по кнопке ---
    QTest.mouseClick(w.btn_theme, Qt.LeftButton)
    pump(700)
    check(dthemes.active_mode() == "light", "клик по кнопке переключил в light")
    check(store.load_prefs().get("theme_mode") == "light", "light сохранён в prefs.json после клика")
    check(w.btn_theme.text() == "🌙", "в светлой теме кнопка показывает 🌙")
    check(dthemes.LIGHT_NEUTRAL["ink"].lower() in w.styleSheet().lower(),
          "QSS светлой темы (актуальный slate-токен) применён к окну мгновенно")

    # эмодзи в светлой теме: стандартный яркий рендер
    pop = w.pages["chat"].popover
    pop.grid.show_pack(EMOJI_TAB)
    pump(800)
    btns_light = pop.findChildren(EmojiCellButton)
    check(len(btns_light) == 131, "после переключения темы эмодзи-вкладка снова собрана (131)")
    light_cell_sats = []
    for b in btns_light[:12]:
        light_cell_sats.append(image_mean_saturation(b.grab().toImage()))
    light_cell_mean = sum(light_cell_sats) / len(light_cell_sats)
    check(light_cell_mean > dark_cell_mean + 0.08,
          f"светлые эмодзи заметно ярче тёмных ({dark_cell_mean:.3f} → {light_cell_mean:.3f})")
    check(light_cell_mean > 0.55,
          f"светлые эмодзи остаются яркими/насыщенными ({light_cell_mean:.3f})")

    light_emoji = os.path.join(OUT, "stage9_light_emoji.png")
    light_emoji_win = os.path.join(OUT, "stage9_light_emoji_window.png")
    pop.grab().save(light_emoji)
    w.grab().save(light_emoji_win)
    SHOTS += [light_emoji, light_emoji_win]

    # --- светлая тема: Лента ---
    w.select("feed")
    pump(700)
    light_main = os.path.join(OUT, "stage9_light_theme.png")
    w.grab().save(light_main)
    SHOTS.append(light_main)

    # --- объективная проверка яркости обеих тем ---
    ld = luma_of_png(dark_main)
    ll = luma_of_png(light_main)
    check(ld < 90, f"тёмный скриншот действительно тёмный (яркость {ld:.0f})")
    check(ll > 150, f"светлый скриншот действительно светлый (яркость {ll:.0f})")
    check(ll - ld > 90, f"темы резко различаются по яркости ({ld:.0f} vs {ll:.0f})")
    check(luma_of_png(dark_emoji_win) < 90, "окно с тёмным эмодзи-поповером тёмное")
    check(luma_of_png(light_emoji_win) > 150, "окно со светлым эмодзи-поповером светлое")

    # --- возврат в тёмную (через программный API) ---
    w.set_theme_mode("dark")
    pump(400)
    check(dthemes.active_mode() == "dark" and w.btn_theme.text() == "☀️",
          "set_theme_mode('dark') возвращает тёмную тему и иконку ☀️")

    # --- плавное закрытие (последним, т.к. окно реально закроется) ---
    check(not getattr(w, "_is_closing", False), "до close() анимация закрытия не активна")
    w.close()  # первое событие перехватывается
    check(getattr(w, "_is_closing", False), "первый close() запустил защиту _is_closing")
    anim = getattr(w, "_fade_anim", None)
    check(anim is not None, "создана QPropertyAnimation windowOpacity")
    if anim is not None:
        check(anim.duration() == 200, f"длительность анимации 200 мс ({anim.duration()})")
        check(abs(float(anim.startValue()) - 1.0) < 0.01, "стартовая opacity = 1.0")
        check(abs(float(anim.endValue()) - 0.0) < 0.01, "конечная opacity = 0.0")
        check(anim.easingCurve().type() == QEasingCurve.OutCubic,
              "кривая анимации — OutCubic")
    # двойной клик / повторный close не должны плодить анимации и падать
    anim_id = id(anim)
    w.close()
    w.close()
    check(id(getattr(w, "_fade_anim", None)) == anim_id,
          "повторные close() не пересоздают анимацию (защита двойного закрытия)")

    deadline = time.time() + 4.0
    while time.time() < deadline and not getattr(w, "_close_allowed", False):
        pump(40)
    check(getattr(w, "_close_allowed", False),
          "анимация завершилась и окно закрыто по-настоящему (_close_allowed)")
    pump(150)
    check(not w.isVisible(), "окно скрыто после плавного закрытия")
    srv = getattr(getattr(w, "manager", None), "server", None)
    check(srv is None or not getattr(srv, "running", False),
          "HTTP-сервер синхронизации остановлен при закрытии (нет зависших потоков)")

    # --- валидность всех скриншотов ---
    for path in SHOTS:
        check(os.path.isfile(path) and os.path.getsize(path) > 20_000,
              f"скриншот {os.path.basename(path)} сохранён ({os.path.getsize(path) if os.path.exists(path) else 0} Б)")
        img = QImage(path)
        check(not img.isNull() and img.width() >= 370 and img.height() >= 390,
              f"скриншот читается QImage {img.width()}x{img.height()}")
        # Полный семпл уменьшенной копии: шаг 4 по сетке 48×32 давал всего
        # 96 точек и ложно признавал тёмный эмодзи-поповер «однотонным»
        # (фон занимает большие площади). Порог 8 по-прежнему отсекает
        # пустой/заливочный скриншот, а реальный UI даёт десятки цветов.
        small = img.scaled(96, 64)
        colors = set()
        for y in range(small.height()):
            for x in range(small.width()):
                colors.add(small.pixelColor(x, y).rgb())
        check(len(colors) >= 8, f"скриншот не однотонный ({len(colors)} цветов)")


# ===========================================================================
# main
# ===========================================================================

def main():
    os.makedirs(OUT, exist_ok=True)
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    app = QApplication(sys.argv)  # QApplication — до создания виджетов

    try:
        run_theme_checks()
        run_emoji_core_checks()
        run_desktop_checks()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("необработанное исключение в сценарии Stage 9")

    print("\nSCREENSHOTS:")
    for s in SHOTS:
        print("  -", s)
    if fails:
        print(f"\nПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("\nВСЕ ПРОВЕРКИ ЭТАПА 9 ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
