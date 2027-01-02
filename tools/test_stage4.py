#!/usr/bin/env python3
"""Сценарный прогон Этапа 4 (+ регрессия Этапа 3).

Проверяет: умные подсказки стикеров по словам «привет»/«hello», обычные
эмодзи в чате/стене/статусе, выравнивание колонки «Друзья» с иконками и
индикаторами статуса, HUB из 5 слотов (ссылка + приложение), а также
поповер/полупрозрачный ввод/аватары/анимации Этапа 3.

Запуск: NOCTURNE_HOME=/tmp/opencode/nocturne_home4 QT_QPA_PLATFORM=wayland \
       venv/bin/python tools/test_stage4.py
"""
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer                   # noqa: E402
from PySide6.QtTest import QTest                        # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from core import hub, store                             # noqa: E402
from desktop.app import MainWindow                      # noqa: E402
from desktop.avatar_ui import Avatar                    # noqa: E402
from desktop.profile_ui import FriendRow                # noqa: E402
from desktop.sticker_ui import (EmojiCellButton, EmojiPicker,  # noqa: E402
                                StickerPicker)

OUT = "/tmp/opencode"
steps = []
notices = []
fails = []


def check(cond, text):
    status = "ok" if cond else "FAIL"
    print(f"[{status}] {text}")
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
    w.resize(1600, 980)
    w.show()
    w.signals.notify.connect(notices.append)

    # ---------- Этап 3: чат ----------

    def s1_open_chat():
        w.select("chat")
        page = w.pages["chat"]
        page.open_dialog("guide")
        check(page._hover_timer.interval() == 150, "hover-задержка поповера 150 мс")
        QTimer.singleShot(350, s2_send)

    def s2_send():
        page = w.pages["chat"]
        page.input_bar.input.setText("Hollow Guide, ты здесь?")
        page.send()
        # Ответ гида собирается в фоновом потоке и при медленной сети может
        # прийти заметно позже 1.6 c (проверка онлайна + поиск). Ждём реальный
        # аватар ответа, но не дольше 16 c, чтобы тест не вис вечно.
        budget = {"ms": 16000}

        def poll_reply():
            try:
                n = len(page.findChildren(Avatar))
            except Exception:
                n = 0
            if n >= 3 or budget["ms"] <= 0:
                s3_alpha()
                return
            budget["ms"] -= 300
            QTimer.singleShot(300, poll_reply)

        QTimer.singleShot(500, poll_reply)

    def s3_alpha():
        page = w.pages["chat"]
        page.input_bar.input.setFocus()
        page.input_bar.input.setText("печатаю в полупрозрачной панели…")
        QTimer.singleShot(320, s4_suggest)

    def s4_suggest():
        page = w.pages["chat"]
        a = page.input_bar.alpha
        check(abs(a - 0.68) < 0.05, f"панель ввода полупрозрачна при наборе ({a:.2f} ≈ 0.68)")
        avs = page.findChildren(Avatar)
        check(len(avs) >= 3, f"аватары в чате есть ({len(avs)} шт.)")

        # --- умные подсказки по словам ---
        page.input_bar.input.setText("привет")
        QTimer.singleShot(350, s5_suggest_hello)

    def s5_suggest_hello():
        page = w.pages["chat"]
        check(page.suggest.isVisible(), "подсказки видны для «привет»")
        chips = [page.suggest.row.itemAt(i).widget()
                 for i in range(page.suggest.row.count())]
        chips = [c for c in chips if c]
        titles = [c.toolTip() for c in chips]
        print("   подсказки «привет»:", titles)
        check(any("Привет" in t or "привет" in t for t in titles),
              "в подсказках есть стикер «Привет»")
        shot("stage4_chat_suggest.png", 100, s6_suggest_click)

    def s6_suggest_click():
        # клик по подсказке → стикер отправлен, полоска скрыта
        page = w.pages["chat"]
        chips = [page.suggest.row.itemAt(i).widget()
                 for i in range(page.suggest.row.count())]
        chips = [c for c in chips if c]
        if chips:
            QTest.mouseClick(chips[0], Qt.LeftButton)
        QTimer.singleShot(1400, s7_after_click)

    def s7_after_click():
        page = w.pages["chat"]
        pr = store.load_profile()
        thread = (pr.get("chats") or {}).get("guide") or []
        last = thread[-1] if thread else {}
        check(bool(last.get("sticker")), "клик по подсказке отправил стикер")
        check(page.input_bar.input.text() == "", "ввод очищен после отправки")
        QTimer.singleShot(350, s8_suggest_hide)

    def s8_suggest_hide():
        page = w.pages["chat"]
        page.input_bar.input.setText("hello")
        QTimer.singleShot(350, s9_suggest_hello)

    def s9_suggest_hello():
        page = w.pages["chat"]
        check(page.suggest.isVisible(), "подсказки видны для «hello» (EN)")
        chips = [page.suggest.row.itemAt(i).widget()
                 for i in range(page.suggest.row.count())]
        print("   подсказки «hello»:", [c.toolTip() for c in chips if c])
        page.input_bar.input.setText("а")
        QTimer.singleShot(300, s10_one_char)

    def s10_one_char():
        page = w.pages["chat"]
        check(not page.suggest.isVisible(), "1 символ — подсказок нет")
        page.input_bar.input.clear()
        page.input_bar.input.clearFocus()
        QTimer.singleShot(350, s11_popover)

    def s11_popover():
        page = w.pages["chat"]
        page._toggle_popover()
        QTimer.singleShot(350, s12_popover_tabs)

    def s12_popover_tabs():
        page = w.pages["chat"]
        check(page.popover.isVisible(), "поповер открыт")
        check(page.popover.parentWidget() is page, "поповер — дочерний виджет страницы")
        tabs = [b.text() for b in page.popover.grid.tab_buttons.values()]
        print("   вкладки поповера:", tabs)
        check(tabs[0].startswith("Соло (20)") and tabs[1].startswith("Дуэт (12)"),
              "вкладки паков «Соло (20)» / «Дуэт (12)»")
        check(any(t.startswith("Эмодзи") for t in tabs), "третья вкладка «Эмодзи»")
        check(page._app_filter, "фильтр клика вне установлен (поповер открыт)")
        check(abs(page.input_bar.alpha - 0.68) < 0.05,
              "панель полупрозрачна при открытом поповере")
        page.popover.grid.show_pack("emoji")
        QTimer.singleShot(300, s13_emoji_chat)

    def s13_emoji_chat():
        page = w.pages["chat"]
        heads = [l.text() for l in page.popover.grid.host.findChildren(QLabel)]
        print("   категории эмодзи:", [h for h in heads if h in
              ("Эмоции", "Жесты", "Музыка и игры", "Символы")])
        check("Эмоции" in heads and "Жесты" in heads,
              "эмодзи разбиты по категориям")
        btns = page.popover.grid.host.findChildren(EmojiCellButton)
        emoji_btns = [b for b in btns if b.pack == "emoji"]
        check(len(emoji_btns) >= 40, f"кнопок эмодзи достаточно ({len(emoji_btns)})")
        shot("stage4_popover_emoji.png", 150, s14_emoji_click)

    def s14_emoji_click():
        page = w.pages["chat"]
        btns = [b for b in page.popover.grid.host.findChildren(EmojiCellButton)
                if b.pack == "emoji"]
        before = page.input_bar.input.text()
        if btns:
            QTest.mouseClick(btns[0], Qt.LeftButton)
        QApplication.processEvents()
        after = page.input_bar.input.text()
        check(bool(btns) and len(after) > len(before),
              "эмодзи вставлено в строку ввода чата")
        check(page.popover.isVisible(), "поповер остался открытым после эмодзи")
        QTimer.singleShot(200, s15_outside_click)

    def s15_outside_click():
        # клик вне поповера (по списку диалогов) — закрывает его
        page = w.pages["chat"]
        QTest.mouseClick(page.dialogs,
                         Qt.LeftButton)
        QTimer.singleShot(350, s16_after_outside)

    def s16_after_outside():
        page = w.pages["chat"]
        check(not page.popover.isVisible(), "клик вне поповера закрыл его")
        check(not page._app_filter, "фильтр клика вне снят после закрытия")
        # клик по SVG-иконке — открытие/закрытие
        icon = page.input_bar.icon
        QTest.mouseClick(icon, Qt.LeftButton)
        QTimer.singleShot(300, s17_icon_click)

    def s17_icon_click():
        page = w.pages["chat"]
        check(page.popover.isVisible() and page._pop_pinned,
              "клик по SVG-иконке открыл поповер (pinned)")
        icon = page.input_bar.icon
        QTest.mouseClick(icon, Qt.LeftButton)
        QTimer.singleShot(350, s18_fade_race)

    def s18_fade_race():
        page = w.pages["chat"]
        check(not page.popover.isVisible(), "повторный клик закрыл поповер")
        # гонка fade_out/fade_in: stop() не эмитит finished — не должна
        # оставить полупрозрачный или скрытый поповер
        page.show_popover(pinned=True)
        page.hide_popover()
        page.show_popover(pinned=True)
        QTimer.singleShot(500, s19_fade_result)

    def s19_fade_result():
        page = w.pages["chat"]
        check(page.popover.isVisible(), "поповер виден после гонки анимаций")
        check(page.popover.graphicsEffect() is None,
              "эффект прозрачности снят после анимации (stop→fallback)")
        # в поле ввода ещё лежит эмодзи из s14 — для проверки «покоя»
        # очищаем текст и снимаем фокус (панель непрозрачна только без текста)
        page.input_bar.input.clear()
        page.input_bar.input.clearFocus()
        page.hide_popover()
        QTimer.singleShot(400, s20_rest_alpha)

    def s20_rest_alpha():
        page = w.pages["chat"]
        check(abs(page.input_bar.alpha - 1.0) < 0.05,
              f"панель непрозрачна в покое ({page.input_bar.alpha:.2f} = 1.0)")
        QTimer.singleShot(150, s21_profile)

    # ---------- Этап 4: профиль, друзья, стена, статус ----------

    def s21_profile():
        w.select("profile")
        p = w.pages["profile"]
        QTimer.singleShot(450, s22_friends)

    def s22_friends():
        p = w.pages["profile"]
        # выравнивание: карточка друзей вровень с блоком ввода поста
        comp_card = p.composer.parentWidget()
        # Заголовок карточки теперь содержит счётчик («ДРУЗЬЯ · 2»).
        fr_lbl = next(l for l in p.findChildren(QLabel)
                      if str(l.text() or "").startswith("ДРУЗЬЯ"))
        fr_card = fr_lbl.parentWidget()
        top = lambda wd: wd.mapTo(w, wd.rect().topLeft()).y()
        check(type(fr_card).__name__ == "QFrame" and fr_card.objectName() == "card",
              "колонка друзей — полноценная карточка (рамка на месте)")
        check(abs(top(comp_card) - top(fr_card)) <= 2,
              f"колонка «Друзья» вровень с блоком ввода ({top(comp_card)} == {top(fr_card)})")
        rows = p.findChildren(FriendRow)
        check(len(rows) == 2, f"строки друзей с мини-аватарами ({len(rows)} шт.)")
        dots = [r.findChildren(Avatar)[0]._dot for r in rows]
        print("   индикаторы статусов:", dots)
        check("online" in dots and "game" in dots,
              "индикаторы: зелёный — в сети, золотой — в игре")
        texts = [l.text() for l in p.findChildren(QLabel)]
        check("ОФЛАЙН" not in texts, "пустая категория «ОФЛАЙН» скрыта")
        check("—" not in texts, "висящий прочерк убран")
        check(p._friends_lbl.pixmap() is not None and not p._friends_lbl.pixmap().isNull(),
              "векторная иконка в заголовке «Друзья»")
        check(not w.friends_btn.icon().isNull(),
              "иконка «Друзья» в левом меню")
        shot("stage4_profile.png", 100, s23_post)

    def s23_post():
        p = w.pages["profile"]
        p.composer.setPlainText("Ночная запись со стикером 🌙")
        p._post_sticker = {"pack": "hollow_smile_solo", "id": "16_ulybnis"}
        p.update_attach_preview()
        p.publish()
        QTimer.singleShot(400, s24_track)

    def s24_track():
        p = w.pages["profile"]
        p.attach_track()               # → «Сейчас ничего не играет»
        # кнопка «Удалить» не обрезает текст
        dels = [b for b in p.findChildren(QPushButton) if b.objectName() == "delPost"]
        if dels:
            need = dels[0].fontMetrics().horizontalAdvance("✕ Удалить") + 32
            check(dels[0].width() >= need, f"кнопка «Удалить» не обрезается ({dels[0].width()} ≥ {need})")
        QTimer.singleShot(200, s25_wall_emoji)

    def s25_wall_emoji():
        p = w.pages["profile"]
        # эмодзи в запись на стене (через выборщик, подменённый на тесте)
        orig = StickerPicker.pick
        StickerPicker.pick = staticmethod(
            lambda parent=None, emoji=True: {"pack": "emoji", "id": "🔥"})
        p.attach_sticker()
        ok_fire = "🔥" in p.composer.toPlainText()
        # реакция-эмодзи на пост
        StickerPicker.pick = staticmethod(
            lambda parent=None, emoji=True: {"pack": "emoji", "id": "😱"})
        pid = (store.load_profile().get("posts") or [{}])[0].get("id")
        p.add_reaction(pid)
        StickerPicker.pick = orig
        QTimer.singleShot(400, s26_check_wall)

    def s26_check_wall():
        p = w.pages["profile"]
        check("🔥" in p.composer.toPlainText(), "эмодзи вставлено в запись стены")
        chips = [b.text() for b in p.findChildren(QPushButton)
                 if b.objectName() == "chip"]
        check(any("😱" in t for t in chips), f"реакция-эмодзи на стене ({chips})")
        QTimer.singleShot(150, s27_status_emoji)

    def s27_status_emoji():
        p = w.pages["profile"]
        orig = EmojiPicker.pick
        EmojiPicker.pick = staticmethod(lambda parent=None: "🌙")
        p.status_emoji()
        EmojiPicker.pick = orig
        saved = store.load_profile().get("status") or ""
        check("🌙" in saved, f"эмодзи вставлено в статус и сохранено ({saved!r})")
        QTimer.singleShot(250, s28_hub)

    # ---------- Этап 4: HUB ----------

    def s28_hub():
        # слот 1 — веб-ссылка, слот 2 — локальное приложение
        marker = os.path.join(OUT, "hub_marker.txt")
        if os.path.exists(marker):
            os.remove(marker)
        script = os.path.join(OUT, "hub_app.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\necho ok > {marker}\n")
        os.chmod(script, 0o755)
        hub.save_slot(0, {"type": "web", "title": "Hollow Wiki",
                          "url": "example.com", "icon": "globe"})
        hub.save_slot(1, {"type": "app", "title": "Тест-скрипт",
                          "path": script, "icon": "terminal"})
        slots = hub.load_slots()
        check(len(slots) == 5, f"HUB — ровно 5 слотов ({len(slots)})")
        check(hub.is_set(slots[0]) and hub.is_set(slots[1]),
              "настроены слоты: ссылка + приложение")
        w.hub_bar.reload()
        check(w.hub_bar.slots[0]._title() == "Hollow Wiki",
              "название слота отображается в панели")
        # запуск веб-слота → во встроенном браузере
        w.hub_bar._activate(0)
        # запуск приложения → маркерный файл
        w.hub_bar._activate(1)
        # пустой слот → уведомление
        w.hub_bar._activate(4)
        QTimer.singleShot(2600, s29_hub_check)

    def s29_hub_check():
        marker = os.path.join(OUT, "hub_marker.txt")
        check(os.path.isfile(marker), "слот-приложение запустился (маркер создан)")
        browser = w.services._browser
        ok_web = False
        if browser is not None:
            view = browser.views.get("hub_0")
            ok_web = view is not None and "example.com" in view.url().toString()
        check(ok_web, "слот-ссылка открылась во встроенном браузере")
        check(any("не настроен" in n for n in notices),
              "пустой слот даёт уведомление «не настроен»")
        # диалог настройки (без модального exec)
        from desktop.hub_ui import HubEditDialog
        dlg = HubEditDialog({"type": "web", "title": "", "url": "", "index": 2})
        dlg.title.setText("Hollow Chat")
        dlg.url.setText("hollow.smile")
        r = dlg.result()
        check(r["type"] == "web" and r["url"] == "hollow.smile",
              "диалог: веб-ссылка сохраняется как есть")
        dlg.kind.setCurrentIndex(1)
        dlg.path.setText("/usr/bin/true")
        r2 = dlg.result()
        check(r2["type"] == "app" and r2["path"] == "/usr/bin/true"
              and r2["url"] == "", "диалог: переключение типа на приложение")
        dlg.show()
        QTimer.singleShot(400, lambda: grab_dialog(dlg))

    def grab_dialog(dlg):
        dlg.grab().save(os.path.join(OUT, "stage4_hub_dialog.png"))
        steps.append("stage4_hub_dialog.png")
        dlg.close()
        QTimer.singleShot(300, s30_final)

    def s30_final():
        shot("stage4_final.png", 100, s31_assert)

    def s31_assert():
        print("NOTICES:", notices)
        check(any("Сейчас ничего не играет" in n for n in notices),
              "уведомление «Сейчас ничего не играет» (Этап 3)")
        check(any("запись опубликована" in n.lower() for n in notices),
              "публикация записи работает")
        print("SCREENSHOTS:", steps)
        if fails:
            print(f"\nПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
            for f in fails:
                print("  -", f)
        else:
            print("\nВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
        app.quit()

    QTimer.singleShot(1500, s1_open_chat)
    app.exec()
    print("DONE", "FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
