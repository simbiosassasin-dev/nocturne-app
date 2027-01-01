"""UI кастомных сервисов: боковая панель, диалоги управления и веб-панель QtWebEngine."""
import os
import shutil
import sqlite3
import tempfile
import time

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QLayout, QLineEdit, QMenu, QMessageBox, QPushButton, QSizePolicy,
    QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from core import paths, store
from desktop import adblock
from desktop import services as svc
from desktop import views as v


class FlowLayout(QLayout):
    """Переносимая сетка иконок: столько в ряд, сколько помещается в колонку."""

    def __init__(self, parent=None, spacing=2):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)
        self._items = []
        self._last_width = 219

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        self._last_width = width
        return self._layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._last_width = rect.width()
        self._layout(rect, False)

    def sizeHint(self):
        return QSize(self._last_width, self.heightForWidth(self._last_width))

    def minimumSize(self):
        s = QSize()
        for item in self._items:
            s = s.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _layout(self, rect, test_only):
        x, y, line_h = rect.x(), rect.y(), 0
        sx = self.spacing() if self.spacing() >= 0 else 2
        sy = sx
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + sx
            if next_x - sx > rect.right() and line_h > 0:
                x = rect.x()
                y += line_h + sy
                line_h = 0
                next_x = x + hint.width() + sx
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


class ServiceButton(QToolButton):
    """Кнопка-иконка сервиса с контекстным меню по правому клику."""

    context_requested = Signal(str, QPoint)

    def __init__(self, sid, parent=None):
        super().__init__(parent)
        self.sid = sid
        self.setObjectName("serviceIcon")
        self.setAutoRaise(True)
        self.setIconSize(QSize(svc.ICON_LOGICAL, svc.ICON_LOGICAL))
        self.setFixedSize(46, 46)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonIconOnly)

    def contextMenuEvent(self, ev):
        self.context_requested.emit(self.sid, self.mapToGlobal(ev.pos()))
        ev.accept()


class ServiceEditDialog(QDialog):
    """Добавление/редактирование сервиса с выбором и нормализацией иконки."""

    def __init__(self, item=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Сервис" if item else "Добавить сервис")
        self.setMinimumWidth(430)
        self._icon_key = (item or {}).get("icon", "")
        self._custom_file = ""
        self._item = item

        vl = QVBoxLayout(self)
        vl.addWidget(v.label("НАЗВАНИЕ", "gold"))
        self.name = QLineEdit((item or {}).get("name", ""))
        self.name.setPlaceholderText("Например, Discord")
        vl.addWidget(self.name)

        vl.addWidget(v.label("URL-ССЫЛКА", "gold"))
        self.url = QLineEdit((item or {}).get("url", ""))
        self.url.setPlaceholderText("https://discord.com")
        vl.addWidget(self.url)

        h = QHBoxLayout()
        self.preview = QLabel()
        self.preview.setFixedSize(44, 44)
        self.preview.setAlignment(Qt.AlignCenter)
        self._update_preview()
        h.addWidget(self.preview)
        pick = QPushButton("Выбрать иконку…")
        pick.clicked.connect(self.pick_icon)
        h.addWidget(pick, 1)
        reset = QPushButton("Сбросить")
        reset.clicked.connect(self.reset_icon)
        h.addWidget(reset)
        vl.addLayout(h)
        vl.addWidget(v.label("Картинка будет отцентрирована, приведена к 36×36 px и скруглена.", "muted", True))

        vl.addWidget(v.label("БЫСТРЫЕ ПРЕСЕТЫ", "gold"))
        pr = QHBoxLayout()
        for name, url, icon in svc.QUICK_PRESETS:
            b = QPushButton(name)
            b.setToolTip(url)
            b.clicked.connect(lambda _=False, n=name, u=url, i=icon: self.apply_preset(n, u, i))
            pr.addWidget(b)
        vl.addLayout(pr)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                              Qt.Horizontal, self)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        vl.addWidget(bb)

    def _update_preview(self):
        self.preview.setPixmap(svc.icon_pixmap(self._icon_key, "active"))
        self.preview.setToolTip("Предпросмотр иконки")

    def apply_preset(self, name, url, icon):
        if not self.name.text().strip():
            self.name.setText(name)
        if not self.url.text().strip():
            self.url.setText(url)
        self._icon_key = icon
        self._custom_file = ""
        self._update_preview()

    def pick_icon(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать иконку сервиса", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.svg *.webp *.ico *.bmp);;Все файлы (*)")
        if not path:
            return
        try:
            name = svc.normalize_icon_file(path)
        except Exception as e:
            QMessageBox.warning(self, "Иконка", f"Не удалось обработать изображение:\n{e}")
            return
        self._custom_file = name
        self._icon_key = "file:" + name
        self._update_preview()

    def reset_icon(self):
        self._custom_file = ""
        self._icon_key = ""
        self._update_preview()

    def accept(self):
        name = self.name.text().strip()
        url = svc.normalize_url(self.url.text())
        if not name:
            QMessageBox.warning(self, "Сервис", "Укажи название")
            return
        if not url:
            QMessageBox.warning(self, "Сервис", "Укажи корректную URL-ссылку")
            return
        self.result_data = {
            "name": name[:60],
            "url": url,
            "icon": self._icon_key or "preset:telegram",
        }
        super().accept()


class ServiceManageDialog(QDialog):
    """Управление списком сервисов из раздела «Настройки»."""

    changed = Signal()

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("Сервисы и соцсети")
        self.resize(560, 380)
        vl = QVBoxLayout(self)
        vl.addWidget(v.label("Список сервисов в левой колонке. Правый клик по иконке — редактировать, статус входа или удалить.", "muted", True))
        self.table = v.make_table(("Название", "URL", "Сессия"))
        self.table.setColumnCount(3)
        vl.addWidget(self.table, 1)

        hl = QHBoxLayout()
        add = QPushButton("+ Добавить сервис")
        add.setObjectName("primary")
        add.clicked.connect(self.add_service)
        edit = QPushButton("Редактировать")
        edit.clicked.connect(self.edit_service)
        dele = QPushButton("Удалить")
        dele.clicked.connect(self.delete_service)
        hl.addWidget(add)
        hl.addWidget(edit)
        hl.addWidget(dele)
        hl.addStretch(1)
        close = QPushButton("Готово")
        close.clicked.connect(self.accept)
        hl.addWidget(close)
        vl.addLayout(hl)
        self.reload()

    def _row_id(self):
        r = self.table.currentRow()
        if r < 0 or r >= len(self.manager.items):
            return None
        return self.manager.items[r]["id"]

    def reload(self):
        self.table.setRowCount(0)
        for it in self.manager.items:
            state = self.manager.state_of(it)
            labels = {"offline": "нет сети", "idle": "не вошёл", "active": "вошёл"}
            r = v.row(self.table, (it.get("name", ""), it.get("url", ""), labels[state]))
            self.table.item(r, 0).setData(Qt.UserRole, it["id"])

    def add_service(self):
        if self.manager.edit_service(None, self):
            self.reload()
            self.changed.emit()

    def edit_service(self):
        sid = self._row_id()
        if sid and self.manager.edit_service(sid, self):
            self.reload()
            self.changed.emit()

    def delete_service(self):
        sid = self._row_id()
        if sid:
            self.manager.remove_service(sid)
            self.reload()
            self.changed.emit()


_ServiceWebPage = None


def service_page_class():
    """QWebEnginePage, открывающая popup/OAuth-окна в той же веб-панели."""
    global _ServiceWebPage
    if _ServiceWebPage is None:
        from PySide6.QtWebEngineCore import QWebEnginePage

        class ServiceWebPage(QWebEnginePage):
            def __init__(self, profile, parent=None):
                super().__init__(profile, parent)
                # Qt 6.11+: явный запрос нового окна (VK ID / Google / OAuth)
                try:
                    self.newWindowRequested.connect(self._on_new_window)
                except Exception:
                    pass

            def createWindow(self, type_):
                # Старый путь Qt: любые popup-окна загружаем в эту же страницу
                return self

            def _on_new_window(self, request):
                try:
                    request.openIn(self)
                except Exception:
                    try:
                        self.setUrl(request.requestedUrl())
                    except Exception:
                        pass

        _ServiceWebPage = ServiceWebPage
    return _ServiceWebPage


class ServiceBrowser(QFrame):
    """Встроенная правая панель браузера с постоянным профилем
    (куки/сессии на диске).

    Панель — крайняя колонка главного QSplitter (не плавающее окно):
    ширину задаёт перетаскивание разделителя, по умолчанию скрыта.
    Масштаб страниц — 0.8 по умолчанию, в шапке кнопки −/+ (vk.ru).
    """

    page_activity = Signal()

    ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.5, 1.5, 0.1

    def __init__(self, profile, manager, parent=None):
        from PySide6.QtWebEngineWidgets import QWebEngineView

        super().__init__(parent)
        self.manager = manager
        self.profile = profile
        self._WebEnginePage = service_page_class()
        self._WebEngineView = QWebEngineView
        self.setObjectName("serviceBrowserPanel")
        self.setWindowTitle("Сервисы · Nocturne")
        self.setMinimumWidth(320)
        self.views = {}
        self.current_id = None
        self._zoom = 0.65                   # десктопный vk.ru влезает целиком

        vl = QVBoxLayout(self)
        vl.setContentsMargins(8, 8, 8, 8)
        vl.setSpacing(6)

        top = QHBoxLayout()
        self.btn_back = QPushButton("←")
        self.btn_fwd = QPushButton("→")
        self.btn_reload = QPushButton("⟳")
        for b in (self.btn_back, self.btn_fwd, self.btn_reload):
            b.setObjectName("icon")
            b.setFixedWidth(34)
            top.addWidget(b)
        self.title_lbl = v.label("Сервисы · Nocturne", "title")
        top.addWidget(self.title_lbl, 1)
        # Встроенный AdBlock (Этап 7): щит-переключатель в шапке браузера
        self.btn_adblock = QPushButton("🛡")
        self.btn_adblock.setObjectName("adblockBtn")
        self.btn_adblock.setCheckable(True)
        self.btn_adblock.setChecked(bool(getattr(manager, "adblock_enabled", True)))
        self.btn_adblock.setFixedSize(32, 28)
        self.btn_adblock.setCursor(Qt.PointingHandCursor)
        self.btn_adblock.clicked.connect(
            lambda _=False: self.manager.set_adblock(not self.manager.adblock_enabled))
        top.addWidget(self.btn_adblock)
        self.manager._style_adblock_tooltip(self.btn_adblock)
        # масштаб страницы: − / процент / + (сброс по клику на процент)
        self.btn_zoom_out = QPushButton("−")
        self.btn_zoom_out.setObjectName("icon")
        self.btn_zoom_out.setToolTip("Уменьшить масштаб")
        self.btn_zoom_in = QPushButton("+")
        self.btn_zoom_in.setObjectName("icon")
        self.btn_zoom_in.setToolTip("Увеличить масштаб")
        self.zoom_lbl = QPushButton("65%")
        self.zoom_lbl.setObjectName("icon")
        self.zoom_lbl.setToolTip("Масштаб страницы (клик — сброс к 100%)")
        self.zoom_lbl.setFixedWidth(48)
        for b in (self.btn_zoom_out, self.zoom_lbl, self.btn_zoom_in):
            b.setFixedHeight(28)
            top.addWidget(b)
        self.btn_ext = QPushButton("↗")
        self.btn_ext.setObjectName("icon")
        self.btn_ext.setToolTip("Открыть в системном браузере")
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("icon")
        self.btn_close.setToolTip("Закрыть панель сервисов")
        top.addWidget(self.btn_ext)
        top.addWidget(self.btn_close)
        vl.addLayout(top)

        self.chips = QHBoxLayout()
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.chips.setSpacing(4)
        self.chip_buttons = {}
        vl.addLayout(self.chips)

        self.stack = QStackedWidget()
        vl.addWidget(self.stack, 1)
        self.url_lbl = v.label("", "muted")
        self.url_lbl.setMaximumHeight(18)
        vl.addWidget(self.url_lbl)

        self.btn_back.clicked.connect(self.go_back)
        self.btn_fwd.clicked.connect(self.go_forward)
        self.btn_reload.clicked.connect(self.reload_current)
        self.btn_ext.clicked.connect(self.open_external)
        self.btn_close.clicked.connect(self.manager.mw.hide_service_panel)
        self.btn_zoom_out.clicked.connect(lambda: self.zoom_rel(-self.ZOOM_STEP))
        self.btn_zoom_in.clicked.connect(lambda: self.zoom_rel(self.ZOOM_STEP))
        self.zoom_lbl.clicked.connect(lambda: self.zoom_set(1.0))
        self._update_zoom_label()

    # --- Масштаб страниц ---

    def zoom_rel(self, delta):
        self.zoom_set(self._zoom + float(delta))

    def zoom_set(self, value):
        """Масштаб для всех страниц панели (0.5 … 1.5, шаг 0.1)."""
        value = round(max(self.ZOOM_MIN, min(self.ZOOM_MAX, float(value))), 2)
        if abs(value - self._zoom) < 0.005:
            return
        self._zoom = value
        for view in self.views.values():
            view.setZoomFactor(self._zoom)
        self._update_zoom_label()

    def _update_zoom_label(self):
        self.zoom_lbl.setText(f"{int(round(self._zoom * 100))}%")

    def _service(self, sid):
        for it in self.manager.items:
            if it["id"] == sid:
                return it
        return None

    def page_url(self, sid):
        view = self.views.get(sid)
        return view.url().toString() if view else ""

    def open(self, service):
        sid = service["id"]
        if sid not in self.views:
            view = self._WebEngineView(self)
            page = self._WebEnginePage(self.profile, view)
            view.setPage(page)
            view.urlChanged.connect(lambda _u, k=sid: self._on_activity(k))
            view.loadFinished.connect(lambda _ok, k=sid: self._on_activity(k))
            view.titleChanged.connect(lambda _t, k=sid: self._on_activity(k))
            self.views[sid] = view
            view.setZoomFactor(self._zoom)
            self.stack.addWidget(view)

            chip = QPushButton(service.get("name", sid)[:22])
            chip.setObjectName("nav")
            chip.clicked.connect(lambda _=False, k=sid: self.show_service(k))
            self.chips.addWidget(chip)
            self.chip_buttons[sid] = chip
            view.load(QUrl(service["url"]))

        self.show_service(sid)
        # встроенная правая панель вместо плавающего окна
        self.manager.mw.show_service_panel()

    def show_service(self, sid):
        view = self.views.get(sid)
        if not view:
            return
        self.current_id = sid
        self.stack.setCurrentWidget(view)
        it = self._service(sid)
        self.title_lbl.setText((it or {}).get("name", "Сервис"))
        self.url_lbl.setText(view.url().toString())
        for k, b in self.chip_buttons.items():
            b.setObjectName("navActive" if k == sid else "nav")
            b.style().unpolish(b)
            b.style().polish(b)
        self._on_activity(sid)

    def _on_activity(self, sid):
        if sid == self.current_id:
            view = self.views.get(sid)
            if view:
                self.url_lbl.setText(view.url().toString())
        self.page_activity.emit()

    def current_view(self):
        return self.views.get(self.current_id)

    def go_back(self):
        w = self.current_view()
        if w:
            w.back()

    def go_forward(self):
        w = self.current_view()
        if w:
            w.forward()

    def reload_current(self):
        w = self.current_view()
        if w:
            w.reload()

    def open_external(self):
        w = self.current_view()
        url = w.url().toString() if w else (self._service(self.current_id) or {}).get("url", "")
        if url:
            QDesktopServices.openUrl(QUrl(url))


class ServiceManager:
    """Координирует хранилище, сеть, куки, состояния и UI сервисов."""

    NET_URLS = (
        "https://www.google.com/generate_204",
        "https://ya.ru/favicon.ico",
        "https://1.1.1.1/cdn-cgi/trace",
    )
    JS_AUTH_PROBES = {
        "telegram": "(function(){try{return !!(localStorage.getItem('user_auth')"
                    "||sessionStorage.getItem('user_auth')||localStorage.getItem('stel_ssid'));}"
                    "catch(e){return false;}})()",
        "discord": "(function(){try{return !!localStorage.getItem('token');}catch(e){return false;}})()",
    }

    def __init__(self, main_window, view_signals=None):
        from PySide6.QtWidgets import QApplication

        self.mw = main_window
        self.sig = view_signals
        self.items = svc.load_services()
        self.online = True
        self.cookies = {}
        self._js_ok = {}
        self._probe_busy = set()
        self._redirect_busy = set()
        self._last_redirect = {}
        self._net_busy = False
        self._net_idx = 0
        self._browser = None
        self._profile = None
        self._manage_dialog = None
        # Встроенный AdBlock (по умолчанию включён, состояние в prefs.json)
        self.adblock_enabled = bool(store.load_prefs().get("adblock", True))
        self._adblock_interceptor = None
        self._adblock_script = None
        self.btn_adblock_side = None
        self._load_cookies_from_disk()
        self._net = QNetworkAccessManager(main_window)
        self._panel = None
        self._buttons = {}

        self._net_timer = QTimer(main_window)
        self._net_timer.timeout.connect(self.check_network)
        self._net_timer.start(5000)
        self._auth_timer = QTimer(main_window)
        self._auth_timer.timeout.connect(self._refresh_states)
        self._auth_timer.start(4000)
        self._redirect_timer = QTimer(main_window)
        self._redirect_timer.timeout.connect(self._check_auth_stall)
        self._redirect_timer.start(2000)
        QTimer.singleShot(0, self.check_network)

    # --- Состояния ---

    def state_of(self, service):
        if not self.online:
            return "offline"
        override = service.get("login", "auto")
        if override == "in":
            return "active"
        if override == "out":
            return "idle"
        sid = service.get("id", "")
        if self._auto_logged_in(service) or self._js_ok.get(sid):
            return "active"
        return "idle"

    def _auto_logged_in(self, service):
        # Учитываем куки основного и смежных доменов (для VK: .vk.ru, id.vk.ru и др.)
        if svc.has_auth_cookie(service["url"], self.cookies.values()):
            return True
        # Эвристика по смене URL: ушли со страницы логина на основной сервис
        if self._browser:
            url = self._browser.page_url(service.get("id", ""))
            if url:
                low = url.lower()
                allowed = svc.auth_domains(service["url"])
                host_base = svc.base_domain(url)
                if host_base and host_base in allowed and not any(h in low for h in svc.LOGIN_URL_HINTS):
                    if any(m in low for m in ("#/chat", "/channels/", "/app", "/feed", "/im", "/friends")):
                        return True
        return False

    def _refresh_states(self):
        if self._browser:
            # Подстраховка: подхватываем cookies из постоянного профиля на диске,
            # если сигнал cookieAdded по какой-то причине не пришёл.
            self._load_cookies_from_disk()
            for it in self.items:
                sid = it["id"]
                if sid in self._browser.views and it.get("login", "auto") == "auto":
                    probe = self.JS_AUTH_PROBES.get(it["icon"].split(":")[-1])
                    if probe and sid not in self._probe_busy:
                        self._probe_busy.add(sid)
                        try:
                            self._browser.views[sid].page().runJavaScript(
                                probe, lambda res, k=sid: self._js_result(k, bool(res)))
                        except Exception:
                            self._probe_busy.discard(sid)
        self._redraw()

    def _js_result(self, sid, ok):
        self._probe_busy.discard(sid)
        if self._js_ok.get(sid) != ok:
            self._js_ok[sid] = ok
            self._redraw()

    def _check_auth_stall(self):
        """Если OAuth/QR-страница пуста, но сессия уже получена — вернуться в сервис."""
        b = self._browser
        if not b or not self.online:
            return
        now = time.time()
        for it in self.items:
            sid = it["id"]
            view = b.views.get(sid)
            if not view or sid in self._redirect_busy:
                continue
            if now - self._last_redirect.get(sid, 0) < 8:
                continue
            url = view.url().toString()
            if not svc.is_auth_page_url(url, it["url"]):
                continue
            if not svc.has_auth_cookie(it["url"], self.cookies.values()):
                continue
            self._redirect_busy.add(sid)
            try:
                view.page().runJavaScript(
                    "(function(){var b=document.body;if(!b)return -1;"
                    "return b.innerText.trim().length + b.querySelectorAll('svg,canvas,video').length;})()",
                    lambda n, k=sid, u=url: self._auth_stall_result(k, u, n))
            except Exception:
                self._redirect_busy.discard(sid)

    def _auth_stall_result(self, sid, url, score):
        self._redirect_busy.discard(sid)
        if score is None or score >= 15:
            return
        b = self._browser
        view = b.views.get(sid) if b else None
        it = self.by_id(sid)
        if not view or not it or view.url().toString() != url:
            return
        if not svc.is_auth_page_url(url, it["url"]):
            return
        if not svc.has_auth_cookie(it["url"], self.cookies.values()):
            return
        self._last_redirect[sid] = time.time()
        view.load(QUrl(it["url"]))
        self.mw.toast("Авторизация получена — возврат в " + it["name"])

    def _redraw(self, list_changed=False):
        if self._panel:
            self.refresh(self.items, self.online, self.state_of)
        if self._manage_dialog and self._manage_dialog.isVisible():
            self._manage_dialog.reload()
        if self.sig:
            if list_changed:
                self.sig.services_changed.emit()
            else:
                self.sig.service_states_changed.emit()

    # --- Сеть (асинхронно, без блокировки UI) ---

    def check_network(self):
        if self._net_busy:
            return
        self._net_busy = True
        url = self.NET_URLS[self._net_idx % len(self.NET_URLS)]
        self._net_idx += 1
        try:
            req = QNetworkRequest(QUrl(url))
            req.setTransferTimeout(2500)
            reply = self._net.head(req)
            reply.finished.connect(lambda r=reply, u=url: self._net_done(r, u))
        except Exception:
            self._set_online(False)

    def _net_done(self, reply, url):
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        ok = reply.error() == QNetworkReply.NoError or (status is not None and int(status) >= 100)
        self._net_busy = False
        reply.deleteLater()
        self._set_online(bool(ok))

    def _set_online(self, ok):
        changed = self.online != bool(ok)
        self.online = bool(ok)
        if changed:
            self._redraw()

    # --- Постоянный профиль QWebEngine и cookies ---

    def _ensure_browser(self):
        from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile,
                                             QWebEngineSettings)
        from PySide6.QtWidgets import QApplication

        if self._browser:
            return self._browser
        os.makedirs(paths.WEB_PROFILE, exist_ok=True)
        os.makedirs(paths.WEB_CACHE, exist_ok=True)
        profile = QWebEngineProfile("nocturne-services", QApplication.instance())
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        profile.setHttpCacheMaximumSize(100 * 1024 * 1024)
        profile.setPersistentStoragePath(paths.WEB_PROFILE)
        profile.setCachePath(paths.WEB_CACHE)
        settings = profile.settings()
        settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.LocalStorageEnabled, True)
        self._profile = profile
        # AdBlock навешивается на профиль до создания первой страницы
        self._apply_adblock_to_profile()

        cs = profile.cookieStore()
        cs.cookieAdded.connect(self._cookie_added)
        cs.cookieRemoved.connect(self._cookie_removed)
        # Восстанавливаем известные cookies из Constant Cookies БД (если Qt ещё не отдал сигналы)
        self._load_cookies_from_disk()
        try:
            cs.loadAllCookies()
        except Exception:
            pass

        self._browser = ServiceBrowser(profile, self, self.mw)
        self._browser.page_activity.connect(self._refresh_states)
        self._sync_adblock_buttons()
        # крайняя правая колонка главного сплиттера, по умолчанию скрыта
        self.mw.right_splitter.addWidget(self._browser)
        self._browser.hide()
        return self._browser

    def _load_cookies_from_disk(self):
        for rel in ("Cookies", os.path.join("Network", "Cookies")):
            src = os.path.join(paths.WEB_PROFILE, rel)
            if not os.path.isfile(src):
                continue
            try:
                with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
                    tmp = tf.name
                shutil.copyfile(src, tmp)
                con = sqlite3.connect(tmp)
                for host, name, value, path_ in con.execute(
                        "SELECT host_key, name, value, path FROM cookies"):
                    key = (host, name, path_)
                    self.cookies[key] = (host, name, str(value or "").encode("utf-8", "ignore"))
                con.close()
                self._export_yt_cookies()
            except Exception:
                pass
            finally:
                try:
                    os.unlink(tmp)
                except Exception:
                    pass

    def _cookie_added(self, cookie):
        key = (str(cookie.domain()), bytes(cookie.name()).decode("utf-8", "ignore"),
               str(cookie.path()))
        self.cookies[key] = (key[0], key[1], bytes(cookie.value()))
        self._export_yt_cookies()
        self._refresh_states()

    def _export_yt_cookies(self):
        """Сохраняет куки YouTube/Google в Netscape-формате для yt-dlp (локально)."""
        yt_domains = ("youtube.com", "google.com", "google.ru", "youtu.be")
        lines = ["# Netscape HTTP Cookie File\n"]
        count = 0
        for (host, name, path_), (_, _, val_bytes) in list(self.cookies.items()):
            h = str(host or "").strip()
            if not any(h == d or h.endswith("." + d) for d in yt_domains):
                continue
            val = val_bytes.decode("utf-8", "ignore") if isinstance(val_bytes, (bytes, bytearray)) else str(val_bytes or "")
            if not val:
                continue
            include_sub = "TRUE" if h.startswith(".") else "FALSE"
            secure = "TRUE" if str(name).startswith("__Secure-") else "FALSE"
            p = str(path_ or "/")
            lines.append(f"{h}\t{include_sub}\t{p}\t{secure}\t2147483647\t{name}\t{val}\n")
            count += 1
        if count > 0:
            try:
                out_dir = os.path.dirname(paths.CACHE_MAP)
                os.makedirs(out_dir, exist_ok=True)
                out_path = os.path.join(out_dir, "yt_cookies.txt")
                tmp_path = out_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as cf:
                    cf.writelines(lines)
                os.replace(tmp_path, out_path)
            except Exception:
                pass

    def _cookie_removed(self, cookie):
        key = (str(cookie.domain()), bytes(cookie.name()).decode("utf-8", "ignore"),
               str(cookie.path()))
        self.cookies.pop(key, None)
        self._refresh_states()

    # --- Встроенный AdBlock ---

    def _style_adblock_tooltip(self, btn):
        state = "включена" if self.adblock_enabled else "выключена"
        btn.setToolTip(f"Блокировка рекламы (AdBlock): {state}\n"
                       "Клик — переключить")

    def _sync_adblock_buttons(self):
        for btn in (getattr(self, "btn_adblock_side", None),
                    getattr(getattr(self, "_browser", None),
                            "btn_adblock", None)):
            if btn is None:
                continue
            btn.blockSignals(True)
            btn.setChecked(self.adblock_enabled)
            btn.blockSignals(False)
            self._style_adblock_tooltip(btn)

    def _apply_adblock_to_profile(self):
        """Применить текущий режим AdBlock к профилю QWebEngine и вкладкам."""
        profile = self._profile
        if profile is None:
            return
        scripts = profile.scripts()
        if self.adblock_enabled:
            if self._adblock_interceptor is None:
                interceptor = adblock.adblock_interceptor_class()()
                interceptor.setParent(self.mw)   # живёт вместе с окном
                self._adblock_interceptor = interceptor
            profile.setUrlRequestInterceptor(self._adblock_interceptor)
            if self._adblock_script is None:
                self._adblock_script = adblock.build_adblock_script()
            if not scripts.contains(self._adblock_script):
                scripts.insert(self._adblock_script)
            # сразу применяем косметику к уже открытым страницам
            views = list(self._browser.views.values()) if self._browser else []
            for view in views:
                try:
                    view.page().runJavaScript(adblock.ADBLOCK_JS)
                except Exception:
                    pass
        else:
            profile.setUrlRequestInterceptor(None)
            if self._adblock_script is not None:
                try:
                    scripts.remove(self._adblock_script)
                except Exception:
                    pass
            views = list(self._browser.views.values()) if self._browser else []
            for view in views:
                try:
                    view.page().runJavaScript(adblock.ADBLOCK_CLEANUP_JS)
                except Exception:
                    pass

    def set_adblock(self, on):
        """Включить/выключить AdBlock (кнопка 🛡). Сохраняется в настройках."""
        self.adblock_enabled = bool(on)
        store.save_prefs({"adblock": self.adblock_enabled})
        self._apply_adblock_to_profile()
        self._sync_adblock_buttons()

    def open_service(self, sid):
        it = self.by_id(sid)
        if not it:
            return
        if not self.online:
            self.mw.toast("Нет интернета — сервис недоступен")
        browser = self._ensure_browser()
        browser.open(it)

    def open_url(self, sid, name, url):
        """Открыть произвольную ссылку во встроенной веб-панели (HUB)."""
        if not self.online:
            self.mw.toast("Нет интернета — ссылка недоступна")
        browser = self._ensure_browser()
        # повторное открытие того же слота с новым URL — просто перезагрузка
        view = browser.views.get(sid)
        if view is not None and view.url().toString() != url:
            from PySide6.QtCore import QUrl
            view.load(QUrl(url))
        browser.open({"id": sid, "name": str(name or "HUB"), "url": url})

    # --- Панель в боковой колонке ---

    def create_panel(self):
        panel = QFrame()
        panel.setObjectName("servicesPanel")
        vl = QVBoxLayout(panel)
        vl.setContentsMargins(4, 6, 4, 4)
        vl.setSpacing(4)

        head = QHBoxLayout()
        head.addWidget(v.label("СЕРВИСЫ", "gold"))
        head.addStretch(1)
        self._net_lbl = v.label("● сеть", "muted")
        head.addWidget(self._net_lbl)
        # Кнопка-переключатель AdBlock 🛡 в шапке панели сервисов
        shield = QToolButton()
        shield.setObjectName("serviceAdblock")
        shield.setText("🛡")
        shield.setCheckable(True)
        shield.setFixedSize(24, 24)
        shield.setCursor(Qt.PointingHandCursor)
        shield.clicked.connect(
            lambda _=False: self.set_adblock(not self.adblock_enabled))
        self.btn_adblock_side = shield
        self._style_adblock_tooltip(shield)
        shield.setChecked(self.adblock_enabled)
        head.addWidget(shield)
        add = QToolButton()
        add.setObjectName("serviceAdd")
        add.setText("+")
        add.setToolTip("Добавить сервис")
        add.setFixedSize(24, 24)
        add.clicked.connect(lambda: self.edit_service(None))
        head.addWidget(add)
        vl.addLayout(head)

        self._grid = FlowLayout(spacing=2)
        vl.addLayout(self._grid)
        self._panel = panel
        self._redraw(list_changed=True)
        return panel

    def _rebuild_buttons(self):
        for b in self._buttons.values():
            b.deleteLater()
        self._buttons.clear()
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for it in self.items:
            b = ServiceButton(it["id"])
            b.clicked.connect(lambda _=False, k=it["id"]: self.open_service(k))
            b.context_requested.connect(self._icon_menu)
            self._grid.addWidget(b)
            self._buttons[it["id"]] = b

    def refresh(self, items, online, state_fn):
        if not self._panel:
            return
        try:
            self._net_lbl.setText("● сеть" if online else "○ нет сети")
            self._net_lbl.setObjectName(
                "serviceOnline" if online else "serviceOffline")
            self._net_lbl.style().unpolish(self._net_lbl)
            self._net_lbl.style().polish(self._net_lbl)
        except RuntimeError:
            return                      # панель уже разрушается при выходе
        if set(self._buttons.keys()) != {it["id"] for it in items}:
            try:
                self._rebuild_buttons()
            except RuntimeError:
                return
        for it in items:
            b = self._buttons.get(it["id"])
            if not b:
                continue
            state = state_fn(it)
            b.setIcon(svc.icon_qicon(it.get("icon", ""), state))
            b.setToolTip(f"{it['name']}\n{svc.STATE_LABELS[state]}\nПравый клик — меню")

    def _icon_menu(self, sid, pos):
        it = self.by_id(sid)
        if not it:
            return
        menu = QMenu(self.mw)
        menu.addAction("Открыть", lambda: self.open_service(sid))
        menu.addSeparator()
        menu.addAction("Редактировать…", lambda: self.edit_service(sid))
        state = menu.addMenu("Статус входа")
        cur = it.get("login", "auto")
        for key, text in (("auto", "Автоопределение"), ("in", "Вход выполнен"), ("out", "Не вошёл")):
            a = state.addAction(text)
            a.setCheckable(True)
            a.setChecked(cur == key)
            a.triggered.connect(lambda _=False, k=sid, m=key: self.set_login_state(k, m))
        menu.addSeparator()
        dele = menu.addAction("Удалить")
        dele.triggered.connect(lambda: self.remove_service(sid))
        menu.exec(pos)

    # --- CRUD ---

    def by_id(self, sid):
        for it in self.items:
            if it["id"] == sid:
                return it
        return None

    def _save(self):
        svc.save_services(self.items)
        self._redraw(list_changed=True)

    def set_login_state(self, sid, mode):
        it = self.by_id(sid)
        if not it:
            return
        it["login"] = mode
        self._save()

    def edit_service(self, sid, parent=None):
        item = self.by_id(sid) if sid else None
        dlg = ServiceEditDialog(item, parent or self.mw)
        if dlg.exec() != QDialog.Accepted:
            return False
        data = dlg.result_data
        if item:
            item.update(data)
            self._js_ok.pop(sid, None)
        else:
            new_id = "svc_" + os.urandom(4).hex()
            self.items.append({"id": new_id, **data, "login": "auto", "added": int(__import__("time").time())})
        self._save()
        self.mw.toast("Сервис сохранён: " + data["name"])
        return True

    def remove_service(self, sid):
        it = self.by_id(sid)
        if not it:
            return
        self.items = [x for x in self.items if x["id"] != sid]
        self._js_ok.pop(sid, None)
        if self._browser and sid in self._browser.views:
            w = self._browser.views.pop(sid)
            w.deleteLater()
            b = self._browser.chip_buttons.pop(sid, None)
            if b:
                b.deleteLater()
            if self._browser.current_id == sid:
                self._browser.current_id = None
        self._save()
        self.mw.toast("Сервис удалён: " + it["name"])

    def show_manage_dialog(self):
        if self._manage_dialog and self._manage_dialog.isVisible():
            self._manage_dialog.raise_()
            return
        self._manage_dialog = ServiceManageDialog(self, self.mw)
        self._manage_dialog.changed.connect(lambda: self._redraw())
        self._manage_dialog.show()
