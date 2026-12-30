"""Аватар-стикер с рамками для профиля и чата.

Один класс на все размеры: от крупного аватара профиля (136 px) до
маленьких кружков в шапке диалога и рядом с сообщениями (30–40 px).
Вся геометрия считается относительно базового размера 136.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF, QPixmap
from PySide6.QtWidgets import QWidget

from core import assets_registry as ar
from desktop.views import current_theme

FRAMES = {
    "blood": "Кровавая луна",
    "gothic": "Готика",
    "neon": "Неон",
    "none": "Без рамки",
}

BASE = 136.0

# Индикаторы статуса друга (зелёный — в сети, золотой — в игре, серый — офлайн)
DOT_COLORS = {
    "online": "#5BD07C",
    "game": "#D4B06A",
    "offline": "#6B6570",
}


class Avatar(QWidget):
    def __init__(self, size=136, parent=None):
        super().__init__(parent)
        self.SIZE = int(size)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.spec = {"kind": "sticker", "pack": "hollow_smile_solo",
                     "id": "19_hollow_smile"}
        self.frame = "blood"
        self._dot = None               # online | game | offline | None
        self._pm_path = None
        self._pm = None

    def set_dot(self, state):
        """Цветной индикатор статуса в правом нижнем углу аватара."""
        self._dot = state if state in DOT_COLORS else None
        self.update()

    def set_spec(self, spec):
        self.spec = dict(spec or {})
        path = self._spec_path()
        if path != self._pm_path:
            self._pm_path = path
            pm = QPixmap(path) if path else QPixmap()
            self._pm = pm if not pm.isNull() else None
        self.update()

    def set_frame(self, frame):
        self.frame = frame if frame in FRAMES else "none"
        self.update()

    def _spec_path(self):
        if self.spec.get("kind") == "image":
            return str(self.spec.get("path") or "") or None
        return ar.sticker_path(str(self.spec.get("pack") or ""),
                               str(self.spec.get("id") or ""))

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        s = self.SIZE / BASE                     # масштаб относительно 136 px
        w = float(self.SIZE)
        inset = 8.0 * s
        img_r = QRectF(inset, inset, w - 2 * inset, w - 2 * inset)
        ring_r = QRectF(4 * s, 4 * s, w - 8 * s, w - 8 * s)
        # картинка со скруглением
        clip = QPainterPath()
        clip.addRoundedRect(img_r, 18 * s, 18 * s)
        p.save()
        p.setClipPath(clip)
        if self._pm is not None:
            scaled = self._pm.scaled(int(img_r.width()), int(img_r.height()),
                                     Qt.KeepAspectRatio, Qt.SmoothTransformation)
            x = img_r.x() + (img_r.width() - scaled.width()) / 2
            y = img_r.y() + (img_r.height() - scaled.height()) / 2
            p.drawPixmap(int(x), int(y), scaled)
        else:
            p.fillPath(clip, QColor("#27181D"))
        p.restore()

        t = current_theme()
        if self.frame == "blood":
            p.setPen(QPen(QColor("#A63A4A"), max(1.0, 4 * s)))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(ring_r, 24 * s, 24 * s)
            # золотой полумесяц на верхней кромке
            cres = QPainterPath()
            cres.addEllipse(QRectF(w / 2 - 9 * s, 4 * s - 9 * s, 18 * s, 18 * s))
            cres.addEllipse(QRectF(w / 2 - 4 * s, 4 * s - 12 * s, 18 * s, 18 * s))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#D4B06A"))
            p.drawPath(cres)
        elif self.frame == "gothic":
            p.setPen(QPen(QColor("#D4B06A"), max(1.0, 2 * s)))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(ring_r, 24 * s, 24 * s)
            p.setPen(QPen(QColor(t["glow"]), max(1.0, 1.5 * s)))
            p.drawRoundedRect(ring_r.adjusted(4 * s, 4 * s, -4 * s, -4 * s),
                              20 * s, 20 * s)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#D4B06A"))
            d = 5 * s
            for cx, cy in ((w / 2, ring_r.top()), (w / 2, ring_r.bottom()),
                           (ring_r.left(), w / 2), (ring_r.right(), w / 2)):
                p.drawPolygon(QPolygonF([QPointF(cx, cy - d), QPointF(cx + d, cy),
                                         QPointF(cx, cy + d), QPointF(cx - d, cy)]))
        elif self.frame == "neon":
            glow_c = QColor("#46E0FF")
            glow_c.setAlpha(70)
            p.setPen(QPen(glow_c, max(1.0, 9 * s)))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(ring_r, 24 * s, 24 * s)
            p.setPen(QPen(QColor("#46E0FF"), max(1.0, 3 * s)))
            p.drawRoundedRect(ring_r, 24 * s, 24 * s)
            p.setPen(QPen(QColor("#FF4DD8"), max(1.0, 3 * s)))
            p.drawArc(ring_r, 35 * 16, 50 * 16)
            p.drawArc(ring_r, 215 * 16, 50 * 16)
        # "none" — без рамки

        # Индикатор статуса: цветной кружок в правом нижнем углу
        if self._dot:
            r_dot = max(3.0, w * 0.11)
            cx, cy = w - r_dot - 1.0 * s, w - r_dot - 1.0 * s
            p.setPen(QPen(QColor(t["ink"]), max(1.0, 2 * s)))
            p.setBrush(QColor(DOT_COLORS[self._dot]))
            p.drawEllipse(QPointF(cx, cy), r_dot, r_dot)
        p.end()
