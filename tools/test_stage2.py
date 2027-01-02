#!/usr/bin/env python3
"""Сценарный прогон Этапа 2: профиль (обложка/аватар/рамка/стена), чат, сайдбар."""
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
sys.path.insert(0, "/var/home/simbios/nocturne")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from core import assets_registry, store
from desktop.app import MainWindow

OUT = "/tmp/opencode"


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.resize(1384, 980)
    w.show()
    steps = []

    def shot(name, nxt, delay=500):
        w.grab().save(os.path.join(OUT, name))
        steps.append(name)
        QTimer.singleShot(delay, nxt)

    def step_profile():
        w.select("profile")
        p = w.pages["profile"]
        p.set_cover({"kind": "gradient", "value": "night"})
        p.set_avatar({"kind": "sticker", "pack": "hollow_smile_solo", "id": "16_ulybnis"})
        p.set_frame("neon")
        p.composer.setPlainText("Ночной ритуал начинается…")
        p._post_sticker = {"pack": "hollow_smile_solo", "id": "19_hollow_smile"}
        p._post_track = {"title": "Hollow Smile", "artist": "Nocturne",
                         "url": "https://example.com/hs.mp3", "source": "test"}
        p.update_attach_preview()
        p.publish()
        pid = store.load_profile()["posts"][0]["id"]
        p.react(pid, "hollow_smile_solo/01_privet")
        p.react(pid, "hollow_smile_solo/01_privet")
        p.react(pid, "hollow_smile_duo/06_ne_strashno")
        QTimer.singleShot(400, scroll_reactions)

    def scroll_reactions():
        p = w.pages["profile"]
        p.feed_scroll.verticalScrollBar().setValue(
            p.feed_scroll.verticalScrollBar().maximum())
        QTimer.singleShot(400, lambda: shot("stage2_reactions.png", step_profile_top))

    def step_profile_top():
        w.select("profile")
        p = w.pages["profile"]
        p.feed_scroll.verticalScrollBar().setValue(0)
        QTimer.singleShot(400, lambda: shot("stage2_profile.png", step_profile2))

    def step_profile2():
        p = w.pages["profile"]
        p.set_cover({"kind": "gradient", "value": "blood"})
        p.set_avatar({"kind": "sticker", "pack": "hollow_smile_duo", "id": "06_ne_strashno"})
        p.set_frame("blood")
        QTimer.singleShot(400, lambda: shot("stage2_profile2.png", step_profile3))

    def step_profile3():
        # своя картинка обложки со сдвигом + рамка «Готика» + аватар-картинка
        p = w.pages["profile"]
        art = assets_registry.sidebar_art_path()
        p.set_cover({"kind": "image", "path": art, "offset": -40})
        p.offset.setValue(-40)
        p.set_avatar({"kind": "sticker", "pack": "hollow_smile_solo", "id": "20_eto_ya"})
        p.set_frame("gothic")
        QTimer.singleShot(400, lambda: shot("stage2_profile3.png", step_chat_me))

    def step_chat_me():
        # открытие диалога через сигнал «друг кликнул»
        w.signals.open_chat.emit("me")
        QTimer.singleShot(400, step_chat_me_send)

    def step_chat_me_send():
        cp = w.pages["chat"]
        assert cp.fid == "me", f"open_chat не открыл диалог: {cp.fid}"
        cp.input_bar.input.setText("Заметка себе: купить пластинку")
        cp.send()
        QTimer.singleShot(500, lambda: shot("stage2_chat_self.png", step_chat_guide))

    def step_chat_guide():
        w.pages["chat"].open_dialog("guide")
        QTimer.singleShot(400, step_chat_guide_send)

    def step_chat_guide_send():
        cp = w.pages["chat"]
        cp.input_bar.input.setText("Hollow Guide, ты здесь?")
        cp.send()
        QTimer.singleShot(1700, lambda: shot("stage2_chat.png", step_sidebar_off))

    def step_sidebar_off():
        store.save_prefs({"sidebarBg": "off"})
        w.apply_theme()
        QTimer.singleShot(400, lambda: shot("stage2_sidebar_off.png", step_sidebar_on))

    def step_sidebar_on():
        store.save_prefs({"sidebarBg": "hollow"})
        w.apply_theme()
        QTimer.singleShot(400, step_settings)

    def step_settings():
        w.select("settings")
        QTimer.singleShot(400, lambda: shot("stage2_settings.png", finish))

    def finish():
        pr = store.load_profile()
        print("STEPS:", steps)
        print("PROFILE:", pr["nick"], "|", pr["status"], "| cover", pr["cover"],
              "| avatar", pr["avatar"], "| frame", pr["frame"])
        print("POSTS:", len(pr["posts"]),
              "| reactions:", pr["posts"][0].get("reactions") if pr["posts"] else None)
        print("CHAT me:", len((pr["chats"].get("me") or [])),
              "| guide:", len((pr["chats"].get("guide") or [])))
        print("SIDEBAR BG:", w.sidebar._bg is not None)
        app.quit()

    QTimer.singleShot(2000, step_profile)
    app.exec()
    print("DONE")


if __name__ == "__main__":
    main()
