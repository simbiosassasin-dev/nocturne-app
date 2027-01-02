#!/usr/bin/env python3
"""Этап 13, Задача 1 (ужесточение): подписанные бейджи + заявка на верификацию.

Проверяет:
* реестр и точные подсказки YouTube/TikTok/Музыкант;
* неподписанные бейджи отклоняются в profile.json и карточке друга;
* HMAC-подпись привязана к node_id и проверяется; владелец (owner/dev) может выдать;
* критерии заявки: код владения, TikTok ≥100 000 (точный отказ ниже),
  YouTube — только с официальной галочкой, музыкант — ссылка на артиста;
* десктопный BadgeButton и ряд в шапке/мини-плашке; телефонный ряд.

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
os.environ["NOCTURNE_DEV"] = "1"   # владелец/разработчик для owner-выдачи в тестах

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
        check(m.get("tooltip") == tip, f"{bid}: точный тултип")
        check(bool(m.get("glyph")) and str(m.get("color", "")).startswith("#"),
              f"{bid}: фирменный глиф и цвет")
    check(list(badges.BADGE_ORDER) == ["youtube", "tiktok", "musician"], "порядок ролей")

    print("\n=== 2. подпись, node-привязка и защита profile.json ===")
    node = "nodeAlice"
    unsigned = [{"id": "youtube", "url": "https://youtube.com/@a"}, "tiktok"]
    check(badges.filter_valid_badges(unsigned, node) == [],
          "неподписанные бейджи отклоняются фильтром")

    good = badges.sign_badge("youtube", "https://youtube.com/@a", node_id=node)
    check(badges.verify_badge(good, node), "подписанный бейдж валиден для своего node")
    check(not badges.verify_badge(good, "nodeEve"), "чужой node отклоняется (привязка)")
    tampered = dict(good, url="https://evil")
    check(not badges.verify_badge(tampered, node), "изменение url ломает подпись")
    forged = dict(good, sig="0" * 64)
    check(not badges.verify_badge(forged, node), "поддельная подпись отклоняется")

    # Неподписанный мусор прямо в profile.json не отображается через get_badges.
    pr = store.load_profile()
    pr["friend_id"] = node
    pr["verified_badges"] = unsigned
    store.save_profile(pr)
    check(badges.get_badges() == [], "get_badges не показывает самовыданные бейджи")

    # Owner-выдача подписывает и сохраняет.
    check(badges.can_issue_owner(), "owner/dev режим активен")
    issued = badges.issue_owner_badges([
        {"id": "youtube", "url": "https://youtube.com/@alice"},
        {"id": "tiktok", "url": "https://tiktok.com/@alice"},
    ], node_id=node)
    check(len(issued) == 2 and all(b.get("sig") for b in issued),
          "owner выдал 2 подписанных бейджа")
    check(len(badges.get_badges()) == 2, "подписанные бейджи читаются из профиля")

    print("\n=== 3. заявка: код владения и критерии площадок ===")
    code = badges.new_verify_code()
    check(code.startswith("nocturne-verify-") and len(code) > 20, "код подтверждения формата nocturne-verify-XXXX")

    # Код отсутствует на странице.
    r = badges.evaluate_application("tiktok", "https://tiktok.com/@x", code,
                                    page_text="пустая биография", followers=200_000)
    check(not r["ok"] and "Код подтверждения не найден" in r["reason"], "код владения обязателен")

    page_tt_low = f'<script>"followerCount":50000</script> bio {code}'
    r = badges.evaluate_application("tiktok", "https://tiktok.com/@x", code,
                                    page_text=page_tt_low)
    check(not r["ok"], "TikTok <100k отклонён")
    check(r["reason"] == "Для верификации TikTok требуется минимум 100 000 подписчиков",
          f"точное сообщение TikTok-порога: {r['reason']!r}")

    page_tt_ok = f'{{"followerCount":250000}} {code}'
    r = badges.evaluate_application("tiktok", "https://tiktok.com/@x", code,
                                    page_text=page_tt_ok)
    check(r["ok"] and r["badge"]["id"] == "tiktok" and r["badge"]["sig"],
          "TikTok ≥100k проходит и подписывается")

    # YouTube без официальной галочки.
    yt_page_no = f'<html>channel {code} subscribers 1234000</html>'
    r = badges.evaluate_application("youtube", "https://youtube.com/@x", code,
                                    page_text=yt_page_no, youtube_verified=False)
    check(not r["ok"], "YouTube без галочки отклонён")
    check("официальная галочка YouTube" in r["reason"], f"точный отказ YouTube: {r['reason']!r}")
    yt_page_yes = f'<html>"isVerified":true {code}</html>'
    r = badges.evaluate_application("youtube", "https://youtube.com/@x", code,
                                    page_text=yt_page_yes)
    check(r["ok"] and r["badge"]["id"] == "youtube", "YouTube с галочкой проходит")

    # Музыкант: только артист-площадка + код.
    r = badges.evaluate_application("musician", "https://example.com/me", code,
                                    page_text=code)
    check(not r["ok"] and "карточку артиста" in r["reason"], "музыкант: нужна артист-площадка")
    r = badges.evaluate_application("musician",
                                    "https://open.spotify.com/artist/123?si=x", code,
                                    page_text=f"official artist {code}")
    check(r["ok"] and r["badge"]["id"] == "musician", "музыкант с артист-ссылкой проходит")

    # submit сохраняет подписанный бейдж в профиль.
    before = len(badges.get_badges())
    res = badges.submit_verification("musician",
                                     "https://music.youtube.com/channel/UC123", code,
                                     page_text=code)
    check(res["ok"], "submit_verification успешен")
    check(any(b["id"] == "musician" for b in badges.get_badges()),
          "подписанный musician сохранён в профиль")

    print("\n=== 4. передача подписанных бейджей в карточке друга ===")
    pr = store.load_profile()
    pr["friend_id"] = node
    store.save_profile(pr)
    A = friends.default_state()
    invite_code, _link, _ = friends.create_invite(A, name="Алиса")
    B = friends.default_state()
    env = friends.create_outgoing_request(B, invite_code, message="дружба")
    check(all(b.get("sig") for b in env.get("badges", [])), "исходящая заявка несёт подписанные бейджи")
    ing = friends.ingest_request(A, env)
    check(ing.get("ok"), "заявка принята")
    rid = env["rid"]
    check(all(b.get("sig") for b in A["requests"][rid].get("badges", [])),
          "неподписанные бейджи отфильтрованы при приёме")
    friends.accept_request(A, rid)
    f = store.friend_by_id(env["frm"])
    check(bool(f) and all(b.get("sig") for b in (f.get("verified_badges") or [])),
          "в карточке друга сохранены только подписанные бейджи")

    print("\n=== 5. десктопный рендер ===")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication(sys.argv)
    from desktop.profile_ui import BadgeButton, ProfilePage
    from desktop.views import ViewSignals

    for bid in badges.BADGE_ORDER:
        b = BadgeButton({"id": bid, "url": "https://e"})
        check(b.toolTip() == badges.meta(bid)["tooltip"], f"BadgeButton {bid}: тултип")

    page = ProfilePage(ViewSignals())
    page.profile = store.load_profile()
    page.render_badges()
    QTest.qWait(60)
    check(page.badge_layout.count() == len(badges.get_badges()),
          f"в шапке показаны подписанные бейджи ({page.badge_layout.count()})")
    check(page.rb_badge_layout.count() == len(badges.get_badges()),
          "компактная мини-плашка тоже содержит бейджи")
    page.close()

    print("\n=== 6. телефонный ряд ===")
    import flet as ft
    from phone import ui as fui
    sample_urls = {
        "youtube": "https://youtube.com/@demo",
        "tiktok": "https://www.tiktok.com/@demo",
        "musician": "https://open.spotify.com/artist/demo",
    }
    sample = [badges.sign_badge(x, sample_urls[x], node_id=node)
              for x in badges.BADGE_ORDER]
    row = fui.NocturneApp._badge_row(object(), badges=sample, size=20)
    check(isinstance(row, ft.Row) and len(row.controls) == 3, "ряд из 3 бейджей")
    tips = [getattr(c, "tooltip", "") for c in row.controls]
    for key in ("YouTube", "TikTok", "музыканта"):
        check(any(key.lower() in t.lower() for t in tips), f"тултип содержит {key!r}")
    check(len(fui.NocturneApp._badge_row(object(), badges=[{"id": "x"}], size=20).controls) == 0,
          "неизвестная роль не рендерится")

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
