#!/usr/bin/env python3
"""Задача 4: видео-истории (галерея/камера) и их воспроизведение.

Покрывает:
* core/feed.py: определение видео, копирование без Pillow, media_type=video,
  отсутствие image_b64 у видео в sync-пакете;
* телефон: канал галереи MEDIA, кнопки «Галерея»/«Камера» в форме, медиа-
  диспетчер возвращает безопасный fallback без flet_video (пакет ленивый);
* десктоп: StoryViewerDialog переключается на QVideoWidget/QMediaPlayer для
  видео-истории, не двигает таймерный прогресс и переключает mute.

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_video \\
    python -u tools/test_video_stories.py
"""
import os
import shutil
import sys

TEST_HOME = "/tmp/opencode/nocturne_video"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image  # noqa: E402

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def main():
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    from core import feed

    print("\n=== 1. core видео-истории ===")
    check(feed.is_video_path("a/b.MP4") and feed.is_video_path("c.mov")
          and feed.is_video_path("d.webm") and feed.is_video_path("e.mkv"),
          "видео-расширения распознаются (mp4/mov/webm/mkv)")
    check(not feed.is_video_path("a.png"), "картинка не считается видео")

    mp4 = os.path.join(TEST_HOME, "clip.MP4")
    with open(mp4, "wb") as f:
        f.write(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4000)
    story = feed.create_story(image_path=mp4, text="видео", include_track=False)
    check(story["media_type"] == "video", "создана видео-история media_type=video")
    check(os.path.splitext(story["image"])[1] == ".mp4", "расширение .mp4 сохранено")
    check(os.path.isfile(story["image"]), "видеофайл скопирован в медиакаталог")
    check(story["image_bytes"] > 4000, "размер видео записан")

    wire = feed._wire_story(story)
    check(wire.get("media_type") == "video", "media_type уходит в sync")
    check("image_b64" not in wire, "видео не встраивается в base64-пакет")

    # видео с неподдерживаемым расширением, но ftyp-брендом → .mp4
    weird = os.path.join(TEST_HOME, "clip.bin")
    with open(weird, "wb") as f:
        f.write(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 100)
    path, _w, _h, size = feed.save_video_media(weird, TEST_HOME, "weird")
    check(path.endswith(".mp4"), "видео по ftyp-магии сохраняется как .mp4")

    # слишком большой файл отклоняется
    big = os.path.join(TEST_HOME, "big.mp4")
    with open(big, "wb") as f:
        f.write(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 1024)
    try:
        feed.save_video_media(big, TEST_HOME, "big", max_bytes=128)
        check(False, "большое видео отклоняется лимитом")
    except ValueError:
        check(True, "большое видео отклоняется лимитом")

    # фото по-прежнему остаётся изображением
    png = os.path.join(TEST_HOME, "p.png")
    Image.new("RGB", (640, 480), (110, 20, 30)).save(png)
    img_story = feed.create_story(image_path=png, text="фото", include_track=False)
    check(img_story["media_type"] == "image"
          and os.path.splitext(img_story["image"])[1] == ".webp",
          "фото-история остаётся image/webp")

    print("\n=== 2. телефон: конфиг галереи/камеры и fallback плеера ===")
    import flet as ft
    from phone import ui as fui
    check(fui.NocturneApp.PICK_CHANNELS["story_image"]["file_type"]
          == ft.FilePickerFileType.MEDIA,
          "галерея истории принимает фото и видео (MEDIA)")
    src = open(os.path.join(ROOT, "phone", "ui.py"), encoding="utf-8").read()
    check('self._btn("🖼 Галерея (фото/видео)"' in src, "в форме есть кнопка Галерея")
    check('"📷 Камера", self._open_camera_story' in src, "в форме есть кнопка Камера")
    check("flet_camera" in src and "flet_video" in src,
          "камера и видео подключаются лениво (flet_camera/flet_video)")

    # Ленивый видео-виджет: пакет flet_video в тестовом venv не установлен —
    # должен вернуться безопасный контейнер, а не исключение.
    bare = fui.NocturneApp.__new__(fui.NocturneApp)
    from desktop import themes as dthemes  # noqa: E402
    bare._palette = dthemes.active_palette()
    fb = bare._story_video_flet("/nonexistent/clip.mp4", height=300)
    check(isinstance(fb, ft.Container), "без flet_video возвращается fallback-контейнер")
    media = bare._story_media_flet({"image": "/x/y.mp4", "media_type": "video"}, 300)
    check(isinstance(media, ft.Container), "диспетчер видео отдаёт fallback")
    img_media = bare._story_media_flet({"image": png, "media_type": "image"}, 200)
    check(isinstance(img_media, ft.Image), "диспетчер фото отдаёт ft.Image")

    print("\n=== 3. десктоп: видео-режим StoryViewerDialog ===")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication(sys.argv)
    from desktop.feed_ui import StoryViewerDialog
    dlg = StoryViewerDialog(author_id="me")
    dlg.stories = feed.active_stories("me")
    check(len(dlg.stories) >= 1, "истории доступны просмотрщику")
    video_idx = next((i for i, s in enumerate(dlg.stories)
                      if s.get("media_type") == "video"), 0)
    dlg.load_index(video_idx)
    QTest.qWait(120)
    check(dlg._is_video is True, "просмотрщик определил видео-историю")
    check(dlg.video_widget.isVisible() and not dlg.image_lbl.isVisible(),
          "показан QVideoWidget, QLabel картинки скрыт")
    check(dlg.btn_video_mute.isVisible(), "кнопка mute видна для видео")
    check(dlg.player.source().isLocalFile(), "QMediaPlayer получил локальный файл")
    # таймерный прогресс для видео не двигает elapsed (им рулит player)
    before = dlg.elapsed_ms
    dlg._tick()
    check(dlg.elapsed_ms == before, "_tick не накручивает время для видео")
    muted_before = dlg.audio_output.isMuted()
    dlg._toggle_video_mute()
    check(dlg.audio_output.isMuted() != muted_before, "mute переключается")
    dlg.close()
    QTest.qWait(60)

    print("\n=== 4. зависимости и права Android ===")
    pp = open(os.path.join(ROOT, "phone", "pyproject.toml"), encoding="utf-8").read()
    req = open(os.path.join(ROOT, "phone", "requirements.txt"), encoding="utf-8").read()
    check("flet-video==1.2.0" in pp and "flet-camera==1.2.0" in pp,
          "flet-video/flet-camera объявлены в pyproject")
    check("flet-video==1.2.0" in req and "flet-camera==1.2.0" in req,
          "расширения есть в requirements.txt")
    check('"android.permission.CAMERA" = true' in pp
          and '"android.permission.RECORD_AUDIO" = true' in pp,
          "добавлены разрешения CAMERA и RECORD_AUDIO")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ ВИДЕО-ИСТОРИЙ ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
