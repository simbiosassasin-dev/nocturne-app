"""Вкладка «Чат»: локальные диалоги, поповер стикеров и полупрозрачный ввод.

Поповер — дочерний виджет страницы, всплывающий прямо над строкой ввода
(без модальных окон и без проблем позиционирования под Wayland). Нижняя
панель ввода при фокусе/наборе/открытом поповере плавно становится
полупрозрачной (0.68), а текст, курсор и иконки остаются на 100%.
"""
from PySide6.QtCore import (QEasingCurve, QEvent, Property, QPoint,
                            QPropertyAnimation, QRect, QSize, QTimer, Qt,
                            Signal)
from PySide6.QtGui import (QColor, QCursor, QKeySequence, QIcon, QPainter,
                           QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from core import assets_registry as ar, guide as guide_mod, store
from desktop import anim
from desktop.avatar_ui import Avatar
from desktop.contacts import (FRIENDS, GUIDE_STICKERS, chat_title, friend,
                              friend_avatar, friend_display, friend_note,
                              my_avatar)
from desktop.sticker_ui import StickerGrid, StickerIcon
from desktop.views import BasePage, current_theme, fmt_date, label

import os
import time
import uuid


# --- Панель ввода с анимированной прозрачностью ---

class InputBar(QWidget):
    """Нижняя панель ввода чата.

    Подложка рисуется в paintEvent с анимируемой альфой: 1.0 в покое,
    0.68 при фокусе/наборе/открытом поповере. Дочерние виджеты (текст,
    курсор, SVG-иконка, кнопка) рисуются поверх независимо — контраст 100%.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inputBar")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._alpha = 1.0
        self._anim = None
        self._overlay = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(8)

        self.input = QLineEdit()
        self.input.setObjectName("chatInput")
        self.input.setPlaceholderText("Сообщение… (Enter — отправить)")
        self.input.installEventFilter(self)
        self.input.textChanged.connect(self._sync)
        lay.addWidget(self.input, 1)

        self.icon = StickerIcon()
        lay.addWidget(self.icon)

        self.send_btn = QPushButton("Отправить")
        self.send_btn.setObjectName("primary")
        lay.addWidget(self.send_btn)

    # --- свойство alpha для QPropertyAnimation ---

    def _get_alpha(self):
        return self._alpha

    def _set_alpha(self, v):
        self._alpha = float(v)
        self.update()

    alpha = Property(float, _get_alpha, _set_alpha)

    def eventFilter(self, obj, ev):
        if obj is self.input and ev.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._sync()
        return super().eventFilter(obj, ev)

    def set_overlay(self, on):
        """Поповер стикеров открыт/закрыт — учитываем в прозрачности."""
        self._overlay = bool(on)
        self._sync()

    def _sync(self):
        active = (self._overlay or self.input.hasFocus()
                  or bool(self.input.text()))
        self._animate_alpha(0.68 if active else 1.0)

    def _animate_alpha(self, target):
        # Сравниваем с целью именно запущенной анимации: в одном синхронном
        # блоке свойство ещё не успело измениться, и обычный guard по _alpha
        # пропустил бы смену цели (панель осталась бы полупрозрачной).
        running = (self._anim is not None
                   and self._anim.state() == QPropertyAnimation.Running)
        if running:
            if abs(float(self._anim.endValue()) - target) < 0.01:
                return                  # уже анимируем к этой цели
        elif abs(self._alpha - target) < 0.01:
            return
        if self._anim is not None:
            try:
                self._anim.stop()
            except RuntimeError:
                pass
        anim_mod = QPropertyAnimation(self, b"alpha", self)
        anim_mod.setDuration(180)
        anim_mod.setStartValue(self._alpha)
        anim_mod.setEndValue(float(target))
        anim_mod.setEasingCurve(QEasingCurve.OutCubic)
        anim_mod.start()
        self._anim = anim_mod

    def paintEvent(self, ev):
        t = current_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRect(self.rect()).adjusted(0, 0, -1, -1)
        bg = QColor(t["panel"])
        bg.setAlphaF(max(0.0, min(1.0, self._alpha)))
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 12, 12)
        border = QColor(t["glow"])
        border.setAlphaF(min(1.0, self._alpha + 0.25))
        p.setPen(QPen(border, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 12, 12)
        p.end()


# --- Поповер стикеров ---

class StickerPopover(QFrame):
    """Компактный поповер над строкой ввода: вкладки «Соло (20)» / «Дуэт (12)»."""
    sticker_chosen = Signal(str, str)       # pack_id, sticker_id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("stickerPopover")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label("Стикеры Hollow Smile", "gold"))
        head.addStretch(1)
        lay.addLayout(head)
        self.grid = StickerGrid(columns=4, cell=84, scroll_height=288)
        self.grid.chosen.connect(self.sticker_chosen.emit)
        lay.addWidget(self.grid)
        lay.addWidget(label("Клик — отправить в чат · Esc — закрыть", "wallHint"))
        self.hide()


# --- Полоска умных подсказок стикеров ---

class SuggestStrip(QFrame):
    """Компактная полоска над строкой ввода: стикеры по введённому слову.

    Появляется плавно при вводе от 2 символов (теги из pack.json, оба пака),
    клик по подсказке сразу отправляет стикер в чат.
    """
    chosen = Signal(str, str)          # pack_id, sticker_id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("suggestStrip")
        self._items = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(6)
        self.hint = label("Стикеры:", "wallHint")
        lay.addWidget(self.hint)
        self.row = QHBoxLayout()
        self.row.setSpacing(4)
        lay.addLayout(self.row, 1)
        self.hide()

    def set_matches(self, items):
        """Перестроить кнопки-миниатюры (до 6 штук)."""
        items = list(items or [])[:6]
        while self.row.count():
            it = self.row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._items = items
        for s in items:
            b = QPushButton()
            b.setObjectName("suggestChip")
            b.setFixedSize(46, 46)
            b.setToolTip(s.get("title") or s.get("id") or "")
            path = ar.thumb_path(s["pack"], s["id"], 64) or s.get("path")
            if path and os.path.isfile(path):
                b.setIcon(QIcon(QPixmap(path)))
                b.setIconSize(QSize(34, 34))
            b.clicked.connect(lambda _=False, p=s["pack"], i=s["id"]:
                              self.chosen.emit(p, i))
            self.row.addWidget(b)
        self.row.addStretch(1)


# --- Страница чата ---

class ChatPage(BasePage):
    title = "Чат"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Личные сообщения", "Локально · тест-контакты Hollow Smile")
        self.fid = None
        self._guide_idx = 0
        self._anim_last = False
        self._pop_pinned = False

        body = QHBoxLayout()

        # --- Список диалогов ---
        left = QVBoxLayout()
        self.dialogs = QListWidget()
        self.dialogs.currentRowChanged.connect(self._row_changed)
        self._stick_bottom = True
        for f in FRIENDS:
            # Этап 7: у «me» — Имя/Фамилия из профиля вместо «Избранное / Я»
            item = QListWidgetItem(f"●  {friend_display(f['id'])}")
            item.setData(Qt.UserRole, f["id"])
            item.setToolTip(friend_note(f["id"]))
            self.dialogs.addItem(item)
        left.addWidget(self.dialogs)
        wleft = QWidget()
        wleft.setLayout(left)
        wleft.setFixedWidth(240)
        body.addWidget(wleft)

        # --- Шапка диалога: аватар собеседника + имя/статус ---
        right = QVBoxLayout()
        right.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.head_avatar = Avatar(40)
        head.addWidget(self.head_avatar)
        ht = QVBoxLayout()
        ht.setContentsMargins(0, 0, 0, 0)
        ht.setSpacing(0)
        self.thread_title = label("Выбери диалог слева", "section")
        self.thread_status = label("", "muted")
        ht.addWidget(self.thread_title)
        ht.addWidget(self.thread_status)
        head.addLayout(ht, 1)
        right.addLayout(head)

        # --- Лента сообщений с наложенной панелью ввода ---
        area = QWidget()
        grid = QGridLayout(area)
        grid.setContentsMargins(8, 0, 8, 8)
        grid.setSpacing(0)
        self.thread_scroll = QScrollArea()
        self.thread_scroll.setWidgetResizable(True)
        self.thread_host = QWidget()
        self.thread_vbox = QVBoxLayout(self.thread_host)
        # нижний отступ, чтобы последнее сообщение не пряталось за панелью
        self.thread_vbox.setContentsMargins(8, 8, 8, 64)
        self.thread_vbox.setSpacing(10)
        self.thread_vbox.addStretch(1)
        self.thread_scroll.setWidget(self.thread_host)
        grid.addWidget(self.thread_scroll, 0, 0)

        # Панель ввода + полоска подсказок над ней (в одной ячейке снизу)
        input_wrap = QWidget()
        iw = QVBoxLayout(input_wrap)
        iw.setContentsMargins(8, 0, 8, 8)
        iw.setSpacing(6)
        self.suggest = SuggestStrip()
        iw.addWidget(self.suggest)
        self.input_bar = InputBar()
        iw.addWidget(self.input_bar)
        grid.addWidget(input_wrap, 0, 0, Qt.AlignmentFlag.AlignBottom)
        right.addWidget(area, 1)

        body.addLayout(right, 1)
        self.layout_.addLayout(body, 1)

        # --- Поповер стикеров (дочерний виджет страницы, над строкой ввода) ---
        self.popover = StickerPopover(self)
        self.popover.sticker_chosen.connect(self._popover_chosen)

        # Наведение на SVG-иконку → показ через 150 мс; уход → скрытие
        # через 300 мс (с проверкой, что курсор не в поповере).
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(150)
        self._hover_timer.timeout.connect(self._hover_show)
        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(300)
        self._leave_timer.timeout.connect(self._leave_hide)
        self.input_bar.icon.installEventFilter(self)
        self.popover.installEventFilter(self)
        # Фильтр «клик вне поповера» — только пока поповер открыт.
        # Ставится НЕ на QApplication (в PySide6 6.12 Python-eventFilter на
        # QApplication падает с segfault на внутренних C++-объектах без
        # Python-обёртки, например при создании QWebEngineView), а на уже
        # обёрнутые виджеты главного окна, и снимается синхронно.
        self._app_filter = False
        self._filter_gen = 0
        self._filter_targets = []

        # Связка строки ввода
        self.input_bar.input.returnPressed.connect(self.send)
        self.input_bar.send_btn.clicked.connect(self.send)
        # Клик по SVG-иконке — открыть/закрить поповер (плюс наведение выше)
        self.input_bar.icon.clicked.connect(self._on_icon_click)
        # Умные подсказки стикеров по введённому слову
        self.suggest.chosen.connect(self._suggest_chosen)
        self.input_bar.input.textChanged.connect(self._update_suggests)

        # Esc — закрыть поповер
        self._esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc.activated.connect(self.hide_popover)

    # --- Фильтр событий: наведение на иконку, клики вне поповера ---

    def eventFilter(self, obj, ev):
        t = ev.type()
        icon = self.input_bar.icon
        if obj is icon:
            if t == QEvent.Enter:
                if not self.popover.isVisible():
                    self._hover_timer.start()
            elif t == QEvent.Leave:
                if not self._pop_pinned and self.popover.isVisible():
                    self._leave_timer.start()
        elif obj is self.popover:
            if t == QEvent.Enter:
                self._leave_timer.stop()
        elif self._app_filter and t == QEvent.MouseButtonPress:
            try:
                gp = ev.globalPosition().toPoint()
            except AttributeError:
                gp = ev.globalPos()
            if (not self._under(self.popover, gp)
                    and not self._under(icon, gp)):
                self.hide_popover()
        return super().eventFilter(obj, ev)

    def _set_app_filter(self, on):
        """Клик вне поповера: ловим нажатия на виджетах главного окна."""
        self._filter_gen += 1
        if on:
            if self._app_filter:
                return
            # Сначала собираем виджеты (findChildren создаёт для всех
            # Python-обёртки), и только потом ставим eventFilter — иначе
            # обёртка C++-объекта во время доставки события опасна в PySide6.
            win = self.window() if self.parentWidget() is not None else None
            targets = []
            seen = set()
            if win is not None:
                candidates = [win] + win.findChildren(QWidget)
            else:
                candidates = [self] + self.findChildren(QWidget)
            for w in candidates:
                if w is None or id(w) in seen:
                    continue
                seen.add(id(w))
                targets.append(w)
            installed = []
            for w in targets:
                try:
                    w.installEventFilter(self)
                    installed.append(w)
                except RuntimeError:
                    continue
            self._filter_targets = installed
            self._app_filter = True
        else:
            self._app_filter = False
            self._remove_app_filter(self._filter_gen)

    def _remove_app_filter(self, gen=None):
        if self._app_filter:
            return
        if gen is not None and gen != self._filter_gen:
            return
        targets, self._filter_targets = self._filter_targets, []
        for w in targets:
            try:
                w.removeEventFilter(self)
            except RuntimeError:
                pass

    @staticmethod
    def _under(widget, global_pos):
        w = QApplication.instance().widgetAt(global_pos)
        while w is not None:
            if w is widget:
                return True
            w = w.parentWidget()
        return False

    # --- Поповер: показ/скрытие ---

    def _hover_show(self):
        icon = self.input_bar.icon
        if self.popover.isVisible():
            return
        if icon.underMouse() or icon.hasFocus():
            self.show_popover(pinned=False)

    def _leave_hide(self):
        if self._pop_pinned or not self.popover.isVisible():
            return
        w = QApplication.instance().widgetAt(QCursor.pos())
        while w is not None:
            if w is self.popover or w is self.input_bar.icon:
                return                      # безопасный коридор: курсор внутри
            w = w.parentWidget()
        self.hide_popover()

    def _toggle_popover(self):
        if self.popover.isVisible():
            self.hide_popover()
        else:
            self.show_popover(pinned=True)

    def _on_icon_click(self):
        # Клик: закрепить открытый (по наведению) поповер либо открыть свой
        if self.popover.isVisible() and not self._pop_pinned:
            self._pop_pinned = True      # «приколоть» — не закроется при уходе
        else:
            self._toggle_popover()

    # --- Умные подсказки стикеров по словам ---

    def _update_suggests(self, text):
        """Полоска подсказок: от 2 символов, пока поповер стикеров закрыт."""
        if self.popover.isVisible() or len(str(text or "").strip()) < 2:
            self._hide_strip()
            return
        matches = ar.suggest_stickers(text, 6)
        if not matches:
            self._hide_strip()
            return
        self.suggest.set_matches(matches)
        if not self.suggest.isVisible():
            self.suggest.show()
            self.suggest.raise_()
            anim.fade_in(self.suggest, 150)
        else:
            self.suggest.update()

    def _hide_strip(self):
        if self.suggest.isVisible():
            anim.fade_out(self.suggest, 120)

    def _suggest_chosen(self, pack, sid):
        """Клик по подсказке — стикер сразу уходит в чат."""
        self.send_sticker(pack, sid)
        self.input_bar.input.clear()

    def show_popover(self, pinned=False):
        if pinned:
            self._pop_pinned = True
        if self.popover.isVisible():
            # если идёт затухание — доводим обратно к полной видимости
            anim.fade_in(self.popover, 120)
            return
        self.popover.adjustSize()
        w, h = self.popover.width(), self.popover.height()
        top = self.input_bar.mapTo(self, QPoint(0, 0))
        x = min(top.x() + self.input_bar.width() - w, self.width() - w - 4)
        x = max(4, x)
        y = max(4, top.y() - h)
        self.popover.move(x, y)
        self._hide_strip()               # поповер встанет на место подсказок
        self.popover.show()
        self.popover.raise_()
        anim.fade_in(self.popover, 170)
        self.input_bar.set_overlay(True)
        self._set_app_filter(True)

    def hide_popover(self):
        self._pop_pinned = False
        self._hover_timer.stop()
        self._leave_timer.stop()
        self._set_app_filter(False)
        if not self.popover.isVisible():
            return
        self.input_bar.set_overlay(False)
        anim.fade_out(self.popover, 150)

    def hideEvent(self, ev):
        # Страница скрыта (смена вкладки) — поповер закрываем сразу.
        self._set_app_filter(False)
        if self.popover.isVisible():
            self._pop_pinned = False
            self.input_bar.set_overlay(False)
            self.popover.hide()
        super().hideEvent(ev)

    # --- Диалоги ---

    def _row_changed(self, row):
        item = self.dialogs.item(row)
        if item is None:
            return
        self.hide_popover()
        self._anim_last = False
        self.fid = item.data(Qt.UserRole)
        self.render()

    def open_dialog(self, fid):
        for i in range(self.dialogs.count()):
            if self.dialogs.item(i).data(Qt.UserRole) == fid:
                if self.dialogs.currentRow() == i:
                    self.render()
                else:
                    self.dialogs.setCurrentRow(i)
                return
        self.hide_popover()
        self.fid = fid
        self.render()

    def _append(self, fid, msg):
        pr = store.load_profile()
        chats = pr.get("chats")
        if not isinstance(chats, dict):
            chats = {}
        thread = chats.get(fid)
        if not isinstance(thread, list):
            thread = []
        thread.append(msg)
        chats[fid] = thread
        pr["chats"] = chats
        store.save_profile(pr)
        if self.fid == fid:
            self.render()

    # --- Отправка ---

    def send(self):
        text = self.input_bar.input.text().strip()
        if not text or not self.fid:
            return
        self.input_bar.input.clear()
        self._anim_last = True
        self._append(self.fid, {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "me": True,
            "text": text[:1000],
            "sticker": None,
        })
        if self.fid == "guide":
            QTimer.singleShot(250, lambda t=text: self._guide_reply(t))

    def send_sticker(self, pack, sid):
        """Отправка стикера (из поповера) в текущий диалог."""
        if not self.fid:
            self.sig.notify.emit("Сначала выбери диалог")
            return
        self._anim_last = True
        self._append(self.fid, {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "me": True,
            "text": "",
            "sticker": {"pack": pack, "id": sid},
        })
        if self.fid == "guide":
            QTimer.singleShot(900, self._guide_reply)

    def _popover_chosen(self, pack, sid):
        if pack == "emoji":
            # обычный эмодзи — вставляем текстом в строку ввода
            self.input_bar.input.insert(str(sid))
            self.input_bar.input.setFocus()
            return
        self.send_sticker(pack, sid)

    def _guide_reply(self, user_text=""):
        idx = self._guide_idx
        self._guide_idx += 1
        try:
            history = list(store.load_profile().get("chats", {}).get("guide") or [])
        except Exception:
            history = []

        if self.fid == "guide":
            self.thread_status.setText("печатает…")

        import threading
        def worker():
            res = guide_mod.generate_reply(user_text, history=history, idx=idx)
            def finish():
                if self.fid == "guide":
                    self.thread_status.setText(
                        "В сети · ИИ-собеседник" if res.get("online") else "Офлайн · шаблонные ответы"
                    )
                txt_out = str(res.get("text") or "").strip()
                stk = res.get("sticker")
                if txt_out:
                    self._anim_last = True
                    self._append("guide", {
                        "id": uuid.uuid4().hex[:12],
                        "ts": int(time.time()),
                        "me": False,
                        "text": txt_out,
                        "sticker": None,
                    })
                if stk:
                    self._anim_last = True
                    self._append("guide", {
                        "id": uuid.uuid4().hex[:12],
                        "ts": int(time.time()),
                        "me": False,
                        "text": "",
                        "sticker": {"pack": stk[0], "id": stk[1]},
                    })
            QTimer.singleShot(0, self, finish)

        threading.Thread(target=worker, daemon=True).start()

    # --- Отрисовка ленты сообщений ---

    def reload(self):
        self._refresh_dialog_list()         # Имя/Фамилия могли измениться
        if self.fid:
            self.render()

    def _refresh_dialog_list(self):
        """Этап 7: актуальные отображаемые имена в списке диалогов."""
        for i in range(self.dialogs.count()):
            item = self.dialogs.item(i)
            fid = item.data(Qt.UserRole)
            item.setText(f"●  {friend_display(fid)}")
            item.setToolTip(friend_note(fid))

    def _scroll_to_bottom(self):
        bar = self.thread_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        QTimer.singleShot(35, lambda: bar.setValue(bar.maximum()))
        QTimer.singleShot(150, lambda: bar.setValue(bar.maximum()))

    def render(self):
        if not getattr(self, "_range_hooked", False):
            self._range_hooked = True
            bar = self.thread_scroll.verticalScrollBar()
            bar.rangeChanged.connect(lambda _mn, mx: bar.setValue(mx) if getattr(self, "_stick_bottom", True) else None)
        self._stick_bottom = True
        while self.thread_vbox.count() > 1:
            it = self.thread_vbox.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self.fid:
            self.thread_title.setText("Выбери диалог слева")
            self.thread_status.setText("")
            return
        f = friend(self.fid)
        # с самим собой — «Избранное» (единственное место заглушки, Этап 7)
        self.thread_title.setText(chat_title(self.fid))
        self.thread_status.setText(str(f.get("note") or ""))
        # актуальный аватар и рамка — из profile.json
        their_spec, their_frame = friend_avatar(self.fid)
        self.head_avatar.set_spec(their_spec)
        self.head_avatar.set_frame(their_frame)

        pr = store.load_profile()
        thread = (pr.get("chats") or {}).get(self.fid) or []
        my_spec, my_frame = my_avatar()
        animate = self._anim_last
        self._anim_last = False
        last = None
        for m in thread:
            if not isinstance(m, dict):
                continue
            if m.get("me"):
                spec, frame = my_spec, my_frame
            else:
                spec, frame = their_spec, their_frame
            last = self.build_message(m, spec, frame)
            self.thread_vbox.insertWidget(self.thread_vbox.count() - 1, last)
        if animate and last is not None:
            anim.fade_in(last, 170)
        self._scroll_to_bottom()

    def build_message(self, m, spec, frame):
        host = QWidget()
        hl = QHBoxLayout(host)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)
        mine = bool(m.get("me"))
        bubble = QWidget()
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(2)
        sticker_path = None
        if m.get("sticker"):
            sticker_path = ar.sticker_path(m["sticker"].get("pack"),
                                           m["sticker"].get("id"))
        if sticker_path and os.path.isfile(sticker_path):
            pm = QPixmap(sticker_path)
            img = QLabel()
            img.setPixmap(pm.scaledToHeight(132, Qt.SmoothTransformation))
            bl.addWidget(img)
        elif not m.get("sticker"):
            txt = QLabel(str(m.get("text") or ""))
            txt.setWordWrap(True)
            txt.setMinimumWidth(170)
            txt.setMaximumWidth(440)
            txt.setObjectName("msgMine" if mine else "msgTheirs")
            bl.addWidget(txt)
        when = label(fmt_date(m.get("ts")), "wallHint")
        when.setAlignment(Qt.AlignRight if mine else Qt.AlignLeft)
        bl.addWidget(when)

        # аватар рядом с сообщением: свой — из профиля, чужой — из контактов
        av = Avatar(30)
        av.set_spec(spec)
        av.set_frame(frame)
        if mine:
            hl.addStretch(1)
            hl.addWidget(bubble)
            hl.addWidget(av)
        else:
            hl.addWidget(av)
            hl.addWidget(bubble)
            hl.addStretch(1)
        return host

    # --- Тема ---

    def refresh_theme(self):
        self.input_bar.update()
        self.head_avatar.update()
        if self.popover.isVisible():
            self.popover.update()
