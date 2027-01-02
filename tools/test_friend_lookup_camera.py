#!/usr/bin/env python3
"""Тесты фиксов QR-камеры и поиска друга по короткому коду (Проблемы 1 и 2).

Проверяет:
Проблема 1 (QR-камера):
  1. Camera сначала монтируется в page.overlay и проходит page.update(),
     и только ПОСЛЕ этого запрашивается разрешение и вызывается camera.initialize().
  2. Разрешение камеры запрашивается/проверяется через PermissionHandler
     (Permission.CAMERA / PermissionType.CAMERA); при отказе initialize() НЕ вызывается,
     а пользователю показывается понятный текст ошибки.
  3. camera_initialized == True выставляется только после успешного await initialize().
  4. Кнопка «Сканировать сейчас», take_picture/capture_image и фоновый цикл заблокированы,
     пока camera_initialized == False.
  5. initialize() и take_picture() обёрнуты в try/except; при закрытии экрана камера
     освобождается и удаляется из overlay без исключений.
Проблема 2 (поиск по коду друга):
  1. Нормализация NCT-XXXX-XXXX (регистр, пробелы, дефисы/подчёркивания, слитный NCT).
  2. Асинхронный поиск не падает молча: логирование/traceback, таймаут и обязательный
     finally, снимающий статус «поиск идёт» (friend_searching = False).
  3. Карточка найденного пользователя или сообщение «не найден»/ошибка явно
     отрисовываются в контейнере результата с вызовом page.update().
  4. core.sync.lookup_friend_by_short_id укладывается в общий дедлайн и не висит
     на зависших TCP-соединениях.

Запуск:
  NOCTURNE_DISABLE_AUTO_UPDATE=1 python -u tools/test_friend_lookup_camera.py
"""
import asyncio
import contextlib
import enum
import io
import json
import os
import shutil
import sys
import time
import types

os.environ["NOCTURNE_DISABLE_AUTO_UPDATE"] = "1"
os.environ["NOCTURNE_DISABLE_RELAY"] = "1"
TEST_HOME = "/tmp/opencode/test_friend_lookup_camera"
os.environ["NOCTURNE_HOME"] = TEST_HOME

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import flet as ft  # noqa: E402

fails = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}", flush=True)
    if not cond:
        fails.append(text)


# ---------------------------------------------------------------------------
# Фейки flet_camera и flet_permission_handler (не требуют нативных плагинов)
# ---------------------------------------------------------------------------

class _CamLensDir:
    BACK = "back"
    FRONT = "front"


class _ResPreset:
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class FakeCamera:
    instances = []
    on_initialize = None

    def __init__(self):
        self.initialized = False
        self.calls = []
        self.initialize_args = []
        self.take_picture_calls = 0
        self.fail_initialize = None
        self.fail_take = None
        self.picture = b"\xff\xd8fake-jpeg"
        self.pause_calls = 0
        self.dispose_calls = 0
        self.stop_stream_calls = 0
        FakeCamera.instances.append(self)

    async def get_available_cameras(self):
        self.calls.append("get_available_cameras")
        return [
            types.SimpleNamespace(name="front0", lens_direction=_CamLensDir.FRONT,
                                  sensor_orientation=270, lens_type="normal"),
            types.SimpleNamespace(name="back0", lens_direction=_CamLensDir.BACK,
                                  sensor_orientation=90, lens_type="normal"),
        ]

    async def initialize(self, description, resolution_preset, enable_audio=True):
        self.calls.append("initialize")
        self.initialize_args.append((description, resolution_preset, enable_audio))
        if FakeCamera.on_initialize is not None:
            FakeCamera.on_initialize(self)
        if self.fail_initialize is not None:
            raise self.fail_initialize
        self.initialized = True

    async def take_picture(self):
        self.take_picture_calls += 1
        self.calls.append("take_picture")
        if self.fail_take is not None:
            raise self.fail_take
        if not self.initialized:
            raise Exception("Camera is not initialized. Call initialize() first.")
        return self.picture

    async def pause_preview(self):
        self.pause_calls += 1

    async def stop_image_stream(self):
        self.stop_stream_calls += 1

    async def dispose(self):
        self.dispose_calls += 1
        self.initialized = False


class _PermEnum:
    CAMERA = "camera"


class _PermTypeAlt:
    """Вариант enum для проверки совместимости PermissionType.CAMERA."""
    CAMERA = "camera_alt"


class _PermStatus(enum.Enum):
    GRANTED = "granted"
    DENIED = "denied"
    PERMANENTLY_DENIED = "permanently_denied"


class FakePermissionHandler:
    instances = []
    status = _PermStatus.GRANTED
    after_request = _PermStatus.GRANTED

    def __init__(self):
        self.status_calls = []
        self.request_calls = []
        FakePermissionHandler.instances.append(self)

    async def get_status(self, perm):
        self.status_calls.append(perm)
        return type(self).status

    async def request(self, perm):
        self.request_calls.append(perm)
        return type(self).after_request

    async def open_app_settings(self):
        return True


fake_fc = types.ModuleType("flet_camera")
fake_fc.Camera = FakeCamera
fake_fc.CameraLensDirection = _CamLensDir
fake_fc.ResolutionPreset = _ResPreset

fake_fph = types.ModuleType("flet_permission_handler")
fake_fph.PermissionHandler = FakePermissionHandler
fake_fph.Permission = _PermEnum
fake_fph.PermissionStatus = _PermStatus

sys.modules["flet_camera"] = fake_fc
sys.modules["flet_permission_handler"] = fake_fph


# ---------------------------------------------------------------------------
# FakePage с отслеживанием overlay/update и заглушкой run_task (как в других тестах)
# ---------------------------------------------------------------------------

class TrackingOverlay(list):
    def __init__(self, events):
        super().__init__()
        self._events = events

    def append(self, item):
        self._events.append(("overlay_append", item))
        super().append(item)

    def remove(self, item):
        self._events.append(("overlay_remove", item))
        super().remove(item)


class FakePage:
    def __init__(self):
        self.events = []
        self.width = 390
        self.height = 844
        self.title = ""
        self.padding = 0
        self.spacing = 0
        self.bgcolor = ""
        self.theme_mode = None
        self.theme = None
        self.platform = ft.PagePlatform.ANDROID
        self.web = False
        self.overlay = TrackingOverlay(self.events)
        self.services = []
        self.dialogs = []
        self.added = []
        self.controls = []
        self.data = {}
        self.update_calls = 0
        self.ran_tasks = []

    def add(self, c):
        self.added.append(c)

    def update(self, *a, **k):
        self.update_calls += 1
        self.events.append(("page_update",))

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def register_service(self, s):
        self.services.append(s)

    def run_task(self, handler, *a, **k):
        # Заглушка как в test_audit_smoke: закрывает корутину и НЕ возвращает Future.
        self.ran_tasks.append(getattr(handler, "__name__", str(handler)))
        try:
            c = handler(*a, **k) if callable(handler) else handler
            if hasattr(c, "close"):
                c.close()
        except Exception:
            pass
        return None

    def run_thread(self, fn, *a, **k):
        pass


def walk(ctrl):
    if ctrl is None:
        return
    if isinstance(ctrl, (list, tuple)):
        for x in ctrl:
            yield from walk(x)
        return
    yield ctrl
    content = getattr(ctrl, "content", None)
    if content is not None:
        yield from walk(content)
    controls = getattr(ctrl, "controls", None)
    if isinstance(controls, list):
        for c in controls:
            yield from walk(c)


def texts_in(ctrl):
    return [c.value for c in walk(ctrl) if isinstance(c, ft.Text) and c.value is not None]


def find_button_by_text(root, label):
    for c in walk(root):
        if isinstance(c, ft.Container) and callable(getattr(c, "on_click", None)):
            if label in texts_in(c):
                return c
    return None


def make_app(fui, defer_names=()):
    """Создаёт NocturneApp на FakePage; coroutine-функции из defer_names складываются в очередь."""
    page = FakePage()
    app = fui.NocturneApp(page)
    pending = []
    if defer_names:
        real_sched = app._schedule_coro

        def selective(coro_fn, *a):
            if getattr(coro_fn, "__name__", "") in defer_names:
                pending.append((coro_fn, a))
            else:
                real_sched(coro_fn, *a)

        app._schedule_coro = selective
    app._pending_inits = pending
    return app, page


def make_foreign_invite(name="Алиса Тест"):
    """Создаёт валидный приглашательный код от ДРУГОГО node_id (не нашего)."""
    from core import friends
    st = friends.default_state()
    st["identity"] = {"node_id": "n_friendtest" + str(int(time.time() * 1000))[-6:],
                      "secret_hex": os.urandom(32).hex()}
    code, _link, _inv = friends.create_invite(
        state=st, name=name, addresses=["http://127.0.0.1:1"], ttl=600)
    return code


# ---------------------------------------------------------------------------
# Секции тестов
# ---------------------------------------------------------------------------

def test_normalize():
    from core import friends
    print("\n=== A. normalize_short_id ===")
    good = [
        "NCT-WTKD-LJZD", "  nct-wtkd-ljzd  ", "\tNCT-WTKD-LJZD\n",
        "NCTWTKDLJZD", "nctwtkdljzd", "nctwtkd-ljzd", "wtkdljzd",
        "wtkd_ljzd", "WTKD LJZD", "nct - wtkd - ljzd",
    ]
    for raw in good:
        got = friends.normalize_short_id(raw)
        check(got == "NCT-WTKD-LJZD", f"normalize_short_id({raw!r}) == NCT-WTKD-LJZD (получено {got!r})")
    bad = ["", None, "NCT-WTKD-LJZI", "NCT-0000-0000", "NOCTURNE-FRIEND-b.abc",
           "nocturne://friend?c=b.abc", "123", "NCT-ABC"]
    for raw in bad:
        got = friends.normalize_short_id(raw)
        check(got == "", f"некорректный ввод {raw!r} отклонён (получено {got!r})")


def test_qr_camera_lifecycle(fui):
    print("\n=== B. QR-камера: монтирование → page.update() → разрешение → initialize ===")
    FakeCamera.instances.clear()
    FakePermissionHandler.instances.clear()
    FakePermissionHandler.status = _PermStatus.DENIED
    FakePermissionHandler.after_request = _PermStatus.GRANTED

    app, page = make_app(fui, defer_names={"init_qr_camera"})
    pending = app._pending_inits

    app._open_qr_scanner()
    check(len(pending) == 1, "инициализация камеры запланирована после отрисовки (не inline)")
    host = app._qr_camera_overlay
    cam = app._qr_camera_ctl
    check(host is not None and host in page.overlay, "overlay QR-сканера добавлен на страницу")
    cam_in_host = any(c is cam for c in walk(host))
    check(cam_in_host, "контрол Camera находится внутри overlay-контейнера на странице")
    check(page.update_calls >= 1, "page.update() вызван после добавления Camera в overlay")

    # До завершения инициализации всё заблокировано, даже если вызвать вручную.
    check(app.camera_initialized is False and app._qr_camera_initialized is False,
          "camera_initialized == False до вызова camera.initialize()")
    check(app._qr_scan_btn is not None and app._qr_scan_btn.disabled is True,
          "кнопка «Сканировать сейчас» заблокирована (disabled=True) до инициализации")
    check("initialize" not in cam.calls, "camera.initialize ещё не вызывался до монтирования")

    before_takes = cam.take_picture_calls
    r_click = app._qr_manual_scan()
    r_bg = asyncio.run(app._qr_scan_once(False))
    check(r_click is False and r_bg is False and cam.take_picture_calls == before_takes,
          "take_picture и фоновый цикл заблокированы, пока camera_initialized == False")
    check("Камера ещё" in (app._qr_status_text.value or ""),
          "при нажатии до готовности выводится понятный статус ожидания камеры")

    # Проверяем порядок вызовов в момент входа в initialize().
    snapshot = {}

    def on_init(c):
        snapshot["camera_in_overlay"] = any(x is c for x in walk(page.overlay))
        snapshot["page_update_calls"] = page.update_calls
        snapshot["flag_at_entry"] = app.camera_initialized
        snapshot["btn_disabled_at_entry"] = app._qr_scan_btn.disabled
        perm = FakePermissionHandler.instances[-1]
        snapshot["perm_checked_before_init"] = bool(perm.status_calls and perm.request_calls)
        snapshot["perm_service_attached"] = perm in page.services

    FakeCamera.on_initialize = on_init
    try:
        fn, args = pending.pop(0)
        asyncio.run(fn(*args))
    finally:
        FakeCamera.on_initialize = None

    check(snapshot.get("camera_in_overlay") is True and snapshot.get("page_update_calls", 0) >= 1,
          "в момент initialize() Camera уже смонтирована и page.update() уже вызывался")
    check(snapshot.get("perm_checked_before_init") is True and snapshot.get("perm_service_attached") is True,
          "PermissionHandler проверен (get_status→request) и прикреплён к странице до initialize")
    check(snapshot.get("flag_at_entry") is False and snapshot.get("btn_disabled_at_entry") is True,
          "на входе в initialize() camera_initialized всё ещё False и кнопка заблокирована")
    check(app.camera_initialized is True and app._qr_camera_initialized is True,
          "после успешного await initialize() флаг camera_initialized == True")
    check(app._qr_scan_btn.disabled is False and app._qr_scan_btn.opacity == 1.0,
          "после инициализации кнопка «Сканировать сейчас» разблокирована")
    check(cam.initialize_args and cam.initialize_args[0][0].name == "back0",
          "выбрана задняя камера (lens_direction BACK)")
    check("Наведите камеру" in (app._qr_status_text.value or ""),
          "статус приглашает навести камеру на QR-код")

    # Проверка сквозного пути: кадр → QR → закрытие камеры → поиск → карточка в UI.
    app.tab = "friends"
    app.friends_hub_open = True
    panel = app._card_friends()
    page.add(panel)
    check(app._friend_result_box is not None and any(x is app._friend_result_box for x in walk(panel)),
          "контейнер результата поиска присутствует на вкладке «Друзья» без лишних кликов")

    target_invite = make_foreign_invite("Алиса Скан")
    orig_lookup = fui.sync_mod.lookup_friend_by_short_id
    orig_decode = app._decode_qr_from_bytes
    seen_ids = []
    def fake_lookup(sid, **kw):
        seen_ids.append(sid)
        return {"ok": True, "short_id": sid, "name": "Алиса Скан", "code": target_invite}
    fui.sync_mod.lookup_friend_by_short_id = fake_lookup
    app._decode_qr_from_bytes = lambda b: "  nctwtkdljzd "
    updates_before = page.update_calls

    async def _scan_and_settle():
        ok_scan = await app._qr_scan_once(True)
        for _ in range(30):
            if not app.friend_searching:
                break
            await asyncio.sleep(0.02)
        return ok_scan

    try:
        scanned = asyncio.run(_scan_and_settle())
    finally:
        fui.sync_mod.lookup_friend_by_short_id = orig_lookup
        app._decode_qr_from_bytes = orig_decode

    check(scanned is True, "сканирование распознало QR и завершилось успешно")
    check(app._qr_camera_overlay is None and host not in page.overlay,
          "после распознавания QR overlay сканера закрыт")
    check(app.camera_initialized is False and app._qr_camera_initialized is False,
          "после закрытия сканера флаги camera_initialized сброшены")
    check(cam.pause_calls >= 1 and cam.dispose_calls >= 1,
          "при закрытии камеры вызваны pause_preview и dispose (освобождение ресурса)")
    check(seen_ids == ["NCT-WTKD-LJZD"] and app.friend_code_draft == "NCT-WTKD-LJZD",
          f"код из QR нормализован перед поиском: {seen_ids}")
    res = app.friend_lookup_result or {}
    card_texts = texts_in(app._friend_result_box.content)
    check(res.get("found") is True and res.get("name") == "Алиса Скан" and "Алиса Скан" in card_texts,
          f"карточка найденного пользователя отрисована в UI: тексты={card_texts}")
    check(any("NCT-WTKD-LJZD" in str(t) for t in card_texts),
          "в карточке найденного отображается его Nocturne ID")
    check(app.friend_searching is False and app._friend_search_btn.disabled is False,
          "после завершения поиска friend_searching == False и кнопка разблокирована")
    check(page.update_calls > updates_before, "после поиска вызван page.update()")
    check("Найден" in (app._friend_status_lbl.value or ""),
          f"статус-метка отражает найденного пользователя: {app._friend_status_lbl.value!r}")

    # Кнопка «Отправить заявку» внутри карточки найденного реально отправляет заявку.
    orig_deliver = fui.sync_mod.deliver_friend_request
    fui.sync_mod.deliver_friend_request = lambda *a, **k: {"ok": True}
    try:
        card_btn = find_button_by_text(app._friend_result_box.content, "Отправить заявку")
        check(card_btn is not None, "в карточке найденного есть рабочая кнопка «Отправить заявку»")
        if card_btn is not None:
            card_btn.on_click(None)
            for _ in range(30):
                if app.friend_lookup_status.startswith("✓ Заявка в друзья доставлена"):
                    break
                time.sleep(0.02)
            check(app.friend_lookup_status.startswith("✓ Заявка") and app.friend_code_draft == "",
                  f"клик по кнопке карточки создаёт заявку и обновляет статус: {app.friend_lookup_status!r}")
    finally:
        fui.sync_mod.deliver_friend_request = orig_deliver
    time.sleep(0.05)


def test_qr_permission_denied(fui):
    print("\n=== C. QR-камера: отказ в разрешении → initialize() НЕ вызывается ===")
    for label, st_now, st_req, needle in [
        ("DENIED", _PermStatus.DENIED, _PermStatus.DENIED, "Нет разрешения"),
        ("PERMANENTLY_DENIED", _PermStatus.DENIED, _PermStatus.PERMANENTLY_DENIED, "настройки"),
    ]:
        FakeCamera.instances.clear()
        FakePermissionHandler.status = st_now
        FakePermissionHandler.after_request = st_req
        app, page = make_app(fui)
        try:
            app._open_qr_scanner()
            cam = FakeCamera.instances[-1]
            status_txt = (app._qr_status_text.value or "")
            check("initialize" not in cam.calls, f"{label}: camera.initialize() НЕ вызывается при отказе")
            check(app.camera_initialized is False and app._qr_scan_btn.disabled is True,
                  f"{label}: camera_initialized == False и кнопка заблокирована")
            check(needle.lower() in status_txt.lower() and "камер" in status_txt.lower(),
                  f"{label}: понятный текст ошибки показан пользователю: {status_txt!r}")
            before_takes = cam.take_picture_calls
            app._qr_manual_scan()
            asyncio.run(app._qr_scan_once(False))
            check(cam.take_picture_calls == before_takes,
                  f"{label}: take_picture не вызывается без разрешения/инициализации")
        finally:
            app._close_qr_scanner()
        check(app.camera_initialized is False and app._qr_camera_overlay is None,
              f"{label}: закрытие экрана после отказа сбрасывает состояние и оверлей")


def test_qr_exceptions(fui):
    print("\n=== D. QR-камера: исключения в initialize() и take_picture() не роняют UI ===")
    FakePermissionHandler.status = _PermStatus.GRANTED
    FakePermissionHandler.after_request = _PermStatus.GRANTED

    FakeCamera.instances.clear()
    orig_cls_init = FakeCamera.__init__
    def init_with_fail(self):
        orig_cls_init(self)
        self.fail_initialize = RuntimeError("HAL camera exploded")
    FakeCamera.__init__ = init_with_fail
    app, page = make_app(fui)
    err = None
    try:
        app._open_qr_scanner()
    except Exception as exc:
        err = exc
    finally:
        FakeCamera.__init__ = orig_cls_init
    cam = FakeCamera.instances[-1]
    check(err is None, f"исключение в initialize() перехвачено (не вылетает наружу: {err})")
    check(app.camera_initialized is False and app._qr_camera_initialized is False and app._qr_scan_btn.disabled is True,
          "после ошибки initialize() camera_initialized остаётся False и кнопка заблокирована")
    check("Ошибка камеры" in (app._qr_status_text.value or ""),
          f"ошибка initialize() выведена пользователю: {app._qr_status_text.value!r}")
    app._close_qr_scanner()
    check(cam.pause_calls >= 1, "после ошибки initialize() камера корректно очищается")

    # Ошибка при снимке (take_picture)
    FakeCamera.instances.clear()
    app2, page2 = make_app(fui)
    app2._open_qr_scanner()
    cam2 = app2._qr_camera_ctl
    check(app2.camera_initialized is True, "повторное открытие сканера инициализирует камеру успешно")
    cam2.fail_take = Exception("Camera is not initialized. Call initialize() first.")
    res = None
    err2 = None
    try:
        res = asyncio.run(app2._qr_scan_once(True))
    except Exception as exc:
        err2 = exc
    check(err2 is None and res is False, "исключение в take_picture() перехвачено и обработано")
    check("Ошибка снимка" in (app2._qr_status_text.value or "") and app2._qr_scan_busy is False,
          f"статус ошибки снимка обновлён, busy-флаг сброшен в finally: {app2._qr_status_text.value!r}")
    app2._close_qr_scanner()


def test_story_camera(fui):
    print("\n=== E. Камера историй: та же безопасная инициализация ===")
    FakePermissionHandler.status = _PermStatus.GRANTED
    FakePermissionHandler.after_request = _PermStatus.GRANTED
    FakeCamera.instances.clear()
    app, page = make_app(fui, defer_names={"init_story_camera"})
    pending = app._pending_inits
    app._open_camera_story()
    cam = app._camera_ctl
    check(cam is not None and app._camera_overlay in page.overlay and app.camera_initialized is False,
          "камера истории смонтирована с camera_initialized == False")
    # Запускаем async take_photo до инициализации
    asyncio.run(app._story_take_photo())
    check(cam.take_picture_calls == 0 and app.story_image is None,
          "камера истории блокирует снимок до завершения initialize()")
    # Запускаем отложенную инициализацию
    for fn, args in pending:
        asyncio.run(fn(*args))
    check(app.camera_initialized is True, "после initialize() камера истории готова (camera_initialized == True)")
    # _story_take_photo — coroutine function, вызываем через asyncio.run
    asyncio.run(app._story_take_photo())
    check(app.story_image and os.path.isfile(app.story_image),
          "после инициализации снимок камеры истории сохраняется в файл")
    app._close_camera_story()
    check(app.camera_initialized is False and app._camera_overlay is None,
          "закрытие камеры истории сбрасывает флаг и оверлей")


def test_friend_search_ui(fui):
    print("\n=== F. Поиск друга по коду: UI-карточка / не найден / ошибка / таймаут / finally ===")
    orig_lookup = fui.sync_mod.lookup_friend_by_short_id
    orig_deliver = fui.sync_mod.deliver_friend_request
    orig_timeout = fui.FRIEND_LOOKUP_TIMEOUT
    fui.sync_mod.deliver_friend_request = lambda *a, **k: {"ok": True}

    invite_code = make_foreign_invite("Борис Найден")

    try:
        # 1) Найден — с нормализацией слитного lowercase ввода
        app, page = make_app(fui)
        app.tab = "friends"
        panel = app._card_friends()
        page.add(panel)
        seen = []
        def ok_lookup(sid, **kw):
            seen.append(sid)
            return {"ok": True, "short_id": sid, "name": "Борис Найден", "code": invite_code}
        fui.sync_mod.lookup_friend_by_short_id = ok_lookup

        app.friend_code_draft = "  nct-brxk-ljzd  ".replace("BRXK", "WTKD")  # "nct-wtkd-ljzd"
        app.friend_code_draft = "  nctwtkdljzd "
        updates0 = page.update_calls
        app._friend_send_request()

        check(seen == ["NCT-WTKD-LJZD"], f"поиск ищет по нормализованному NCT-ID: {seen}")
        res = app.friend_lookup_result or {}
        check(res.get("found") is True and res.get("name") == "Борис Найден",
              "результат поиска сохранён как найденный пользователь")
        rtexts = texts_in(app._friend_result_box.content)
        check(app._friend_result_box.visible is True and any("Борис Найден" in str(t) for t in rtexts),
              f"карточка найденного отрисована в контейнере результата: {rtexts}")
        check(app.friend_searching is False and app._friend_search_btn.disabled is False,
              "после успешного поиска friend_searching == False (finally) и кнопка активна")
        check(page.update_calls > updates0, "page.update() вызван при старте и при завершении поиска")

        # 2) «Не найден» (None)
        app.friend_code_draft = "NCT-WTKD-LJZD"
        fui.sync_mod.lookup_friend_by_short_id = lambda sid, **kw: None
        app._friend_send_request()
        res = app.friend_lookup_result or {}
        rtexts = texts_in(app._friend_result_box.content)
        check(res.get("found") is False and any("не найден" in str(t).lower() for t in rtexts),
              f"при ответе None в UI выводится «не найден»: {rtexts}")
        check(app.friend_searching is False and app._friend_search_btn.disabled is False,
              "после «не найден» статус «поиск идёт» сброшен")
        check("не найден" in (app._friend_status_lbl.value or "").lower(),
              "статус-метка также показывает «не найден»")

        # 3) Исключение внутри поиска — логируется (traceback в stderr) и сбрасывает загрузку
        def boom_lookup(sid, **kw):
            raise RuntimeError("connection refused (simulated)")
        fui.sync_mod.lookup_friend_by_short_id = boom_lookup
        stderr_buf = io.StringIO()
        err = None
        try:
            with contextlib.redirect_stderr(stderr_buf):
                app._friend_send_request()
        except Exception as exc:
            err = exc
        check(err is None, "исключение в поиске не уходит наружу из _friend_send_request")
        err_log = stderr_buf.getvalue()
        check("RuntimeError" in err_log and "connection refused" in err_log,
              "исключение залогировано с traceback в stderr/logcat")
        check(app.friend_searching is False and app._friend_search_btn.disabled is False,
              "finally гарантированно сбрасывает friend_searching после исключения")
        etexts = texts_in(app._friend_result_box.content)
        check(app._friend_result_box.visible is True and any("Ошибка" in str(t) for t in etexts),
              f"сообщение об ошибке отрисовано в UI: {etexts}")

        # 4) Таймаут поиска (FRIEND_LOOKUP_TIMEOUT уменьшаем для теста).
        # Измеряем именно момент сброса UI-состояния (а не ожидание завершения
        # фонового потока executor при остановке event loop в asyncio.run).
        def slow_lookup(sid, **kw):
            time.sleep(2.5)
            return None
        fui.sync_mod.lookup_friend_by_short_id = slow_lookup
        fui.FRIEND_LOOKUP_TIMEOUT = 0.25

        async def _run_timeout_case():
            loop = asyncio.get_running_loop()
            orig_rt = app.page.run_task
            app.page.run_task = lambda handler, *a, **k: loop.create_task(handler(*a, **k))
            try:
                t0 = time.monotonic()
                app._friend_send_request()
                while app.friend_searching and (time.monotonic() - t0) < 3.0:
                    await asyncio.sleep(0.01)
                return time.monotonic() - t0
            finally:
                app.page.run_task = orig_rt

        elapsed = asyncio.run(_run_timeout_case())
        fui.FRIEND_LOOKUP_TIMEOUT = orig_timeout
        ttexts = texts_in(app._friend_result_box.content)
        check(elapsed < 1.0 and app.friend_searching is False,
              f"таймаут поиска срабатывает за {elapsed:.2f}с и сбрасывает загрузку")
        check(any("времени" in str(t).lower() or "таймаут" in str(t).lower() for t in ttexts),
              f"пользователю показано сообщение о таймауте: {ttexts}")

        # 5) Свой собственный ID и повторный клик во время поиска
        fui.sync_mod.lookup_friend_by_short_id = ok_lookup
        seen.clear()
        app.friend_code_draft = fui.friends_mod.my_short_id()
        app._friend_send_request()
        check(not seen and "собственный" in (app.friend_lookup_status or "").lower(),
              "свой собственный NCT-ID отклоняется без сетевого запроса")
        app.friend_searching = True
        app.friend_code_draft = "NCT-WTKD-LJZD"
        app._friend_send_request()
        check(not seen, "повторный клик во время активного поиска игнорируется")
        app.friend_searching = False

        # 6) Реальный асинхронный цикл страницы (как Flet page.run_task на event loop)
        class LoopPage(FakePage):
            def run_task(self, handler, *a, **k):
                loop = asyncio.get_running_loop()
                return loop.create_task(handler(*a, **k))

        async def run_real_loop():
            lp = LoopPage()
            la = fui.NocturneApp(lp)
            la._card_friends()
            la.friend_code_draft = "nct-wtkd-ljzd"
            la._friend_send_request()
            check(la.friend_searching is True, "в реальном event loop флаг friend_searching=True сразу при старте")
            await asyncio.sleep(0.35)
            return la, lp

        fui.sync_mod.lookup_friend_by_short_id = ok_lookup
        la, lp = asyncio.run(run_real_loop())
        check(la.friend_searching is False and (la.friend_lookup_result or {}).get("found") is True,
              "при запуске через реальный page.run_task(event loop) результат доходит в UI и флаг сбрасывается")
        check(lp.update_calls > 0, "при асинхронном цикле вызывался page.update()")

        # 7) Пустой ввод
        la.friend_code_draft = "   "
        la._friend_send_request()
        check(la.friend_searching is False and la.friend_lookup_result is not None,
              "пустой код друга обрабатывается без зависания")
    finally:
        fui.sync_mod.lookup_friend_by_short_id = orig_lookup
        fui.sync_mod.deliver_friend_request = orig_deliver
        fui.FRIEND_LOOKUP_TIMEOUT = orig_timeout


def test_sync_lookup_deadline():
    print("\n=== G. core.sync.lookup_friend_by_short_id: общий дедлайн и ранний возврат ===")
    from core import friends, sync as sync_mod

    # 1) Свой ID → {"error": "self"} без сети
    r_self = sync_mod.lookup_friend_by_short_id(friends.my_short_id())
    check(isinstance(r_self, dict) and r_self.get("error") == "self",
          "lookup_friend_by_short_id для своего ID сразу возвращает {'error': 'self'}")

    # 2) Все сокеты «висят» дольше дедлайна → функция всё равно возвращается вовремя
    orig_urlopen = sync_mod.urllib.request.urlopen
    orig_discover = sync_mod.discover
    orig_candidates = sync_mod._subnet_candidate_urls
    orig_relay = sync_mod.relay.lookup_via_relay

    def hanging_urlopen(req, timeout=None):
        time.sleep(6.0)
        raise OSError("simulated hang")

    def hanging_relay(short_id, timeout=6.5):
        time.sleep(6.0)
        return None

    try:
        sync_mod.urllib.request.urlopen = hanging_urlopen
        sync_mod.discover = lambda timeout=1.2: [{"url": "http://127.0.0.1:19991"}]
        sync_mod._subnet_candidate_urls = lambda ports: [f"http://10.0.0.{i}:19991" for i in range(1, 30)]
        sync_mod.relay.lookup_via_relay = hanging_relay

        t0 = time.monotonic()
        out = sync_mod.lookup_friend_by_short_id("NCT-WTKD-LJZD", overall_timeout=2.5)
        dt = time.monotonic() - t0
        check(out is None and dt < 4.5,
              f"при зависших сокетах и реле поиск возвращает None за {dt:.2f}с (дедлайн 2.5с), не висит")

        # 3) Найден по приоритетному адресу быстро, даже если relay висит
        class FakeResp:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self):
                return json.dumps({"ok": True, "short_id": "NCT-WTKD-LJZD",
                                   "name": "LAN Друг", "code": "CODE-123"}).encode("utf-8")

        def fast_urlopen(req, timeout=None):
            url = getattr(req, "full_url", str(req))
            if "127.0.0.1:19991" in url:
                return FakeResp()
            time.sleep(3.0)
            raise OSError("slow")

        sync_mod.urllib.request.urlopen = fast_urlopen
        t1 = time.monotonic()
        found = sync_mod.lookup_friend_by_short_id("nctwtkdljzd", extra_urls=["http://127.0.0.1:19991"],
                                                  overall_timeout=10.0)
        dt2 = time.monotonic() - t1
        check(isinstance(found, dict) and found.get("code") == "CODE-123" and dt2 < 3.0,
              f"найденный в LAN узел возвращается сразу ({dt2:.2f}с), не дожидаясь медленного relay")
        check(isinstance(found, dict) and found.get("short_id") == "NCT-WTKD-LJZD",
              "результат LAN-поиска содержит нормализованный short_id")
    finally:
        sync_mod.urllib.request.urlopen = orig_urlopen
        sync_mod.discover = orig_discover
        sync_mod._subnet_candidate_urls = orig_candidates
        sync_mod.relay.lookup_via_relay = orig_relay


def main():
    os.makedirs("/tmp/opencode", exist_ok=True)
    shutil.rmtree(TEST_HOME, ignore_errors=True)
    os.makedirs(TEST_HOME, exist_ok=True)

    from core import relay as relay_mod
    from phone import ui as fui

    class _NoopRelayListener:
        def start(self):
            return self
        def stop(self):
            pass

    orig_start_sync = fui.NocturneApp._start_sync_client
    orig_relay_cls = relay_mod.RelayListener
    fui.NocturneApp._start_sync_client = lambda self: None
    relay_mod.RelayListener = _NoopRelayListener
    try:
        test_normalize()
        test_qr_camera_lifecycle(fui)
        test_qr_permission_denied(fui)
        test_qr_exceptions(fui)
        test_story_camera(fui)
        test_friend_search_ui(fui)
        test_sync_lookup_deadline()
    finally:
        fui.NocturneApp._start_sync_client = orig_start_sync
        relay_mod.RelayListener = orig_relay_cls

    print("\n" + "=" * 60)
    if fails:
        print(f"FAIL: {len(fails)} проверок не прошли:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("OK: все проверки test_friend_lookup_camera.py прошли")


if __name__ == "__main__":
    main()
