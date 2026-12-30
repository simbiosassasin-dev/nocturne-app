"""HUB быстрого запуска: панель из 5 слотов + диалог настройки (ПК-UI).

Ядро (модель, валидация, запуск) — в core/hub.py, здесь только отрисовка
и связка с приложением: веб-ссылка открывается во встроенном браузере,
локальное приложение запускается по пути. Конфигурация хранится локально
в ~/.local/share/nocturne/hub.json и в будущем переиспользуется в Flet.
"""
from PySide6.QtCore import (QEasingCurve, Property, QPoint, QPointF,
                            QPropertyAnimation, QRectF, Qt, Signal)
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QPushButton, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from core import hub
from desktop.sticker_ui import svg_icon
from desktop.views import current_theme, label


class HubSlot(QWidget):
    """Один слот HUB: иконка + название, плавная подсветка при наведении."""
    activated = Signal(int)
    configure_requested = Signal(int, QPoint)

    def __init__(self, index, parent=None):
        super().__init__(parent)
        self.index = int(index)
        self.slot = hub.default_slot(self.index)
        self._glow = 0.0
        self._anim = None
        self._show_title = True
        self._icon_pm = None
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(112)
        self.setMaximumWidth(156)
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    # --- свойство glow для плавной анимации ---

    def _get_glow(self):
        return self._glow

    def _set_glow(self, v):
        self._glow = float(v)
        self.update()

    glow = Property(float, _get_glow, _set_glow)

    def set_slot(self, slot):
        self.slot = hub.normalize_slot(slot, self.index)
        self._icon_pm = None
        self.setToolTip(self._tooltip())
        self.update()

    def set_show_title(self, on):
        on = bool(on)
        if on != self._show_title:
            self._show_title = on
            # подпись требует места: без неё — компактная иконка
            self.setMinimumWidth(112 if on else 46)
            self.update()

    def _title(self):
        t = str(self.slot.get("title") or "").strip()
        return t if hub.is_set(self.slot) else f"+ Слот {self.index + 1}"

    def _tooltip(self):
        if not hub.is_set(self.slot):
            return f"Слот {self.index + 1} не настроен — ПКМ или⚙"
        kind, target = hub.slot_action(self.slot)
        kind_lbl = "Веб-ссылка" if kind == "web" else "Приложение"
        return f"{self.slot.get('title')}\n{kind_lbl}: {target}\nКлик — открыть, ПКМ — настроить"

    # --- иконка ---

    def _icon(self, color):
        dpr = self.devicePixelRatioF()
        icon = str(self.slot.get("icon") or "star")
        if icon.startswith("file:"):
            path = icon[5:]
            key = ("file", path, int(round(16 * dpr)))
            if getattr(self, "_file_key", None) != key:
                pm = QPixmap(path)
                if not pm.isNull():
                    pm = pm.scaled(int(16 * dpr), int(16 * dpr),
                                   Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    pm.setDevicePixelRatio(dpr)
                    self._file_pm = pm
                else:
                    self._file_pm = None
                self._file_key = key
            return self._file_pm
        path = hub.builtin_icon_path(icon)
        pm = svg_icon(path, color, 16, dpr)
        pm = QPixmap(pm)
        pm.setDevicePixelRatio(dpr)
        return pm

    # --- анимация подсветки ---

    def _animate(self, target):
        if self._anim is not None:
            try:
                self._anim.stop()
            except RuntimeError:
                pass
        anim = QPropertyAnimation(self, b"glow", self)
        anim.setDuration(160)
        anim.setStartValue(self._glow)
        anim.setEndValue(float(target))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()
        self._anim = anim

    def enterEvent(self, ev):
        self._animate(1.0)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._animate(0.0)
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.activated.emit(self.index)
        super().mousePressEvent(ev)

    def contextMenuEvent(self, ev):
        # ПКМ — меню настройки слота
        self.configure_requested.emit(self.index, ev.globalPos())
        ev.accept()

    def paintEvent(self, ev):
        t = current_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        g = self._glow
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        # фон: panel2 + золотистое свечение при наведении
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t["panel2"]))
        p.drawRoundedRect(r, 8, 8)
        if g > 0.01:
            hi = QColor(t["glow"])
            hi.setAlphaF(0.55 * g)
            p.setBrush(hi)
            p.drawRoundedRect(r, 8, 8)
        border = QColor(t["gold"] if g > 0.5 else t["glow"])
        p.setPen(QPen(border, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 8, 8)

        x = 8.0
        color = t["gold"] if g > 0.5 else t["bone"]
        pm = self._icon(color)
        if pm is not None and not pm.isNull():
            ih = pm.height() / pm.devicePixelRatioF()
            if not self._show_title:
                x = (self.width() - pm.width() / pm.devicePixelRatioF()) / 2
            p.drawPixmap(QPointF(x, (self.height() - ih) / 2), pm)
            x += 16 + 6
        elif not self._show_title:
            x = self.width() / 2
        if self._show_title:
            text = self._title()
            avail = int(self.width() - x - 8)
            if avail > 12:
                f = p.font()
                f.setPixelSize(11)
                p.setFont(f)
                p.setPen(QColor(t["ash"] if not hub.is_set(self.slot) else color))
                elided = p.fontMetrics().elidedText(text, Qt.ElideRight, avail)
                p.drawText(QRectF(x, 0, avail, self.height()),
                           Qt.AlignVCenter | Qt.AlignLeft, elided)
        p.end()


class HubBar(QFrame):
    """Компактная панель HUB из 5 слотов (в шапке окна).

    opener(kind, target, slot) приложение передаёт сюда: как открывать
    слот (веб — во встроенном браузере, приложение — запуск на ПК).
    """
    def __init__(self, opener=None, notifier=None, parent=None):
        super().__init__(parent)
        self.setObjectName("hubBar")
        self.opener = opener
        self.notifier = notifier
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.slots = []
        for i in range(hub.SLOT_COUNT):
            s = HubSlot(i)
            s.activated.connect(self._activate)
            s.configure_requested.connect(self._slot_menu)
            lay.addWidget(s)
            self.slots.append(s)
        self.gear = QToolButton()
        self.gear.setObjectName("hubGear")
        self.gear.setText("⚙")
        self.gear.setToolTip("Настроить слот HUB")
        self.gear.setFixedSize(26, 26)
        self.gear.clicked.connect(self._gear_menu)
        lay.addWidget(self.gear)
        self.reload()

    def reload(self):
        for i, slot in enumerate(hub.load_slots()):
            self.slots[i].set_slot(slot)

    def set_show_titles(self, on):
        for s in self.slots:
            s.set_show_title(on)

    def _notify(self, text):
        if self.notifier:
            self.notifier(str(text))

    def _activate(self, index):
        slot = self.slots[index].slot
        kind, target = hub.slot_action(slot)
        if not kind:
            self._notify(f"Слот {index + 1} не настроен — ПКМ → «Настроить…»")
            return
        if self.opener:
            self.opener(kind, target, slot)

    # --- меню слота (ПКМ) ---

    def _slot_menu(self, index, global_pos):
        slot = self.slots[index].slot
        m = QMenu(self)
        act_open = m.addAction("Открыть")
        act_open.setEnabled(hub.is_set(slot))
        act_open.triggered.connect(lambda: self._activate(index))
        act_cfg = m.addAction("Настроить…")
        act_cfg.triggered.connect(lambda: self.configure_slot(index))
        if hub.is_set(slot):
            act_clr = m.addAction("Очистить слот")
            act_clr.triggered.connect(lambda: self._clear(index))
        m.exec(global_pos)

    def _gear_menu(self, global_pos=None):
        m = QMenu(self)
        for i in range(hub.SLOT_COUNT):
            slot = self.slots[i].slot
            title = str(slot.get("title") or "") or f"Слот {i + 1} (пуст)"
            m.addAction(f"{i + 1}. {title}",
                        lambda _=False, k=i: self.configure_slot(k))
        m.exec(global_pos or self.gear.mapToGlobal(self.gear.rect().bottomLeft()))

    def configure_slot(self, index):
        dlg = HubEditDialog(self.slots[index].slot, parent=self)
        if dlg.exec():
            saved = hub.save_slot(index, dlg.result())
            self.reload()
            if saved:
                self._notify(f"HUB: слот {index + 1} обновлён")

    def _clear(self, index):
        hub.clear_slot(index)
        self.reload()
        self._notify(f"HUB: слот {index + 1} очищен")


class HubEditDialog(QDialog):
    """Настройка слота: тип (веб-ссылка / локальное приложение), название,
    URL или путь, иконка (встроенная или своя картинка)."""

    def __init__(self, slot, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Настройка слота HUB")
        self._custom_icon = None
        s = hub.normalize_slot(slot, slot.get("index", 0) if isinstance(slot, dict) else 0)
        self._index = int(s.get("index") or 0)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(9)
        root.addWidget(label(f"Слот {self._index + 1}", "gold"))

        # Тип
        row1 = QHBoxLayout()
        row1.addWidget(label("Тип", "muted"))
        self.kind = QComboBox()
        self.kind.addItem("Веб-ссылка", "web")
        self.kind.addItem("Локальное приложение / игра", "app")
        idx = 0 if s["type"] != "app" else 1
        self.kind.setCurrentIndex(idx)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        row1.addWidget(self.kind, 1)
        root.addLayout(row1)

        # Название
        row2 = QHBoxLayout()
        row2.addWidget(label("Название", "muted"))
        self.title = QLineEdit(s["title"])
        self.title.setPlaceholderText("Например: Hollow Wiki")
        row2.addWidget(self.title, 1)
        root.addLayout(row2)

        # URL
        self.url = QLineEdit(s["url"])
        self.url.setPlaceholderText("https://example.com")
        root.addWidget(self.url)

        # Путь к приложению
        path_row = QHBoxLayout()
        self.path = QLineEdit(s["path"])
        self.path.setPlaceholderText("/opt/game/run.sh  (можно с аргументами)")
        path_row.addWidget(self.path, 1)
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self._browse)
        path_row.addWidget(browse)
        self.path_row = path_row
        root.addLayout(path_row)

        # Иконка
        icon_row = QHBoxLayout()
        icon_row.addWidget(label("Иконка", "muted"))
        self.icon = QComboBox()
        for name, title in hub.BUILTIN_ICONS:
            self.icon.addItem(f"{title} · {name}", name)
        cur = str(s.get("icon") or "star")
        self._custom_icon = cur if cur.startswith("file:") else None
        if self._custom_icon:
            self.icon.addItem("Своя картинка", "custom")
            self.icon.setCurrentIndex(self.icon.count() - 1)
        else:
            i = self.icon.findData(cur)
            self.icon.setCurrentIndex(i if i >= 0 else 0)
        self.icon.currentIndexChanged.connect(self._update_preview)
        icon_row.addWidget(self.icon, 1)
        own = QPushButton("Своя…")
        own.clicked.connect(self._own_icon)
        icon_row.addWidget(own)
        self.preview = QLabel()
        self.preview.setFixedSize(30, 30)
        icon_row.addWidget(self.preview)
        root.addLayout(icon_row)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

        self._kind_changed()
        self._update_preview()
        self.resize(430, 300)

    # --- переключение типа ---

    def _kind_changed(self):
        is_web = self.kind.currentData() == "web"
        self.url.setVisible(is_web)
        for i in range(self.path_row.count()):
            w = self.path_row.itemAt(i).widget()
            if w:
                w.setVisible(not is_web)

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Путь к приложению/игре", "/usr/bin",
            "Исполняемые файлы (*);;Все файлы (*)")
        if path:
            self.path.setText(path)

    def _own_icon(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Картинка иконки", hub.hub_icons_dir(),
            "Изображения (*.png *.jpg *.jpeg *.webp *.svg *.ico)")
        if path:
            icon = hub.set_custom_icon(self._index, path)
            if icon:
                self._custom_icon = icon
                if self.icon.findData("custom") < 0:
                    self.icon.addItem("Своя картинка", "custom")
                self.icon.setCurrentIndex(self.icon.findData("custom"))
                self._update_preview()

    def _update_preview(self):
        if self.icon.currentData() == "custom" and self._custom_icon:
            pm = QPixmap(self._custom_icon[5:])
        else:
            pm = QPixmap(hub.builtin_icon_path(str(self.icon.currentData() or "star")))
        if pm.isNull():
            self.preview.clear()
            return
        self.preview.setPixmap(pm.scaled(28, 28, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))

    # --- результат ---

    def result(self):
        kind = str(self.kind.currentData() or "web")
        icon = self._custom_icon if (self.icon.currentData() == "custom"
                                     and self._custom_icon) else str(
            self.icon.currentData() or "star")
        return hub.normalize_slot({
            "type": kind,
            "title": self.title.text().strip(),
            "url": self.url.text().strip() if kind == "web" else "",
            "path": self.path.text().strip() if kind == "app" else "",
            "icon": icon,
            "index": self._index,
        }, self._index)
