from core import updater
"""Экраны нативного десктопного Nocturne (широкая раскладка под ПК)."""
import json
import os
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QGridLayout, 
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QProgressBar, QPushButton, QSlider, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QScrollArea
)

from core import paths, player, seasons, store, sync as sync_mod
from desktop import services as svc
from desktop import themes
from desktop.workers import DiscoverWorker, SyncWorker


class ViewSignals(QObject):
    play_tracks = Signal(object, int)
    open_search = Signal()
    notify = Signal(str)
    data_changed = Signal()
    theme_changed = Signal()
    services_changed = Signal()
    service_states_changed = Signal()
    manage_services = Signal()
    add_service = Signal()
    open_chat = Signal(str)              # id друга → вкладка «Чат»
    open_group = Signal(str)             # id группы → страница блога в центре
    open_profile = Signal()              # назад из страницы группы


def fmt_time(sec):
    sec = int(sec or 0)
    if sec <= 0:
        return "—"
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_date(ts):
    try:
        return time.strftime("%d.%m %H:%M", time.localtime(int(ts)))
    except Exception:
        return ""


def label(text, obj=None, word=False):
    l = QLabel(text)
    if obj:
        l.setObjectName(obj)
    if word:
        l.setWordWrap(True)
    return l


def card(obj="card"):
    f = QFrame()
    f.setObjectName(obj)
    return f


def current_theme():
    """Палитра активной темы (для кастомной отрисовки виджетов).

    Этап 9: учитывает переключатель dark/light (prefs.theme_mode) и
    возвращает полную палитру нужного режима."""
    return themes.active_palette()


def make_table(headers, stretch_col=1):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setAlternatingRowColors(False)
    t.verticalHeader().setVisible(False)
    h = t.horizontalHeader()
    for i in range(len(headers)):
        h.setSectionResizeMode(i, QHeaderView.Stretch if i == stretch_col else QHeaderView.ResizeToContents)
    h.setStretchLastSection(False)
    return t


def row(t, values, data=None):
    i = t.rowCount()
    t.insertRow(i)
    for c, v in enumerate(values):
        item = QTableWidgetItem(str(v))
        item.setData(Qt.UserRole, data)
        t.setItem(i, c, item)
    t.setRowHeight(i, 34)
    return i


def tracks_table(t, items, cols=("title", "artist", "source", "dur")):
    t.setRowCount(0)
    for idx, it in enumerate(items or []):
        if not isinstance(it, dict):
            continue
        vals = []
        for c in cols:
            if c == "title":
                vals.append(it.get("title") or "Без названия")
            elif c == "artist":
                vals.append(it.get("artist") or "")
            elif c == "source":
                vals.append(it.get("source") or "—")
            elif c == "dur":
                vals.append(fmt_time(it.get("dur")))
            elif c == "ts":
                vals.append(fmt_date(it.get("ts")))
            elif c == "when":
                vals.append(fmt_date(it.get("ts") or it.get("updated")))
        row(t, vals, it)





class BasePage(QWidget):
    title = ""

    def __init__(self, sig, parent=None):
        super().__init__(parent)
        self.sig = sig
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(20, 18, 20, 18)
        self.layout_.setSpacing(12)

    def header(self, text, sub=None):
        h = QHBoxLayout()
        h.addWidget(label(text, "section"))
        if sub:
            h.addWidget(label(sub, "muted"), 1, Qt.AlignRight)
        else:
            h.addStretch(1)
        self.layout_.addLayout(h)


    def music_nav_bar(self, active_key):
        bar = QHBoxLayout()
        bar.setSpacing(6)
        for key, title in [("queue", "▶ Очередь и плеер"), ("playlists", "♫ Плейлисты"), ("sources", "⚯ Источники и ссылки")]:
            b = QPushButton(title)
            if key == active_key:
                b.setObjectName("primary")
            else:
                b.setObjectName("chip")
            b.clicked.connect(lambda _=False, k=key: self.window().select(k) if hasattr(self.window(), "select") else None)
            bar.addWidget(b)
        bar.addStretch(1)
        back = QPushButton("← В профиль")
        back.setObjectName("chip")
        back.clicked.connect(lambda: self.window().select("profile") if hasattr(self.window(), "select") else None)
        bar.addWidget(back)
        self.layout_.addLayout(bar)


# --- Поиск ---

class SearchPage(BasePage):
    title = "Поиск"

    def __init__(self, sig):
        super().__init__(sig)
        self.tracks = []
        self.worker = None
        self.header("Поиск музыки", "Muzofond · прямые ссылки")
        top = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Название, исполнитель или ссылка http:// …")
        self.query.returnPressed.connect(self.do_search)
        btn = QPushButton("Найти")
        btn.setObjectName("primary")
        btn.clicked.connect(self.do_search)
        top.addWidget(self.query, 1)
        top.addWidget(btn)
        self.layout_.addLayout(top)

        self.table = make_table(["№", "Название", "Исполнитель", "Источник", "Время", ""])
        self.table.cellDoubleClicked.connect(self._dbl)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.layout_.addWidget(self.table, 1)

        # --- Панель плейлистов / альбомов внизу (скролл вниз и влево-вправо + стрелочки) ---
        self.pl_box = QWidget()
        pl_v = QVBoxLayout(self.pl_box)
        pl_v.setContentsMargins(0, 8, 0, 4)
        pl_v.setSpacing(6)

        pl_hdr = QHBoxLayout()
        pl_hdr.setContentsMargins(0, 0, 0, 0)
        pl_hdr.setSpacing(6)
        pl_hdr.addWidget(label("ПЛЕЙЛИСТЫ И АЛЬБОМЫ", "gold"))
        pl_hdr.addStretch(1)

        arrow_css = (
            "QPushButton { background: rgba(212, 175, 55, 0.16); color: #f5d77f; "
            "border: 1px solid rgba(212, 175, 55, 0.45); border-radius: 6px; "
            "font-weight: bold; font-size: 13px; padding: 0px; }"
            "QPushButton:hover { background: rgba(212, 175, 55, 0.32); border-color: #f5d77f; }"
        )
        btn_left = QPushButton("◀")
        btn_left.setFixedSize(32, 26)
        btn_left.setCursor(Qt.PointingHandCursor)
        btn_left.setToolTip("Прокрутить влево")
        btn_left.setStyleSheet(arrow_css)

        btn_right = QPushButton("▶")
        btn_right.setFixedSize(32, 26)
        btn_right.setCursor(Qt.PointingHandCursor)
        btn_right.setToolTip("Прокрутить вправо")
        btn_right.setStyleSheet(arrow_css)

        btn_up = QPushButton("▲")
        btn_up.setFixedSize(32, 26)
        btn_up.setCursor(Qt.PointingHandCursor)
        btn_up.setToolTip("Прокрутить вверх")
        btn_up.setStyleSheet(arrow_css)

        btn_down = QPushButton("▼")
        btn_down.setFixedSize(32, 26)
        btn_down.setCursor(Qt.PointingHandCursor)
        btn_down.setToolTip("Прокрутить вниз")
        btn_down.setStyleSheet(arrow_css)

        pl_hdr.addWidget(btn_left)
        pl_hdr.addWidget(btn_right)
        pl_hdr.addWidget(btn_up)
        pl_hdr.addWidget(btn_down)
        pl_v.addLayout(pl_hdr)

        self.pl_scroll = QScrollArea()
        self.pl_scroll.setWidgetResizable(True)
        self.pl_scroll.setFixedHeight(142)
        self.pl_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.pl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.pl_scroll.setStyleSheet(
            "QScrollArea { border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; background: rgba(0,0,0,0.18); }"
        )

        self.pl_container = QWidget()
        self.pl_grid = QGridLayout(self.pl_container)
        self.pl_grid.setContentsMargins(8, 8, 8, 8)
        self.pl_grid.setHorizontalSpacing(10)
        self.pl_grid.setVerticalSpacing(8)
        self.pl_scroll.setWidget(self.pl_container)
        pl_v.addWidget(self.pl_scroll)

        btn_left.clicked.connect(lambda: self.pl_scroll.horizontalScrollBar().setValue(
            self.pl_scroll.horizontalScrollBar().value() - 320))
        btn_right.clicked.connect(lambda: self.pl_scroll.horizontalScrollBar().setValue(
            self.pl_scroll.horizontalScrollBar().value() + 320))
        btn_up.clicked.connect(lambda: self.pl_scroll.verticalScrollBar().setValue(
            self.pl_scroll.verticalScrollBar().value() - 96))
        btn_down.clicked.connect(lambda: self.pl_scroll.verticalScrollBar().setValue(
            self.pl_scroll.verticalScrollBar().value() + 96))

        self.pl_box.hide()
        self.layout_.addWidget(self.pl_box)

        bottom = QHBoxLayout()
        bottom.addWidget(label("Двойной клик — воспроизвести и сделать очередью · ПКМ — добавить в плейлист", "muted"))
        bottom.addStretch(1)
        add = QPushButton("＋ В плейлист")
        add.clicked.connect(lambda: self._add_selected_to_playlist())
        bottom.addWidget(add)
        self.layout_.addLayout(bottom)

    def do_search(self):
        q = self.query.text().strip()
        if not q:
            return
        if self.worker and self.worker.isRunning():
            return
        self.table.setRowCount(0)
        self.table.setHorizontalHeaderLabels(["№", "Поиск…", "Исполнитель", "Источник", "Время", ""])
        from desktop.workers import SearchWorker
        self.worker = SearchWorker(q)
        self.worker.done.connect(self.set_tracks)
        self.worker.failed.connect(lambda e: self.sig.notify.emit("Ошибка поиска: " + e))
        self.worker.start()

    def _open_playlist_url(self, pl_url, title=""):
        if not pl_url:
            return
        self.query.setText(pl_url)
        self.do_search()

    def _render_playlists_bar(self):
        while self.pl_grid.count():
            item = self.pl_grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        pls = store.load_json(paths.r("muzofond-playlists.json"), []) or []
        if not pls:
            self.pl_box.hide()
            return
        cols = 4
        for idx, pl in enumerate(pls):
            title = str(pl.get("title") or "Плейлист").strip()
            purl = str(pl.get("url") or "").strip()
            btn = QPushButton("💿  " + title)
            btn.setMinimumHeight(42)
            btn.setMinimumWidth(230)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(title)
            btn.setStyleSheet(
                "QPushButton { padding: 8px 14px; border-radius: 9px; text-align: left; font-size: 13px; "
                "background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.14); }"
                "QPushButton:hover { background: rgba(212, 175, 55, 0.22); border-color: #d4af37; color: #fff; }"
            )
            btn.clicked.connect(lambda checked=False, u=purl, t=title: self._open_playlist_url(u, t))
            self.pl_grid.addWidget(btn, idx // cols, idx % cols)
        self.pl_box.show()

    def set_tracks(self, items):
        self.tracks = list(items or [])
        self.table.setHorizontalHeaderLabels(["№", "Название", "Исполнитель", "Источник", "Время", ""])
        self.table.setRowCount(0)
        for i, t in enumerate(self.tracks):
            row(self.table, [str(i + 1), t.get("title") or "Без названия", t.get("artist") or "",
                             t.get("source") or "—", fmt_time(t.get("dur")), "▶"], t)
        self._render_playlists_bar()
        self.sig.notify.emit(f"Найдено треков: {len(self.tracks)}")

    def _dbl(self, r, c):
        if 0 <= r < len(self.tracks):
            self.sig.play_tracks.emit(self.tracks, r)

    def _selected(self):
        r = self.table.currentRow()
        return self.tracks[r] if 0 <= r < len(self.tracks) else None

    def _menu(self, pos):
        t = self._selected()
        if not t:
            return
        m = QMenu(self)
        a = m.addAction("▶ Воспроизвести")
        a.triggered.connect(lambda: self.sig.play_tracks.emit(self.tracks, self.table.currentRow()))
        b = m.addAction("＋ Добавить в плейлист")
        b.triggered.connect(lambda: self._add_selected_to_playlist(t))
        c = m.addAction("Скопировать ссылку")
        c.triggered.connect(lambda: self._copy(t))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _copy(self, t):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(str(t.get("url") or ""))
        self.sig.notify.emit("Ссылка скопирована")

    def _add_selected_to_playlist(self, t=None):
        t = t or self._selected()
        if not t:
            return
        pls = store.load_playlists()
        if not pls:
            pid = store.pl_create("Избранное")
            store.pl_add(pid, t)
            self.sig.notify.emit("Создан плейлист «Избранное» и добавлен трек")
            self.sig.data_changed.emit()
            return
        m = QMenu(self)
        for p in pls:
            act = m.addAction(p["name"])
            act.triggered.connect(lambda _=False, pid=p["id"]: self._do_add(pid, t))
        m.exec(self.mapToGlobal(self.rect().center()))

    def _do_add(self, pid, t):
        store.pl_add(pid, t)
        self.sig.notify.emit("Добавлено в плейлист")
        self.sig.data_changed.emit()


# --- Очередь / плеер ---

class QueuePage(BasePage):
    title = "Плеер"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Моя музыка · Плеер", "Очередь · Плейлисты · Ссылки и источники")
        self.music_nav_bar("queue")
        self._search_worker = None
        self._search_results = []
        url_row = QHBoxLayout()
        self.quick_url = QLineEdit()
        self.quick_url.setPlaceholderText("Введи название трека / исполнителя или вставь ссылку…")
        self.quick_url.returnPressed.connect(self._play_quick_url)
        self.btn_url = QPushButton("🔍 Найти / Играть")
        self.btn_url.setObjectName("primary")
        self.btn_url.clicked.connect(self._play_quick_url)
        btn_file = QPushButton("📂 С диска")
        btn_file.setToolTip("Добавить аудио или .mp4 с компьютера (можно также перетащить файлы в окно)")
        btn_file.clicked.connect(self._pick_local_files)
        url_row.addWidget(self.quick_url, 1)
        url_row.addWidget(self.btn_url)
        url_row.addWidget(btn_file)
        self.layout_.addLayout(url_row)

        # Выпадающая панель результатов поиска по названию (для выбора исполнителя/версии)
        self.search_box = card()
        self.search_box.setVisible(False)
        sb_lay = QVBoxLayout(self.search_box)
        sb_lay.setContentsMargins(10, 8, 10, 8)
        sb_lay.setSpacing(6)
        sb_top = QHBoxLayout()
        self.search_hdr = label("Результаты поиска", "gold")
        sb_top.addWidget(self.search_hdr, 1)
        btn_sr_play = QPushButton("▶ Играть")
        btn_sr_play.setObjectName("primary")
        btn_sr_play.clicked.connect(self._play_selected_search)
        btn_sr_add = QPushButton("＋ В очередь")
        btn_sr_add.clicked.connect(self._enqueue_selected_search)
        btn_sr_close = QPushButton("✕")
        btn_sr_close.setObjectName("chip")
        btn_sr_close.setFixedWidth(30)
        btn_sr_close.setToolTip("Скрыть результаты поиска")
        btn_sr_close.clicked.connect(lambda: self.search_box.setVisible(False))
        sb_top.addWidget(btn_sr_play)
        sb_top.addWidget(btn_sr_add)
        sb_top.addWidget(btn_sr_close)
        sb_lay.addLayout(sb_top)

        self.search_table = make_table(["№", "Название", "Исполнитель", "Источник", "Время", ""])
        self.search_table.setMinimumHeight(130)
        self.search_table.setMaximumHeight(220)
        self.search_table.cellDoubleClicked.connect(lambda r, c: self._play_search_row(r))
        sb_lay.addWidget(self.search_table)
        self.layout_.addWidget(self.search_box)
        self.setAcceptDrops(True)
        self.now = card()
        nl = QHBoxLayout(self.now)
        self.rune = label("✦", "big")
        nl.addWidget(self.rune)
        self.now_title = label("Ничего не играет", "title")
        self.now_artist = label("Выбери трек в поиске, истории или плейлисте", "muted")
        box = QVBoxLayout()
        box.addWidget(self.now_title)
        box.addWidget(self.now_artist)
        nl.addLayout(box, 1)
        self.layout_.addWidget(self.now)

        self.table = make_table(["№", "Название", "Исполнитель", "Источник", "Время", ""])
        self.table.cellDoubleClicked.connect(lambda r, c: player.playindex(r))
        self.layout_.addWidget(self.table, 1)
        bar = QHBoxLayout()
        for txt, fn in [
            ("▶ Играть", lambda: self._play()),
            ("↑ Выше", lambda: self._move(-1)),
            ("↓ Ниже", lambda: self._move(1)),
            ("✕ Убрать", lambda: self._remove()),
        ]:
            b = QPushButton(txt)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        b_clr = QPushButton("Очистить")
        b_clr.setToolTip("Очистить всю очередь воспроизведения")
        b_clr.clicked.connect(self._clear)
        bar.addWidget(b_clr)
        self.layout_.addLayout(bar)

    def _is_direct_url(self, text):
        t = text.strip()
        if " " in t:
            return False
        if t.startswith(("http://", "https://", "file://")):
            return True
        if "/" in t and "." in t.split("/")[0]:
            return True
        return False

    def _local_library_matches(self, query_text):
        q_low = query_text.lower().strip()
        if not q_low:
            return []
        seen = set()
        found = []
        pools = []
        try:
            pools.extend(store.load_history() or [])
        except Exception:
            pass
        try:
            for pl in (store.load_playlists() or []):
                pools.extend(pl.get("items") or [])
        except Exception:
            pass
        for raw in pools:
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title") or "")
            artist = str(raw.get("artist") or "")
            url = str(raw.get("url") or "")
            if not url or url in seen:
                continue
            if q_low in f"{title} {artist}".lower():
                seen.add(url)
                t_copy = dict(raw)
                if not t_copy.get("source"):
                    t_copy["source"] = "библиотека"
                found.append(store.norm_track(t_copy))
        return found

    def _play_quick_url(self):
        u = self.quick_url.text().strip()
        if not u:
            return
        if self._is_direct_url(u):
            if not (u.startswith("http://") or u.startswith("https://") or u.startswith("file://")):
                u = "https://" + u
            tr = store.norm_track({"title": u.split("/")[-1] or u, "url": u, "source": "url"})
            self.quick_url.clear()
            self.search_box.setVisible(False)
            self.sig.play_tracks.emit([tr], 0)
            return

        # Режим поиска трека по названию / исполнителю
        if self._search_worker and self._search_worker.isRunning():
            return
        local_hits = self._local_library_matches(u)
        self._search_results = list(local_hits)
        self._render_search_results(u, loading=True)
        from desktop.workers import SearchWorker
        self._search_worker = SearchWorker(u)
        self._search_worker.done.connect(lambda items, q_str=u, loc=local_hits: self._on_search_done(q_str, loc, items))
        self._search_worker.failed.connect(lambda err: self._on_search_failed(err))
        self._search_worker.start()

    def _on_search_done(self, query_str, local_hits, remote_items):
        seen = {str(t.get("url") or "") for t in local_hits if t.get("url")}
        merged = list(local_hits)
        for it in (remote_items or []):
            u = str(it.get("url") or "")
            if u and u not in seen:
                seen.add(u)
                merged.append(it)
        self._search_results = merged
        self._render_search_results(query_str, loading=False)

    def _on_search_failed(self, err):
        self.search_hdr.setText(f"Поиск завершён (ошибка сети: {err})")
        self.sig.notify.emit("Ошибка поиска: " + str(err))

    def _render_search_results(self, query_str, loading=False):
        self.search_box.setVisible(True)
        cnt = len(self._search_results)
        if loading:
            self.search_hdr.setText(f"Ищем «{query_str}»… (уже найдено: {cnt})")
        else:
            self.search_hdr.setText(f"Найдено по запросу «{query_str}»: {cnt} (двойной клик — играть)")
        self.search_table.setRowCount(0)
        for i, t in enumerate(self._search_results):
            row(self.search_table, [
                str(i + 1),
                t.get("title") or "Без названия",
                t.get("artist") or "Неизвестный исполнитель",
                t.get("source") or "—",
                fmt_time(t.get("dur")),
                "▶"
            ], t)

    def _play_search_row(self, r):
        if 0 <= r < len(self._search_results):
            tr = self._search_results[r]
            self.sig.play_tracks.emit([tr], 0)

    def _play_selected_search(self):
        r = self.search_table.currentRow()
        if r < 0 and self._search_results:
            r = 0
        self._play_search_row(r)

    def _enqueue_selected_search(self):
        r = self.search_table.currentRow()
        if r < 0 and self._search_results:
            r = 0
        if 0 <= r < len(self._search_results):
            tr = self._search_results[r]
            q = player.load_queue()
            items = q.get("items") or []
            items.append(tr)
            q["items"] = items
            if q.get("index", -1) < 0:
                q["index"] = 0
            player.save_queue(q)
            self.reload()
            self.sig.notify.emit(f"Добавлено в очередь: {tr.get('title', 'Трек')}")

    def _pick_local_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Выбрать треки с компьютера",
            "",
            "Аудио и медиа (*.mp3 *.flac *.ogg *.wav *.m4a *.opus *.aac *.mp4 *.webm);;Все файлы (*)"
        )
        if files:
            self._add_local_paths(files)

    def _add_local_paths(self, paths_list):
        import os
        exts = getattr(store, "MUSIC_EXTS", (".mp3", ".flac", ".ogg", ".wav", ".m4a", ".opus", ".aac", ".mp4", ".webm"))
        tracks = []
        for raw in paths_list:
            if os.path.isdir(raw):
                for root, _, names in os.walk(raw):
                    for n in sorted(names):
                        if n.lower().endswith(exts):
                            fp = os.path.join(root, n)
                            tracks.append(store.norm_track({"title": os.path.splitext(n)[0], "url": fp, "source": "local"}))
            elif os.path.isfile(raw) and raw.lower().endswith(exts):
                tracks.append(store.norm_track({"title": os.path.splitext(os.path.basename(raw))[0], "url": raw, "source": "local"}))
        if not tracks:
            self.sig.notify.emit("Подходящие аудио/mp4 файлы не найдены")
            return
        q = player.load_queue()
        items = q.get("items") or []
        was_empty = len(items) == 0
        items.extend(tracks)
        q["items"] = items
        if was_empty:
            q["index"] = 0
        player.save_queue(q)
        self.reload()
        if was_empty or not player.is_running():
            player.playindex(0 if was_empty else max(0, len(items) - len(tracks)))
        self.sig.notify.emit(f"Добавлено треков: {len(tracks)}")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            paths_list = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths_list:
                self._add_local_paths(paths_list)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def reload(self):
        q = player.load_queue()
        self.items = q.get("items") or []
        self.cur = int(q.get("index", -1))
        self.table.setRowCount(0)
        for i, t in enumerate(self.items):
            row(self.table, [str(i + 1), t.get("title") or "Без названия", t.get("artist") or "",
                             t.get("source") or "—", fmt_time(t.get("dur")),
                             "▶" if i == self.cur else ""], t)
        if 0 <= self.cur < len(self.items):
            self.table.selectRow(self.cur)

    def update_status(self, st):
        prefs = store.load_prefs()
        self.rune.setText(prefs.get("rune") or "✦")
        if st.get("title"):
            self.now_title.setText(st.get("title"))
            self.now_artist.setText((st.get("artist") or "") +
                                    ("  ·  " + st.get("state", "") if st.get("state") else ""))
        else:
            self.now_title.setText("Ничего не играет")
            self.now_artist.setText("Выбери трек в поиске, истории или плейлисте")

    def _play(self):
        r = self.table.currentRow()
        if r >= 0:
            player.playindex(r)

    def _move(self, d):
        q = player.load_queue()
        items = q.get("items") or []
        i = self.table.currentRow()
        j = i + d
        if 0 <= i < len(items) and 0 <= j < len(items):
            items[i], items[j] = items[j], items[i]
            q["items"] = items
            q["index"] = j if q.get("index") == i else (i if q.get("index") == j else q.get("index"))
            player.save_queue(q)
            self.reload()

    def _remove(self):
        q = player.load_queue()
        items = q.get("items") or []
        i = self.table.currentRow()
        if 0 <= i < len(items):
            items.pop(i)
            if items:
                q["index"] = max(0, min(int(q.get("index", 0)), len(items) - 1))
            else:
                q["index"] = -1
            q["items"] = items
            player.save_queue(q)
            if not items:
                try:
                    player.stop_player()
                except Exception:
                    pass
            self.reload()

    def _clear(self):
        q = player.load_queue()
        cnt = len(q.get("items") or [])
        if cnt == 0:
            return
        from PySide6.QtWidgets import QMessageBox
        ans = QMessageBox.question(
            self,
            "Очистить очередь",
            f"Удалить все треки из очереди ({cnt} шт.)?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        player.save_queue({"index": -1, "items": []})
        try:
            player.stop_player()
        except Exception:
            pass
        self.reload()
        self.sig.notify.emit("Очередь очищена")


# --- История и статистика ---

class HistoryPage(BasePage):
    title = "История"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("История и статистика", "Общая для ПК и телефона при синхронизации")
        stats = QHBoxLayout()
        self.cards = {}
        for key, name in [("total", "ПРОСЛУШИВАНИЙ"), ("hours", "ЧАСОВ"),
                          ("artists", "АРТИСТОВ"), ("today", "ЗА СУТКИ"), ("week", "ЗА НЕДЕЛЮ")]:
            c = card()
            v = QVBoxLayout(c)
            big = label("0", "big")
            cap = label(name, "muted")
            v.addWidget(big)
            v.addWidget(cap)
            stats.addWidget(c, 1)
            self.cards[key] = big
        self.layout_.addLayout(stats)

        mid = QHBoxLayout()
        top = card()
        tl = QVBoxLayout(top)
        tl.addWidget(label("ЛЮБИМЫЕ АРТИСТЫ", "gold"))
        self.bars = QVBoxLayout()
        tl.addLayout(self.bars)
        tl.addStretch(1)
        mid.addWidget(top, 1)

        src = card()
        sl = QVBoxLayout(src)
        sl.addWidget(label("ИСТОЧНИКИ", "gold"))
        self.src_bars = QVBoxLayout()
        sl.addLayout(self.src_bars)
        sl.addStretch(1)
        mid.addWidget(src, 1)
        self.layout_.addLayout(mid)

        bar = QHBoxLayout()
        bar.addWidget(label("История прослушиваний", "section"))
        bar.addStretch(1)
        imp = QPushButton("Импорт старой истории…")
        imp.clicked.connect(self.import_legacy)
        clr = QPushButton("Очистить")
        clr.clicked.connect(self.clear)
        bar.addWidget(imp)
        bar.addWidget(clr)
        self.layout_.addLayout(bar)

        self.table = make_table(["№", "Название", "Исполнитель", "Источник", "Время", "Когда", ""])
        self.table.cellDoubleClicked.connect(self._dbl)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.layout_.addWidget(self.table, 1)

    def reload(self):
        a = store.compute_analysis()
        self.cards["total"].setText(str(a.get("total", 0)))
        self.cards["hours"].setText(f"{a.get('totalSeconds', 0) / 3600:.1f}")
        self.cards["artists"].setText(str(a.get("uniqueArtists", 0)))
        self.cards["today"].setText(str(a.get("today", 0)))
        self.cards["week"].setText(str(a.get("week", 0)))

        while self.bars.count():
            w = self.bars.takeAt(0).widget()
            if w:
                w.deleteLater()
        top = a.get("topArtists") or []
        mx = max([x.get("count", 0) for x in top] or [1])
        for x in top[:6]:
            h = QHBoxLayout()
            h.addWidget(label(x.get("name") or "—", "muted"), 1)
            pb = QProgressBar()
            pb.setRange(0, mx)
            pb.setValue(x.get("count", 0))
            pb.setTextVisible(False)
            pb.setFixedWidth(160)
            h.addWidget(pb)
            h.addWidget(label(str(x.get("count", 0)), "gold"))
            w = QWidget()
            w.setLayout(h)
            self.bars.addWidget(w)

        while self.src_bars.count():
            w = self.src_bars.takeAt(0).widget()
            if w:
                w.deleteLater()
        for x in (a.get("topSources") or [])[:6]:
            h = QHBoxLayout()
            h.addWidget(label(x.get("name") or "—", "muted"))
            h.addStretch(1)
            h.addWidget(label(str(x.get("count", 0)), "gold"))
            w = QWidget()
            w.setLayout(h)
            self.src_bars.addWidget(w)

        self.items = store.load_history()
        tracks_table(self.table, self.items, ("title", "artist", "source", "dur", "ts"))
        self.table.setHorizontalHeaderLabels(["№", "Название", "Исполнитель", "Источник", "Время", "Когда", ""])

    def _dbl(self, r, c):
        if 0 <= r < len(self.items):
            self.sig.play_tracks.emit([self.items[r]], 0)

    def _menu(self, pos):
        r = self.table.currentRow()
        if not (0 <= r < len(self.items)):
            return
        m = QMenu(self)
        a = m.addAction("▶ Воспроизвести")
        a.triggered.connect(lambda: self.sig.play_tracks.emit([self.items[r]], 0))
        b = m.addAction("✕ Удалить из истории")
        b.triggered.connect(lambda: (store.del_history_item(self.items[r]["uid"]), self.reload(),
                                     self.sig.data_changed.emit()))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def clear(self):
        store.clear_history()
        self.reload()
        self.sig.data_changed.emit()
        self.sig.notify.emit("История очищена")

    def import_legacy(self):
        d = QFileDialog.getExistingDirectory(self, "Папка со старыми данными Nocturne",
                                             os.path.expanduser("~"))
        if not d:
            return
        res = store.import_legacy_dir(d)
        self.reload()
        self.sig.data_changed.emit()
        self.sig.notify.emit(f"Импорт: история {res['history']}, плейлисты {res['playlists']}, источники {res['sources']}")


# --- Плейлисты ---

class PlaylistsPage(BasePage):
    title = "Плейлисты"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Моя музыка · Плейлисты", "Синхронизируются между устройствами")
        self.music_nav_bar("playlists")
        body = QHBoxLayout()
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select)
        left.addWidget(self.list, 1)
        lb = QHBoxLayout()
        for txt, fn in [("＋", self.create), ("✎", self.rename), ("✕", self.delete)]:
            b = QPushButton(txt)
            b.setFixedWidth(36)
            b.clicked.connect(fn)
            lb.addWidget(b)
        left.addLayout(lb)
        wleft = QWidget()
        wleft.setLayout(left)
        wleft.setFixedWidth(250)
        body.addWidget(wleft)

        right = QVBoxLayout()
        rb = QHBoxLayout()
        self.name = label("Плейлист", "section")
        rb.addWidget(self.name, 1)
        for txt, fn in [("▶ Играть", self.play), ("✕ Убрать трек", self.remove_track),
                        ("✦ Микс", self.smart_mix), ("✧ Рекомендации", self.smart_suggest)]:
            b = QPushButton(txt)
            b.clicked.connect(fn)
            rb.addWidget(b)
        right.addLayout(rb)
        self.table = make_table(["№", "Название", "Исполнитель", "Источник", "Время", ""])
        self.table.cellDoubleClicked.connect(lambda r, c: self._play_at(r))
        right.addWidget(self.table, 1)
        wright = QWidget()
        wright.setLayout(right)
        body.addWidget(wright, 1)
        self.layout_.addLayout(body, 1)

    def reload(self):
        self.playlists = store.load_playlists()
        cur = self.list.currentRow()
        self.list.clear()
        for p in self.playlists:
            self.list.addItem(QListWidgetItem(f"{p['name']}  ({len(p['items'])})"))
        if self.playlists:
            self.list.setCurrentRow(min(max(0, cur), len(self.playlists) - 1))
        else:
            self.name.setText("Плейлистов пока нет")
            self.table.setRowCount(0)

    def _select(self, row):
        if not (0 <= row < len(self.playlists)):
            return
        p = self.playlists[row]
        self.name.setText(p["name"])
        tracks_table(self.table, p["items"], ("title", "artist", "source", "dur"))
        self.table.setHorizontalHeaderLabels(["№", "Название", "Исполнитель", "Источник", "Время", ""])

    def _current(self):
        r = self.list.currentRow()
        return self.playlists[r] if 0 <= r < len(self.playlists) else None

    def create(self):
        name, ok = QInputDialog.getText(self, "Новый плейлист", "Название:")
        if ok and name.strip():
            store.pl_create(name.strip())
            self.reload()
            self.sig.data_changed.emit()
            self.sig.notify.emit("Плейлист создан")

    def rename(self):
        p = self._current()
        if not p:
            return
        name, ok = QInputDialog.getText(self, "Переименовать", "Название:", text=p["name"])
        if ok and name.strip():
            store.pl_rename(p["id"], name.strip())
            self.reload()
            self.sig.data_changed.emit()

    def delete(self):
        p = self._current()
        if not p:
            return
        store.pl_delete(p["id"])
        self.reload()
        self.sig.data_changed.emit()

    def play(self):
        p = self._current()
        if p and p["items"]:
            self.sig.play_tracks.emit(p["items"], 0)

    def _play_at(self, r):
        p = self._current()
        if p and 0 <= r < len(p["items"]):
            self.sig.play_tracks.emit(p["items"], r)

    def remove_track(self):
        p = self._current()
        r = self.table.currentRow()
        if p and 0 <= r < len(p["items"]):
            store.pl_remove(p["id"], p["items"][r]["uid"])
            self.reload()
            self.sig.data_changed.emit()

    def smart_mix(self):
        n = player.smart_mix()
        self.reload()
        self.sig.notify.emit(f"Микс по артистам: {n} треков")

    def smart_suggest(self):
        prefs = store.load_prefs()
        self.sig.notify.emit("Подбираем рекомендации…")
        n = player.smart_suggest(prefs.get("favGenres", ""))
        self.reload()
        self.sig.notify.emit(f"Рекомендаций: {n} треков")


# --- Источники ---

class SourcesPage(BasePage):
    title = "Источники"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Моя музыка · Источники и ссылки", "До 15 источников")
        self.music_nav_bar("sources")
        top = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://…  (страница, плейлист или аудио)")
        self.label_ = QLineEdit()
        self.label_.setPlaceholderText("Название (необязательно)")
        self.label_.setFixedWidth(200)
        add = QPushButton("Добавить")
        add.setObjectName("primary")
        add.clicked.connect(self.add)
        top.addWidget(self.url, 1)
        top.addWidget(self.label_)
        top.addWidget(add)
        self.layout_.addLayout(top)

        self.table = make_table(["Название", "Ссылка", "Треков", "Обновлено", ""])
        self.table.cellDoubleClicked.connect(lambda r, c: self.load())
        self.layout_.addWidget(self.table, 1)
        self.msg = label("", "muted")
        self.layout_.addWidget(self.msg)

        bar = QHBoxLayout()
        for txt, fn in [("▶ Загрузить", self.load), ("⟳ Обновить", self.refresh), ("✕ Удалить", self.delete)]:
            b = QPushButton(txt)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        self.layout_.addLayout(bar)

    def reload(self):
        self.items = store.load_sources()
        self.table.setRowCount(0)
        for s in self.items:
            row(self.table, [s.get("label") or s.get("url"), s.get("url"),
                             str(s.get("count", 0)), fmt_date(s.get("updated") or s.get("ts")), "⤵"], s)
        try:
            self.msg.setText(open(paths.SRC_MSG, encoding="utf-8").read())
        except Exception:
            pass

    def _current(self):
        r = self.table.currentRow()
        return self.items[r] if 0 <= r < len(self.items) else None

    def add(self):
        s = self.url.text().strip()
        if not s:
            return
        self.sig.notify.emit("Читаем ссылку…")
        res = player.src_add(store.b64e(json.dumps({"url": s, "label": self.label_.text().strip()}, ensure_ascii=False)))
        if res.get("ok"):
            self.url.clear()
            self.label_.clear()
            self.sig.data_changed.emit()
        self.reload()
        self.sig.notify.emit(res.get("error") or "Источник сохранён")

    def load(self):
        p = self._current()
        if p:
            n = player.src_load(p["id"])
            if n:
                self.sig.play_tracks.emit(player.load_queue().get("items") or [], 0)

    def refresh(self):
        p = self._current()
        if p:
            res = player.src_refresh(p["id"])
            self.reload()
            self.sig.notify.emit(res.get("error") or "Источник обновлён")

    def delete(self):
        p = self._current()
        if p:
            player.src_del(p["id"])
            self.reload()
            self.sig.data_changed.emit()


# --- Настройки ---

class SettingsPage(BasePage):
    title = "Настройки"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Оформление и предпочтения")
        _outer_layout = self.layout_
        _scroll = QScrollArea()
        _scroll.setWidgetResizable(True)
        _scroll.setFrameShape(QFrame.NoFrame)
        _scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        _content = QWidget()
        _content.setStyleSheet("background: transparent;")
        self.layout_ = QVBoxLayout(_content)
        self.layout_.setContentsMargins(0, 0, 10, 12)
        self.layout_.setSpacing(14)
        self.layout_.addWidget(label("ОБНОВЛЕНИЯ И ОТКАТ ВЕРСИЙ", "gold"))
        upd_box = card()
        upd_lay = QVBoxLayout(upd_box)
        upd_lay.setSpacing(8)
        cur_bi = updater.installed_build_info()
        cur_txt = f"Текущая сборка: {cur_bi.get('tag') or 'локальная'}" + (f" ({cur_bi['sha'][:7]})" if cur_bi.get("sha") else "")
        self.upd_status = label(cur_txt, "muted", True)
        upd_lay.addWidget(self.upd_status)
        upd_row = QHBoxLayout()
        self.upd_combo = QComboBox()
        self.upd_combo.setMinimumWidth(260)
        self.upd_combo.addItem("Нажми «Проверить сборки» для загрузки списка…", None)
        upd_row.addWidget(self.upd_combo, 1)
        self.btn_upd_check = QPushButton("⟳ Проверить сборки")
        self.btn_upd_check.clicked.connect(self._check_updates)
        self.btn_upd_install = QPushButton("⬇ Установить выбранную")
        self.btn_upd_install.setObjectName("primary")
        self.btn_upd_install.setEnabled(False)
        self.btn_upd_install.clicked.connect(self._install_selected_update)
        upd_row.addWidget(self.btn_upd_check)
        upd_row.addWidget(self.btn_upd_install)
        upd_lay.addLayout(upd_row)
        from PySide6.QtWidgets import QCheckBox
        self.chk_auto_upd = QCheckBox("Уведомлять при запуске, если вышла новая сборка")
        self.chk_auto_upd.setChecked(bool(store.load_prefs().get("auto_update_notify", True)))
        self.chk_auto_upd.toggled.connect(lambda val: store.save_prefs({"auto_update_notify": bool(val)}))
        upd_lay.addWidget(self.chk_auto_upd)
        self.layout_.addWidget(upd_box)

        self.layout_.addWidget(label("СИНХРОНИЗАЦИЯ УСТРОЙСТВ", "gold"))
        sync_card = card()
        sync_lay = QHBoxLayout(sync_card)
        sync_lay.addWidget(label(
            "Общий аккаунт по локальной сети: код сопряжения с телефоном, история, плейлисты и источники.",
            "muted", True
        ), 1)
        self.open_sync_btn = QPushButton("⇄ Открыть синхронизацию")
        self.open_sync_btn.clicked.connect(self._open_sync_page)
        sync_lay.addWidget(self.open_sync_btn)
        self.layout_.addWidget(sync_card)

        self.layout_.addWidget(label("ТЕМА", "gold"))
        th = QHBoxLayout()
        self.theme_cards = {}
        for tid, t in themes.THEMES.items():
            c = card()
            c.setMinimumHeight(145)
            vl = QVBoxLayout(c)
            vl.setContentsMargins(14, 14, 14, 14)
            vl.setSpacing(8)
            sw = QHBoxLayout()
            sw.setSpacing(6)
            for key in ("ink", "panel", "blood", "gold"):
                swatch = QLabel()
                swatch.setFixedSize(26, 26)
                swatch.setStyleSheet(f"background:{t[key]};border:1px solid {t['ash']};border-radius:5px;")
                sw.addWidget(swatch)
            sw.addStretch(1)
            vl.addLayout(sw)
            vl.addWidget(label(t["name"], "title"))
            desc_lbl = label(t["desc"], "muted", True)
            desc_lbl.setMinimumHeight(32)
            vl.addWidget(desc_lbl)
            b = QPushButton("Выбрать")
            b.setMinimumHeight(32)
            b.clicked.connect(lambda _=False, k=tid: self.set_theme(k))
            vl.addWidget(b)
            th.addWidget(c, 1)
            self.theme_cards[tid] = c
        self.layout_.addLayout(th)

        # --- Сезонное оформление (Этап 11): авто/выкл/Новый год/Хэллоуин ---
        self.layout_.addWidget(label("СЕЗОННОЕ ОФОРМЛЕНИЕ", "gold"))
        season_box = card()
        season_lay = QVBoxLayout(season_box)
        season_lay.addWidget(label(
            "Авто по дате: ❄ Новый год (20 дек – 14 янв) и 🎃 Хэллоуин "
            "(24 окт – 3 ноя). Праздничный снег или искры рисуются лёгким "
            "прозрачным слоем поверх окна и не перехватывают клики. Эффект "
            "можно включить вручную для предпросмотра или полностью отключить.",
            "muted", True))
        season_row = QHBoxLayout()
        self.season_buttons = {}
        for mode, text in (
            (seasons.MODE_AUTO, "Авто по дате"),
            (seasons.MODE_NONE, "Отключено"),
            (seasons.MODE_NEW_YEAR, "❄ Новый год"),
            (seasons.MODE_HALLOWEEN, "🎃 Хэллоуин"),
        ):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName("seasonModeButton")
            b.clicked.connect(lambda _checked=False, m=mode: self.set_season_mode(m))
            season_row.addWidget(b, 1)
            self.season_buttons[mode] = b
        season_lay.addLayout(season_row)
        self.season_state = label("", "muted", True)
        season_lay.addWidget(self.season_state)
        self.layout_.addWidget(season_box)

        self.layout_.addWidget(label("РУНА ПРИЛОЖЕНИЯ", "gold"))
        rl = QHBoxLayout()
        for rune in themes.RUNES:
            b = QPushButton(rune)
            b.setFixedSize(48, 36)
            b.setStyleSheet("font-size: 16px;")
            b.clicked.connect(lambda _=False, r=rune: self.set_rune(r))
            rl.addWidget(b)
        rl.addStretch(1)
        self.layout_.addLayout(rl)

        self.layout_.addWidget(label("ФОН БОКОВОЙ ПАНЕЛИ", "gold"))
        sb = QHBoxLayout()
        self.bg_buttons = {}
        for key, text in (("hollow", "Hollow Smile"), ("custom", "Своя картинка…"), ("off", "Выкл")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.set_sidebar_bg(k))
            sb.addWidget(b)
            self.bg_buttons[key] = b
        self.bg_path = label("", "muted")
        sb.addWidget(self.bg_path, 1)
        self.layout_.addLayout(sb)

        self.layout_.addWidget(label("СЕРВИСЫ И СОЦСЕТИ", "gold"))
        sc = card()
        sv = QVBoxLayout(sc)
        sv.addWidget(label(
            "Иконки в левой колонке: ВК, Telegram, Discord, YouTube и свои ссылки. "
            "Правый клик по иконке — редактировать, отметка входа или удалить.", "muted", True))
        self.services_table = make_table(("Сервис", "Ссылка", "Сессия"))
        self.services_table.setMaximumHeight(150)
        sv.addWidget(self.services_table)
        sb = QHBoxLayout()
        b_add = QPushButton("+ Добавить сервис")
        b_add.setObjectName("primary")
        b_add.clicked.connect(lambda: self.sig.add_service.emit())
        b_manage = QPushButton("Управлять списком…")
        b_manage.clicked.connect(lambda: self.sig.manage_services.emit())
        sb.addWidget(b_add)
        sb.addWidget(b_manage)
        sb.addStretch(1)
        sv.addLayout(sb)
        self.layout_.addWidget(sc)
        self.service_state_fn = None

        form = QHBoxLayout()
        v1 = QVBoxLayout()
        v1.addWidget(label("ЛЮБИМЫЕ ЖАНРЫ (через запятую)", "gold"))
        self.genres = QLineEdit()
        v1.addWidget(self.genres)
        v1.addWidget(label("ЛЮБИМЫЕ АРТИСТЫ (через запятую)", "gold"))
        self.artists = QLineEdit()
        v1.addWidget(self.artists)
        form.addLayout(v1, 1)
        v2 = QVBoxLayout()
        v2.addWidget(label("ГРОМКОСТЬ", "gold"))
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.valueChanged.connect(lambda v: player.set_volume(v))
        v2.addWidget(self.vol)
        save = QPushButton("Сохранить предпочтения")
        save.setObjectName("primary")
        save.setMinimumHeight(34)
        save.clicked.connect(self.save)
        v2.addWidget(save)
        v2.addStretch(1)
        form.addLayout(v2, 1)
        self.layout_.addLayout(form)
        self.layout_.addStretch(1)
        _scroll.setWidget(_content)
        _outer_layout.addWidget(_scroll, 1)
        self.layout_ = _outer_layout

    def reload(self):
        p = store.load_prefs()
        self.genres.setText(p.get("favGenres", ""))
        self.artists.setText(p.get("favArtists", ""))
        self.vol.setValue(int(p.get("volume", 100)))
        for tid, c in self.theme_cards.items():
            c.setObjectName("cardHi" if tid == p.get("theme") else "card")
            c.style().unpolish(c)
            c.style().polish(c)
        # сезонные кнопки и строка текущего состояния
        season_mode = seasons.get_mode(p)
        for m, b in getattr(self, "season_buttons", {}).items():
            b.setChecked(m == season_mode)
        active = seasons.active_season(mode=season_mode, prefs=p)
        if active:
            self.season_state.setText(
                "Сейчас активен: " + str(active.get("badge") or active.get("name") or ""))
        elif season_mode == seasons.MODE_AUTO:
            self.season_state.setText(
                "Сейчас вне праздничных дат — в авто-режиме эффект появится "
                "автоматически в сезон.")
        else:
            self.season_state.setText("Сезонные эффекты отключены.")
        kind = p.get("sidebarBg", "hollow")
        for key, b in self.bg_buttons.items():
            b.setChecked(key == kind)
        custom = str(p.get("sidebarBgPath") or "")
        self.bg_path.setText(custom if (kind == "custom" and custom) else
                             ("картинка не выбрана" if kind == "custom" else ""))
        self.reload_services()

    def reload_services(self):
        self.services_table.setRowCount(0)
        labels = {"offline": "нет сети", "idle": "не вошёл", "active": "вошёл"}
        for it in svc.load_services():
            state = self.service_state_fn(it) if self.service_state_fn else "idle"
            r = row(self.services_table,
                    (it.get("name", ""), it.get("url", ""), labels.get(state, "—")))
            self.services_table.item(r, 0).setData(Qt.UserRole, it.get("id", ""))

    def set_theme(self, tid):
        store.save_prefs({"theme": tid})
        self.reload()
        self.sig.theme_changed.emit()

    def set_season_mode(self, mode):
        """Сохраняет режим сезона и просит MainWindow переприменить оформление
        (сигнал theme_changed → MainWindow.apply_theme → _apply_season)."""
        mode = seasons.save_mode(mode)
        self.reload()
        self.sig.theme_changed.emit()
        if mode == seasons.MODE_AUTO:
            self.sig.notify.emit("Сезон: автоматически по дате")
        elif mode == seasons.MODE_NONE:
            self.sig.notify.emit("Сезонные эффекты отключены")
        else:
            name = seasons.SEASONS.get(mode, {}).get("name") or mode
            self.sig.notify.emit("Сезон включён для предпросмотра: " + name)
        return mode

    def set_rune(self, rune):
        store.save_prefs({"rune": rune})
        self.sig.notify.emit("Руна обновлена")

    def set_sidebar_bg(self, kind):
        if kind == "custom":
            path, _ = QFileDialog.getOpenFileName(
                self, "Картинка фона боковой панели", os.path.expanduser("~"),
                "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
            if not path:
                self.reload()
                return
            store.save_prefs({"sidebarBg": "custom", "sidebarBgPath": path})
        else:
            store.save_prefs({"sidebarBg": kind, "sidebarBgPath": ""})
        self.reload()
        self.sig.theme_changed.emit()
        self.sig.notify.emit("Фон боковой панели обновлён")

    def save(self):
        store.save_prefs({"favGenres": self.genres.text().strip(),
                          "favArtists": self.artists.text().strip(),
                          "volume": self.vol.value()})
        self.sig.data_changed.emit()
        self.sig.notify.emit("Настройки сохранены")


# --- Синхронизация ---

    def _check_updates(self):
        import threading
        self.btn_upd_check.setEnabled(False)
        self.upd_status.setText("Загружаем список актуальных и прошлых сборок с GitHub…")

        def _work():
            try:
                rels = updater.fetch_releases()
            except Exception as exc:
                rels = exc

            def _apply():
                self.btn_upd_check.setEnabled(True)
                if isinstance(rels, Exception):
                    self.upd_status.setText(f"Ошибка проверки: {rels}")
                    return
                self.upd_combo.clear()
                if not rels:
                    self.upd_combo.addItem("Сборки для этой ОС не найдены", None)
                    self.btn_upd_install.setEnabled(False)
                    self.upd_status.setText("Подходящих сборок в Releases пока нет.")
                    return
                for r in rels:
                    mark = "★ Актуальная" if r.get("is_latest") else f"↩ Прошлая ({r.get('published_at')})"
                    sha_s = f" [{r['sha'][:7]}]" if r.get("sha") else ""
                    sz_mb = f" · {r['size'] // (1024 * 1024)} МБ" if r.get("size") else ""
                    self.upd_combo.addItem(f"{mark}: {r.get('name')}{sha_s}{sz_mb}", r)
                self.btn_upd_install.setEnabled(True)
                self.upd_status.setText(f"Найдено сборок: {len(rels)}. Выбери актуальную для обновления или прошлую для отката.")

            QTimer.singleShot(0, self, _apply)

        threading.Thread(target=_work, daemon=True).start()

    def _install_selected_update(self):
        import threading
        item = self.upd_combo.currentData()
        if not isinstance(item, dict):
            return
        self.btn_upd_install.setEnabled(False)
        self.btn_upd_check.setEnabled(False)
        self.upd_status.setText(f"Скачиваем {item.get('asset_name')}…")

        def _prog(done, total):
            pct = f"{int(done * 100 / total)}%" if total > 0 else f"{done // (1024 * 1024)} МБ"
            QTimer.singleShot(0, self, lambda p=pct, n=item.get('asset_name'): self.upd_status.setText(f"Скачивание {n}: {p}"))

        def _work():
            try:
                path = updater.download_release_asset(item, on_progress=_prog)
                launched = updater.launch_installer(path)
            except Exception as exc:
                path, launched = exc, False

            def _done():
                self.btn_upd_install.setEnabled(True)
                self.btn_upd_check.setEnabled(True)
                if isinstance(path, Exception):
                    self.upd_status.setText(f"Ошибка загрузки: {path}")
                    return
                if launched:
                    self.upd_status.setText(f"Установщик запущен ({path}). Закрываем Nocturne для обновления…")
                    QTimer.singleShot(1200, self, lambda: QApplication.instance().quit())
                else:
                    self.upd_status.setText(f"Файл скачан: {path}")

            QTimer.singleShot(0, self, _done)

        threading.Thread(target=_work, daemon=True).start()

    def _open_sync_page(self):
        win = self.window()
        if win is not None and hasattr(win, "select"):
            win.select("sync")


class SyncPage(BasePage):
    title = "Синхронизация"

    def __init__(self, sig, manager):
        super().__init__(sig)
        self.manager = manager
        self.worker = None
        self.header("Общий аккаунт по домашней сети",
                    "История · плейлисты · источники · статистика")
        back_row = QHBoxLayout()
        self.back_settings_btn = QPushButton("← Назад в Настройки")
        self.back_settings_btn.clicked.connect(lambda: self.window().select("settings") if hasattr(self.window(), "select") else None)
        back_row.addWidget(self.back_settings_btn)
        back_row.addStretch(1)
        self.layout_.addLayout(back_row)
        top = QHBoxLayout()
        srv = card()
        sl = QVBoxLayout(srv)
        sl.addWidget(label("ЭТОТ ПК — СЕРВЕР", "gold"))
        self.srv_state = label("Запуск…", "title")
        sl.addWidget(self.srv_state)
        self.addr = label("", "muted")
        sl.addWidget(self.addr)
        self.code_lbl = label("", "big")
        sl.addWidget(self.code_lbl)
        sl.addWidget(label("Код сопряжения: введи его на телефоне", "muted"))
        self.paired = label("", "muted")
        sl.addWidget(self.paired)
        top.addWidget(srv, 1)

        cli = card()
        cl = QVBoxLayout(cli)
        cl.addWidget(label("ПОДКЛЮЧИТЬ ДРУГОЕ УСТРОЙСТВО", "gold"))
        self.url = QLineEdit()
        self.url.setPlaceholderText("http://192.168.0.15:8750")
        cl.addWidget(label("Адрес сервера", "muted"))
        cl.addWidget(self.url)
        self.code = QLineEdit()
        self.code.setPlaceholderText("6 цифр")
        cl.addWidget(label("Код сопряжения", "muted"))
        cl.addWidget(self.code)
        bl = QHBoxLayout()
        disc = QPushButton("Найти в сети")
        disc.clicked.connect(self.discover)
        pair = QPushButton("Сопрячь и подключить")
        pair.setObjectName("primary")
        pair.clicked.connect(self.pair)
        bl.addWidget(disc)
        bl.addWidget(pair)
        cl.addLayout(bl)
        now = QPushButton("Синхронизировать сейчас")
        now.clicked.connect(self.sync_now)
        cl.addWidget(now)
        self.status = label("", "muted", True)
        cl.addWidget(self.status)
        top.addWidget(cli, 1)
        self.layout_.addLayout(top)
        self.layout_.addWidget(label(
            "Статистика пересчитывается из объединённой истории, поэтому прослушивания с ПК и телефона "
            "сразу суммируются в общий счётчик. Очередь и текущая позиция остаются на каждом устройстве.",
            "muted", True))
        self.layout_.addStretch(1)

    def reload(self):
        st = self.manager.status()
        self.srv_state.setText("Сервер работает" if st["server"] else "Сервер выключен")
        self.addr.setText(f"Адрес: {st['address']}:{st['port']}" if st["server"] else "")
        self.code_lbl.setText(st["code"] if st["server"] else "")
        self.paired.setText(f"Подключено устройств: {st['paired']}")
        cfg = sync_mod.load_config()
        if cfg.get("server_url") and not self.url.text():
            self.url.setText(cfg.get("server_url"))
        if st["client"]:
            self.status.setText(f"Подключено к {st['client_url']} · последняя синхронизация: "
                                + (fmt_date(st["last_sync"]) if st["last_sync"] else "ещё не было"))
            if st["last_error"]:
                self.status.setText(self.status.text() + " · " + st["last_error"])
        else:
            self.status.setText("Клиент не подключён")

    def discover(self):
        self.status.setText("Ищем Nocturne в локальной сети…")
        w = DiscoverWorker()
        w.done.connect(self._found)
        w.start()
        self._dw = w

    def _found(self, servers):
        if not servers:
            self.status.setText("Серверы не найдены — введи адрес вручную")
            return
        self.url.setText(servers[0]["url"])
        self.status.setText("Найдено: " + ", ".join(f"{s['device']} ({s['url']})" for s in servers))

    def pair(self):
        url = self.url.text().strip()
        code = self.code.text().strip()
        if not url or not code:
            self.sig.notify.emit("Укажи адрес и код")
            return
        self.status.setText("Сопряжение…")
        self.worker = SyncWorker(url, code, "ПК Nocturne")
        self.worker.done.connect(self._paired)
        self.worker.start()

    def _paired(self, ok, msg):
        self.status.setText(msg)
        self.manager.reload_client()
        self.reload()
        self.sig.notify.emit(msg)

    def sync_now(self):
        self.status.setText("Синхронизация…")
        self.worker = SyncWorker()
        self.worker.done.connect(self._paired)
        self.worker.start()
