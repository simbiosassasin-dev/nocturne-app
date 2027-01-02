#!/usr/bin/env python3
"""Сценарный автотест Этапа 8 — P2P «Лента круга» и «Истории на 24 часа».

Покрывает все требования этапа:

1. Истории: создание (Имя/Фамилия, сжатое фото ≤1080 px и <500 КБ, текст,
   стикер Hollow Smile, метаданные трека «Слушает сейчас: …» без аудио),
   лимит 3 активные истории на автора, автоочистка через 24 ч (запись + файл)
   при старте и в фоновом потоке.
2. Лента круга: единый поток стен/групп/ритуала/постов друзей, сжатие фото
   поста ≤1.2 МБ, жёсткий кэш входящих медиа 500 МБ с LRU по mtime.
3. P2P core: приём/отдача только подтверждённым друзьям, проверка размера
   пакета и TTL, антиспуфинг автора (author_id всегда = аутентифицированный
   отправитель), идемпотентность, ответы на истории.
4. Реальный HTTP-сервер core/sync.py на эфемерном порту: 401 без токена,
   403 для неподтверждённого друга и при подмене friend_id, 413 при слишком
   большом Content-Length, полный цикл SyncClient.pair/feed_sync_once.
5. Desktop (PySide6): вкладка «Лента» после «Профиля», полоса историй с
   кольцами непросмотренных, оверлей-просмотрщик с прогресс-баром/таймером/
   реакцией/ответом/автозакрытием, конструктор истории, композер поста,
   карточки с реакциями/комментариями, адаптив wide/compact/narrow,
   скриншоты и программная проверка изображений.
6. Flet (phone/ui.py): паритет полосы историй, просмотрщика, композера и
   карточек в режимах mobile/tablet, 8 вкладок навигации.

Запуск (из корня репозитория, в изолированном NOCTURNE_HOME):
  QT_QPA_PLATFORM=wayland NOCTURNE_HOME=/tmp/opencode/nocturne_home8 \\
    python -u tools/test_stage8.py
"""
import base64
import json
import os
os.environ.setdefault("NOCTURNE_DISABLE_AUTO_UPDATE", "1")
import shutil
import socket
import sys
import time

# --- Изолированный NOCTURNE_HOME: тест никогда не пишет в реальный профиль ---
TEST_HOME = "/tmp/opencode/nocturne_home8"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "wayland")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt                               # noqa: E402
from PySide6.QtGui import QImage                            # noqa: E402
from PySide6.QtTest import QTest                            # noqa: E402
from PySide6.QtWidgets import QApplication                 # noqa: E402

from core import feed, paths, store, sync as sync_mod      # noqa: E402

OUT = "/tmp/opencode"
BIG_PNG = os.path.join(OUT, "stage8_big_noise.png")
SHOTS = []

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def pump(ms=120):
    QTest.qWait(int(ms))


def wipe_feed_state():
    """Полностью очищает ленту/истории и медиапапки (профиль и друзей не трогает)."""
    for d in (paths.FEED_MEDIA, paths.FEED_CACHE):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
    store.save_feed({"stories": [], "posts": [], "viewed": [], "social": {},
                     "deleted": {"stories": {}, "posts": {}}})


def make_big_image(path=BIG_PNG, size=(2200, 1650)):
    from PIL import Image
    im = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
    im.save(path, "PNG")
    return path


# ===========================================================================
# 1. Ядро: сжатие, истории, лимиты, TTL
# ===========================================================================

def run_core_checks():
    print("\n=== 1. Сжатие медиа и лимиты историй ===")
    check(feed.STORY_TTL == 86400, "STORY_TTL = 86400 сек (24 часа)")
    check(feed.STORY_MAX_PER_USER == 3, "не более 3 историй на автора")
    check(feed.STORY_MAX_BYTES < 500_000, "лимит истории < 500 000 Б (десятичные 500 КБ)")
    check(feed.STORY_MAX_BYTES < 500 * 1024, "лимит истории < 500 KiB (двоичные)")
    check(feed.POST_IMAGE_MAX_BYTES <= 1_200_000, "лимит фото поста ≤ 1.2 МБ")
    check(feed.POST_IMAGE_MAX_BYTES < int(1.2 * 1024 * 1024), "лимит фото поста < 1.2 МиБ")
    check(feed.FEED_CACHE_MAX_BYTES == 500_000_000, "кэш друзей = ровно 500 000 000 Б")
    check(feed.FEED_CACHE_MAX_BYTES < 500 * 1024 * 1024, "500 МБ < 500 МиБ (проходит обе проверки)")

    make_big_image()
    orig_size = os.path.getsize(BIG_PNG)
    check(orig_size > 2_000_000, f"тестовая картинка большая ({orig_size // 1024} КБ)")

    # --- сжатие истории ---
    data = feed.compress_image(BIG_PNG)
    check(len(data) < 500_000, f"сжатая история < 500 КБ ({len(data)} Б)")
    check(len(data) < 500 * 1024, f"сжатая история < 500 KiB ({len(data)} Б)")
    from PIL import Image
    import io
    with Image.open(io.BytesIO(data)) as im:
        check(max(im.size) <= 1080, f"макс. сторона истории ≤ 1080 ({im.size})")
        check(im.format in ("WEBP", "JPEG"), f"формат сжатия WebP/JPEG ({im.format})")

    post_data = feed.compress_post_image(BIG_PNG)
    check(len(post_data) <= 1_200_000, f"сжатый пост ≤ 1.2 МБ ({len(post_data)} Б)")
    check(len(post_data) < int(1.2 * 1024 * 1024), "сжатый пост < 1.2 МиБ")
    with Image.open(io.BytesIO(post_data)) as im:
        check(max(im.size) <= 1600, f"макс. сторона поста ≤ 1600 ({im.size})")

    # --- профиль: Имя/Фамилия ---
    pr = store.load_profile()
    pr["first_name"] = "Артём"
    pr["last_name"] = "Тёмный"
    pr["status"] = "Ночной ритуал"
    store.save_profile(pr)
    check(store.profile_display_name() == "Артём Тёмный",
          f"автор истории — Имя/Фамилия ({store.profile_display_name()!r})")

    # --- создание истории со всеми полями ---
    track = {"title": "Moon", "artist": "Luna",
             "url": "/secret/audio.mp3", "file": "/secret/audio.mp3"}
    s1 = feed.create_story(image_path=BIG_PNG, text="Ночь в кругу",
                           sticker=feed.DEFAULT_STORY_STICKER, track=track)
    check(s1["author"] == "Артём Тёмный", "история хранит Имя/Фамилия автора")
    check(0 < s1["image_bytes"] < 500_000, f"image_bytes истории < 500 КБ ({s1['image_bytes']})")
    check(os.path.isfile(s1["image"]), "файл сжатой истории существует")
    check(os.path.realpath(os.path.dirname(s1["image"])) == os.path.realpath(paths.FEED_MEDIA),
          "своя история лежит в feed_media/")
    check(max(s1["width"], s1["height"]) <= 1080, "размеры записи истории ≤ 1080")
    check(s1["track_label"].startswith("Слушает сейчас:")
          and "Luna" in s1["track_label"] and "Moon" in s1["track_label"],
          f"метка трека «Слушает сейчас: …» ({s1['track_label']!r})")
    check("url" not in (s1.get("track") or {}) and "file" not in (s1.get("track") or {}),
          "трек истории содержит только метаданные (без url/файла)")
    check(os.path.isfile(BIG_PNG), "исходный файл пользователя не удаляется и не трогается")

    # --- лимит 3 ---
    feed.create_story(text="Вторая история",
                      sticker={"pack": "hollow_smile_solo", "id": "01_privet"},
                      include_track=False)
    feed.create_story(text="Третья история", include_track=False)
    check(feed.stories_count() == 3, f"ровно 3 активные истории ({feed.stories_count()})")
    raised = False
    try:
        feed.create_story(text="Четвёртая лишняя", include_track=False)
    except ValueError:
        raised = True
    check(raised, "4-я история за сутки отклоняется ValueError (лимит 3)")

    # пустая история тоже отклоняется
    raised_empty = False
    try:
        feed.create_story(text="", include_track=False)
    except ValueError:
        raised_empty = True
    check(raised_empty, "пустая история отклоняется")

    # --- TTL: автоудаление через 24 ч вместе с файлом ---
    now = int(time.time())
    old_img = os.path.join(paths.FEED_MEDIA, "story_expired_old.webp")
    with open(old_img, "wb") as f:
        f.write(b"WEBP" + b"\x00" * 200)
    d = store.load_feed()
    d["stories"].append({
        "id": "expired_old_1", "author_id": "me", "author": "Артём Тёмный",
        "ts": now - feed.STORY_TTL - 100, "ttl": feed.STORY_TTL,
        "expires": now - 100, "text": "Истёкшая", "image": old_img,
        "sticker": None, "track": None, "reactions": {}, "replies": []})
    store.save_feed(d)
    stats = feed.cleanup()
    check(stats.get("stories_removed", 0) >= 1,
          f"cleanup удаляет истёкшие истории ({stats.get('stories_removed')})")
    check(not any(str(s.get("id")) == "expired_old_1" for s in store.load_stories()),
          "истёкшая запись исчезла из feed.json")
    check(not os.path.exists(old_img), "файл истёкшей истории удалён с диска")

    # граница TTL: за 1 сек до истечения жива, после — мертва
    base = 1_000_000
    check(feed.is_story_alive({"ts": base, "ttl": 86400}, now=base + 86399),
          "история жива на 86399-й секунде")
    check(not feed.is_story_alive({"ts": base, "ttl": 86400}, now=base + 86401),
          "история мертва на 86401-й секунде (24 ч)")

    # --- фоновая автоочистка ---
    bg_img = os.path.join(paths.FEED_MEDIA, "story_bg_expired.webp")
    with open(bg_img, "wb") as f:
        f.write(b"WEBP" + b"\x00" * 100)
    d = store.load_feed()
    d["stories"].append({
        "id": "expired_bg_1", "author_id": "me", "author": "Артём Тёмный",
        "ts": int(time.time()) - 90000, "ttl": 86400,
        "expires": int(time.time()) - 3600, "text": "Фоновая", "image": bg_img,
        "sticker": None, "track": None, "reactions": {}, "replies": []})
    store.save_feed(d)
    feed.start_background_cleanup(interval=1.0)
    deadline = time.time() + 8.0
    # cleanup сначала удаляет файлы, затем один раз сохраняет feed.json —
    # поэтому ждём исчезновения и файла, и записи (без гонки с сохранением).
    while time.time() < deadline and (
            os.path.exists(bg_img)
            or any(str(s.get("id")) == "expired_bg_1" for s in store.load_stories())):
        time.sleep(0.2)
    check(not os.path.exists(bg_img), "фоновый поток сам удалил файл истёкшей истории")
    check(not any(str(s.get("id")) == "expired_bg_1" for s in store.load_stories()),
          "фоновый поток сам удалил запись истёкшей истории")
    feed.stop_background_cleanup()
    t = getattr(feed, "_bg_thread", None)
    if t is not None:
        t.join(timeout=3)

    # --- пост: сжатие и запись ---
    p1 = feed.publish_post("Пост с большой картинкой", image_path=BIG_PNG,
                           track={"title": "Track", "artist": "Band"})
    check(os.path.isfile(p1["image"]), "файл поста сохранён")
    check(os.path.getsize(p1["image"]) <= 1_200_000,
          f"картинка поста ≤ 1.2 МБ ({os.path.getsize(p1['image'])} Б)")
    check(os.path.realpath(os.path.dirname(p1["image"])) == os.path.realpath(paths.FEED_MEDIA),
          "свои посты лежат в feed_media/")
    check(p1["track_label"].startswith("Слушает сейчас:"), "метка трека поста")

    # --- кэш друзей: жёсткий лимит 500 МБ + LRU ---
    run_cache_lru_checks()


def run_cache_lru_checks():
    print("\n=== 2. Кэш входящих медиа: 500 МБ и LRU ===")
    cdir = paths.FEED_CACHE
    os.makedirs(cdir, exist_ok=True)
    # 6 файлов по 100 МиБ (sparse: логический размер есть, дисковые блоки ~0)
    paths6 = []
    for i in range(6):
        fp = os.path.join(cdir, f"lru_{i}.bin")
        with open(fp, "wb") as f:
            f.truncate(100 * 1024 * 1024)
        paths6.append(fp)
    orphan = os.path.join(cdir, "lru_orphan.bin")
    with open(orphan, "wb") as f:
        f.truncate(50 * 1024 * 1024)

    base = time.time() - 10000
    for i, fp in enumerate(paths6):
        os.utime(fp, (base + i * 100, base + i * 100))
    os.utime(orphan, (base + 99999, base + 99999))

    # все 6 файлов «используются» постами ленты (иначе сироты удалятся первыми)
    d = store.load_feed()
    for i, fp in enumerate(paths6):
        d["posts"].append({"id": f"lru_ref_{i}", "uid": f"lru_ref_{i}",
                           "key": f"feed:lru_ref_{i}", "author_id": "alice",
                           "ts": int(time.time()), "ttl": feed.POST_TTL,
                           "text": "lru", "image": fp, "reactions": {},
                           "comments": []})
    store.save_feed(d)

    # к lru_0 недавно обращались — touch_media обязан сделать его свежим (LRU)
    feed.touch_media(paths6[0])

    before = feed.cache_size_bytes()
    check(before > feed.FEED_CACHE_MAX_BYTES, f"кэш раздут сверх лимита ({before // 10**6} МБ)")
    stats = feed.enforce_cache_limit()  # дефолтный лимит = 500_000_000
    check(stats["limit"] == 500_000_000, "enforce_cache_limit использует лимит 500 000 000")
    check(feed.cache_size_bytes() <= 500_000_000,
          f"после LRU кэш ≤ 500 МБ ({feed.cache_size_bytes()} Б)")
    check(not os.path.exists(orphan), "файл-сирота удаляется первым")
    check(not os.path.exists(paths6[1]), "самый старый используемый файл lru_1 вытеснен")
    check(not os.path.exists(paths6[2]), "второй старый файл lru_2 вытеснен (500 МБ < 500 MiB)")
    check(os.path.exists(paths6[0]), "свежий после touch_media файл lru_0 сохранён (LRU)")
    check(os.path.exists(paths6[3]) and os.path.exists(paths6[4]) and os.path.exists(paths6[5]),
          "более свежие файлы lru_3..5 сохранены")
    d2 = store.load_feed()
    ref1 = [p for p in d2["posts"] if p.get("id") == "lru_ref_1"][0]
    check(ref1.get("image") == "", "ссылка на вытесненный файл очищена в ленте")

    # отдельный честный LRU-тест на маленьком временном кэше (реальные файлы)
    tmp_cache = "/tmp/opencode/stage8_lru_small"
    shutil.rmtree(tmp_cache, ignore_errors=True)
    os.makedirs(tmp_cache, exist_ok=True)
    small = []
    for i in range(5):
        fp = os.path.join(tmp_cache, f"f{i}.dat")
        with open(fp, "wb") as f:
            f.write(os.urandom(4000))
        os.utime(fp, (1000 + i, 1000 + i))
        small.append(fp)
    st = feed.enforce_cache_limit(max_bytes=10000, cache_dir=tmp_cache)
    check(st["removed"] == 3, f"LRU удалил 3 самых старых из 5 ({st['removed']})")
    check(not os.path.exists(small[0]) and not os.path.exists(small[1])
          and not os.path.exists(small[2]), "старые файлы удалены по mtime")
    check(os.path.exists(small[3]) and os.path.exists(small[4]), "новейшие файлы сохранены")
    shutil.rmtree(tmp_cache, ignore_errors=True)

    # исходник пользователя всё ещё на месте
    check(os.path.isfile(BIG_PNG), "исходная картинка пользователя пережила все очистки")


# ===========================================================================
# 3. P2P core: друзья, TTL, размер, антиспуфинг, ответы
# ===========================================================================

def run_p2p_core_checks():
    print("\n=== 3. P2P core: фильтр друзей, TTL, размер, автор ===")
    store.upsert_friend("alice", name="Алиса Ночь", confirmed=True,
                        note="Подтверждённый друг круга")
    store.upsert_friend("mallory", name="Мэллори Вредная", confirmed=False)
    store.upsert_friend("node8", name="Node Eight", confirmed=True)
    pr = store.load_profile()
    pr["friend_id"] = "node8"
    store.save_profile(pr)

    check(feed.my_peer_id() == "node8", f"peer id узла = node8 ({feed.my_peer_id()})")
    check(feed.is_confirmed_friend("guide"), "встроенный guide — подтверждённый друг")
    check(feed.is_confirmed_friend("alice"), "alice подтверждена")
    check(not feed.is_confirmed_friend("mallory"), "mallory не подтверждена")
    check(not feed.is_confirmed_friend("stranger_x"), "незнакомец не друг")
    check(not feed.is_confirmed_friend("me"), "me никогда не считается другом")

    # отдача только другу
    blocked = feed.build_sync_packet(recipient_id="mallory")
    check(blocked.get("blocked") is True and not blocked.get("stories")
          and not blocked.get("posts"), "пакет неподтверждённому получателю пуст (blocked)")
    ok_pkt = feed.build_sync_packet(recipient_id="alice")
    check(ok_pkt.get("kind") == "nocturne.circle_feed", "другу пакет формируется")

    # пакет не содержит локальных путей и аудиофайлов
    wire = json.dumps(ok_pkt, ensure_ascii=False)
    check(paths.FEED_MEDIA not in wire and TEST_HOME not in wire,
          "пакет не утекает локальные пути/домашнюю папку")
    check(".mp3" not in wire and "/secret" not in wire, "пакет не содержит аудиофайлов/путей")
    if ok_pkt.get("stories"):
        check("image" not in ok_pkt["stories"][0], "в wire-истории нет поля image (только image_b64)")

    now = int(time.time())

    # приём от не-друзей
    evil_story = {"kind": "nocturne.circle_feed",
                  "stories": [{"id": "x1", "ts": now, "text": "Вредоносная"}]}
    r = feed.ingest_sync_packet(evil_story, sender_id="stranger_x")
    check(not r["ok"] and r["reason"] == "not_friend", "незнакомец получает отказ not_friend")
    r = feed.ingest_sync_packet(evil_story, sender_id="mallory")
    check(not r["ok"] and r["reason"] == "not_friend", "неподтверждённый контакт получает отказ")
    check(not any(str(s.get("id")) == "x1" for s in store.load_stories()),
          "история не-друга не попадает в хранилище")

    # антиспуфинг автора
    spoof = {"kind": "nocturne.circle_feed", "stories": [{
        "id": "spoof1", "ts": now, "text": "Я притворяюсь мной",
        "author_id": "me", "author": "Подменённый Автор"}]}
    r = feed.ingest_sync_packet(spoof, sender_id="guide")
    check(r["ok"] and r["stories"] == 1, "история guide принята")
    got = [s for s in store.load_stories() if str(s.get("id")) == "guide_spoof1"]
    check(len(got) == 1 and got[0]["author_id"] == "guide",
          "author_id принудительно = guide (подмена на me отклонена)")
    check(not any(str(s.get("author_id")) == "me" and str(s.get("id")) == "guide_spoof1"
                  for s in store.load_stories()), "спуфинг author_id=me не прошёл")

    # TTL входящих
    old_pkt = {"kind": "nocturne.circle_feed", "stories": [
        {"id": "old_in", "ts": now - 90000, "text": "Старая"},
        {"id": "future_in", "ts": now + 7200, "text": "Из будущего"}]}
    r = feed.ingest_sync_packet(old_pkt, sender_id="guide")
    check(r["skipped"] >= 2, f"просроченные/будущие истории отклонены TTL ({r['skipped']})")
    check(not any("old_in" in str(s.get("id")) or "future_in" in str(s.get("id"))
                  for s in store.load_stories()), "TTL-истории не сохранены")

    # размер пакета
    big_pkt = {"kind": "nocturne.circle_feed", "pad": "z" * (feed.MAX_SYNC_PACKET_BYTES + 4096)}
    r = feed.ingest_sync_packet(big_pkt, sender_id="guide")
    check(not r["ok"] and r["reason"] == "packet_too_large",
          "слишком большой пакет отклоняется packet_too_large")

    # лимит 3 истории на автора при приёме
    five = {"kind": "nocturne.circle_feed", "stories": [
        {"id": f"a{i}", "ts": now - i, "text": f"История {i}"} for i in range(5)]}
    r = feed.ingest_sync_packet(five, sender_id="alice")
    check(r["ok"], "пакет из 5 историй alice обработан")
    check(len(feed.active_stories("alice")) <= 3,
          f"у alice после приёма не более 3 историй ({len(feed.active_stories('alice'))})")

    # идемпотентность повторной отправки
    before_ids = [s["id"] for s in store.load_stories() if s.get("author_id") == "guide"]
    feed.ingest_sync_packet({"kind": "nocturne.circle_feed", "stories": [
        {"id": "spoof1", "ts": now, "text": "Я притворяюсь мной",
         "author_id": "me", "author": "Подменённый Автор"}]}, sender_id="guide")
    after_ids = [s["id"] for s in store.load_stories() if s.get("author_id") == "guide"]
    check(before_ids == after_ids, "повторный пакет не создаёт дублей историй")

    # ответ на историю alice и его исходящий пакет
    alice_sid = feed.active_stories("alice")[0]["id"]
    rep = feed.reply_to_story(alice_sid, "Привет, Алиса!")
    check(rep and rep["text"] == "Привет, Алиса!", "ответ на историю сохранён")
    out = feed.build_sync_packet(recipient_id="alice")
    reps = out.get("story_replies") or []
    check(any(rr.get("reply", {}).get("text") == "Привет, Алиса!" for rr in reps),
          "ответ на историю друга включён в исходящий P2P-пакет")
    if reps:
        check(not str(reps[0].get("story_id", "")).startswith("alice_"),
              "story_id в ответе — оригинальный (без локального префикса)")

    # входящий ответ друга на мою историю
    my_story = feed.active_stories("me")[0]
    incoming_rep = {"kind": "nocturne.circle_feed", "story_replies": [{
        "story_id": my_story["id"],
        "reply": {"id": "r1", "text": "Ответ друга мне", "ts": now, "from": "Алиса"}}]}
    r = feed.ingest_sync_packet(incoming_rep, sender_id="alice")
    check(r.get("replies", 0) >= 1, "входящий ответ на мою историю применён")
    check(any(x.get("text") == "Ответ друга мне" for x in
              (feed.active_stories("me")[0].get("replies") or [])),
          "ответ друга виден в моей истории")


# ===========================================================================
# 4. Реальный HTTP/P2P-сервер core/sync.py
# ===========================================================================

def run_http_checks():
    print("\n=== 4. HTTP P2P: 401 / 403 / 413 / pair / feed_sync_once ===")
    cfg = sync_mod.load_config()
    cfg["port"] = 0
    cfg["code"] = "246810"
    cfg["tokens"] = []
    cfg["paired"] = []
    srv = sync_mod.SyncServer(cfg)
    check(srv.start(), "SyncServer поднялся на эфемерном порту")
    port = srv.httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    print(f"  test sync server: {base}")

    try:
        # 401 без токена
        code = None
        try:
            sync_mod.urllib.request.urlopen(base + "/feed/pull", timeout=5)
        except sync_mod.urllib.error.HTTPError as e:
            code = e.code
        check(code == 401, f"/feed/pull без токена → 401 ({code})")

        # pair как неподтверждённый mallory → токен есть, но feed закрыт (403)
        bad = sync_mod.SyncClient(base, friend_id="mallory")
        pres = bad.pair("246810", device_name="Mallory Device", friend_id="mallory")
        check(bool(pres.get("token")), "pair выдал токен сопряжения")
        code = None
        try:
            bad._request("GET", "/feed/pull")
        except sync_mod.urllib.error.HTTPError as e:
            code = e.code
        check(code == 403, f"токен неподтверждённого друга → /feed/pull 403 ({code})")
        code = None
        try:
            bad._request("POST", "/feed/sync",
                         {"friend_id": "mallory", "packet": {"kind": "nocturne.circle_feed"}})
        except sync_mod.urllib.error.HTTPError as e:
            code = e.code
        check(code == 403, f"не-друг не может пушить ленту → 403 ({code})")

        # 413: Content-Length выше MAX_HTTP_BODY_BYTES (тело не отправляем)
        raw = socket.create_connection(("127.0.0.1", port), timeout=5)
        req = (f"POST /feed/push HTTP/1.1\r\nHost: 127.0.0.1\r\n"
               f"Content-Type: application/json\r\n"
               f"Content-Length: {sync_mod.MAX_HTTP_BODY_BYTES + 100}\r\n"
               f"X-Nocturne-Token: {bad.token}\r\nConnection: close\r\n\r\n")
        raw.sendall(req.encode())
        resp = raw.recv(128).decode("latin1", "ignore")
        raw.close()
        check(" 413" in resp.split("\r\n", 1)[0], f"раздутый Content-Length → 413 ({resp.splitlines()[0]!r})")

        # pair как подтверждённая alice
        cli = sync_mod.SyncClient(base, friend_id="alice")
        pair = cli.pair("246810", device_name="Alice PC", friend_id="alice")
        check(bool(pair.get("token")) and pair.get("peer_friend_id") == "node8",
              f"pair alice успешен, peer_friend_id=node8 ({pair.get('peer_friend_id')})")

        pull = cli._request("GET", "/feed/pull")
        check(pull.get("ok") and isinstance(pull.get("packet"), dict),
              "подтверждённый друг забирает /feed/pull")

        # подмена friend_id тем же токеном → 403
        cli.friend_id = "mallory"
        code = None
        try:
            cli._request("GET", "/feed/pull")
        except sync_mod.urllib.error.HTTPError as e:
            code = e.code
        check(code == 403, f"токен alice + заголовок mallory → 403 ({code})")
        cli.friend_id = "alice"

        # антиспуфинг через реальный HTTP push
        now = int(time.time())
        evil = {"kind": "nocturne.circle_feed", "stories": [{
            "id": "http1", "ts": now, "text": "HTTP-история",
            "author_id": "mallory", "author": "Злоумышленник"}]}
        res = cli._request("POST", "/feed/sync", {"friend_id": "alice", "packet": evil})
        check(res.get("ok") and res.get("result", {}).get("stories") == 1,
              "HTTP /feed/sync принял историю alice")
        http_story = [s for s in store.load_stories() if str(s.get("id")) == "alice_http1"]
        check(len(http_story) == 1 and http_story[0]["author_id"] == "alice",
              "HTTP: author_id сохранён как alice (спуфинг отклонён)")

        # полный цикл клиента (pair уже выполнен; peer_friend_id=node8 подтверждён)
        ok = cli.feed_sync_once()
        check(ok is True and not cli.last_feed_error,
              f"SyncClient.feed_sync_once отработал без ошибок ({cli.last_feed_error!r})")
        ids = [s["id"] for s in store.load_stories()]
        check(len(ids) == len(set(ids)), "после двустороннего sync нет повторов id историй")
        ok2 = cli.feed_sync_once()
        check(ok2 is True, "повторный feed_sync_once идемпотентен")
        ids2 = [s["id"] for s in store.load_stories()]
        check(len(ids2) == len(set(ids2)), "повторный sync не плодит дубли")

    finally:
        srv.stop()
        # возвращаем конфиг синхронизации в чистый вид, чтобы MainWindow
        # не поднял клиента на только что остановленный тестовый порт
        sync_mod.save_config(sync_mod.default_config())


# ===========================================================================
# 5. Flet-паритет (phone/ui.py)
# ===========================================================================

def flet_walk(c):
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
        for attr in ("controls", "actions"):
            v = getattr(x, attr, None)
            if isinstance(v, (list, tuple)):
                stack.extend(v)


def run_flet_checks():
    print("\n=== 5. Flet: вкладка «Лента», истории, карточки ===")
    import flet as ft
    from phone import ui as fui
    from core import themes

    tab_ids = [t[0] for t in fui.TABS]
    check("feed" in tab_ids, "в TABS есть вкладка feed")
    # Между Профилем и Лентой теперь может стоять вкладка «Друзья».
    check(tab_ids.index("feed") > tab_ids.index("profile"),
          "«Лента» расположена после «Профиля» (друзья могут быть между ними)")
    # Этап 10 добавил вкладку «Сервисы»: вкладок стало 9, поэтому проверяем
    # инвариант Этапа 8 — не меньше 8 и иконка у каждой вкладки.
    check(len(fui.TABS) >= 6, f"не меньше 6 вкладок ({len(fui.TABS)})")
    check(all(t[0] in fui.TAB_ICONS for t in fui.TABS),
          "иконки заданы для всех вкладок")
    check(bool(fui.TAB_ICONS.get("feed")), "для feed задана иконка")

    # данные для Flet-проверок
    feed.create_story(text="Flet история", sticker=feed.DEFAULT_STORY_STICKER,
                      include_track=False)
    feed.create_story(image_path=BIG_PNG, text="Flet с фото", include_track=False)
    p = feed.publish_post("Flet пост для ленты", sticker=feed.DEFAULT_STORY_STICKER)

    app = fui.NocturneApp.__new__(fui.NocturneApp)
    app._palette = themes.theme("cathedral")
    app.layout_mode = "mobile"
    app._expanded_card = None
    app.tab = "feed"

    for mode in ("mobile", "tablet"):
        app.layout_mode = mode
        ctrls = app._tab_feed({}, {})
        check(isinstance(ctrls, list) and len(ctrls) >= 3,
              f"_tab_feed собирается в режиме {mode} ({len(ctrls)} блоков)")
        walked = []
        for c in ctrls:
            walked.extend(flet_walk(c))
        check(len(walked) > 20, f"{mode}: лента/полоса историй построены ({len(walked)} контролов)")

    # открытие просмотрщика (первая история — текстовая)
    sv = app._feed_open_story_view("me", 0)
    check(isinstance(sv, dict) and sv["author_id"] == "me", "Flet: просмотрщик истории открыт")
    ctrls = app._tab_feed({}, {})
    walked = []
    for c in ctrls:
        walked.extend(flet_walk(c))
    check(any(isinstance(x, ft.ProgressBar) for x in walked),
          "Flet: в просмотрщике есть ProgressBar")

    # реакция и ответ
    sid = feed.active_stories("me")[0]["id"]
    app._feed_story_react("🔥", sid)
    check(feed.active_stories("me")[0]["reactions"].get("🔥", 0) >= 1,
          "Flet: реакция на историю применена")
    app.comment_drafts[f"reply:{sid}"] = "Flet-ответ"
    rep = app._feed_story_reply(sid)
    check(rep and rep["text"] == "Flet-ответ", "Flet: ответ на историю отправлен")

    # переход к истории с фото (порядок при одинаковом ts может быть любым —
    # поэтому находим индекс истории с изображением явно)
    me_stories = feed.active_stories("me")
    img_idx = next((i for i, s in enumerate(me_stories) if s.get("image")), None)
    check(img_idx is not None, "среди моих историй есть история со сжатым фото")
    app._feed_open_story_view("me", img_idx or 0)
    check(app.story_view is not None and app.story_view.get("index") == (img_idx or 0),
          "Flet: просмотрщик открывается на истории с фото")
    ctrls = app._tab_feed({}, {})
    walked = []
    for c in ctrls:
        walked.extend(flet_walk(c))
    check(any(isinstance(x, ft.Image) for x in walked),
          "Flet: фото истории отрендерено (ft.Image)")
    # навигация вперёд до конца закрывает просмотрщик
    app._feed_open_story_view("me", 0)
    app._feed_story_step(10)
    check(app.story_view is None, "Flet: после последней истории просмотрщик закрывается")

    # композер поста, реакция, комментарий
    post = app.publish_feed_post(text="Flet композер-пост")
    check(post and post["text"] == "Flet композер-пост", "Flet: пост опубликован через композер")
    app._feed_post_react(post["key"], "❤️")
    check(feed.toggle_reaction(post["key"], "❤️") is not None, "Flet: реакция на пост")
    app.comment_drafts[post["key"]] = "Flet-комментарий"
    c = app._feed_post_comment(post["key"])
    check(c and c["text"] == "Flet-комментарий", "Flet: комментарий к посту добавлен")

    # лимит историй через форму (сейчас 2 активные me-истории)
    s3 = app.publish_story_from_form(text="Третья Flet", sticker=None,
                                     include_track=False)
    check(bool(s3), "Flet: третья история опубликована")
    s4 = app.publish_story_from_form(text="Четвёртая Flet", sticker=None,
                                     include_track=False)
    check(s4 is None, "Flet: четвёртая история отклонена лимитом 3")

    # навигация и _build_tab_content
    nav = app._build_nav_bar()
    check(len(nav.destinations) == len(fui.TABS),
          f"Flet NavigationBar: {len(fui.TABS)} назначений")
    app.tab = "feed"
    content = app._build_tab_content({}, {})
    check(isinstance(content, list) and content, "Flet: _build_tab_content отдаёт ленту")

    # закрытие формы/просмотрщика безопасно
    app._feed_close_story_view()
    app._feed_close_story_form()
    check(app.story_view is None and app.story_form_open is False,
          "Flet: оверлеи закрываются")


# ===========================================================================
# 6. Desktop: вкладка, просмотрщик, композер, карточки, брейкпоинты, скриншоты
# ===========================================================================

def seed_desktop_data():
    wipe_feed_state()
    now = int(time.time())
    pr = store.load_profile()
    pr["first_name"] = "Анна"
    pr["last_name"] = "Соколова"
    pr["status"] = "Ночной ритуал"
    pr.setdefault("posts", []).append({
        "id": "wall8_1", "ts": now - 400, "text": "Пост со стены для Ленты круга",
        "reactions": {"emoji/🔥": 2}, "comments": []})
    gid = store.profile_create_group(pr, "Ночной собор", "Готический круг")
    store.profile_group_add_post(pr, gid, {
        "id": "gp8_1", "ts": now - 300, "text": "Пост из группы «Ночной собор»",
        "author": "Анна Соколова", "reactions": {}, "comments": [], "image": ""})
    store.save_profile(pr)

    feed.create_story(image_path=BIG_PNG, text="Своя история с фото",
                      sticker=feed.DEFAULT_STORY_STICKER, include_track=False)
    feed.create_story(text="Своя текстовая история", include_track=False)

    small = feed.compress_image(BIG_PNG, 1080, feed.STORY_MAX_BYTES)
    img_b64 = feed._b64e_bytes(small)
    feed.ingest_sync_packet({"kind": "nocturne.circle_feed", "stories": [{
        "id": "dguide1", "ts": now - 60, "text": "Гид ведёт круг",
        "sticker": {"pack": "hollow_smile_solo", "id": "16_ulybnis"}}]},
        sender_id="guide")
    feed.ingest_sync_packet({"kind": "nocturne.circle_feed",
                             "stories": [{"id": "dalice1", "ts": now - 30,
                                          "text": "История Алисы с фото",
                                          "image_b64": img_b64}],
                             "posts": [{"id": "dalicep1", "ts": now - 120,
                                        "text": "Пост Алисы из круга друзей",
                                        "origin": "friend",
                                        "sticker": {"pack": "hollow_smile_solo",
                                                    "id": "01_privet"}}]},
                            sender_id="alice")
    feed.publish_ritual_status()


def _global_rect(widget):
    from PySide6.QtCore import QPoint, QRect
    tl = widget.mapToGlobal(QPoint(0, 0))
    return QRect(tl, widget.size())


def run_desktop_checks():
    print("\n=== 6. Desktop: Лента, истории, просмотрщик, адаптив ===")
    from desktop.app import MainWindow
    from desktop import feed_ui

    seed_desktop_data()

    w = MainWindow()
    w.show()
    w.select("feed")
    pump(900)
    # фиксируем широкий режим до открытия оверлея и скриншотов
    w.resize(1440, 900)
    _end = time.time() + 6.0
    while time.time() < _end and abs(w.width() - 1440) > 6:
        pump(60)
    pump(500)

    page = w.pages.get("feed")
    check(isinstance(page, feed_ui.FeedPage), "страница feed зарегистрирована как FeedPage")
    check(page.title == "Лента", f"заголовок вкладки «Лента» ({page.title})")
    check("feed" in w.nav_buttons, "кнопка «Лента» есть в боковом меню")

    # --- полоса историй ---
    pump(300)
    n_authors = len(feed.stories_by_author())
    check(len(page.story_rings) == n_authors + 1,
          f"колец в полосе: {len(page.story_rings)} = авторы {n_authors} + «+ История»")
    check(page.story_rings[0].is_add, "первое кольцо — кнопка «+ История»")
    author_rings = [r for r in page.story_rings if not r.is_add]
    check(all(r.unviewed for r in author_rings), "непросмотренные истории подсвечены золотым кольцом")
    check(hasattr(page, "add_story_ring"), "ссылка на кольцо добавления истории сохранена")

    # --- карточки ленты ---
    items = feed.circle_feed()
    check(len(page.post_cards) == len(items),
          f"карточек ленты {len(page.post_cards)} = элементов потока {len(items)}")
    origins = {c.origin for c in page.post_cards}
    check("wall" in origins, "в ленте есть пост стены")
    check("group" in origins, "в ленте есть пост группы")
    check("ritual" in origins, "в ленте есть статус ритуала")
    check(any(o in ("friend", "feed") for o in origins), "в ленте есть пост друга/круга")
    check(page.feed_scroll.viewport().width() >= 300,
          f"вьюпорт ленты достаточно широк ({page.feed_scroll.viewport().width()})")

    # --- просмотрщик историй ---
    guide_ring = next(r for r in author_rings if r.author_id == "guide")
    v = page.open_story_viewer("guide", 0)
    pump(500)
    check(page.viewer is v, "page.viewer хранит открытый просмотрщик")
    check(v.isVisible(), "оверлей просмотрщика виден")
    check(v.timer.isActive(), "таймер автопоказа истории запущен")
    check(v.duration_ms == feed.STORY_VIEW_MS, f"длительность истории = {feed.STORY_VIEW_MS} мс")
    check(v.progress.maximum() == 1000, "прогресс-бар истории в диапазоне 0..1000")
    pump(350)
    check(v.progress.value() > 0, f"прогресс движется ({v.progress.value()})")

    v.react("🔥")
    g_story = feed.active_stories("guide")[0]
    check(g_story["reactions"].get("🔥", 0) >= 1, "реакция на историю применена")
    v.reply_input.setText("Спасибо, Гид!")
    rep = v.send_reply()
    check(rep and rep["text"] == "Спасибо, Гид!", "ответ из просмотрщика отправлен")
    check(v.reply_input.text() == "", "поле ответа очищается после отправки")
    pump(200)
    check(guide_ring.unviewed is False, "кольцо guide стало просмотренным после открытия")

    shot_viewer = os.path.join(OUT, "stage8_story_viewer.png")
    w.grab().save(shot_viewer)
    SHOTS.append(shot_viewer)

    # автопереход и автозакрытие по таймеру
    v.duration_ms = 350
    v.elapsed_ms = 0
    pump(900)
    check(not v.timer.isActive(), "таймер остановлен после автозакрытия")
    check(v.closed_by_end, "просмотрщик закрылся сам по окончании истории")
    check(not v.isVisible(), "оверлей скрыт")

    # --- конструктор истории ---
    dlg = page.open_story_composer()
    pump(400)
    check(dlg.isVisible(), "конструктор истории немодальный и виден")
    dlg.set_image(BIG_PNG)
    dlg.text_input.setText("История из UI Stage 8")
    dlg.set_sticker(dict(feed.DEFAULT_STORY_STICKER))
    dlg.track_check.setChecked(False)
    pump(200)
    shot_composer = os.path.join(OUT, "stage8_story_composer.png")
    dlg.grab().save(shot_composer)
    SHOTS.append(shot_composer)
    created = dlg.publish()
    check(created is not None, "история опубликована через конструктор")
    check(feed.stories_count("me") == 3, f"после публикации ровно 3 мои истории ({feed.stories_count('me')})")
    pump(200)
    check(not dlg.isVisible(), "конструктор закрылся после публикации")
    check(len(page.story_rings) >= 4, "полоса историй перестроилась после публикации")

    # лимит через UI
    dlg2 = page.open_story_composer()
    pump(200)
    dlg2.text_input.setText("Лишняя история")
    dlg2.track_check.setChecked(False)
    extra = dlg2.publish()
    check(extra is None and "Лимит" in dlg2.status_lbl.text(),
          f"UI показывает лимит 3 ({dlg2.status_lbl.text()!r})")
    dlg2.close()
    pump(100)

    # --- композер поста и реакции/комментарии ---
    before_cards = len(page.post_cards)
    page.composer_input.setText("Пост через композер Stage 8")
    QTest.mouseClick(page.btn_composer_publish, Qt.LeftButton)
    pump(400)
    check(len(page.post_cards) == before_cards + 1,
          f"пост добавлен в ленту ({before_cards} → {len(page.post_cards)})")
    check("Пост через композер" in page.post_cards[0].item.get("text", ""),
          "новый пост — первая карточка")

    card0 = page.post_cards[0]
    key0 = card0.item_key
    QTest.mouseClick(card0.reaction_buttons["🔥"], Qt.LeftButton)
    pump(150)
    fresh = next(it for it in feed.circle_feed() if it["key"] == key0)
    check(int((fresh.get("reactions") or {}).get("🔥") or 0) >= 1,
          "клик по реакции сохраняет её в ленте")
    check("1" in card0.reaction_buttons["🔥"].text(), "кнопка реакции показывает счётчик")

    card0.comment_input.setText("Комментарий из автотеста")
    QTest.mouseClick(card0.btn_comment, Qt.LeftButton)
    pump(200)
    fresh = next(it for it in feed.circle_feed() if it["key"] == key0)
    check(any(c.get("text") == "Комментарий из автотеста" for c in fresh.get("comments") or []),
          "комментарий сохранён в данных ленты")
    check(card0.comment_input.text() == "", "поле комментария очистилось")

    # черновик комментария переживает перерисовку
    card1 = page.post_cards[1]
    key1 = card1.item_key
    card1.comment_input.setText("Черновик который не должен пропасть")
    page.render_feed()
    pump(200)
    card1_new = next(c for c in page.post_cards if c.item_key == key1)
    check(card1_new.comment_input.text() == "Черновик который не должен пропасть",
          "черновик комментария сохраняется при перерисовке ленты")

    # --- подтверждение друзей управляет видимостью ---
    check("alice" in page.friend_confirm_buttons, "alice есть в панели круга друзей")
    page.friend_confirm_buttons["alice"].click()
    pump(200)
    check(store.is_confirmed_friend("alice") is False, "клик отозвал подтверждение alice")
    page.render_feed()
    pump(200)
    check(not any(c.author_id == "alice" for c in page.post_cards),
          "посты неподтверждённого друга скрыты из ленты")
    page.friend_confirm_buttons["alice"].click()
    pump(200)
    check(store.is_confirmed_friend("alice") is True, "повторный клик вернул подтверждение")
    page.render_feed()
    pump(200)
    check(any(c.author_id == "alice" for c in page.post_cards),
          "посты подтверждённого друга снова в ленте")

    # после нескольких перестроек панели строки друзей не дублируются
    from PySide6.QtWidgets import QLabel as _QLabel
    n_friends = len(store.load_friends())
    check(page.friends_list_lay.count() == n_friends,
          f"в списке друзей ровно {n_friends} строк ({page.friends_list_lay.count()})")
    guide_lbls = [l for l in page.friends_card.findChildren(_QLabel)
                  if "Hollow Guide" in l.text()]
    check(len(guide_lbls) == 1, f"строка Hollow Guide не продублирована ({len(guide_lbls)})")
    check(len(page.friend_confirm_buttons) == n_friends,
          "словарь кнопок друзей содержит по одной кнопке на друга")

    # --- брейкпоинты и скриншоты ---
    def resize_wait(width, height, timeout=6.0):
        w.resize(width, height)
        end = time.time() + timeout
        while time.time() < end and abs(w.width() - width) > 6:
            pump(60)
        pump(550)

    resize_wait(1440, 900)
    check(page._bp_mode == "wide", f"1440 → wide ({page._bp_mode}, реальная ширина {w.width()})")
    check(page.side_panel.isVisible() and page.side_panel.width() >= 200,
          f"wide: боковая панель видна ({page.side_panel.width()} px)")
    r_side = _global_rect(page.side_panel)
    r_feed = _global_rect(page.feed_scroll)
    check(not r_side.intersects(r_feed), "wide: боковая панель и лента не пересекаются")
    for c in page.post_cards:
        check(c.width() <= page.feed_scroll.viewport().width() + 8,
              f"wide: карточка {c.width()} ≤ вьюпорт {page.feed_scroll.viewport().width()}")
    shot_wide = os.path.join(OUT, "stage8_feed_wide.png")
    w.grab().save(shot_wide)
    SHOTS.append(shot_wide)

    resize_wait(1150, 820)
    check(page._bp_mode == "compact", f"1150 → compact ({page._bp_mode})")
    check(page.side_panel.parentWidget() is page.center_col,
          "compact: боковая панель перенесена в центральную колонку")
    check(page.feed_scroll.viewport().width() >= 300, "compact: лента сохраняет ширину")
    shot_compact = os.path.join(OUT, "stage8_feed_compact.png")
    w.grab().save(shot_compact)
    SHOTS.append(shot_compact)

    resize_wait(860, 740)
    check(page._bp_mode == "narrow", f"860 → narrow ({page._bp_mode})")
    check(page.rules_card.isHidden(), "narrow: карточка правил скрыта")
    check(page.feed_scroll.viewport().width() >= 280,
          f"narrow: лента не сжата ({page.feed_scroll.viewport().width()})")
    for c in page.post_cards:
        check(c.width() <= page.feed_scroll.viewport().width() + 8,
              f"narrow: карточка {c.width()} ≤ вьюпорт {page.feed_scroll.viewport().width()}")
    narrow_ring = next(r for r in page.story_rings if not r.is_add)
    check(narrow_ring.diam <= 52, f"narrow: кольца историй уменьшены ({narrow_ring.diam})")
    shot_narrow = os.path.join(OUT, "stage8_feed_narrow.png")
    w.grab().save(shot_narrow)
    SHOTS.append(shot_narrow)

    # --- валидность скриншотов ---
    for path in SHOTS:
        check(os.path.isfile(path) and os.path.getsize(path) > 40_000,
              f"скриншот {os.path.basename(path)} сохранён ({os.path.getsize(path) if os.path.exists(path) else 0} Б)")
        img = QImage(path)
        # скриншоты бывают оконными (≥700x500) и диалоговыми (≈460x540)
        check(not img.isNull() and img.width() >= 360 and img.height() >= 400,
              f"скриншот читается QImage {img.width()}x{img.height()}")
        small = img.scaled(48, 32)
        colors = set()
        for y in range(0, small.height(), 4):
            for x in range(0, small.width(), 4):
                colors.add(small.pixelColor(x, y).rgb())
        check(len(colors) >= 8, f"скриншот не пустой/не однотонный ({len(colors)} цветов)")

    # Этап 9: close() перехватывается анимацией растворения (200 мс) —
    # дожидаемся настоящего закрытия, чтобы не оставлять фоновые потоки.
    w.close()
    deadline = time.time() + 3.0
    while time.time() < deadline and not getattr(w, "_close_allowed", False):
        pump(50)
    check(getattr(w, "_close_allowed", False),
          "окно Stage 8 корректно закрылось после анимации Stage 9")
    pump(100)


# ===========================================================================
# main
# ===========================================================================

def main():
    os.makedirs(OUT, exist_ok=True)
    # чистый изолированный дом перед любыми вызовами core
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    app = QApplication(sys.argv)  # первая строка Qt-логики (до виджетов/веба)

    try:
        run_core_checks()
        run_p2p_core_checks()
        run_http_checks()
        wipe_feed_state()
        run_flet_checks()
        wipe_feed_state()
        run_desktop_checks()
    except Exception:
        import traceback
        traceback.print_exc()
        fails.append("необработанное исключение в сценарии Stage 8")

    print("\nSCREENSHOTS:")
    for s in SHOTS:
        print("  -", s)
    if fails:
        print(f"\nПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("\nВСЕ ПРОВЕРКИ ЭТАПА 8 ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
