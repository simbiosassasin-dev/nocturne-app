#!/usr/bin/env python3
"""Сценарный прогон Этапа 6: Имя/Фамилия, плашки «Музыка» и «Группы».

Проверяет:
- диалог Имени/Фамилии → сохранение в profile.json и шапка профиля;
- плашка «МУЗЫКА»: + Добавить (копия mp3 в папку профиля), список,
  полный список в диалоге, клик → play_tracks (нижний плеер);
- плашка «ГРУППЫ»: + Создать (название/описание/аватар), список,
  страница блога в центре: пост с картинкой, редактирование, удаление;
- скрытие/возврат всей правой колонки при открытии/закрытии ВК.

Запуск: NOCTURNE_HOME=/tmp/opencode/nocturne_home6 QT_QPA_PLATFORM=wayland \
       venv/bin/python tools/test_stage6.py
"""
import json
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QTimer                       # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame, QLineEdit, QTextEdit  # noqa: E402

from core import paths, store                               # noqa: E402
from desktop.app import MainWindow                          # noqa: E402
from desktop.profile_ui import ColRow                       # noqa: E402

OUT = "/tmp/opencode"
FAKE_MP3 = os.path.join(OUT, "Hollow Artist - Night Ritual.mp3")
POST_IMG = os.path.join(ROOT, "assets", "ui", "sidebar_hollow_smile.png")
steps = []
notices = []
played = []
fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def shot(name, delay, nxt):
    # возврат в event loop: deleteLater отрабатывает — на скриншоте
    # не остаётся устаревших виджетов (пустая подсказка и т.п.)
    QApplication.processEvents()
    w.grab().save(os.path.join(OUT, name))
    steps.append(name)
    QTimer.singleShot(delay, nxt)


def modal():
    return QApplication.activeModalWidget()


def main():
    global w
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    w.signals.notify.connect(notices.append)

    # фиктивный mp3 с «Исполнитель - Название» в имени файла
    with open(FAKE_MP3, "wb") as f:
        f.write(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 512)

    def s1_start():
        w.resize(1600, 900)
        QTimer.singleShot(500, s2_name)

    # ---------- 1. Имя/Фамилия ----------

    def s2_name():
        w.select("profile")
        p = w.pages["profile"]
        check(p.full_name.text() == "Имя и фамилия не заданы",
              f"до редактирования — подсказка ({p.full_name.text()!r})")

        def fill():
            d = modal()
            check(d is not None and type(d).__name__ == "NameDialog",
                  "диалог Имени/Фамилии открыт")
            edits = d.findChildren(QLineEdit) if d else []
            if len(edits) >= 2:
                edits[0].setText("Иван")
                edits[1].setText("Петров")
            d.accept()

        QTimer.singleShot(150, fill)
        QTest.mouseClick(p.btn_edit_name, Qt.LeftButton)   # через кнопку ✎ Имя
        QTimer.singleShot(300, s3_name_done)

    def s3_name_done():
        p = w.pages["profile"]
        check(p.full_name.text() == "Иван Петров",
              f"Имя/Фамилия в шапке профиля ({p.full_name.text()!r})")
        data = store.load_json(paths.PROFILE, {})
        check(data.get("first_name") == "Иван" and data.get("last_name") == "Петров",
              f"сохранено в локальный профиль ({data.get('first_name')!r}, "
              f"{data.get('last_name')!r})")
        p.reload()                                # перечитывание из хранилища
        check(p.full_name.text() == "Иван Петров",
              "после reload Имя/Фамилия читаются из хранилища")
        shot("stage6_profile_name.png", 300, s4_music)

    # ---------- 2. Плашка «МУЗЫКА» ----------

    def s4_music():
        p = w.pages["profile"]
        check(p.right_col.isVisible(), "правая колонка видна по умолчанию")
        check(p.music_list.count() == 0, "список музыки пуст до добавления")
        p.add_music([FAKE_MP3])                    # минуя файловый диалог
        music = p.profile.get("music") or []
        check(len(music) == 1, f"трек добавлен в личную музыку ({len(music)})")
        t = music[0] if music else {}
        check(str(t.get("url", "")).startswith(paths.PROFILE_MUSIC),
              f"файл скопирован в папку профиля ({t.get('url')})")
        check(os.path.isfile(t.get("url") or ""), "скопированный файл существует")
        check(t.get("title") == "Night Ritual" and t.get("artist") == "Hollow Artist",
              f"разбор имени файла «Исполнитель - Название» "
              f"({t.get('artist')!r} - {t.get('title')!r})")
        check(p.music_list.count() == 1, f"строка в плашке ({p.music_list.count()})")
        check("1 треков" in p.music_hint.text(), f"подпись списка ({p.music_hint.text()!r})")
        check(p.music_more.isVisible(), "кнопка «Открыть полный список» видна")

        def close_full():
            d = modal()
            check(d is not None and type(d).__name__ == "MusicFullDialog",
                  "полный список музыки открыт")
            if d is not None:
                check(d.listw.count() == 1, f"в полном списке 1 трек ({d.listw.count()})")
                d.close()

        QTimer.singleShot(150, close_full)
        p.open_music_full()
        QTimer.singleShot(250, s5_play)

    def s5_play():
        p = w.pages["profile"]
        # клик по треку → нижний плеер (обработчик приложения отключён,
        # чтобы тест не запускал mpv)
        w.signals.play_tracks.disconnect(w.play_tracks)
        w.signals.play_tracks.connect(
            lambda items, idx: played.append((list(items), int(idx))))
        row_w = p.music_list.itemAt(0).widget()
        check(isinstance(row_w, ColRow), "строка трека — ColRow")
        QTest.mouseClick(row_w, Qt.LeftButton)
        QTimer.singleShot(300, s5b_played)

    def s5b_played():
        check(len(played) == 1, f"клик по треку → play_tracks ({len(played)})")
        if played:
            items, idx = played[0]
            check(idx == 0 and items and items[0].get("title") == "Night Ritual",
                  f"в плеер ушёл трек из профиля ({items[0].get('title') if items else '?'})")
        shot("stage6_music.png", 300, s6_group)

    # ---------- 3. Плашка «ГРУППЫ» и блог ----------

    def s6_group():
        p = w.pages["profile"]
        check(p.groups_list.count() == 0, "список групп пуст до создания")

        def fill():
            d = modal()
            check(d is not None and type(d).__name__ == "GroupDialog",
                  "диалог создания группы открыт")
            if d is not None:
                edits = d.findChildren(QLineEdit)
                texts = d.findChildren(QTextEdit)
                if edits:
                    edits[0].setText("Ночной дневник")
                if texts:
                    texts[0].setPlainText("Блог для ночных записей")
                d.avatar_path = POST_IMG           # аватар (опционально)
            d.accept()

        QTimer.singleShot(150, fill)
        p.create_group()                           # блокируется до accept
        QTimer.singleShot(500, s7_group_page)

    def s7_group_page():
        p = w.pages["profile"]
        gp = w.pages["group"]
        profile = store.load_profile()
        check(len(profile.get("groups") or []) == 1, "группа сохранена в профиль")
        g = profile["groups"][0]
        check(g["name"] == "Ночной дневник" and g["desc"] == "Блог для ночных записей",
              f"название и описание группы ({g['name']!r})")
        check(os.path.isfile(g.get("avatar") or ""),
              f"аватар скопирован в папку группы ({g.get('avatar')})")
        check(str(paths.PROFILE_GROUPS) in str(g.get("avatar")),
              "аватар лежит в profile_groups/")
        check(p.groups_list.count() == 1, "строка группы в плашке «ГРУППЫ»")
        check(w.stack.currentWidget() is gp,
              "клик по группе → страница блога в центральной области")
        check("Ночной дневник" in gp.title, f"заголовок страницы ({gp.title!r})")
        check(gp.name_lbl.text() == "Ночной дневник", "название в шапке страницы")

        # --- публикация поста: текст + картинка ---
        gp.composer.setPlainText("Первая запись блога")
        gp.attach_image(POST_IMG)                  # без файлового диалога
        gp.publish()
        group = store.profile_group(store.load_profile(), gp._gid)
        posts = group.get("posts") or []
        check(len(posts) == 1, f"запись опубликована ({len(posts)})")
        post = posts[0] if posts else {}
        check(post.get("text") == "Первая запись блога", "текст записи сохранён")
        check(os.path.isfile(post.get("image") or ""),
              "картинка записи скопирована в папку группы")
        check(post.get("author") == "Иван Петров",
              f"автор — Имя Фамилия ({post.get('author')!r})")
        cards = [f for f in gp.findChildren(QFrame)
                 if f.objectName() == "postCard"]
        check(len(cards) >= 1, f"карточка поста в ленте ({len(cards)})")
        # Счётчики подписчиков и записей объединены в один stats_lbl.
        check("записей: 1" in gp.stats_lbl.text(),
              f"счётчик записей в шапке ({gp.stats_lbl.text()!r})")
        shot("stage6_group.png", 300, s8_edit)

    def s8_edit():
        gp = w.pages["group"]
        group = store.profile_group(store.load_profile(), gp._gid)
        pid = group["posts"][0]["id"]
        gp.edit_post(pid)
        check(gp.composer.toPlainText() == "Первая запись блога",
              "редактирование: текст перенесён в композер")
        check(gp.pub_btn.text() == "Сохранить", "кнопка переключена в «Сохранить»")
        gp.composer.setPlainText("Первая запись (обновлена)")
        gp.publish()
        group = store.profile_group(store.load_profile(), gp._gid)
        check(group["posts"][0]["text"] == "Первая запись (обновлена)",
              "запись отредактирована и сохранена")
        check(bool(group["posts"][0].get("edited")), "пометка об изменении записи")
        gp.delete_post(pid)
        group = store.profile_group(store.load_profile(), gp._gid)
        check(len(group.get("posts") or []) == 0, "запись удалена")
        # запись для финального скриншота
        gp.composer.setPlainText("Ночная запись после ритуала")
        gp.publish()
        group = store.profile_group(store.load_profile(), gp._gid)
        check(len(group.get("posts") or []) == 1, "новая запись на месте")
        QTimer.singleShot(300, s9_vk)

    # ---------- 4. Правая колонка и панель ВК ----------

    def s9_vk():
        w.select("profile")
        p = w.pages["profile"]
        check(p.right_col.isVisible() and p._friends_card.isVisible(),
              "правая колонка целиком видна до открытия ВК")
        w.services.open_service("vk")
        QTimer.singleShot(2500, s10_vk_hidden)

    def s10_vk_hidden():
        p = w.pages["profile"]
        b = w.services._browser
        check(b is not None and b.isVisible(), "панель сервисов открыта справа")
        check(p.right_col.isHidden(),
              "правая колонка (Друзья·Музыка·Группы) скрыта целиком")
        first_music = p.music_list.itemAt(0).widget() if p.music_list.count() else None
        first_group = p.groups_list.itemAt(0).widget() if p.groups_list.count() else None
        check(not p._friends_card.isVisible()
              and (first_music is None or not first_music.isVisible())
              and (first_group is None or not first_group.isVisible()),
              "карточки колонки не видны при открытой панели ВК")
        check(p.full_name.isVisible(),
              "шапка профиля (Имя/Фамилия) при этом остаётся видимой")
        shot("stage6_vk_hidden.png", 300, s11_vk_close)

    def s11_vk_close():
        b = w.services._browser
        QTest.mouseClick(b.btn_close, Qt.LeftButton)
        QTimer.singleShot(700, s12_after_close)

    def s12_after_close():
        p = w.pages["profile"]
        check(p.right_col.isVisible(),
              "правая колонка возвращена после закрытия ВК")
        check(p._friends_card.isVisible() and p.music_list.count() == 1
              and p.groups_list.count() == 1,
              "все три карточки колонки на месте (Друзья·Музыка·Группы)")
        check(abs(w.center.width() - w.right_splitter.width()) <= 2,
              f"центральная область вернула ширину ({w.center.width()} vs {w.right_splitter.width()})")
        shot("stage6_final.png", 200, s_done)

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
