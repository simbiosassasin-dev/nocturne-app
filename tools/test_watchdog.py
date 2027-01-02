#!/usr/bin/env python3
"""Тест самодиагностики и «Агента-помощника» (core/watchdog.py + UI).

Проверяет:
  * маскировку приватных данных в sanitize_text (пути, инвайты, ссылки, NCT-ID,
    email, телефоны, токены);
  * отсутствие имён/переписок/ключей в collect_diagnostics;
  * локальный триаж ошибок пользователя/среды без создания тикетов;
  * создание тикета TKT-XXXX и восстановление повреждённого кэша при Traceback;
  * UI на Desktop (кнопка в профиле, диалог, предпросмотр, проверка) и Phone
    (карточка «Агент-диагност», оверлей, предпросмотр, локальная проверка).

Запуск:
  QT_QPA_PLATFORM=offscreen NOCTURNE_HOME=/tmp/opencode/nocturne_watchdog \
    python -u tools/test_watchdog.py
"""
import json
import os
import re
import shutil
import sys

TEST_HOME = "/tmp/opencode/nocturne_watchdog"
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


def _tickets():
    d = os.path.join(TEST_HOME, "diagnostics")
    if not os.path.isdir(d):
        return []
    return [f for f in os.listdir(d) if f.startswith("ticket_") and f.endswith(".json")]


def _reset_home():
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)


def main():
    _reset_home()
    from core import watchdog as wd

    # Детерминированный сетевой пинг (без реального интернета в тестах).
    online_state = {"online": True, "relay_ok": True, "targets": []}
    orig_probe = wd.network_probe
    wd.network_probe = lambda: dict(online_state)

    print("=== 1. Санитайзер приватных данных ===")
    raw = (
        "Ошибка в /home/ivan_n/secret.txt и C:\\Users\\Oleg\\nocturne\\key.json; "
        "код nocturne:invite:AbCdEfGhIjKlMnOpQrSt_123 "
        "ссылка relay://NODE-KEY-SECRET-123456 "
        "диплинк nocturne://invite/secretpayload123456789 "
        "id NCT-AB12-CD34, NCT-efgh-5678 "
        "почта secret.person@example.com, тел +7 (999) 123-45-67 "
        "token=ghp_SuperSecretToken12345678901234567890 "
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    clean = wd.sanitize_text(raw)
    forbidden = [
        "ivan_n", "Oleg", "AbCdEfGh", "NODE-KEY-SECRET", "secretpayload",
        "NCT-AB12-CD34", "NCT-EFGH-5678", "secret.person", "999", "123-45-67",
        "ghp_SuperSecretToken", "eyJhbGci", "SflKxwRJS",
    ]
    check(all(f not in clean and f.lower() not in clean.lower() for f in forbidden),
          "все личные идентификаторы вырезаны")
    check("~" in clean, "домашние пути заменены на ~")
    check("[REDACTED" in clean, "плейсхолдеры [REDACTED...] присутствуют")
    check(wd.sanitize_text("") == "" and wd.sanitize_text(None) == "",
          "пустой/None ввод обрабатывается безопасно")

    # Настоящий инвайт из core/friends (формат NOCTURNE-FRIEND-b.<b64> и ?c=b.<b64>).
    from core import friends as friends_mod
    import base64 as _b64
    fake_payload = "b." + _b64.urlsafe_b64encode(os.urandom(48)).decode().rstrip("=")
    real_code = friends_mod.CODE_PREFIX + fake_payload
    real_link = friends_mod.DEEPLINK_SCHEME + "?c=" + fake_payload
    c_inv = wd.sanitize_text(f"Мой код {real_code} и ссылка {real_link} и токен {fake_payload}")
    check(fake_payload not in c_inv and real_code not in c_inv and "NOCTURNE-FRIEND" not in c_inv,
          "реальный формат инвайт-кода NOCTURNE-FRIEND-b.* / диплинка маскируется целиком")

    print("\n=== 2. Обезличенный снимок collect_diagnostics ===")
    store_profile = {
        "name": "СЕКРЕТНЫЙ_НИК_ПРИВАТ", "first_name": "Петросяния", "last_name": "Секретов",
        "about": "МОЙ_ЛИЧНЫЙ_СЕКРЕТ_ABOUT",
        "chats": {"friend1": [{"me": True, "text": "ТАЙНАЯ_ПЕРЕПИСКА_999"}]},
        "posts": [{"text": "ПОСТ_ПРИВАТ_777"}],
        "verified_badges": [{"id": "youtube", "url": "https://example.com/secret-handle"}],
    }
    with open(os.path.join(TEST_HOME, "profile.json"), "w", encoding="utf-8") as f:
        json.dump(store_profile, f, ensure_ascii=False)
    with open(os.path.join(TEST_HOME, "friends.json"), "w", encoding="utf-8") as f:
        json.dump({"friends": [{"code": "nct:invite:SECRETINVITEPAYLOAD", "name": "ДругСекрет"}],
                   "blocks": ["NODE1"]}, f, ensure_ascii=False)
    from core import shop as shop_mod
    shop_mod.save_state(shop_mod.default_state())

    diag = wd.collect_diagnostics()
    diag_blob = json.dumps(diag, ensure_ascii=False)
    check("СЕКРЕТНЫЙ_НИК_ПРИВАТ" not in diag_blob and "Петросяния" not in diag_blob
          and "Секретов" not in diag_blob, "имя/ник/фамилия не попадают в диагностику")
    check("ТАЙНАЯ_ПЕРЕПИСКА_999" not in diag_blob and "ПОСТ_ПРИВАТ_777" not in diag_blob
          and "МОЙ_ЛИЧНЫЙ_СЕКРЕТ_ABOUT" not in diag_blob, "переписка/посты/био не утекают")
    check("SECRETINVITEPAYLOAD" not in diag_blob and "secret-handle" not in diag_blob,
          "инвайт-коды и ссылки профилей не утекают")
    check(diag["app"]["version"] and diag["app"]["platform"] in ("linux", "windows", "android")
          and diag["app"]["runtime"] in ("frozen", "source"),
          "версия, платформа и режим (frozen/source) указаны")
    check(diag["storage"]["profile"]["valid"] and diag["storage"]["friends"]["valid"]
          and diag["storage"]["shop"]["valid"],
          "валидность локальных JSON определяется корректно")
    check(diag["storage"]["profile"]["chats_count"] == 1
          and diag["storage"]["friends"]["friends_count"] == 1
          and diag["storage"]["friends"]["blocked_count"] == 1,
          "счётчики локальных записей собраны")
    check("network" in diag and "online" in diag["network"], "быстрый пинг сети/релея присутствует")

    print("\n=== 3. Триаж ошибок пользователя/среды (без тикетов) ===")
    # Чистые логи перед проверками среды.
    for p in (wd.error_log_path(), os.path.join(TEST_HOME, "logs")):
        if os.path.isfile(p):
            os.remove(p)
    shutil.rmtree(os.path.join(TEST_HOME, "logs"), ignore_errors=True)

    online_state.update({"online": False, "relay_ok": False})
    r_net = wd.diagnose_issue("Нет сети, ничего не грузит")
    check(r_net["status"] == "advice" and not r_net["ticket_id"]
          and "интернет" in r_net["message"].lower(),
          "нет сети -> понятная подсказка без тикета")
    check(not _tickets(), "при сетевой проблеме тикет не создаётся")

    online_state.update({"online": True, "relay_ok": True})
    r_inv = wd.diagnose_issue("Не принимает инвайт код друга")
    check(r_inv["status"] == "advice" and "инвайт" in r_inv["message"].lower(),
          "битый инвайт-код -> подсказка про инвайт")

    r_self = wd.diagnose_issue("Хочу добавить себя в друзья")
    check(r_self["status"] == "advice" and "нельзя добавить себя" in r_self["message"].lower(),
          "попытка добавить себя -> понятный ответ")

    r_vote = wd.diagnose_issue("Не даёт проголосовать в магазине, лимит 5")
    check(r_vote["status"] == "advice" and ("5" in r_vote["message"]) and "голос" in r_vote["message"].lower(),
          "лимит 5 голосов -> подсказка про лимит голосов")

    r_author = wd.diagnose_issue("В студии автора пустые поля название, не отправить набор")
    check(r_author["status"] == "advice" and "название" in r_author["message"].lower(),
          "пустые поля студии автора -> подсказка заполнить название")

    r_clean = wd.diagnose_issue("Просто проверка")
    check(r_clean["status"] == "ok" and r_clean["ticket_id"] is None,
          "при чистых логах и обычном описании тикет не создаётся")
    check(len(_tickets()) == 0, "после всех user-error случаев тикетов 0")

    # Вставленные секреты в описание не попадают в результат/тикеты.
    r_secret_desc = wd.diagnose_issue("Мой email test@secret.com, NCT-AAAA-BBBB, тел +7 900 111-22-33")
    check("test@secret.com" not in json.dumps(r_secret_desc, ensure_ascii=False)
          and "NCT-AAAA-BBBB" not in json.dumps(r_secret_desc, ensure_ascii=False),
          "описание пользователя тоже санитизируется перед сохранением")

    print("\n=== 4. Traceback в логах -> тикет TKT-XXXX ===")
    private_marker = "PRIVATE_PHRASE_4242"
    try:
        open("/home/someuser/секрет_файл.txt", "r").read()
    except Exception:
        wd.record_exception(context=f"test-crash email=leak@private.org")
    _ = private_marker

    log_file = wd.error_log_path()
    check(os.path.isfile(log_file), "локальный файл логов ошибок создан")
    log_txt = open(log_file, encoding="utf-8").read()
    check("someuser" not in log_txt and "leak@private.org" not in log_txt,
          "записанный в лог traceback очищен от домашнего пути и email")

    r_bug = wd.diagnose_issue("Приложение падает при открытии настроек test@secret.com")
    check(r_bug["status"] == "bug_confirmed" and str(r_bug.get("ticket_id", "")).startswith("TKT-"),
          f"при Traceback получен статус bug_confirmed и номер {r_bug.get('ticket_id')}")
    tpath = os.path.join(TEST_HOME, "diagnostics", f"ticket_{r_bug['ticket_id']}.json")
    check(os.path.isfile(tpath), "файл тикета ticket_<id>.json сохранён в <home>/diagnostics/")
    tdata = json.loads(open(tpath, encoding="utf-8").read())
    tser = json.dumps(tdata, ensure_ascii=False)
    check("test@secret.com" not in tser and "leak@private.org" not in tser
          and "someuser" not in tser,
          "в тикете нет email/имени пользователя из путей")
    check("someuser" not in tser and "leak@private.org" not in tser, "путь пользователя и email маскированы в тикете")
    check("СЕКРЕТНЫЙ_НИК_ПРИВАТ" not in tser and "ТАЙНАЯ_ПЕРЕПИСКА_999" not in tser,
          "в тикете нет личных данных профиля и чатов")

    # Даже если traceback пишут напрямую в run/nocturne.log, он тоже подхватывается.
    _reset_home()
    os.makedirs(os.path.join(TEST_HOME, "run"), exist_ok=True)
    with open(os.path.join(TEST_HOME, "run", "nocturne.log"), "w", encoding="utf-8") as f:
        f.write("INFO start\nTraceback (most recent call last):\nRuntimeError: boom at /root/.secret\n")
    r_bug2 = wd.diagnose_issue("Что-то сломалось")
    check(r_bug2["status"] == "bug_confirmed" and re.match(r"^TKT-[0-9A-F]{8}$", r_bug2["ticket_id"]),
          "Traceback в runtime-логе тоже создаёт тикет в формате TKT-XXXXXXXX")

    print("\n=== 5. Восстановление повреждённого кэша ===")
    _reset_home()
    bad_shop = os.path.join(TEST_HOME, "shop.json")
    with open(bad_shop, "w", encoding="utf-8") as f:
        f.write("{ broken json ,,, ")
    r_rec = wd.diagnose_issue("Магазин не открывается после обновления")
    check(r_rec["status"] == "bug_confirmed" and r_rec["ticket_id"].startswith("TKT-"),
          "повреждённый кэш -> bug_confirmed с тикетом")
    backups = [x for x in os.listdir(TEST_HOME) if x.startswith("shop.json.broken-")]
    check(len(backups) == 1, "резервная копия повреждённого JSON сохранена (.broken-*)")
    repaired_shop = json.loads(open(bad_shop, encoding="utf-8").read())
    check(isinstance(repaired_shop, dict) and isinstance(repaired_shop.get("owned"), dict),
          "магазин восстановлен в валидный JSON с дефолтным состоянием")
    check(shop_mod.load_state()["owned"] == {}, "shop.load_state() читает восстановленный файл")

    print("\n=== 6. Desktop UI ===")
    _reset_home()
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication(sys.argv)
    from desktop.profile_ui import ProfilePage, AgentDialog
    from desktop.views import ViewSignals
    page = ProfilePage(ViewSignals())
    QTest.qWait(50)
    check(hasattr(page, "btn_agent") and "🛡 Сообщить Агенту" in page.btn_agent.text(),
          "на десктопе в профиле есть кнопка «🛡 Сообщить Агенту»")
    # Кнопка не должна раздувать строку имени (лежит в отдельном ряду действий).
    check(page.btn_agent.minimumSizeHint().width() < 210,
          f"кнопка компактная ({page.btn_agent.minimumSizeHint().width()}px)")

    dlg = AgentDialog(page)
    check(dlg.chk_report.isChecked(), "чекбокс «Приложить обезличенный технический отчёт» включён по умолчанию")
    dlg._preview()
    prev_txt = dlg.result.toPlainText()
    check("Nocturne" in prev_txt and "profile" in prev_txt, "предпросмотр отчёта выводит JSON снимка")

    dlg.desc.setPlainText("Не работает инвайт код")
    dlg._run()
    verdict = dlg.result.toPlainText()
    check("инвайт" in verdict.lower(), "десктопный диалог выводит вердикт Агента")

    try:
        raise ValueError("desktop boom /home/rootuser/x")
    except Exception:
        wd.record_exception(context="desktop-test")
    dlg.desc.setPlainText("Ошибка при сохранении")
    dlg._run()
    verdict2 = dlg.result.toPlainText()
    check("TKT-" in verdict2 and "Номер тикета" in verdict2,
          "при ошибке в логах десктопный диалог показывает ID тикета")
    dlg.close()
    page.deleteLater()
    QTest.qWait(20)

    print("\n=== 7. Phone UI ===")
    from phone import ui as fui
    fui.NocturneApp._start_sync_client = lambda self: None
    phone = fui.NocturneApp(FakePage())
    phone.profile_section = "profile"
    main_controls = phone._profile_main({"state": "stopped"}, {"items": [], "index": -1})

    def _collect_text(ctrl, out):
        if ctrl is None:
            return
        val = getattr(ctrl, "value", None)
        if isinstance(val, str):
            out.append(val)
        label = getattr(ctrl, "label", None)
        if isinstance(label, str):
            out.append(label)
        content = getattr(ctrl, "content", None)
        if content is not None and not isinstance(content, str):
            _collect_text(content, out)
        for ch in getattr(ctrl, "controls", None) or []:
            _collect_text(ch, out)

    texts = []
    for c in main_controls:
        _collect_text(c, texts)
    blob = "\n".join(texts)
    check("Агент-диагност" in blob, "карточка «🛡 Агент-диагност» есть в Профиле телефона")

    phone.watchdog_open = False
    phone._toggle_watchdog()
    check(phone.watchdog_open and phone.profile_section == "profile",
          "открытие оверлея Агента переводит на секцию Профиля")
    ov = phone._profile_overlays()
    check(len(ov) >= 1 and phone._watchdog_panel() is not None,
          "мобильный оверлей Агента строится и попадает в _profile_overlays")

    phone._wd_preview()
    check("Nocturne" in phone._wd_result, "на телефоне работает предпросмотр санитизированного отчёта")

    # Очищаем логи ошибок от desktop-шага, чтобы проверить чистый user-error триаж.
    shutil.rmtree(os.path.join(TEST_HOME, "logs"), ignore_errors=True)
    phone._wd_desc = "Не даёт проголосовать в магазине, лимит 5"
    phone._wd_run()
    check("голос" in phone._wd_result.lower() and not phone._wd_ticket,
          "локальная проверка на телефоне выводит вердикт без тикета")

    try:
        raise RuntimeError("android crash /storage/emulated/0/Android/data/dev.nocturne")
    except Exception:
        wd.record_exception(context="phone-test")
    phone._wd_desc = "Падение при открытии"
    phone._wd_run()
    check("TKT-" in phone._wd_result and str(phone._wd_ticket or "").startswith("TKT-"),
          "при Traceback на телефоне выдаётся номер тикета TKT-")

    wd.network_probe = orig_probe
    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ WATCHDOG / АГЕНТА ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
