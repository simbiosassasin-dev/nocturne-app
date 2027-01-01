#!/usr/bin/env python3
"""Этап 13, Задача 1: тематические бейджи верификации (YouTube/TikTok/Музыкант).

Проверяет реестр BADGE_REGISTRY, нормализацию и хранение verified_badges,
передачу бейджей в заявке/карточке друга, десктопный BadgeButton и ряд в шапке
профиля, а также телефонный ряд бейджей и точные тексты подсказок.

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_badges \\
    python -u tools/test_badges.py
"""
import os
import shutil
import sys

TEST_HOME = "/tmp/opencode/nocturne_badges"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def main():
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    from core import badges, store, friends

    print("\n=== 1. реестр и подсказки ===")
    for bid, tip in (("youtube", "Подтверждённый профиль YouTube"),
                     ("tiktok", "Подтверждённый профиль TikTok"),
                     ("musician", "Подтверждённый профиль музыканта")):
        m = badges.meta(bid)
        check(bool(m), f"роль {bid} в реестре")
        check(m.get("tooltip") == tip, f"{bid}: точный тултип «{tip}»")
        check(bool(m.get("glyph")) and str(m.get("color", "")).startswith("#"),
              f"{bid}: есть фирменный глиф и цвет")
    check([b for b in badges.BADGE_ORDER] == ["youtube", "tiktok", "musician"],
          "порядок показа: YouTube, TikTok, Музыкант")

    print("\n=== 2. нормализация и хранение ===")
    raw = [
        "youtube",
        {"id": "tiktok", "url": "tiktok.com/@bob"},
        {"id": "musician"},
        "unknown_role",
        {"id": "youtube", "url": "https://youtube.com/@dup"},
    ]
    norm = badges.normalize_badges(raw)
    ids = [b["id"] for b in norm]
    check(ids == ["youtube", "tiktok", "musician"],
          f"нормализация отбрасывает неизвестное/дубли и держит порядок: {ids}")
    yt = next(b for b in norm if b["id"] == "youtube")
    check(yt["url"] == "https://youtube.com/@dup", "url нормализуется (схема добавляется)")
    tt = next(b for b in norm if b["id"] == "tiktok")
    check(tt["url"].startswith("https://"), "голый домен получает https://")

    saved = badges.save_badges([
        {"id": "youtube", "url": "https://youtube.com/@alice"},
        {"id": "musician", "url": ""},
    ])
    check([b["id"] for b in saved] == ["youtube", "musician"], "save_badges сохраняет")
    pr = store.load_profile()
    check(len(pr.get("verified_badges") or []) == 2, "verified_badges в profile.json")
    check(len(badges.get_badges()) == 2, "get_badges читает профиль")

    # профильная нормализация store.load_profile не ломает произвольные записи
    pr["verified_badges"] = ["tiktok", {"id": "youtube", "url": "x"}]
    store.save_profile(pr)
    pr2 = store.load_profile()
    check(isinstance(pr2["verified_badges"], list) and len(pr2["verified_badges"]) == 2,
          "store.load_profile сохраняет список бейджей")

    print("\n=== 3. передача в карточке друга ===")
    badges.save_badges([{"id": "youtube", "url": "https://yt/@alice"},
                        {"id": "tiktok", "url": "https://tt/@alice"}])
    A = friends.default_state()
    code, _link, _ = friends.create_invite(A, name="Алиса")
    B = friends.default_state()
    env = friends.create_outgoing_request(B, code, message="дружба")
    check(len(env.get("badges") or []) == 2, "заявка несёт бейджи профиля")
    res = friends.ingest_request(A, env)
    check(res.get("ok"), "заявка с бейджами принята")
    rid = env["rid"]
    check(len(A["requests"][rid].get("badges") or []) == 2, "бейджи сохранены в заявке")
    friends.accept_request(A, rid)
    fid = env["frm"]
    f = store.friend_by_id(fid)
    check(bool(f) and len(f.get("verified_badges") or []) == 2,
          "при принятии бейджи попадают в карточку друга")

    print("\n=== 4. десктопный рендер ===")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication(sys.argv)
    from desktop.profile_ui import BadgeButton, ProfilePage
    from desktop.views import ViewSignals

    for bid in badges.BADGE_ORDER:
        b = BadgeButton({"id": bid, "url": "https://example.com"})
        check(b.toolTip() == badges.meta(bid)["tooltip"],
              f"BadgeButton {bid}: точная подсказка")
        check(not b.text().isspace(), f"BadgeButton {bid} рисует глиф")

    page = ProfilePage(ViewSignals())
    page.profile = store.load_profile()
    page.render_badges()
    QTest.qWait(60)
    n_header = page.badge_layout.count()
    check(n_header == 2, f"в шапке профиля 2 бейджа ({n_header})")
    n_mini = page.rb_badge_layout.count()
    check(n_mini == 2, f"в компактной мини-плашке тоже 2 бейджа ({n_mini})")
    # клик по YouTube с ссылкой не должен падать (открытие URL в offscreen)
    yt_btn = next((page.badge_layout.itemAt(i).widget()
                   for i in range(page.badge_layout.count())
                   if isinstance(page.badge_layout.itemAt(i).widget(), BadgeButton)
                   and page.badge_layout.itemAt(i).widget().badge["id"] == "youtube"), None)
    check(yt_btn is not None, "кнопка YouTube найдена в шапке")
    try:
        yt_btn._activate()
        activated = True
    except Exception:
        activated = False
    check(activated, "клик по бейджу с ссылкой безопасен")
    page.close()

    print("\n=== 5. телефонный ряд бейджей ===")
    import flet as ft
    from phone import ui as fui
    sample = [{"id": "youtube", "url": "https://yt"},
              {"id": "tiktok", "url": ""},
              {"id": "musician", "url": ""}]
    row = fui.NocturneApp._badge_row(object(), badges=sample, size=20)
    check(isinstance(row, ft.Row) and len(row.controls) == 3,
          f"phone _badge_row строит 3 контейнера ({len(row.controls)})")
    tips = []
    for c in row.controls:
        tips.append(getattr(c, "tooltip", ""))
        check(isinstance(c, ft.Container) and c.width == 20, "бейдж — компактный Container 20px")
    for bid, tip in (("youtube", "YouTube"), ("tiktok", "TikTok"), ("musician", "музыканта")):
        check(any(tip.lower() in str(t).lower() for t in tips), f"телефонный тултип содержит {tip!r}")
    # неизвестная роль пропускается
    row_bad = fui.NocturneApp._badge_row(object(), badges=[{"id": "nope"}], size=20)
    check(len(row_bad.controls) == 0, "неизвестный бейдж не рендерится")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ БЕЙДЖЕЙ ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
