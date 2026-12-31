"""Этап 11: лёгкий сезонный оверлей для десктопа.

Поверх окна рисует:
* Новый год — плавный снегопад;
* Хэллоуин — парящие оранжево-фиолетовые искры и медленные тени.

Виджет полностью прозрачен для мыши (``WA_TransparentForMouseEvents``),
не заливает фон и использует короткий таймер (~15 fps) с небольшим числом
частиц, чтобы не грузить CPU и не перехватывать клики.
"""
import math
import random
import time

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from core import seasons

_SNOW_COUNT = 42
_SPARK_COUNT = 34
_WISP_COUNT = 6
_TICK_MS = 66


class SeasonOverlay(QWidget):
    """Прозрачный слой частиц поверх всего окна."""

    def __init__(self, parent=None, season_id="new_year"):
        super().__init__(parent)
        self.season_id = str(season_id or "new_year")
        self.meta = seasons.SEASONS.get(self.season_id) or {}
        # Ключевое: оверлей никогда не перехватывает клики/фокус.
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setObjectName("seasonOverlay")
        # Локальный стиль важнее глобального QSS QWidget { background: ... }.
        self.setStyleSheet("QWidget#seasonOverlay { background: transparent; }")
        self._particles = []
        self._wisps = []
        self._last = time.time()
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self._tick)
        self.set_season(self.season_id)

    # --- жизненный цикл -------------------------------------------------

    def set_season(self, season_id):
        self.season_id = str(season_id or "new_year")
        self.meta = seasons.SEASONS.get(self.season_id) or {}
        self._seed()
        self.update()

    def start(self):
        if not self._timer.isActive():
            self._last = time.time()
            self._timer.start()

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()

    def is_animating(self):
        return self._timer.isActive()

    # --- частицы --------------------------------------------------------

    def _seed(self):
        w = max(200, int(self.width() or 1280))
        h = max(200, int(self.height() or 800))
        rnd = random.Random(20261231 if self.season_id == "new_year" else 1031)
        self._particles = []
        if self.meta.get("effect") == "snow":
            for _ in range(_SNOW_COUNT):
                self._particles.append({
                    "x": rnd.uniform(0, w), "y": rnd.uniform(0, h),
                    "r": rnd.uniform(1.2, 3.1),
                    "vy": rnd.uniform(14.0, 34.0),     # px/сек
                    "drift": rnd.uniform(6.0, 20.0),
                    "phase": rnd.uniform(0, math.tau),
                    "a": rnd.uniform(0.45, 0.95),
                })
        else:
            for _ in range(_SPARK_COUNT):
                self._particles.append({
                    "x": rnd.uniform(0, w), "y": rnd.uniform(0, h),
                    "r": rnd.uniform(1.4, 3.0),
                    "vy": rnd.uniform(-26.0, -8.0),    # искры поднимаются
                    "drift": rnd.uniform(8.0, 26.0),
                    "phase": rnd.uniform(0, math.tau),
                    "a": rnd.uniform(0.5, 0.95),
                    "glint": rnd.random() < 0.35,
                    "purple": rnd.random() < 0.4,
                })
            self._wisps = [{
                "x": rnd.uniform(0, w), "y": rnd.uniform(h * 0.3, h),
                "r": rnd.uniform(60, 130),
                "vy": rnd.uniform(-7.0, -3.0),
                "phase": rnd.uniform(0, math.tau),
                "a": rnd.uniform(0.05, 0.11),
            } for _ in range(_WISP_COUNT)]

    def _tick(self):
        now = time.time()
        dt = min(0.08, max(0.001, now - self._last))
        self._last = now
        w = max(1, self.width())
        h = max(1, self.height())
        for p in self._particles:
            p["phase"] += dt * 1.4
            p["y"] += p["vy"] * dt
            p["x"] += math.sin(p["phase"]) * p["drift"] * dt
            if self.meta.get("effect") == "snow":
                if p["y"] > h + 6:
                    p["y"] = -6
                    p["x"] = random.uniform(0, w)
            else:
                if p["y"] < -10:
                    p["y"] = h + 8
                    p["x"] = random.uniform(0, w)
            if p["x"] < -8:
                p["x"] = w + 6
            elif p["x"] > w + 8:
                p["x"] = -6
        for wp in getattr(self, "_wisps", []):
            wp["phase"] += dt * 0.5
            wp["y"] += wp["vy"] * dt
            wp["x"] += math.sin(wp["phase"]) * 6.0 * dt
            if wp["y"] < -wp["r"]:
                wp["y"] = h + wp["r"]
        self.update()

    # --- отрисовка ------------------------------------------------------

    def paintEvent(self, _ev):
        if not self.meta:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            if self.meta.get("effect") == "snow":
                c1 = QColor(self.meta.get("particle", "#F2F7FF"))
                c2 = QColor(self.meta.get("particle2", "#BFD6F2"))
                for i, s in enumerate(self._particles):
                    col = c1 if i % 3 else c2
                    col.setAlphaF(max(0.0, min(1.0, s["a"])))
                    p.setPen(Qt.NoPen)
                    p.setBrush(col)
                    p.drawEllipse(QPointF(s["x"], s["y"]), s["r"], s["r"])
            else:
                # медленные тени/дымка
                for wp in self._wisps:
                    col = QColor("#5B2E78")
                    col.setAlphaF(wp["a"])
                    p.setPen(Qt.NoPen)
                    p.setBrush(col)
                    p.drawEllipse(QPointF(wp["x"], wp["y"]), wp["r"], wp["r"] * 0.7)
                orange = QColor(self.meta.get("particle", "#F0913F"))
                purple = QColor(self.meta.get("particle2", "#9A63C9"))
                for s in self._particles:
                    col = purple if s.get("purple") else orange
                    col.setAlphaF(max(0.0, min(1.0, s["a"])))
                    p.setPen(Qt.NoPen)
                    p.setBrush(col)
                    r = s["r"]
                    p.drawEllipse(QPointF(s["x"], s["y"]), r, r)
                    if s.get("glint"):
                        # четырёхлучевая искра
                        pen = QColor(col)
                        pen.setAlphaF(min(1.0, s["a"] + 0.15))
                        p.setPen(QPen(pen, 1.2))
                        L = r * 3.2
                        p.drawLine(QPointF(s["x"] - L, s["y"]), QPointF(s["x"] + L, s["y"]))
                        p.drawLine(QPointF(s["x"], s["y"] - L), QPointF(s["x"], s["y"] + L))
        finally:
            p.end()
