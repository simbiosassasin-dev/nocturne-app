"""Мягкие анимации появления/исчезновения виджетов (150–200 мс).

Единая точка для плавных переходов UI: смена вкладок, новые записи на
стене, отправка сообщений, открытие поповера стикеров. Работает под
Wayland; страницы, содержащие QWebEngineView, анимировать не пытаемся
(безопасно для их рендер-процесса).
"""
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

_DURATION = 170


def _effect_for(widget):
    eff = widget.graphicsEffect()
    if isinstance(eff, QGraphicsOpacityEffect):
        return eff
    eff = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(eff)
    return eff


def _has_webengine(widget):
    cached = getattr(widget, "_fade_webengine", None)
    if cached is not None:
        return cached
    try:
        found = any("WebEngine" in type(ch).__name__
                    for ch in widget.findChildren(QWidget))
    except RuntimeError:
        found = True
    try:
        widget._fade_webengine = found
    except Exception:
        pass
    return found


def _stop_old(widget):
    old = getattr(widget, "_fade_anim", None)
    if old is not None:
        try:
            old.stop()
        except RuntimeError:
            pass


def fade_in(widget, duration=_DURATION):
    """Плавно проявляет виджет из прозрачности (0 → 1)."""
    if widget is None or _has_webengine(widget):
        return None
    _stop_old(widget)
    eff = _effect_for(widget)
    anim = QPropertyAnimation(eff, b"opacity", widget)
    anim.setDuration(int(duration))
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.finished.connect(lambda w=widget, e=eff, a=anim: _finish(w, e, a))
    try:
        widget._fade_anim = anim
    except Exception:
        pass
    # Страховка: stop() не эмитит finished — доводим эффект вручную,
    # если анимацию не заменили новой.
    QTimer.singleShot(int(duration) + 40, widget,
                      lambda w=widget, e=eff, a=anim: _fallback_in(w, e, a))
    anim.start()
    return anim


def _fallback_in(widget, eff, anim):
    try:
        if getattr(widget, "_fade_anim", None) is not anim:
            return                      # уже запущена другая анимация
        eff.setOpacity(1.0)
        _finish(widget, eff, anim)
    except RuntimeError:
        pass


def fade_out(widget, duration=_DURATION, on_done=None):
    """Плавно скрывает виджет (1 → 0) и вызывает on_done (обычно hide)."""
    if widget is None:
        if on_done:
            on_done()
        return None
    if _has_webengine(widget):
        widget.hide()
        if on_done:
            on_done()
        return None
    _stop_old(widget)
    eff = _effect_for(widget)
    anim = QPropertyAnimation(eff, b"opacity", widget)
    anim.setDuration(int(duration))
    anim.setStartValue(eff.opacity())
    anim.setEndValue(0.0)
    anim.setEasingCurve(QEasingCurve.InCubic)

    def _done(w=widget, e=eff, a=anim, cb=on_done):
        try:
            w.hide()
        except RuntimeError:
            pass
        _finish(w, e, a)
        if cb:
            cb()

    anim.finished.connect(_done)
    try:
        widget._fade_anim = anim
    except Exception:
        pass
    # stop() не эмитит finished: если анимацию не заменили новой —
    # доводим скрытие вручную, чтобы виджет не остался полупрозрачным.
    QTimer.singleShot(int(duration) + 40, widget,
                      lambda: _fallback_out(widget, eff, anim, _done))
    anim.start()
    return anim


def _fallback_out(widget, eff, anim, done):
    try:
        if getattr(widget, "_fade_anim", None) is not anim:
            return                      # уже запущена другая анимация
        done()
    except RuntimeError:
        pass


def _finish(widget, eff, anim):
    try:
        if getattr(widget, "_fade_anim", None) is not anim:
            return                      # уже запущена новая анимация
        if widget.graphicsEffect() is eff:
            widget.setGraphicsEffect(None)   # Qt сам удаляет eff
        widget._fade_anim = None
    except RuntimeError:
        pass                            # виджет уже уничтожен
