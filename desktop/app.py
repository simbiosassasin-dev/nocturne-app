#!/usr/bin/env python3
"""Нативное десктопное приложение Nocturne (PySide6)."""
import base64
import json
import os
import sys
import shutil
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from PySide6.QtCore import (Qt, QSize, QTimer, QProcess, QSettings, Signal,
                            QObject, QPropertyAnimation, QEasingCurve)
from PySide6.QtGui import (QColor, QIcon, QKeySequence, QLinearGradient, QPainter,
                           QPixmap, QShortcut)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QSlider, QSizePolicy, QSplitter, QStackedLayout, QStackedWidget,
    QVBoxLayout, QWidget,
)

from core import (updater, friends as friends_mod, assets_registry, feed, hub, paths, player, seasons, store,
                  sync as sync_mod)
from desktop import anim, chat_ui, feed_ui, group_ui, hub_ui, profile_ui
from desktop import season_ui
from desktop import service_ui
from desktop import shop_ui
from desktop import sticker_ui
from desktop import themes
from desktop import views as v


class SidebarFrame(QFrame):
    """Боковая панель с приглушённой подложкой Hollow Smile (18% + затухание)."""

    def __init__(self):
        super().__init__()
        self._bg = None

    def set_bg(self, pixmap):
        self._bg = pixmap
        self.update()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if self._bg is None or self._bg.isNull():
            return
        t = themes.active_palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setClipRect(0, 0, self.width() - 1, self.height())
        # в светлой пергаментной теме фирменный арт делаем ещё деликатнее
        p.setOpacity(0.10 if themes.active_mode() == themes.LIGHT_MODE else 0.18)
        pm = self._bg.scaled(self.size(), Qt.KeepAspectRatioByExpanding,
                             Qt.SmoothTransformation)
        p.drawPixmap((self.width() - pm.width()) // 2,
                     (self.height() - pm.height()) // 2, pm)
        p.setOpacity(1.0)
        panel = QColor(t["panel"])
        transparent = QColor(t["panel"])
        transparent.setAlpha(0)
        fade = 130
        h = self.height()
        if h > fade * 2:
            top = QLinearGradient(0, 0, 0, fade)
            top.setColorAt(0, panel)
            top.setColorAt(1, transparent)
            p.fillRect(0, 0, self.width(), fade, top)
            bottom = QLinearGradient(0, h - fade, 0, h)
            bottom.setColorAt(0, transparent)
            bottom.setColorAt(1, panel)
            p.fillRect(0, h - fade, self.width(), fade, bottom)
        p.end()


class Bridge(QObject):
    data_changed = Signal()
    notify = Signal(str)
    theme_changed = Signal()


def app_icon():
    """Иконка приложения: assets/icon.png (Hollow Smile, прозрачная маска),
    в запасном варианте — старый SVG."""
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    for name in ("icon.png", "icon_256.png"):
        png_path = os.path.join(root, "assets", name)
        if os.path.exists(png_path):
            pix = QPixmap(png_path)
            if not pix.isNull():
                return QIcon(pix)
    svg_path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "nocturne.svg")
    if os.path.exists(svg_path):
        renderer = QSvgRenderer(svg_path)
        pix = QPixmap(256, 256)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        renderer.render(painter)
        painter.end()
        return QIcon(pix)
    return QIcon()


class QtAudioBackend(player.AudioBackend):
    """Встроенный фолбэк-плеер на PySide6.QtMultimedia (работает без mpv.exe)."""
    name = "qt"

    def __init__(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        self._QUrl = QUrl
        self._mp = QMediaPlayer()
        self._ao = QAudioOutput()
        self._ao.setVolume(1.0)
        self._mp.setAudioOutput(self._ao)
        self._ended = False
        self._mp.mediaStatusChanged.connect(self._on_status)

    def _on_status(self, st):
        from PySide6.QtMultimedia import QMediaPlayer
        if st == QMediaPlayer.MediaStatus.EndOfMedia:
            self._ended = True

    def start(self, track, play_url, paused=False):
        self._mp.stop()
        self._ended = False
        u = self._QUrl.fromLocalFile(play_url) if os.path.exists(str(play_url)) else self._QUrl(str(play_url))
        self._mp.setSource(u)
        if paused:
            self._mp.pause()
        else:
            self._mp.play()
        return {"pid": os.getpid()}

    def stop(self):
        self._ended = False
        self._mp.stop()

    def running(self):
        from PySide6.QtMultimedia import QMediaPlayer
        return self._mp.playbackState() != QMediaPlayer.PlaybackState.StoppedState

    def poll(self):
        from PySide6.QtMultimedia import QMediaPlayer
        st = self._mp.playbackState()
        pos = max(0, int(self._mp.position() // 1000))
        dur = max(0, int(self._mp.duration() // 1000))
        d = {"pos": pos, "paused": st == QMediaPlayer.PlaybackState.PausedState}
        if dur > 0:
            d["dur"] = dur
        if self._ended:
            d["ended"] = True
        return d

    def toggle(self):
        from PySide6.QtMultimedia import QMediaPlayer
        if self._mp.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._mp.pause()
        else:
            self._mp.play()

    def set_pause(self, paused):
        if paused:
            self._mp.pause()
        else:
            self._mp.play()

    def seek_rel(self, sec):
        self._mp.setPosition(max(0, int(self._mp.position() + float(sec) * 1000)))

    def seek_abs(self, sec):
        self._mp.setPosition(max(0, int(float(sec) * 1000)))

    def set_volume(self, vol):
        self._ao.setVolume(max(0.0, min(1.0, float(vol) / 100.0)))


class FriendInviteToast(QFrame):
    """Всплывающая плашка в стиле Steam справа внизу при новой заявке в друзья."""
    def __init__(self, parent, req, on_accept, on_open):
        super().__init__(parent)
        self.setObjectName("card")
        self.setFixedWidth(320)
        self.setStyleSheet(
            "QFrame#card { background: rgba(24, 16, 22, 244); "
            "border: 1px solid #d4af37; border-radius: 12px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        title = QLabel("✦ ЗАЯВКА В ДРУЗЬЯ")
        title.setStyleSheet("color: #d4af37; font-weight: bold; font-size: 11px; letter-spacing: 1px;")
        top.addWidget(title, 1)
        btn_x = QPushButton("✕")
        btn_x.setFixedSize(22, 22)
        btn_x.setStyleSheet("background: transparent; color: #aaa; border: none;")
        btn_x.clicked.connect(self.hide)
        top.addWidget(btn_x)
        lay.addLayout(top)

        sender = str(req.get("name") or req.get("from_node") or "Пользователь")
        msg = str(req.get("message") or "Хочет добавить тебя в друзья Nocturne")[:80]
        lbl_name = QLabel(sender)
        lbl_name.setStyleSheet("color: #f3ead8; font-weight: bold; font-size: 14px;")
        lay.addWidget(lbl_name)
        lbl_msg = QLabel(msg)
        lbl_msg.setWordWrap(True)
        lbl_msg.setStyleSheet("color: #b8afa6; font-size: 11px;")
        lay.addWidget(lbl_msg)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        b_acc = QPushButton("✓ Принять")
        b_acc.setObjectName("primary")
        b_acc.clicked.connect(lambda _=False: on_accept(req["request_id"]))
        b_open = QPushButton("Открыть")
        b_open.setObjectName("chip")
        b_open.clicked.connect(lambda _=False: on_open())
        btns.addWidget(b_acc, 1)
        btns.addWidget(b_open)
        lay.addLayout(btns)
        self.adjustSize()


class CompressibleHeader(QFrame):
    """Шапка центра, которую можно сжать по ширине ниже минимума её layout.

    В шапке живут HUB-слоты, статус синхронизации и кнопки; их суммарный
    minimumSizeHint (~760–1070 px) не должен блокировать QSplitter панели
    сервисов. По ширине родительского layout шапка может сжиматься (контент
    адаптируется через ``_adapt_hub_titles``), по высоте — сохраняет
    естественный минимум."""

    def minimumSizeHint(self):
        base = super().minimumSizeHint()
        return QSize(0, max(34, base.height()))

    def minimumSize(self):
        return QSize(0, super().minimumSize().height())


class CurrentPageStack(QStackedWidget):
    """Стек страниц, минимальный размер которого определяет только текущая.

    Базовый QStackedWidget сообщает максимум минимальных размеров всех
    страниц сразу: одна широкая страница (например, «Плейлисты» с её
    таблицами) не даёт сжать текущий «Профиль» при открытой панели сервисов,
    и QSplitter зажимает панель до минимума 320 px. Здесь минимум и
    подсказка размера берутся у активной страницы."""

    def __init__(self, parent=None):
        super().__init__(parent)
        try:
            self.layout().setStackingMode(QStackedLayout.StackOne)
        except Exception:
            pass
        self.currentChanged.connect(lambda _i: self.updateGeometry())

    def minimumSizeHint(self):
        w = self.currentWidget()
        if w is not None and w.minimumSizeHint().isValid():
            return w.minimumSizeHint()
        return super().minimumSizeHint()

    def sizeHint(self):
        w = self.currentWidget()
        if w is not None and w.sizeHint().isValid():
            return w.sizeHint()
        return super().sizeHint()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        paths.ensure_dirs()
        self.setWindowTitle("Nocturne")
        self.setWindowIcon(app_icon())
        self.resize(1240, 800)
        # Этап 7: допускаем узкие окна (< 1000 px) — правая колонка
        # в этом режиме перетекает в ленту профиля
        self.setMinimumSize(340, 300)
        self._ui_scale = max(0.75, min(1.65, float(store.load_prefs().get("ui_scale", 1.0))))
        self._scale_anim = None
        self.bridge = Bridge()
        self.signals = v.ViewSignals()
        self.manager = sync_mod.SyncManager(on_update=lambda: self.bridge.data_changed.emit())
        self._seeking = False
        self._play_started = 0
        self._queue_key = None
        self._manual_stop = False
        self._auto_next_guard = 0.0
        self._seen_friend_reqs = set()
        self._friend_toast = None
        try:
            st0 = friends_mod.load_state()
            self._seen_friend_reqs = {r["request_id"] for r in friends_mod.list_requests(st0, "in", "pending")}
        except Exception:
            pass
        self._friend_poll_timer = QTimer(self)
        self._friend_poll_timer.timeout.connect(self._poll_incoming_friends)
        self._friend_poll_timer.start(2500)

        root = QWidget()
        self.setCentralWidget(root)
        main = QHBoxLayout(root)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # --- Боковая панель ---
        self.sidebar = SidebarFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(248)
        sl = QVBoxLayout(self.sidebar)
        sl.setContentsMargins(14, 20, 14, 14)
        sl.setSpacing(5)
        brand = QHBoxLayout()
        self.brand_rune = QLabel("✦")
        self.brand_rune.setObjectName("big")
        bt = QVBoxLayout()
        bt.addWidget(v.label("NOCTURNE", "brand"))
        sub = v.label("музыкальный ритуал · v" + paths.VERSION, "brandSub")
        sub.setToolTip("Nocturne v" + paths.VERSION)
        bt.addWidget(sub)
        brand.addWidget(self.brand_rune)
        brand.addLayout(bt)
        sl.addLayout(brand)
        sl.addSpacing(18)
        self.nav_buttons = {}
        self.pages = {}
        self.page_order = []

        sync_zoom_row = QHBoxLayout()
        sync_zoom_row.setContentsMargins(0, 0, 0, 0)
        sync_zoom_row.setSpacing(6)
        self.sync_badge = QPushButton("● Синхронизация")
        self.sync_badge.setObjectName("nav")
        self.sync_badge.clicked.connect(lambda: self.select("sync"))
        sync_zoom_row.addWidget(self.sync_badge, 1)
        self.btn_zoom = QPushButton(f"🔍 {int(round(self._ui_scale * 100))}%")
        self.btn_zoom.setObjectName("chip")
        self.btn_zoom.setCursor(Qt.PointingHandCursor)
        self.btn_zoom.setToolTip("Масштаб интерфейса (Ctrl + / Ctrl - / Ctrl 0)")
        self.btn_zoom.clicked.connect(self._open_zoom_popup)
        sync_zoom_row.addWidget(self.btn_zoom, 0)
        sl.addLayout(sync_zoom_row)
        main.addWidget(self.sidebar)

        # --- Правая область (станет центральной колонкой сплиттера) ---
        self.center = QWidget()
        self.center.setObjectName("centerPane")
        right = QVBoxLayout(self.center)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.header = CompressibleHeader()
        self.header.setObjectName("header")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(20, 12, 20, 12)
        self.section_title = v.label("Поиск", "section")
        hl.addWidget(self.section_title, 1)
        # HUB быстрого запуска: 5 настраиваемых слотов в шапке
        # notify → toast (см. ниже): уведомления HUB видны и в статус-баре,
        # и через сигнал приложения
        self.hub_bar = hub_ui.HubBar(opener=self._hub_open,
                                     notifier=self.signals.notify.emit)
        hl.addWidget(self.hub_bar)
        self.sync_dot = v.label("", "muted")
        hl.addWidget(self.sync_dot)
        # Этап 11: сезонный бейдж (Новый год / Хэллоуин)
        self.season_badge = QLabel("")
        self.season_badge.setObjectName("seasonBadge")
        self.season_badge.setVisible(False)
        hl.addWidget(self.season_badge)
        # Этап 9: переключатель тёмной/светлой темы (🌙 / ☀️)
        self.btn_theme = QPushButton("☀️")
        self.btn_theme.setObjectName("icon")
        self.btn_theme.setFixedSize(40, 34)
        self.btn_theme.setCursor(Qt.PointingHandCursor)
        self.btn_theme.setToolTip("Переключить тёмную/светлую тему")
        self.btn_theme.clicked.connect(self.toggle_theme)
        hl.addWidget(self.btn_theme)
        right.addWidget(self.header)

        self.stack = CurrentPageStack()
        right.addWidget(self.stack, 1)

        self.playerbar = QFrame()
        self.playerbar.setObjectName("playerbar")
        pl = QHBoxLayout(self.playerbar)
        pl.setContentsMargins(8, 8, 8, 8)
        pl.setSpacing(6)
        self.cover = QLabel("✦")
        self.cover.setObjectName("big")
        self.cover.setFixedWidth(30)
        self.cover.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.cover)
        pt = QVBoxLayout()
        pt.setContentsMargins(0, 0, 0, 0)
        pt.setSpacing(1)
        self.now_title = v.label("Ничего не играет", "title")
        self.now_artist = v.label("Nocturne", "muted")
        pt.addWidget(self.now_title)
        pt.addWidget(self.now_artist)
        ptw = QWidget()
        ptw.setLayout(pt)
        ptw.setMinimumWidth(70)
        ptw.setMaximumWidth(260)
        ptw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        pl.addWidget(ptw, 1)

        self.btn_prev = QPushButton("⏮\uFE0E")
        self.btn_prev.setObjectName("playerIcon")
        self.btn_play = QPushButton("▶")
        self.btn_play.setObjectName("play")
        self.btn_play.setFixedWidth(40)
        self.btn_next = QPushButton("⏭\uFE0E")
        self.btn_next.setObjectName("playerIcon")
        self.btn_repeat = QPushButton("↻")
        self.btn_repeat.setObjectName("playerIcon")
        self.btn_repeat.setToolTip("Повтор: выкл")
        self.btn_repeat.setCursor(Qt.PointingHandCursor)
        for b in (self.btn_prev, self.btn_next, self.btn_repeat):
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_prev.clicked.connect(self.play_prev)
        self.btn_next.clicked.connect(self.play_next)
        self.btn_repeat.clicked.connect(self.cycle_repeat_play)
        self.btn_play.clicked.connect(self.toggle_play)
        pl.addWidget(self.btn_prev)
        pl.addWidget(self.btn_play)
        pl.addWidget(self.btn_next)
        pl.addWidget(self.btn_repeat)

        self.time_lbl = v.label("0:00 / 0:00", "muted")
        self.time_lbl.setFixedWidth(80)
        self.time_lbl.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.time_lbl)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.setMinimumWidth(50)
        self.seek.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.seek.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek.sliderReleased.connect(self._seek_done)
        pl.addWidget(self.seek, 1)
        self.cache_lbl = v.label("", "muted")
        self.cache_lbl.setFixedWidth(30)
        self.cache_lbl.setAlignment(Qt.AlignCenter)
        pl.addWidget(self.cache_lbl)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setMinimumWidth(50)
        self.vol.setMaximumWidth(90)
        self.vol.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.vol.valueChanged.connect(lambda x: player.set_volume(x))
        pl.addWidget(self.vol)

        self.btn_friend_req = QPushButton("👤+ 1")
        self.btn_friend_req.setCursor(Qt.PointingHandCursor)
        self.btn_friend_req.setFixedHeight(28)
        self.btn_friend_req.setToolTip("Входящая заявка в друзья — нажми, чтобы открыть")
        self.btn_friend_req.setStyleSheet(
            "QPushButton { background: rgba(212, 175, 55, 0.25); color: #ffe082; "
            "border: 1px solid #d4af37; border-radius: 14px; padding: 2px 10px; font-weight: bold; }"
            "QPushButton:hover { background: rgba(212, 175, 55, 0.42); color: #ffffff; }"
        )
        self.btn_friend_req.clicked.connect(self._open_friends_window)
        self.btn_friend_req.setVisible(False)
        pl.addWidget(self.btn_friend_req)

        right.addWidget(self.playerbar)

        # --- Главный сплиттер: центр | встроенная панель сервисов ---
        # Крайняя правая колонка справа от центральной области; ширину
        # можно менять перетаскиванием разделителя. Панель по умолчанию
        # скрыта (показывается по иконке сервиса в левом нижнем меню).
        self.right_splitter = QSplitter(Qt.Horizontal)
        self.right_splitter.setObjectName("mainSplitter")
        self.right_splitter.setChildrenCollapsible(False)
        self.right_splitter.addWidget(self.center)
        self.right_splitter.setStretchFactor(0, 1)
        self.center.setMinimumWidth(0)
        # при ручном перетаскивании разделителя HubBar тоже должен сжиматься
        self.right_splitter.splitterMoved.connect(
            lambda _pos, _idx: QTimer.singleShot(0, self._adapt_hub_titles))
        main.addWidget(self.right_splitter, 1)

        # --- Экраны ---
        self._add_page("profile", "Профиль", "◉", profile_ui.ProfilePage(self.signals))
        self._add_page("feed", "Лента", "◌", feed_ui.FeedPage(self.signals))
        self._add_page("chat", "Чат", "✉", chat_ui.ChatPage(self.signals))
        self._add_page("search", "Поиск", "⌕", v.SearchPage(self.signals))
        self._add_page("queue", "Плеер", "▶", v.QueuePage(self.signals))
        self._add_page("shop", "Магазин", "🛍", shop_ui.ShopPage(self.signals))
        self._add_page("history", "История", "◷", v.HistoryPage(self.signals))
        self._add_page("playlists", "Плейлисты", "♫", v.PlaylistsPage(self.signals))
        self._add_page("sources", "Источники", "⚯", v.SourcesPage(self.signals))
        self._add_page("settings", "Настройки", "✧", v.SettingsPage(self.signals))
        self._add_page("sync", "Синхронизация", "⇄", v.SyncPage(self.signals, self.manager))

        # Страница группы (блог) — без пункта в меню: открывается кликом
        # по плашке «ГРУППЫ» в правой колонке профиля (Этап 6)
        self.pages["group"] = group_ui.GroupPage(self.signals)
        self.stack.addWidget(self.pages["group"])

        for i, (key, title, mark, _) in enumerate(self.page_order):
            b = QPushButton(f"{mark}   {title}")
            b.setObjectName("nav")
            b.clicked.connect(lambda _=False, k=key: self.select(k))
            sl.insertWidget(2 + i, b)
            self.nav_buttons[key] = b
        # Задача 3: отдельный пункт «Плеер» убран из бокового меню ПК — вход
        # в плеер/очередь находится в Профиле (кнопка «▶ Плеер» карточки Музыка).
        # Сама страница queue и нижний плеербар остаются (select("queue") работает).
        for _hidden_key in ("queue", "playlists", "sources", "sync"):
            _nb = self.nav_buttons.get(_hidden_key)
            if _nb is not None:
                _nb.setVisible(False)
        # «Друзья» в левом меню сразу под «Профилем»: открывает отдельное окно друзей
        self.friends_btn = QPushButton("   Друзья")
        self.friends_btn.setObjectName("nav")
        self.friends_btn.setToolTip("Список друзей и приглашения")
        self.friends_btn.setIconSize(QSize(15, 15))
        self.friends_btn.clicked.connect(self._open_friends_window)
        self.friends_btn.setIcon(self._friends_nav_icon())
        sl.insertWidget(3, self.friends_btn)
        sl.insertStretch(3 + len(self.page_order), 1)
        # Кастомные сервисы — в пустующей нижней части левой колонки
        self.services = service_ui.ServiceManager(self)
        sl.addWidget(self.services.create_panel())

        # --- Сигналы ---
        self.signals.play_tracks.connect(self.play_tracks)
        self.signals.notify.connect(self.toast)
        self.signals.data_changed.connect(self.reload_all)
        self.signals.theme_changed.connect(self.apply_theme)
        self.signals.open_search.connect(lambda: self.select("search"))
        self.signals.services_changed.connect(self._services_updated)
        self.signals.service_states_changed.connect(self._services_updated)
        self.signals.manage_services.connect(lambda: self.services.show_manage_dialog())
        self.signals.add_service.connect(lambda: self.services.edit_service(None))
        self.signals.open_chat.connect(self._open_chat)
        self.signals.open_group.connect(self._open_group)
        self.signals.open_profile.connect(lambda: self.select("profile"))
        self.services.sig = self.signals
        self.pages["settings"].service_state_fn = self.services.state_of
        self.bridge.data_changed.connect(self.reload_all)
        self.bridge.notify.connect(self.toast)
        self.bridge.theme_changed.connect(self.apply_theme)

        # Этап 8: стартовая автоочистка историй (> 24 ч) и фоновый GC кэша
        try:
            feed.startup_cleanup()
            feed.start_background_cleanup()
        except Exception:
            pass

        self._setup_shortcuts()
        self.apply_theme()
        self.select("search")
        self.reload_all()
        self.manager.start()

        if shutil.which("mpv") is None:
            try:
                player.set_backend(QtAudioBackend())
            except Exception:
                pass
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(400)
        QTimer.singleShot(3500, self._bg_check_updates)

        s = QSettings("Nocturne", "Nocturne")
        if s.value("geometry"):
            self.restoreGeometry(s.value("geometry"))
        self.vol.blockSignals(True)
        self.vol.setValue(int(store.load_prefs().get("volume", 100)))
        self.vol.blockSignals(False)

    def _add_page(self, key, title, mark, page):
        self.pages[key] = page
        self.page_order.append((key, title, mark, page))
        self.stack.addWidget(page)

    def _open_friends_window(self):
        prof = self.pages.get("profile")
        if prof is not None and hasattr(prof, "open_friends_hub"):
            prof.open_friends_hub()
        else:
            self.select("profile")

    def select(self, key):
        page = self.pages.get(key)
        if not page:
            return
        prev = self.stack.currentWidget()
        self.stack.setCurrentWidget(page)
        self.section_title.setText(page.title)
        # группа — подстраница профиля: подсветка остаётся на «Профиль»
        nav_key = "profile" if key == "group" else key
        for k, b in self.nav_buttons.items():
            b.setObjectName("navActive" if k == nav_key else "nav")
            b.style().unpolish(b)
            b.style().polish(b)
        if prev is not page:
            # мягкое плавное появление страницы (170 мс, OutCubic)
            anim.fade_in(page, 170)
        if hasattr(page, "reload"):
            page.reload()

    def _services_updated(self):
        if "settings" in self.pages:
            self.pages["settings"].reload_services()

    def _open_chat(self, fid):
        """Друг в колонке «Друзья» → диалог во вкладке «Чат»."""
        self.select("chat")
        page = self.pages.get("chat")
        if page:
            page.open_dialog(str(fid))

    def _open_group(self, gid):
        """Плашка группы в правой колонке → страница блога в центре."""
        page = self.pages.get("group")
        if page:
            page.open_group(str(gid))
            self.select("group")

    # --- Встроенная панель сервисов (правая колонка сплиттера) ---

    def _service_panel_width(self):
        """Комфортная стартовая ширина: ~52% ширины окна,
        но не меньше 740 px — чтобы десктопная версия vk.ru помещалась
        без горизонтального скролла."""
        sw = max(self.right_splitter.width(), self.width() - 220)
        want = max(int(self.width() * 0.56), 830)
        cap = sw - 340
        if cap < 360:
            cap = int(sw * 0.55)
        return max(360, min(want, cap))

    def _apply_service_panel_size(self):
        browser = self.services._browser
        if browser is None or not browser.isVisible():
            return
        panel_w = self._service_panel_width()
        sw = self.right_splitter.width()
        if sw > panel_w:
            self.right_splitter.setSizes([sw - panel_w, panel_w])

    def show_service_panel(self):
        """Открыть панель сервисов справа (вызывается ServiceBrowser.open)."""
        browser = self.services._browser
        page = self.pages.get("profile")
        if page:
            # правая колонка «Друзья» уступает место — центр не сжимается дважды
            page.set_friends_visible(False)
        if browser is None:
            return
        if not browser.isVisible():
            browser.show()
        # Шапка и стек не держат минимальную ширину (CompressibleHeader /
        # CurrentPageStack), поэтому сплиттер сразу получает целевые размеры.
        self._apply_service_panel_size()
        QTimer.singleShot(0, self._apply_service_panel_size)
        QTimer.singleShot(60, self._apply_service_panel_size)
        QTimer.singleShot(120, self._adapt_hub_titles)
        QTimer.singleShot(180, self._apply_service_panel_size)
        QTimer.singleShot(280, self._adapt_hub_titles)
        browser.raise_()

    def hide_service_panel(self):
        """Кнопка X в шапке панели: скрыть и вернуть ширину центру."""
        browser = self.services._browser
        if browser is not None:
            browser.hide()
            # центр снова занимает всю ширину сплиттера
            self.right_splitter.setSizes([self.right_splitter.width(), 0])
        page = self.pages.get("profile")
        if page:
            page.set_friends_visible(True)
        QTimer.singleShot(0, self._adapt_hub_titles)

    # --- HUB быстрого запуска ---

    def _hub_open(self, kind, target, slot):
        """Слот HUB: веб-ссылка — во встроенном браузере, приложение — на ПК."""
        title = str(slot.get("title") or "HUB")
        if kind == "web":
            self.services.open_url(f"hub_{int(slot.get('index') or 0)}",
                                   title, target)
            return
        prog, args = hub.launch_cmd(slot)
        if not prog:
            return
        if QProcess.startDetached(prog, args):
            self.signals.notify.emit("▶ " + title)
        else:
            self.signals.notify.emit(f"Не удалось запустить: {prog}")

    def _friends_nav_icon(self):
        """Векторная иконка «Друзья» для левого меню (цвет темы)."""
        path = os.path.join(assets_registry.ui_dir(), "icon_friends.svg")
        t = themes.active_palette()
        dpr = self.devicePixelRatioF()
        pm = QPixmap(sticker_ui.svg_icon(path, t["bone"], 15, dpr))
        pm.setDevicePixelRatio(dpr)
        return QIcon(pm)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._adapt_hub_titles()
        self._adapt_breakpoints()
        self._position_season_overlay()

    def showEvent(self, ev):
        super().showEvent(ev)
        # ширины виджетов известны только после первой раскладки
        QTimer.singleShot(0, self._adapt_hub_titles)
        QTimer.singleShot(0, self._adapt_breakpoints)

    def _adapt_breakpoints(self):
        """Брейкпоинты Этапа 7 (core.layout): ширина окна → режим раскладки
        правой колонки профиля (три колонки / компактная / в ленте)."""
        pages = getattr(self, "pages", None)
        page = (pages or {}).get("profile")
        if page is not None:
            page.adapt_to_width(self.width())
        fpage = (pages or {}).get("feed")
        if fpage is not None and hasattr(fpage, "adapt_to_width"):
            fpage.adapt_to_width(self.width())

    # Пороги адаптации шапки (ширина header в px): ниже — скрываем статус
    # синхронизации и подписи HUB-слотов, чтобы шапка не держала минимальную
    # ширину и сплиттер сервисной панели мог расширить панель.
    HEADER_SYNC_LIMIT = 820

    def _adapt_hub_titles(self):
        if not hasattr(self, "hub_bar") or not hasattr(self, "header"):
            return
        width = self.header.width()
        # статус синхронизации — вторичный текст: на узкой шапке скрываем
        # первым (его minimumSizeHint ~175 px иначе не даёт сжать центр)
        show_sync = width >= self.HEADER_SYNC_LIMIT
        if hasattr(self, "sync_dot") and self.sync_dot.isVisible() != show_sync:
            self.sync_dot.setVisible(show_sync)
        # естественная ширина заголовка (label растягивается на всё свободное)
        fm = self.section_title.fontMetrics()
        title_w = fm.horizontalAdvance(self.section_title.text())
        sync_w = self.sync_dot.width() if show_sync else 0
        avail = width - title_w - sync_w - 60
        # слоту с подписью нужно ~112 px, иконке-режиму — 46 px
        self.hub_bar.set_show_titles(avail >= 5 * 112 + 26)

    def _reload_sidebar_bg(self):
        prefs = store.load_prefs()
        kind = prefs.get("sidebarBg", "hollow")
        path = None
        if kind == "hollow":
            path = assets_registry.sidebar_art_path()
        elif kind == "custom":
            path = str(prefs.get("sidebarBgPath") or "") or None
        pm = None
        if path and os.path.isfile(path):
            loaded = QPixmap(path)
            if not loaded.isNull():
                pm = loaded
        self.sidebar.set_bg(pm)

    def _scaled_qss(self, raw_qss, scale):
        import re
        if abs(scale - 1.0) < 0.01:
            return raw_qss
        def _repl(m):
            prop = m.group(1)
            val = float(m.group(2))
            scaled = max(1, int(round(val * scale)))
            return f"{prop}: {scaled}px"
        return re.sub(
            r"(font-size|min-height|min-width|border-radius|padding-top|padding-bottom|padding-left|padding-right)\s*:\s*(\d+(?:\.\d+)?)px",
            _repl,
            raw_qss,
        )

    def _apply_ui_scale_instant(self, scale, persist=False):
        self._ui_scale = max(0.75, min(1.65, float(scale)))
        if persist:
            store.save_prefs({"ui_scale": round(self._ui_scale, 3)})
        if hasattr(self, "btn_zoom"):
            self.btn_zoom.setText(f"🔍 {int(round(self._ui_scale * 100))}%")
        if hasattr(self, "sidebar"):
            self.sidebar.setFixedWidth(max(190, int(round(248 * self._ui_scale))))
        app_inst = QApplication.instance()
        if app_inst is not None:
            f = app_inst.font()
            base_pt = 10.0
            f.setPointSizeF(max(7.5, round(base_pt * self._ui_scale, 1)))
            app_inst.setFont(f)
        prefs = store.load_prefs()
        tid = prefs.get("theme", "gothic")
        self.setStyleSheet(self._scaled_qss(themes.qss(tid), self._ui_scale))

    def set_ui_scale(self, target_scale, animate=True):
        target = max(0.75, min(1.65, float(target_scale)))
        store.save_prefs({"ui_scale": round(target, 3)})
        if not animate:
            self._apply_ui_scale_instant(target, persist=False)
            return
        try:
            from PySide6.QtCore import QVariantAnimation, QEasingCurve
            if getattr(self, "_scale_anim", None) is not None:
                self._scale_anim.stop()
            anim_obj = QVariantAnimation(self)
            anim_obj.setDuration(180)
            anim_obj.setStartValue(float(getattr(self, "_ui_scale", 1.0)))
            anim_obj.setEndValue(float(target))
            anim_obj.setEasingCurve(QEasingCurve.OutCubic)
            anim_obj.valueChanged.connect(lambda val: self._apply_ui_scale_instant(float(val), persist=False))
            self._scale_anim = anim_obj
            anim_obj.start()
        except Exception:
            self._apply_ui_scale_instant(target, persist=False)

    def _open_zoom_popup(self):
        from PySide6.QtWidgets import QMenu, QWidgetAction
        menu = QMenu(self)
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)
        top = QHBoxLayout()
        lbl = v.label(f"Масштаб: {int(round(self._ui_scale * 100))}%", "title")
        top.addWidget(lbl, 1)
        btn_reset = QPushButton("100%")
        btn_reset.setObjectName("chip")
        btn_reset.clicked.connect(lambda: (slider.setValue(100), self.set_ui_scale(1.0, True)))
        top.addWidget(btn_reset)
        lay.addLayout(top)

        row = QHBoxLayout()
        btn_minus = QPushButton("−")
        btn_minus.setFixedSize(30, 28)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(75, 165)
        slider.setSingleStep(5)
        slider.setPageStep(10)
        slider.setMinimumWidth(160)
        slider.setValue(int(round(self._ui_scale * 100)))
        btn_plus = QPushButton("+")
        btn_plus.setFixedSize(30, 28)
        row.addWidget(btn_minus)
        row.addWidget(slider, 1)
        row.addWidget(btn_plus)
        lay.addLayout(row)

        presets = QHBoxLayout()
        for pct in (90, 100, 125, 150):
            pb = QPushButton(f"{pct}%")
            pb.setObjectName("chip")
            pb.clicked.connect(lambda _=False, p_val=pct: (slider.setValue(p_val), self.set_ui_scale(p_val / 100.0, True)))
            presets.addWidget(pb)
        lay.addLayout(presets)

        def _on_slide(val):
            lbl.setText(f"Масштаб: {val}%")
            self._apply_ui_scale_instant(val / 100.0, persist=True)

        slider.valueChanged.connect(_on_slide)
        btn_minus.clicked.connect(lambda: slider.setValue(max(75, slider.value() - 10)))
        btn_plus.clicked.connect(lambda: slider.setValue(min(165, slider.value() + 10)))

        act = QWidgetAction(menu)
        act.setDefaultWidget(box)
        menu.addAction(act)
        menu.exec(self.btn_zoom.mapToGlobal(self.btn_zoom.rect().topLeft()))

    def apply_theme(self):
        prefs = store.load_prefs()
        tid = prefs.get("theme", "gothic")
        mode = themes.active_mode()
        self._ui_scale = max(0.75, min(1.65, float(prefs.get("ui_scale", getattr(self, "_ui_scale", 1.0)))))
        if hasattr(self, "btn_zoom"):
            self.btn_zoom.setText(f"🔍 {int(round(self._ui_scale * 100))}%")
        if hasattr(self, "sidebar"):
            self.sidebar.setFixedWidth(max(190, int(round(248 * self._ui_scale))))
        self.setStyleSheet(self._scaled_qss(themes.qss(tid), self._ui_scale))
        # кнопка-переключатель: иконка показывает тему, в которую переключимся
        if hasattr(self, "btn_theme"):
            self.btn_theme.setText("🌙" if mode == themes.LIGHT_MODE else "☀️")
            self.btn_theme.setToolTip(
                "Включить тёмную готическую тему" if mode == themes.LIGHT_MODE
                else "Включить светлую пергаментную тему")
        rune = prefs.get("rune") or "✦"
        self.brand_rune.setText(rune)
        self.cover.setText(rune)
        self._reload_sidebar_bg()
        self.friends_btn.setIcon(self._friends_nav_icon())
        for page in self.pages.values():
            if hasattr(page, "refresh_theme"):
                page.refresh_theme()
        # Этап 9: эмодзи-ячейки перерисовываются в соответствии с режимом
        try:
            from desktop import sticker_ui
            for btn in self.findChildren(sticker_ui.EmojiCellButton):
                btn.update()
        except Exception:
            pass
        if hasattr(self.pages["settings"], "reload"):
            self.pages["settings"].reload()
        # Этап 11: сезонный бейдж и эффект зависят от темы/режима сезона
        try:
            self._apply_season()
        except Exception:
            pass

    # --- Этап 11: сезонное оформление -----------------------------------

    def set_season_mode(self, mode):
        """Сохраняет режим сезона (auto/none/new_year/halloween) и применяет."""
        seasons.save_mode(mode)
        self._apply_season()
        try:
            self.signals.notify.emit("Сезонное оформление обновлено")
        except Exception:
            pass
        return seasons.get_mode()

    def _apply_season(self):
        season = seasons.active_season()
        badge = getattr(self, "season_badge", None)
        if badge is not None:
            if season:
                badge.setText(str(season.get("badge") or season.get("name") or ""))
                badge.setStyleSheet(
                    f"QLabel#seasonBadge {{ background: {themes.active_palette().get('panel2', '#27181D')};"
                    f" color: {season.get('accent', '#D4B06A')};"
                    f" border: 1px solid {season.get('accent2', '#D4B06A')};"
                    " border-radius: 11px; padding: 3px 11px; font-size: 11px;"
                    " font-weight: 700; }")
                badge.setVisible(True)
            else:
                badge.setVisible(False)
        overlay = getattr(self, "season_overlay", None)
        if season and season.get("effect"):
            if overlay is None:
                overlay = season_ui.SeasonOverlay(self, season["id"])
                self.season_overlay = overlay
            else:
                overlay.set_season(season["id"])
            overlay.setGeometry(self.rect())
            overlay.show()
            overlay.raise_()
            overlay.start()
        elif overlay is not None:
            overlay.stop()
            overlay.hide()

    def _position_season_overlay(self):
        ov = getattr(self, "season_overlay", None)
        if ov is not None and ov.isVisible():
            ov.setGeometry(self.rect())

    def toggle_theme(self):
        """Переключает dark ↔ light, сохраняет выбор в prefs.json и применяет QSS."""
        new_mode = (themes.LIGHT_MODE if themes.active_mode() == themes.DARK_MODE
                    else themes.DARK_MODE)
        themes.set_mode(new_mode)
        self.apply_theme()
        try:
            self.toast("Светлая тема включена" if new_mode == themes.LIGHT_MODE
                       else "Тёмная тема включена")
        except Exception:
            pass
        return new_mode

    def set_theme_mode(self, mode):
        """Программная установка режима темы (для тестов и настроек)."""
        themes.set_mode(mode)
        self.apply_theme()
        return themes.active_mode()

    def reload_all(self):
        for page in self.pages.values():
            if hasattr(page, "reload"):
                try:
                    page.reload()
                except Exception:
                    pass
        self.apply_theme()

    def play_tracks(self, items, index):
        if not items:
            return
        payload = {"items": list(items), "index": int(index)}
        b = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode().rstrip("=")
        self._manual_stop = False
        if player.playqueue(b):
            self._play_started = time.time()
            self.toast("▶ " + (items[index].get("title") or "Воспроизведение"))
        else:
            self.toast("Не удалось запустить mpv (проверь PATH)")

    def toggle_play(self):
        if not player.is_running():
            q = player.load_queue()
            if q.get("items"):
                self._manual_stop = False
                self._play_started = time.time()
                player.playindex(max(0, int(q.get("index", 0))))
            return
        player.toggle()

    def play_next(self):
        self._manual_stop = False
        self._play_started = time.time()
        player.next_track()

    def play_prev(self):
        self._manual_stop = False
        self._play_started = time.time()
        player.prev_track()

    def cycle_repeat_play(self):
        """Кнопка повтора: off → all → one → off."""
        mode = player.cycle_repeat()
        self._refresh_repeat_button(mode)
        labels = {
            player.REPEAT_OFF: "Повтор выключен",
            player.REPEAT_ALL: "Повтор всего списка",
            player.REPEAT_ONE: "Повтор одного трека",
        }
        try:
            self.signals.notify.emit(labels.get(mode, "Повтор"))
        except Exception:
            pass

    def _refresh_repeat_button(self, mode=None):
        btn = getattr(self, "btn_repeat", None)
        if btn is None:
            return
        mode = mode or player.get_repeat()
        gold = themes.active_palette().get("gold", "#D4B06A")
        if mode == player.REPEAT_ONE:
            btn.setText("↻1")
            btn.setToolTip("Повтор одного трека (1): вкл")
            btn.setStyleSheet(f"color: {gold};")
        elif mode == player.REPEAT_ALL:
            btn.setText("↻")
            btn.setToolTip("Повтор всего списка: вкл")
            btn.setStyleSheet(f"color: {gold};")
        else:
            btn.setText("↻")
            btn.setToolTip("Повтор: выкл")
            btn.setStyleSheet("")

    def stop_playback(self):
        self._manual_stop = True
        player.stop()

    def _seek_done(self):
        self._seeking = False
        if player.is_running():
            dur = player.mpv_get("duration", 0) or 0
            if dur > 0:
                player.seek_abs(self.seek.value() / 1000.0 * dur)

    def _adapt_playerbar(self):
        """При узкой центральной области скрываем второстепенные элементы без наложений."""
        w = self.playerbar.width()
        self.cache_lbl.setVisible(w >= 460)
        self.vol.setVisible(w >= 420)
        self.time_lbl.setVisible(w >= 360)
        self.btn_prev.setVisible(w >= 320)
        self.btn_next.setVisible(w >= 320)
        self.cover.setVisible(w >= 260)

    def tick(self):
        self._adapt_playerbar()
        prev = player.read_status()
        prev_state = prev.get("state")
        was_active = prev_state in ("playing", "paused")
        st = player.status()
        running = player.is_running()
        now = time.time()
        # Автопереход на следующий трек, когда текущий закончился сам.
        # Срабатывает, когда mpv завершился естественно (статус стал stopped,
        # процесс не запущен), но пользователь не нажимал «Стоп».
        ended_naturally = (
            was_active
            and st.get("state") == "stopped"
            and not running
            and not self._manual_stop
            and (now - self._play_started) > 1.5
            and (now - self._auto_next_guard) > 1.0
        )
        if ended_naturally:
            q = player.load_queue()
            items = q.get("items") or []
            idx = int(q.get("index", -1))
            repeat_mode = player.get_repeat()
            self._auto_next_guard = now
            self._play_started = now
            if repeat_mode == player.REPEAT_ONE and items and 0 <= idx < len(items):
                # Повтор текущего трека: перезапускаем его с начала.
                player.playindex(idx)
                st = player.status()
                running = player.is_running()
            elif 0 <= idx < len(items) - 1:
                player.playindex(idx + 1)
                st = player.status()
                running = player.is_running()
            elif repeat_mode == player.REPEAT_ALL and items:
                # Круговой повтор списка: с последнего трека — на первый.
                player.playindex(0)
                st = player.status()
                running = player.is_running()
            elif items:
                # Конец очереди при repeat=off: фиксируем остановленное состояние.
                self._manual_stop = True
        title_text = st.get("title") or "Ничего не играет"
        artist_text = (st.get("artist") or "Nocturne") + ("  ·  пауза" if st.get("state") == "paused" else "")
        for lbl, text in ((self.now_title, title_text), (self.now_artist, artist_text)):
            fm = lbl.fontMetrics()
            width = max(60, lbl.width())
            lbl.setText(fm.elidedText(text, Qt.ElideRight, width))
        self.btn_play.setText("❚❚" if st.get("state") == "playing" else "▶")
        repeat_mode = st.get("repeat") or player.get_repeat()
        if repeat_mode != getattr(self, "_repeat_ui_mode", None):
            self._repeat_ui_mode = repeat_mode
            self._refresh_repeat_button(repeat_mode)
        dur = max(0, int(st.get("dur") or 0))
        pos = max(0, int(st.get("pos") or 0))
        self.time_lbl.setText(f"{v.fmt_time(pos)} / {v.fmt_time(dur)}")
        if not self._seeking:
            self.seek.setValue(int(pos / dur * 1000) if dur > 0 else 0)
        self.cache_lbl.setText("кэш" if st.get("cached") else "")
        self.pages["queue"].update_status(st)
        qkey = (st.get("queueIndex"), st.get("queueLen"))
        if qkey != self._queue_key:
            self.pages["queue"].reload()
            self._queue_key = qkey
        if st.get("state") in ("playing", "paused"):
            self._manual_stop = False
        try:
            req_cnt = friends_mod.pending_incoming_count(friends_mod.load_state())
        except Exception:
            req_cnt = 0
        prev_cnt = getattr(self, "_last_friend_req_cnt", 0)
        if req_cnt > prev_cnt:
            self.toast(f"👤+ Новый запрос в друзья ({req_cnt}) — нажми на значок справа снизу")
        self._last_friend_req_cnt = req_cnt
        if req_cnt > 0:
            self.btn_friend_req.setText(f"👤+ {req_cnt}")
            self.btn_friend_req.setVisible(True)
        else:
            self.btn_friend_req.setVisible(False)

        mstat = self.manager.status()
        self.sync_dot.setText("⇄ синхронизация активна" if (mstat["server"] or mstat["client"]) else "⇄ автономно")

    def toast(self, text):
        self.statusBar().showMessage(str(text), 6000)

    def _setup_shortcuts(self):
        def sc(key, fn):
            s = QShortcut(QKeySequence(key), self)
            s.activated.connect(fn)
        sc("Space", self.toggle_play)
        sc("Ctrl+K", lambda: (self.select("search"), self.pages["search"].query.setFocus()))
        sc("Left", lambda: player.seek_rel(-10))
        sc("Right", lambda: player.seek_rel(10))
        sc("Ctrl+Q", self.close)
        for i, (key, _, _, _) in enumerate(self.page_order[:7], 1):
            sc(f"Ctrl+{i}", lambda _=False, k=key: self.select(k))

    def _stop_audio_immediately(self):
        """Мгновенно глушит звук mpv по IPC (не дожидаясь завершения процесса)."""
        try:
            player.mpv_send(["stop"])
        except Exception:
            pass
        try:
            player.set_pause(True)
        except Exception:
            pass

    def _finish_close(self):
        """Настоящее завершение после проигрывания анимации растворения."""
        if getattr(self, "_close_allowed", False):
            return
        self._close_allowed = True
        try:
            player.stop()
        except Exception:
            pass
        try:
            self.manager.stop()
        except Exception:
            pass
        try:
            self.close()
        except Exception:
            pass

    def closeEvent(self, ev):
        # Повторное событие после завершения анимации — закрываемся по-настоящему.
        if getattr(self, "_close_allowed", False):
            QSettings("Nocturne", "Nocturne").setValue("geometry", self.saveGeometry())
            try:
                self.manager.stop()
            except Exception:
                pass
            super().closeEvent(ev)
            return
        # Первое событие: перехватываем, сразу глушим звук и плавно (200 мс,
        # OutCubic) растворяем окно. _is_closing защищает от двойного клика
        # по крестику / повторного Ctrl+Q.
        ev.ignore()
        if getattr(self, "_is_closing", False):
            return
        self._is_closing = True
        try:
            QSettings("Nocturne", "Nocturne").setValue("geometry", self.saveGeometry())
        except Exception:
            pass
        self._stop_audio_immediately()
        try:
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(200)
            anim.setStartValue(float(self.windowOpacity()) if self.windowOpacity() > 0 else 1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.finished.connect(self._finish_close)
            self._fade_anim = anim  # защита от сборки мусора
            anim.start()
        except Exception:
            # Если анимация недоступна — закрываемся сразу, без зависания.
            self._finish_close()


    # --- Автопроверка обновлений с выбором из 3 кнопок ---

    def _bg_check_updates(self):
        if os.environ.get("NOCTURNE_DISABLE_AUTO_UPDATE") == "1":
            return
        prefs = store.load_prefs()
        if not prefs.get("auto_update_notify", True):
            return
        import threading

        def _work():
            try:
                latest = updater.check_new_release(timeout=8)
            except Exception:
                latest = None
            if not latest:
                return
            uid = updater.release_uid(latest)
            if not uid or uid == str(store.load_prefs().get("last_notified_release") or ""):
                return
            QTimer.singleShot(0, self, lambda rel=latest, rid=uid: self._prompt_update_dialog(rel, rid))

        threading.Thread(target=_work, daemon=True).start()

    def _prompt_update_dialog(self, rel, uid):
        from PySide6.QtWidgets import QMessageBox
        store.save_prefs({"last_notified_release": uid})
        name = str(rel.get("name") or rel.get("tag") or "Новая версия")
        sha_txt = f" ({rel['sha'][:7]})" if rel.get("sha") else ""
        date_txt = f" от {rel['published_at']}" if rel.get("published_at") else ""

        if getattr(self, "_active_update_box", None) is not None:
            try:
                self._active_update_box.close()
            except Exception:
                pass

        box = QMessageBox(self)
        self._active_update_box = box
        box.setAttribute(Qt.WA_DeleteOnClose, True)
        box.setWindowTitle("Обновление Nocturne")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"Доступна новая сборка: {name}{sha_txt}{date_txt}")
        box.setInformativeText("Хотите скачать и установить обновление сейчас?")

        btn_now = box.addButton("⬇ Обновить сейчас", QMessageBox.ButtonRole.AcceptRole)
        btn_later = box.addButton("Позже", QMessageBox.ButtonRole.RejectRole)
        btn_never = box.addButton("🔕 Никогда не уведомлять", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(btn_now)

        # Немодальный показ: фоновое уведомление не должно блокировать UI
        # или ввод пользователя через exec().
        def _on_button(clicked):
            if clicked == btn_never:
                store.save_prefs({"auto_update_notify": False})
                self.toast("Уведомления об обновлениях отключены (можно включить в Настройках)")
                return
            if clicked != btn_now:
                return

            # Запускаем скачивание и установку
            import threading
            self.toast(f"⬇ Скачиваем обновление {rel.get('asset_name')}…")

            def _prog(done, total):
                pct = f"{int(done * 100 / total)}%" if total > 0 else f"{done // (1024 * 1024)} МБ"
                QTimer.singleShot(0, self, lambda p=pct: self.toast(f"⬇ Загрузка обновления: {p}"))

            def _dl():
                try:
                    path = updater.download_release_asset(rel, on_progress=_prog)
                    launched = updater.launch_installer(path)
                except Exception as exc:
                    path, launched = exc, False

                def _finish():
                    if isinstance(path, Exception):
                        self.toast(f"Ошибка загрузки обновления: {path}")
                        return
                    if launched:
                        self.toast("Установщик запущен — перезапускаем Nocturne…")
                        QTimer.singleShot(1200, self, lambda: QApplication.instance().quit())
                    else:
                        self.toast(f"Обновление скачано: {path}")

                QTimer.singleShot(0, self, _finish)

            threading.Thread(target=_dl, daemon=True).start()

        box.buttonClicked.connect(_on_button)
        box.open()


    def _position_friend_toast(self):
        t = getattr(self, "_friend_toast", None)
        if t is not None and t.isVisible():
            t.adjustSize()
            x = max(12, self.width() - t.width() - 22)
            y = max(12, self.height() - t.height() - 86)
            t.move(x, y)
            t.raise_()

    def _accept_toast_req(self, rid):
        try:
            st = friends_mod.load_state()
            friends_mod.accept_request(st, rid)
            friends_mod.save_state(st)
        except Exception:
            pass
        if getattr(self, "_friend_toast", None):
            self._friend_toast.hide()
        try:
            if hasattr(self, "profile_page") and hasattr(self.profile_page, "_rebuild_friends_list"):
                self.profile_page._rebuild_friends_list()
        except Exception:
            pass

    def _open_friends_from_toast(self):
        if getattr(self, "_friend_toast", None):
            self._friend_toast.hide()
        try:
            if hasattr(self, "profile_page") and hasattr(self.profile_page, "open_friends_hub"):
                self.profile_page.open_friends_hub()
        except Exception:
            pass

    def _show_friend_toast(self, req):
        if getattr(self, "_friend_toast", None) is not None:
            self._friend_toast.deleteLater()
        t = FriendInviteToast(self, req, self._accept_toast_req, self._open_friends_from_toast)
        self._friend_toast = t
        t.show()
        self._position_friend_toast()
        QTimer.singleShot(12000, t.hide)

    def _poll_incoming_friends(self):
        try:
            st = friends_mod.load_state()
            pending = friends_mod.list_requests(st, "in", "pending")
            for req in pending:
                rid = req.get("request_id")
                if rid and rid not in self._seen_friend_reqs:
                    self._seen_friend_reqs.add(rid)
                    self._show_friend_toast(req)
                    if hasattr(self, "profile_page") and hasattr(self.profile_page, "_rebuild_friends_list"):
                        self.profile_page._rebuild_friends_list()
        except Exception:
            pass


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Nocturne")
    app.setOrganizationName("Nocturne")
    app.setWindowIcon(app_icon())
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
