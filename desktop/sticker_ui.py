"""Стикеры в UI Nocturne: SVG-иконка, сетка с вкладками паков, модальный выбор.

Разделение паков («Соло (20)» / «Дуэт (12)») живёт здесь и переиспользуется
и поповером чата, и выборщиком записи на стене/аватара.
"""
import os

from PySide6.QtCore import (QEasingCurve, QByteArray, Property, QPointF,
                            QPropertyAnimation, QRectF, Qt, Signal)
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy,
                               QSpacerItem, QVBoxLayout, QWidget)

from core import assets_registry as ar
from core import emoji as emoji_core
from desktop.views import current_theme, label

# Порядок и подписи вкладок поповера/выборщика.
PACK_TABS = [
    ("hollow_smile_solo", "Соло"),
    ("hollow_smile_duo", "Дуэт"),
]

EMOJI_TAB = "emoji"                   # особый «пак»: обычные эмодзи

_ICON_PATH = os.path.join(ar.ui_dir(), "icon_sticker.svg")
_icon_cache = {}


def packs_for_tabs():
    """[(pack_id, имя, кол-во)] только для существующих паков."""
    known = {p["id"]: p for p in ar.load_packs()}
    out = []
    for pid, name in PACK_TABS:
        p = known.get(pid)
        if p:
            out.append((pid, name, p["count"]))
    return out


def svg_icon(path, color, size=22, dpr=1.0):
    """Любая SVG-иконка из assets/ui, перекрашенная в цвет темы (кэш).

    Общий помощник: стикер-иконка чата, иконки HUB-слотов и раздела
    «Друзья» рисуются одинаково.
    """
    key = (str(path), str(color), max(1, int(round(size * dpr))))
    pm = _icon_cache.get(key)
    if pm is not None:
        return pm
    px = key[2]
    rend = None
    try:
        with open(path, "rb") as f:
            data = QByteArray(f.read())
        rend = QSvgRenderer(data)
    except Exception:
        rend = None
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    if rend is not None and rend.isValid():
        rend.render(p)
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(pm.rect(), QColor(color))
    else:
        # запасной вариант — простой кружок, если файла SVG нет
        p.setPen(QPen(QColor(color), max(1, px // 12)))
        p.setBrush(Qt.NoBrush)
        m = max(2, px // 8)
        p.drawRoundedRect(pm.rect().adjusted(m, m, -m, -m), px // 5, px // 5)
    p.end()
    _icon_cache[key] = pm
    return pm


def sticker_icon(color, size=22, dpr=1.0):
    """SVG-иконка стикера, перекрашенная в цвет темы (кэшируется)."""
    return svg_icon(_ICON_PATH, color, size, dpr)


class StickerIcon(QPushButton):
    """Кастомная векторная SVG-иконка стикера для строки ввода чата.

    Цвет берётся из активной темы (тёмной/светлой) и меняется при наведении.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("stickerIcon")
        self.setFixedSize(36, 36)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Стикеры Hollow Smile")
        self._hover = False

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, ev):
        t = current_theme()
        color = t["gold"] if (self._hover or self.isDown()) else t["bone"]
        size = 22
        dpr = self.devicePixelRatioF()
        pm = sticker_icon(color, size, dpr)
        pm.setDevicePixelRatio(dpr)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if self._hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(t["glow"]))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        p.drawPixmap(QPointF((self.width() - size) / 2,
                             (self.height() - size) / 2), pm)
        p.end()


class StickerButton(QWidget):
    """Ячейка сетки: стикер увеличивается при наведении, клик — выбор."""
    chosen = Signal(str, str)          # pack_id, sticker_id

    def __init__(self, pack, sid, title="", cell=84, parent=None):
        super().__init__(parent)
        self.pack = pack
        self.sid = sid
        self.cell = int(cell)
        self.setFixedSize(self.cell, self.cell)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(str(title or sid))
        self._scale = 1.0
        self._anim = None
        self._emoji = pack == EMOJI_TAB     # обычный символ вместо картинки
        self._pm = None
        if not self._emoji:
            path = ar.sticker_path(pack, sid)
            self._pm = QPixmap(path) if path and os.path.isfile(path) else QPixmap()

    def _get_scale(self):
        return self._scale

    def _set_scale(self, v):
        self._scale = float(v)
        self.update()

    # Свойство для плавного увеличения стикера при наведении.
    scale = Property(float, _get_scale, _set_scale)

    def enterEvent(self, ev):
        self._animate(1.16)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._animate(1.0)
        super().leaveEvent(ev)

    def _animate(self, target):
        if self._anim is not None:
            try:
                self._anim.stop()
            except RuntimeError:
                pass
        anim = QPropertyAnimation(self, b"scale", self)
        anim.setDuration(130)
        anim.setStartValue(self._scale)
        anim.setEndValue(float(target))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()
        self._anim = anim

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.chosen.emit(self.pack, self.sid)
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        t = current_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        hovered = self._scale > 1.001
        if hovered:
            p.setPen(QPen(QColor(t["gold"]), 1))
            p.setBrush(QColor(t["glow"]))
            p.drawRoundedRect(r, 10, 10)
        if self._emoji:
            # обычный эмодзи: крупный символ по центру ячейки
            f = p.font()
            f.setPixelSize(max(14, int(self.cell * 0.46 * self._scale)))
            p.setFont(f)
            p.setPen(QColor(t["bone"]))
            p.drawText(r, Qt.AlignCenter, str(self.sid))
        elif not self._pm.isNull():
            base = self.cell * 0.74
            target = base * self._scale
            dpr = self.devicePixelRatioF()
            pm = self._pm.scaled(int(target * dpr), int(target * dpr),
                                 Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            x = (self.cell - target) / 2
            p.drawPixmap(QPointF(x, x), pm)
        p.end()


class StickerGrid(QWidget):
    """Сетка стикеров с вкладками: «Соло (20)» / «Дуэт (12)» / «Эмодзи».

    Стандартные эмодзи (вкладка with_emoji) вставляются как текст —
    сигнал chosen отдаёт pack_id == "emoji" и сам символ.
    """
    chosen = Signal(str, str)          # pack_id, sticker_id ("emoji" → символ)

    def __init__(self, columns=4, cell=84, scroll_height=None,
                 with_packs=True, with_emoji=True, emoji_cell=None,
                 parent=None):
        super().__init__(parent)
        self.columns = int(columns)
        self.cell = int(cell)
        self.emoji_cell = int(emoji_cell or min(self.cell, 46))
        self.pack = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(6)
        self.tab_buttons = {}
        if with_packs:
            for pid, name, count in packs_for_tabs():
                b = QPushButton(f"{name} ({count})")
                b.setObjectName("packTab")
                b.setCheckable(True)
                b.clicked.connect(lambda _=False, p=pid: self.show_pack(p))
                tabs_row.addWidget(b)
                self.tab_buttons[pid] = b
        if with_emoji:
            n = len(emoji_core.all_emojis())
            b = QPushButton(f"Эмодзи ({n})")
            b.setObjectName("packTab")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False: self.show_pack(EMOJI_TAB))
            tabs_row.addWidget(b)
            self.tab_buttons[EMOJI_TAB] = b
        tabs_row.addStretch(1)
        root.addLayout(tabs_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        if scroll_height:
            self.scroll.setFixedHeight(int(scroll_height))
        self.host = QWidget()
        self.grid = QGridLayout(self.host)
        self.grid.setContentsMargins(2, 2, 2, 2)
        self.grid.setSpacing(4)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)

        if self.tab_buttons:
            self.show_pack(next(iter(self.tab_buttons)))

    def show_pack(self, pack_id):
        if pack_id not in self.tab_buttons:
            return
        for pid, b in self.tab_buttons.items():
            b.setChecked(pid == pack_id)
        self.pack = pack_id
        self._rebuild(pack_id)

    def _clear(self):
        while self.grid.count():
            it = self.grid.takeAt(0)      # spacer'ы просто уходят из лейаута
            w = it.widget()
            if w:
                w.deleteLater()

    def _add_spacer(self, row):
        self.grid.addItem(QSpacerItem(0, 0, QSizePolicy.Minimum,
                                      QSizePolicy.Expanding), row, 0,
                          1, self.columns)

    def _rebuild(self, pack_id):
        self._clear()
        if pack_id == EMOJI_TAB:
            self._rebuild_emoji()
            return
        stickers = [s for s in ar.all_stickers() if s["pack"] == pack_id]
        for i, s in enumerate(stickers):
            btn = StickerButton(s["pack"], s["id"], s["title"], cell=self.cell)
            btn.chosen.connect(self.chosen.emit)
            self.grid.addWidget(btn, i // self.columns, i % self.columns)
        rows = (len(stickers) + self.columns - 1) // self.columns
        if rows:
            self._add_spacer(rows)

    def _rebuild_emoji(self):
        """Эмодзи с заголовками простых категорий (эмоции, жесты…)."""
        row = 0
        for name, items in emoji_core.categories():
            head = label(name, "gold")
            self.grid.addWidget(head, row, 0, 1, self.columns)
            row += 1
            for i, ch in enumerate(items):
                btn = StickerButton(EMOJI_TAB, ch, ch, cell=self.emoji_cell)
                btn.chosen.connect(self.chosen.emit)
                self.grid.addWidget(btn, row + i // self.columns,
                                    i % self.columns)
            row += (len(items) + self.columns - 1) // self.columns
        if row:
            self._add_spacer(row)


class StickerPicker(QDialog):
    """Модальный выбор стикера/эмодзи (запись на стене, реакции, аватар).

    Те же вкладки, что и в поповере чата: «Соло», «Дуэт» и «Эмодзи»
    (эмодзи отключается там, где нужен только образ — например, аватар).
    """

    def __init__(self, parent=None, emoji=True):
        super().__init__(parent)
        self.setWindowTitle("Стикеры Hollow Smile")
        self.chosen = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        lay.addWidget(label("Выбор стикера", "gold"))
        self.grid = StickerGrid(columns=4, cell=84, with_emoji=bool(emoji))
        self.grid.chosen.connect(self._pick)
        lay.addWidget(self.grid, 1)
        lay.addWidget(label("Клик — выбрать · Esc — закрыть", "wallHint"))
        self.resize(420, 560)

    def _pick(self, pack, sid):
        self.chosen = {"pack": pack, "id": sid}
        self.accept()

    @staticmethod
    def pick(parent=None, emoji=True):
        dlg = StickerPicker(parent, emoji=emoji)
        if dlg.exec():
            return dlg.chosen
        return None


class EmojiPicker(QDialog):
    """Компактный выборщик только обычных эмодзи (статус профиля)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Эмодзи")
        self.chosen = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        lay.addWidget(label("Эмодзи", "gold"))
        self.grid = StickerGrid(columns=8, cell=42, with_packs=False,
                                with_emoji=True, emoji_cell=42)
        self.grid.chosen.connect(self._pick)
        lay.addWidget(self.grid, 1)
        lay.addWidget(label("Клик — вставить в статус · Esc — закрыть",
                            "wallHint"))
        self.resize(430, 460)

    def _pick(self, pack, sid):
        self.chosen = str(sid)
        self.accept()

    @staticmethod
    def pick(parent=None):
        dlg = EmojiPicker(parent)
        if dlg.exec():
            return dlg.chosen
        return None
