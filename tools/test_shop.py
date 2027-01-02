#!/usr/bin/env python3
"""Этап 14, Задача 3: «Магазин» — витрина, мастерская голосования, автор.

Проверяет core/shop.py (каталог, идемпотентное получение, материализацию
стикер-пака, голосование 1..5, подачу набора), десктопную ShopPage и
телефонный экран магазина с действиями.

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_shop \\
    python -u tools/test_shop.py
"""
import os
import shutil
import sys

TEST_HOME = "/tmp/opencode/nocturne_shop"
os.environ["NOCTURNE_HOME"] = TEST_HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


class FakePage:
    def __init__(self):
        for k, v in dict(width=390, height=844, title="", padding=0, spacing=0,
                         bgcolor="", theme_mode=None, theme=None, overlay=[],
                         services=[], on_resize=None, on_resized=None,
                         dialogs=[], added=[]).items():
            setattr(self, k, v)

    def add(self, c):
        self.added.append(c)

    def update(self, *a, **k):
        pass

    def register_service(self, s):
        self.services.append(s)

    def run_task(self, coro, *a, **k):
        try:
            coro.close()
        except Exception:
            pass

    def run_thread(self, fn, *a, **k):
        pass

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        pass


def main():
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    from core import shop, assets_registry as ar

    print("\n=== 1. каталог ===")
    packs = shop.list_packs()
    check(len(packs) >= 9, f"в каталоге ≥9 паков ({len(packs)})")
    free = [p for p in packs if p.get("price", 0) == 0]
    paid = [p for p in packs if p.get("price", 0) > 0]
    check(len(free) >= 3 and len(paid) >= 5, f"есть бесплатные фирменные ({len(free)}) и платные авторские ({len(paid)})")

    st = shop.load_state()
    check(len(shop.list_proposals(st)) == 10, "в Мастерской ровно 10 стартовых предложений")

    print("\n=== 2. получение пака и локальный стикер-пак ===")
    st, res = shop.obtain_pack(st, "hollow_smile_solo")
    check(res.get("ok") and shop.is_owned(st, "hollow_smile_solo"), "бесплатный фирменный пак получен")
    st, res2 = shop.obtain_pack(st, "hollow_smile_solo")
    check(res2.get("already"), "повторное получение идемпотентно")

    cid = "shop_neon_nights"
    st, res = shop.obtain_pack(st, cid)
    check(res.get("ok") and res.get("path") and os.path.isdir(res["path"]),
          "авторский пак материализован в assets/stickers")
    pack_json = os.path.join(res["path"], "pack.json")
    check(os.path.isfile(pack_json), "создан pack.json")
    pngs = [f for f in os.listdir(res["path"]) if f.endswith(".png")]
    check(len(pngs) >= 6, f"создано ≥6 PNG стикеров ({len(pngs)})")
    ar._pack_cache = None
    ids = {p["id"] for p in ar.load_packs(force=True)}
    check(cid in ids, "материализованный пак обнаружен assets_registry")

    print("\n=== 3. голосование 1..5 ===")
    st = shop.load_state()
    proposals = shop.list_proposals(st)
    # выбираем первые 5
    for p in proposals[:5]:
        st, r = shop.toggle_vote(st, p["id"])
        check(r.get("ok"), f"голос за {p['id']} принят")
    check(len(st["my_votes"]) == 5, f"выбрано ровно 5 ({len(st['my_votes'])})")
    st, r = shop.toggle_vote(st, proposals[5]["id"])
    check(not r.get("ok") and r.get("error") == "limit", "6-й голос отклонён лимитом 5")
    st, r = shop.toggle_vote(st, proposals[0]["id"])
    check(r.get("ok") and len(st["my_votes"]) == 4, "снятие голоса работает")
    top = shop.top_proposals(st, 5)
    check(len(top) == 5 and all("votes" in p for p in top), "топ-5 возвращается с голосами")
    # повторный toggle того же — снятие
    st, r = shop.toggle_vote(st, proposals[1]["id"])
    check(r.get("voted") is False, "повторный тап снимает отметку")

    print("\n=== 4. подача авторского набора ===")
    before = len(shop.list_proposals(st))
    st, r = shop.submit_pack(st, "Мой набор", "Художник", "описание")
    check(r.get("ok") and not r.get("duplicate"), "набор принят")
    check(len(shop.list_proposals(st)) == before + 1, "набор добавлен в пул Мастерской")
    # двойной быстрый клик по «Отправить» не плодит дубликаты
    st, rd = shop.submit_pack(st, "Мой набор", "Художник", "описание")
    check(rd.get("duplicate") and len(shop.list_proposals(st)) == before + 1,
          "повторная подача того же пака за 10 с дедуплицируется")
    st, r = shop.submit_pack(st, "x", "a")
    check(not r.get("ok") and r.get("error") == "title_too_short", "короткое название отклонено")

    print("\n=== 5. десктопная ShopPage ===")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication(sys.argv)
    from desktop.views import ViewSignals
    from desktop.shop_ui import ShopPage
    page = ShopPage(ViewSignals())
    QTest.qWait(80)
    check(page.tabs.count() == 3, "десктоп: 3 вкладки (Витрина/Голосование/Автор)")
    check(page.store_box.count() >= 9, f"десктоп: карточки витрины ({page.store_box.count()})")
    check(page.vote_box.count() >= 10, f"десктоп: строки голосования ({page.vote_box.count()})")
    # действие получения не должно падать
    page._obtain("shop_pixel_pals")
    QTest.qWait(40)
    check(shop.is_owned(shop.load_state(), "shop_pixel_pals"), "десктоп: покупка сохраняется")

    print("\n=== 6. телефонный экран магазина ===")
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None
    phone = fui.NocturneApp(FakePage())
    screen = phone._shop_screen()
    check(screen is not None, "phone: экран магазина строится")
    store_view = phone._shop_store_view()
    vote_view = phone._shop_vote_view()
    author_view = phone._shop_author_view()
    check(len(store_view.controls) >= 9, "phone: список витрины")
    check(len(vote_view.controls) >= 10, "phone: список голосования")
    check(len(author_view.controls) >= 3, "phone: форма автора")
    phone._shop_obtain("shop_cozy_cats")
    check(shop.is_owned(shop.load_state(), "shop_cozy_cats"), "phone: получение пака")
    st_before = len(shop.load_state()["my_votes"])
    phone._shop_vote("w7")
    check("w7" in shop.load_state()["my_votes"], "phone: голос сохраняется")
    phone.shop_title = "Телефонный пак"
    phone.shop_author = "Автор"
    phone._shop_submit()
    check(any(p["title"] == "Телефонный пак" for p in shop.load_state()["proposals"]),
          "phone: подача набора")

    print("\n=== 7. частично повреждённый shop.json ===")
    import json as _json
    corrupt_home = "/tmp/opencode/nocturne_shop_corrupt"
    shutil.rmtree(corrupt_home, ignore_errors=True)
    os.makedirs(corrupt_home, exist_ok=True)
    os.environ["NOCTURNE_HOME"] = corrupt_home
    corrupt = {
        "owned": "я-сломан",
        "my_votes": ["w1", "ghost", 123],
        "vote_delta": {"w1": "3", "ghost": "x", "w2": 2},
        "proposals": [
            "мусорная строка",
            {"id": "w1", "title": "Уцелевший seed"},
            {"no_id": True},
            {"id": "sub_keep", "title": "Моя подача", "author": "Я", "base_votes": 0},
        ],
        "submissions": "тоже сломано",
    }
    with open(os.path.join(corrupt_home, "shop.json"), "w", encoding="utf-8") as f:
        _json.dump(corrupt, f, ensure_ascii=False)
    try:
        repaired = shop.load_state()
        ids = {p.get("id") for p in repaired["proposals"]}
        check("w1" in ids and "w10" in ids and "sub_keep" in ids,
              "битые предложения отброшены, seed дополнен, подача сохранена")
        check(repaired["my_votes"] == ["w1"],
              f"голоса очищены от мусора/несуществующих id ({repaired['my_votes']})")
        check(repaired["vote_delta"].get("w1") == 3 and "ghost" not in repaired["vote_delta"],
              "дельты голосов приведены к целым и очищены")
        check(repaired["owned"] == {} and repaired["submissions"] == [],
              "сломанные owned/submissions безопасно сброшены")
        # UI-путь: список и переключение не падают.
        lp = shop.list_proposals(repaired)
        check(all(isinstance(p, dict) and "votes" in p for p in lp),
              "list_proposals устойчив к восстановленным данным")
        repaired, tr = shop.toggle_vote(repaired, "w2")
        check(tr.get("ok") and "w2" in repaired["my_votes"],
              "голосование работает после восстановления")
        repaired, tr2 = shop.toggle_vote(repaired, "ghost")
        check(not tr2.get("ok"), "голос за несуществующий proposal отклонён")
    finally:
        os.environ["NOCTURNE_HOME"] = TEST_HOME

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ МАГАЗИНА ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
