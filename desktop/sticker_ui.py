"""Стикеры в UI Nocturne: SVG-иконка, сетка с вкладками паков, модальный выбор.

Разделение паков («Соло (20)» / «Дуэт (12)») живёт здесь и переиспользуется
и поповером чата, и выборщиком записи на стене/аватара.
"""
import os

from PySide6.QtCore import (QEasingCurve, QByteArray, Property, QPointF,
                            QPropertyAnimation, QRectF, Qt, Signal)
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QImage,
                           QPainter, QPen, QPixmap)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy,
                               QSpacerItem, QStyle, QStyleOptionButton,
                               QVBoxLayout, QWidget)

from core import assets_registry as ar
from core import emoji as emoji_core
from desktop import themes
from desktop.views import current_theme, label

# Порядок и подписи вкладок поповера/выборщика.
PACK_TABS = [
    ("hollow_smile_solo", "Соло"),
    ("hollow_smile_duo", "Дуэт"),
    ("smile_play", "Smile Play"),
]

EMOJI_TAB = "emoji"                   # особый «пак»: обычные эмодзи

_ICON_PATH = os.path.join(ar.ui_dir(), "icon_sticker.svg")
_icon_cache = {}


def packs_for_tabs():
    """[(pack_id, имя, кол-во)] для вкладок пикера.

    Сначала — явный порядок PACK_TABS с короткими подписями, затем любые
    дополнительные паки из реестра (чтобы новые наборы появлялись сами)."""
    known = {p["id"]: p for p in ar.load_packs()}
    out = []
    seen = set()
    for pid, name in PACK_TABS:
        p = known.get(pid)
        if p:
            out.append((pid, name, p["count"]))
            seen.add(pid)
    for p in ar.load_packs():
        if p["id"] not in seen:
            out.append((p["id"], p["name"], p["count"]))
            seen.add(p["id"])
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


# --- Эмодзи-ячейки (Этап 7: явный стек цветных эмодзи-шрифтов) ---

# Канонический стек из требования + Linux-резервы. QSS понимает список
# семейств через запятую, но шрифт, который числится в системе и содержит
# эмодзи-таблицу, может не отрисовать цветные глифы в конкретной сборке Qt
# (например, COLRv1 Noto в некоторых версиях) — тогда более поздние
# семейства не опрашиваются. Поэтому перед показом определяем реально
# рабочее семейство коротким рендер-тестом (emoji_font_family()).
EMOJI_FONT_STACK = [
    "Noto Color Emoji", "Segoe UI Emoji", "Apple Color Emoji",
    "Twemoji", "Noto Emoji",
]
EMOJI_FONT_CSS = ('"Noto Color Emoji", "Segoe UI Emoji", "Apple Color Emoji", '
                  '"Twemoji", "Noto Emoji", sans-serif')
_emoji_family_cache = None


def _font_renders_emoji(family, ch="😀"):
    """Рендер-тест семейства: рисуем эмодзи и считаем непрозрачные пиксели."""
    try:
        pm = QPixmap(48, 48)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        f = QFont(family)
        f.setPixelSize(34)
        p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(0, 0, 48, 48), Qt.AlignCenter, ch)
        p.end()
        img = pm.toImage()
        ink = 0
        for y in range(0, 48, 2):
            for x in range(0, 48, 2):
                if img.pixelColor(x, y).alpha() > 24:
                    ink += 1
        return ink >= 8
    except Exception:
        return False


def emoji_font_family():
    """Первое семейство из стека, реально рисующее эмодзи (кэш)."""
    global _emoji_family_cache
    if _emoji_family_cache:
        return _emoji_family_cache
    try:
        available = set(QFontDatabase.families())
    except Exception:
        available = set()
    for fam in EMOJI_FONT_STACK:
        if fam in available and _font_renders_emoji(fam):
            _emoji_family_cache = fam
            return fam
    _emoji_family_cache = EMOJI_FONT_STACK[0]
    return _emoji_family_cache


def emoji_grid_qss():
    """Стиль ячеек эмодзи: прозрачный фон, нет обводки до наведения.

    Шрифт ставится рабочим семейством первым, дальше — полный стек
    требования (для переноса настроек на Windows/macOS)."""
    fam = emoji_font_family()
    return f"""
    QPushButton#emojiCell {{
        font-family: "{fam}", {EMOJI_FONT_CSS};
        font-size: 20px;
        background: transparent;
        border: 1px solid transparent;
        border-radius: 9px;
        padding: 0;
        margin: 0;
    }}
    QPushButton#emojiCell:hover {{
        background: rgba(212, 176, 106, 0.16);
        border: 1px solid rgba(212, 176, 106, 0.45);
    }}
    QPushButton#emojiCell:pressed {{
        background: rgba(166, 58, 74, 0.32);
    }}
    """


# --- Этап 9: готическая стилизация эмодзи в тёмной теме ---
# В светлой теме эмодзи рисуются стандартным цветным шрифтом (яркий
# Twemoji/Noto/Segoe). В тёмной — глиф рендерится в QImage и проходит
# мягкую постобработку: насыщенность ~70% от исходной + лёгкий холодный
# лунно-стальной оттенок, сохраняющий читаемость каждого смайлика.

DARK_EMOJI_SATURATION = 0.70
# Холодный готический оттенок (лунный свет / сталь собора).
DARK_EMOJI_TINT = (150, 164, 193)
DARK_EMOJI_TINT_STRENGTH = 0.12
_EMOJI_GLYPH_CACHE = {}
_EMOJI_DARK_PM_CACHE = {}


def emoji_glyph_image(ch, size=96):
    """Рендер цветного глифа эмодзи в прозрачный QImage (кэш по символу)."""
    size = int(size)
    key = (str(ch), size, emoji_font_family())
    cached = _EMOJI_GLYPH_CACHE.get(key)
    if cached is not None:
        return cached
    img = QImage(size, size, QImage.Format_RGBA8888)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    f = QFont(emoji_font_family())
    f.setPixelSize(int(size * 0.80))
    p.setFont(f)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, str(ch))
    p.end()
    _EMOJI_GLYPH_CACHE[key] = img
    return img


def stylize_emoji_image(img, saturation=DARK_EMOJI_SATURATION,
                        tint=DARK_EMOJI_TINT,
                        tint_strength=DARK_EMOJI_TINT_STRENGTH):
    """Приглушает насыщенность и добавляет холодный готический оттенок.

    Работает напрямую с байтами QImage (без numpy). Альфа-канал и контуры
    глифа не трогаются — читаемость сохраняется. Возвращает НОВЫЙ QImage.
    """
    if not isinstance(img, QImage) or img.isNull():
        return QImage()
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    src = bytes(img.constBits())
    data = bytearray(src)
    tr, tg, tb = (int(c) for c in tint)
    sat = max(0.0, min(1.0, float(saturation)))
    k = max(0.0, min(0.6, float(tint_strength)))
    for y in range(h):
        row = y * bpl
        for x in range(w):
            i = row + x * 4
            a = data[i + 3]
            if a == 0:
                continue
            r = data[i]
            g = data[i + 1]
            b = data[i + 2]
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            sr = lum + sat * (r - lum)
            sg = lum + sat * (g - lum)
            sb = lum + sat * (b - lum)
            # лёгкий холодный сдвиг каналов (меньше красного, больше синего)
            sr *= 0.93
            sg *= 0.99
            sb *= 1.08
            # готический лунно-стальной оттенок
            sr = sr * (1.0 - k) + tr * k
            sg = sg * (1.0 - k) + tg * k
            sb = sb * (1.0 - k) + tb * k
            data[i] = 0 if sr < 0 else (255 if sr > 255 else int(sr))
            data[i + 1] = 0 if sg < 0 else (255 if sg > 255 else int(sg))
            data[i + 2] = 0 if sb < 0 else (255 if sb > 255 else int(sb))
    out = QImage(bytes(data), w, h, bpl, QImage.Format_RGBA8888)
    return out.copy()  # отвязываем от временного bytes-буфера


def image_mean_saturation(img):
    """Средняя насыщенность непрозрачных пикселей (0..1) — для тестов."""
    if not isinstance(img, QImage) or img.isNull():
        return 0.0
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    data = bytes(img.constBits())
    total = 0.0
    n = 0
    for y in range(0, h, 2):
        row = y * bpl
        for x in range(0, w, 2):
            i = row + x * 4
            if data[i + 3] < 24:
                continue
            r, g, b = data[i] / 255.0, data[i + 1] / 255.0, data[i + 2] / 255.0
            mx, mn = max(r, g, b), min(r, g, b)
            total += 0.0 if mx <= 1e-6 else (mx - mn) / mx
            n += 1
    return total / n if n else 0.0


def dark_emoji_pixmap(ch, size=64):
    """Кэшированная стилизованная иконка эмодзи для тёмной темы."""
    size = int(size)
    key = (str(ch), size)
    pm = _EMOJI_DARK_PM_CACHE.get(key)
    if pm is not None and not pm.isNull():
        return pm
    styled = stylize_emoji_image(emoji_glyph_image(ch, 96))
    pm = QPixmap.fromImage(styled).scaled(
        size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    _EMOJI_DARK_PM_CACHE[key] = pm
    return pm


class EmojiCellButton(QPushButton):
    """Ячейка эмодзи: настоящий текст с цветным эмодзи-шрифтом.

    В отличие от кастомно рисуемого StickerButton, здесь используется
    QPushButton + QSS со стеком шрифтов — это гарантирует цветные эмодзи
    на Windows (Segoe UI Emoji), macOS (Apple Color Emoji) и Linux
    (Noto/Twemoji)."""
    chosen = Signal(str, str)          # pack_id == "emoji", sid == символ

    def __init__(self, ch, cell=46, parent=None):
        super().__init__(str(ch), parent)
        self._ch = str(ch)
        self.pack = EMOJI_TAB              # совместимость с API StickerButton
        self.sid = self._ch
        self.setObjectName("emojiCell")
        self.setFixedSize(int(cell), int(cell))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(self._ch)
        self.setFocusPolicy(Qt.NoFocus)
        self.clicked.connect(lambda _checked=False:
                             self.chosen.emit(EMOJI_TAB, self._ch))

    def _dark_mode(self):
        try:
            return themes.active_mode() == themes.DARK_MODE
        except Exception:
            return True

    def paintEvent(self, ev):
        if not self._dark_mode():
            # Светлая тема: стандартный яркий цветной глиф шрифта (Twemoji и т.п.).
            return super().paintEvent(ev)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        # Штатная панель кнопки (фон/ховер/нажатие из QSS), но без текста:
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        opt.icon = QIcon()
        self.style().drawControl(QStyle.CE_PushButton, opt, p, self)
        pm = dark_emoji_pixmap(self._ch, 72)
        g = max(18, min(self.width(), self.height()) - 12)
        target = QRectF((self.width() - g) / 2.0, (self.height() - g) / 2.0, g, g)
        p.drawPixmap(target, pm, QRectF(0, 0, pm.width(), pm.height()))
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
        # Этап 7: стек цветных эмодзи-шрифтов и прозрачные ячейки
        self.setStyleSheet(emoji_grid_qss())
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
                btn = EmojiCellButton(ch, cell=self.emoji_cell)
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
