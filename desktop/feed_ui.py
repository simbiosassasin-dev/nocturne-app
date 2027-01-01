"""Этап 8: вкладка «Лента» на ПК — «Лента круга» и «Истории на 24 часа».

Нативный Qt-интерфейс поверх общего модуля core/feed.py:
- Полоса историй сверху: кнопка «+ История», кружки авторов с подсветкой
  непросмотренных (золотое кольцо), счётчиком активных историй.
- Просмотрщик историй (StoryViewerDialog): сжатое фото, текст, стикер Hollow
  Smile, метаданные трека «Слушает сейчас: …» (без аудиофайла), прогресс-бар и
  таймер автоперехода, реакции и поле ответа автору.
- Конструктор истории (StoryComposerDialog): картинка, короткий текст, стикер,
  текущий трек; показывает остаток лимита 3 истории на 24 часа.
- Лента ниже: быстрый композер поста (фото / стикер / трек / ритуал) и единый
  поток карточек со стен, из групп и статусов музыкального ритуала с реакциями
  и комментариями. Адаптив под wide / compact / narrow (core/layout.py).
"""
import os
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from core import assets_registry as ar, feed, layout as layout_mod, store
from desktop.contacts import friend_avatar, friend_display, friend_note
from desktop.sticker_ui import StickerPicker
from desktop.views import BasePage, card, current_theme, fmt_date, label

STORY_DUR_MS = feed.STORY_VIEW_MS
DEFAULT_STICKER_ID = ("hollow_smile_solo", "19_hollow_smile")


def _sticker_pixmap(sticker, size=96):
    if not sticker:
        return QPixmap()
    path = ar.sticker_path(str(sticker.get("pack") or ""), str(sticker.get("id") or ""))
    if path and os.path.isfile(path):
        pm = QPixmap(path)
        if not pm.isNull():
            return pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return QPixmap()


def _avatar_pixmap(aid, size=64):
    if aid == "me":
        spec, _frame = friend_avatar("me")
        path = None
        if spec.get("kind") == "image":
            path = spec.get("path")
        elif spec.get("pack"):
            path = ar.sticker_path(spec.get("pack"), spec.get("id"))
    else:
        spec, _frame = friend_avatar(aid)
        path = spec.get("path") if spec.get("kind") == "image" else ar.sticker_path(
            spec.get("pack", "hollow_smile_solo"), spec.get("id", DEFAULT_STICKER_ID[1]))
    if path and os.path.isfile(path):
        pm = QPixmap(path)
        if not pm.isNull():
            return pm
    path = ar.sticker_path(*DEFAULT_STICKER_ID)
    return QPixmap(path) if path and os.path.isfile(path) else QPixmap()


def _cover_pixmap(author_id, cover, size=64):
    img = str((cover or {}).get("image") or "")
    if img and os.path.isfile(img):
        pm = QPixmap(img)
        if not pm.isNull():
            return pm
    st_pm = _sticker_pixmap((cover or {}).get("sticker"), size)
    if not st_pm.isNull():
        return st_pm
    return _avatar_pixmap(author_id, size)


def _short_left(ts, now=None):
    now = int(time.time() if now is None else now)
    left = max(0, int(ts) - now)
    h, rem = divmod(left, 3600)
    m = rem // 60
    if h >= 1:
        return f"осталось {h} ч {m} мин"
    return f"осталось {m} мин"


# ---------------------------------------------------------------------------
# Кружок истории в полосе сверху
# ---------------------------------------------------------------------------

class StoryRingButton(QPushButton):
    """Круглая кнопка истории с кольцом непросмотренных (рисуется вручную)."""

    def __init__(self, author_id="", author="", cover=None, unviewed=False,
                 is_add=False, parent=None):
        super().__init__(parent)
        self.author_id = str(author_id or "")
        self.author = str(author or "")
        self.cover = dict(cover or {}) if cover else None
        self.unviewed = bool(unviewed)
        self.is_add = bool(is_add)
        self.diam = 62
        self.cell_w = 84
        self.setText("+ История" if self.is_add else self.author)
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("storyAddRing" if self.is_add else "storyRing")
        self.setToolTip(self.text())
        self.set_metrics(self.diam, self.cell_w)
        self._pm = None
        self._pm_key = None

    def set_metrics(self, diam, cell_w):
        self.diam = int(diam)
        self.cell_w = int(cell_w)
        self.setFixedSize(self.cell_w, self.diam + 30)
        self._pm_key = None
        self.update()

    def _cover_pm(self):
        key = (self.author_id, self.diam,
               (self.cover or {}).get("image") if self.cover else None)
        if self._pm_key != key or self._pm is None:
            self._pm = _cover_pixmap(self.author_id, self.cover, self.diam)
            self._pm_key = key
        return self._pm

    def paintEvent(self, _ev):
        t = current_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        cx = w / 2.0
        cy = self.diam / 2.0 + 4.0
        r_out = self.diam / 2.0 + 2.0
        r_in = self.diam / 2.0 - 2.5

        # фон кольца
        ring_color = (QColor(t["gold"]) if self.unviewed
                      else QColor(t["blood"]) if self.is_add
                      else QColor(t["ash"]))
        p.setPen(Qt.NoPen)
        p.setBrush(ring_color)
        p.drawEllipse(QPointF(cx, cy), r_out, r_out)
        p.setBrush(QColor(t["panel"]))
        p.drawEllipse(QPointF(cx, cy), r_out - 2.5, r_out - 2.5)

        # содержимое круга
        clip = QPainterPath()
        clip.addEllipse(QPointF(cx, cy), r_in, r_in)
        p.save()
        p.setClipPath(clip)
        p.setBrush(QColor(t["panel2"]))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(cx - r_in, cy - r_in, r_in * 2, r_in * 2))
        if self.is_add:
            p.setPen(QPen(QColor(t["gold"]), 3))
            p.drawLine(QPointF(cx - 10, cy), QPointF(cx + 10, cy))
            p.drawLine(QPointF(cx, cy - 10), QPointF(cx, cy + 10))
        else:
            pm = self._cover_pm()
            if pm is not None and not pm.isNull():
                side = min(pm.width(), pm.height())
                sx = (pm.width() - side) / 2.0
                sy = (pm.height() - side) / 2.0
                p.drawPixmap(QRectF(cx - r_in, cy - r_in, r_in * 2, r_in * 2),
                             pm, QRectF(sx, sy, side, side))
        p.restore()

        # подпись автора
        f = QFont(self.font())
        f.setPixelSize(10)
        f.setBold(bool(self.unviewed))
        p.setFont(f)
        p.setPen(QColor(t["gold"] if self.is_add else (t["bone"] if self.unviewed else t["ash"])))
        caption = "История" if self.is_add else self.author
        elided = p.fontMetrics().elidedText(caption, Qt.ElideRight, int(w - 4))
        p.drawText(QRectF(0, self.diam + 8, w, 20), Qt.AlignHCenter | Qt.AlignVCenter, elided)
        p.end()


# ---------------------------------------------------------------------------
# Просмотрщик историй (таймер, прогресс-бар, реакция и ответ)
# ---------------------------------------------------------------------------

class StoryViewerDialog(QFrame):
    """Оверлей просмотра историй поверх страницы «Лента» (таймер, прогресс, реакции).

    Не является отдельным системным окном — живёт дочерним виджетом внутри
    окна Nocturne, не перехватывает глобальные события приложения и не мешает
    другим страницам. Сохраняет интерфейс диалога (close(), exec-совместимый
    атрибут accepted не нужен, есть closed_by_end)."""

    def __init__(self, parent=None, author_id="", index=0, on_change=None):
        super().__init__(parent)
        self.setObjectName("storyOverlay")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFrameShape(QFrame.NoFrame)
        self.author_id = str(author_id or "")
        self.index = int(index)
        self.stories = []
        self.current_story = None
        self.story_id = ""
        self.elapsed_ms = 0
        self.duration_ms = STORY_DUR_MS
        self.closed_by_end = False
        self.last_reaction = ""
        self._on_change = on_change

        t = current_theme()
        self.window_title = "Истории · Лента круга"
        self.setStyleSheet(
            f"QFrame#storyOverlay {{ background-color: {t['ink']};"
            f" border: 1px solid {t['glow']}; border-radius: 12px; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.addStretch(1)
        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.panel = card("postCard")
        self.panel.setMaximumWidth(520)
        center_row.addWidget(self.panel, 1)
        center_row.addStretch(1)
        outer.addLayout(center_row)
        outer.addStretch(1)

        root = QVBoxLayout(self.panel)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # Прогресс-бар таймера истории
        self.progress = QProgressBar()
        self.progress.setObjectName("storyProgress")
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setStyleSheet(
            f"QProgressBar {{ background: {t['panel2']}; border: 1px solid {t['glow']};"
            f" border-radius: 3px; }} QProgressBar::chunk {{ background: {t['gold']};"
            f" border-radius: 3px; }}")
        root.addWidget(self.progress)

        head = QHBoxLayout()
        self.author_lbl = label("", "gold")
        self.author_lbl.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.ttl_lbl = label("", "wallHint")
        self.counter_lbl = label("", "muted")
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("icon")
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.author_lbl)
        head.addStretch(1)
        head.addWidget(self.ttl_lbl)
        head.addWidget(self.counter_lbl)
        head.addWidget(self.btn_close)
        root.addLayout(head)

        # Сцена (картинка + текст/стикер/трек)
        self.stage = card()
        st_l = QVBoxLayout(self.stage)
        st_l.setContentsMargins(14, 14, 14, 14)
        st_l.setSpacing(8)
        self.image_lbl = QLabel()
        self.image_lbl.setObjectName("storyImage")
        self.image_lbl.setAlignment(Qt.AlignCenter)
        self.image_lbl.setMinimumHeight(220)
        self.image_lbl.setWordWrap(True)
        st_l.addWidget(self.image_lbl, 1)

        # Задача 4: видео-история (QMediaPlayer + QVideoWidget, тот же stage).
        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumHeight(220)
        self.video_widget.hide()
        st_l.addWidget(self.video_widget, 1)
        self.audio_output = QAudioOutput()
        self.audio_output.setMuted(True)   # автоплей без звука; пользователь включает
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setVideoOutput(self.video_widget)
        self.player.positionChanged.connect(self._on_video_position)
        self.player.mediaStatusChanged.connect(self._on_video_status)
        self._video_duration = 0
        self._is_video = False
        self.btn_video_mute = QPushButton("🔇")
        self.btn_video_mute.setObjectName("chip")
        self.btn_video_mute.setToolTip("Включить/выключить звук видео")
        self.btn_video_mute.setFixedWidth(44)
        self.btn_video_mute.clicked.connect(self._toggle_video_mute)
        self.btn_video_mute.hide()
        head.insertWidget(head.indexOf(self.btn_close), self.btn_video_mute)

        self.sticker_lbl = QLabel()
        self.sticker_lbl.setAlignment(Qt.AlignCenter)
        st_l.addWidget(self.sticker_lbl)
        self.text_lbl = label("", None, True)
        self.text_lbl.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.text_lbl.setStyleSheet("font-size: 15px;")
        st_l.addWidget(self.text_lbl)
        self.track_lbl = label("", "gold", True)
        self.track_lbl.setAlignment(Qt.AlignCenter)
        st_l.addWidget(self.track_lbl)
        self.social_lbl = label("", "wallHint", True)
        self.social_lbl.setAlignment(Qt.AlignCenter)
        st_l.addWidget(self.social_lbl)
        root.addWidget(self.stage, 1)

        # Реакции
        self.reaction_buttons = {}
        rrow = QHBoxLayout()
        rrow.setSpacing(6)
        for emo in feed.REACTION_EMOJIS:
            b = QPushButton(emo)
            b.setObjectName("chip")
            b.setToolTip(f"Реакция {emo}")
            b.setFixedHeight(34)
            b.clicked.connect(lambda _=False, e=emo: self.react(e))
            self.reaction_buttons[emo] = b
            rrow.addWidget(b)
        self.reaction_status_lbl = label("", "muted")
        rrow.addWidget(self.reaction_status_lbl, 1)
        root.addLayout(rrow)

        # Ответ автору
        arow = QHBoxLayout()
        self.reply_input = QLineEdit()
        self.reply_input.setPlaceholderText("Ответить автору истории…")
        self.reply_input.returnPressed.connect(lambda: self.send_reply())
        self.btn_reply = QPushButton("Ответить")
        self.btn_reply.setObjectName("primary")
        self.btn_reply.clicked.connect(lambda _=False: self.send_reply())
        arow.addWidget(self.reply_input, 1)
        arow.addWidget(self.btn_reply)
        root.addLayout(arow)

        nav = QHBoxLayout()
        self.btn_prev = QPushButton("‹ Предыдущая")
        self.btn_next = QPushButton("Следующая ›")
        self.btn_prev.clicked.connect(self.prev_story)
        self.btn_next.clicked.connect(self.next_story)
        nav.addWidget(self.btn_prev)
        nav.addStretch(1)
        nav.addWidget(self.btn_next)
        root.addLayout(nav)

        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)

        self.reload_stories(keep_index=True)
        self.load_index(self.index)
        if parent is not None:
            self.setGeometry(parent.rect())
            parent.installEventFilter(self)
        self.show()
        self.raise_()
        self.start_timer()

    def eventFilter(self, obj, ev):
        if obj is self.parent() and ev.type() == QEvent.Resize:
            self.setGeometry(self.parent().rect())
            self._refresh_image_pixmap()
        return super().eventFilter(obj, ev)

    def reload_stories(self, keep_index=True):
        old_id = self.story_id
        self.stories = feed.active_stories(self.author_id)
        if keep_index and old_id:
            for i, s in enumerate(self.stories):
                if str(s.get("id")) == old_id:
                    self.index = i
                    break

    def current_index_safe(self):
        if not self.stories:
            return 0
        return max(0, min(int(self.index), len(self.stories) - 1))

    def load_index(self, index):
        if not self.stories:
            self.current_story = None
            self.story_id = ""
            self.author_lbl.setText("Нет активных историй")
            self.image_lbl.setText("")
            self.text_lbl.setText("Все истории уже истекли (24 часа).")
            self.track_lbl.setText("")
            self.sticker_lbl.clear()
            self.btn_prev.setEnabled(False)
            self.btn_next.setEnabled(False)
            self.timer.stop()
            return False
        self.index = max(0, min(int(index), len(self.stories) - 1))
        s = self.stories[self.index]
        self.current_story = dict(s)
        self.story_id = str(s.get("id"))
        feed.mark_story_viewed(self.story_id)
        feed.touch_media(s.get("image"))

        self.author_lbl.setText(str(s.get("author") or self.author_id))
        self.ttl_lbl.setText(_short_left(s.get("expires") or feed.story_expires_at(s)))
        self.counter_lbl.setText(f"{self.index + 1} / {len(self.stories)}")
        self.text_lbl.setText(str(s.get("text") or ""))
        self.track_lbl.setText(str(s.get("track_label") or ""))

        pm_path = str(s.get("image") or "")
        is_video = s.get("media_type") == "video" or feed.is_video_path(pm_path)
        self._is_video = bool(is_video and pm_path and os.path.isfile(pm_path))
        # Сначала останавливаем предыдущее видео.
        try:
            self.player.stop()
        except Exception:
            pass
        if self._is_video:
            self.image_lbl.clear()
            self.image_lbl.hide()
            self.video_widget.show()
            self.btn_video_mute.show()
            self._video_duration = int(s.get("duration_ms") or 0)
            self.player.setSource(QUrl.fromLocalFile(pm_path))
            self.player.play()
        else:
            self.video_widget.hide()
            self.btn_video_mute.hide()
            self.image_lbl.show()
            self._image_pm = QPixmap(pm_path) if pm_path and os.path.isfile(pm_path) else QPixmap()
            self._refresh_image_pixmap()

        st_pm = _sticker_pixmap(s.get("sticker"), 96)
        if not st_pm.isNull():
            self.sticker_lbl.setPixmap(st_pm)
            self.sticker_lbl.setVisible(True)
        else:
            self.sticker_lbl.clear()
            self.sticker_lbl.setVisible(False)

        self._refresh_social_labels()
        self.btn_prev.setEnabled(self.index > 0)
        self.btn_next.setEnabled(self.index < len(self.stories) - 1)

        self.elapsed_ms = 0
        self.progress.setValue(0)
        if self._on_change:
            try:
                self._on_change()
            except Exception:
                pass
        return True

    def _refresh_social_labels(self):
        s = self.current_story or {}
        # обновим свежие счётчики из хранилища
        for cur in feed.active_stories(self.author_id):
            if str(cur.get("id")) == self.story_id:
                s["reactions"] = cur.get("reactions") or {}
                s["replies"] = cur.get("replies") or []
                self.current_story = s
                break
        r = s.get("reactions") or {}
        parts = [f"{k} {v}" for k, v in sorted(r.items()) if v]
        reps = s.get("replies") or []
        txt = ""
        if parts:
            txt += "Реакции: " + "  ".join(parts)
        if reps:
            if txt:
                txt += "\n"
            txt += f"Ответов: {len(reps)} (последний: {reps[-1].get('text', '')})"
        self.social_lbl.setText(txt)

    def _refresh_image_pixmap(self):
        pm = getattr(self, "_image_pm", None)
        if pm is not None and not pm.isNull():
            w = max(80, self.image_lbl.width() - 8)
            h = max(80, self.image_lbl.height() - 8)
            self.image_lbl.setPixmap(pm.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        elif self.current_story is not None:
            self.image_lbl.setText("✦  История без фото  ✦")

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._refresh_image_pixmap()

    def start_timer(self):
        self.elapsed_ms = 0 if self.progress.value() >= 1000 else self.elapsed_ms
        if self.current_story is not None:
            self.timer.start()

    def stop_timer(self):
        self.timer.stop()

    def is_running(self):
        return self.timer.isActive()

    def _on_video_position(self, pos_ms):
        if not getattr(self, "_is_video", False):
            return
        dur = int(self.player.duration() or self._video_duration or 0)
        if dur > 0:
            self.progress.setValue(int(max(0, min(dur, pos_ms)) / dur * 1000))

    def _on_video_status(self, status):
        if not getattr(self, "_is_video", False):
            return
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if not self.next_story():
                self.closed_by_end = True
                self.close()

    def _toggle_video_mute(self):
        muted = not self.audio_output.isMuted()
        self.audio_output.setMuted(muted)
        self.btn_video_mute.setText("🔇" if muted else "🔊")

    def _tick(self):
        if self.current_story is None:
            self.timer.stop()
            return
        if getattr(self, "_is_video", False):
            # Прогресс и автопереход видео ведутся сигналами QMediaPlayer.
            return
        self.elapsed_ms += self.timer.interval()
        frac = min(1.0, self.elapsed_ms / float(max(1, self.duration_ms)))
        self.progress.setValue(int(frac * 1000))
        if self.elapsed_ms >= self.duration_ms:
            if not self.next_story():
                self.closed_by_end = True
                self.close()

    def next_story(self):
        if not self.stories:
            return False
        if self.index + 1 < len(self.stories):
            return self.load_index(self.index + 1)
        return False

    def prev_story(self):
        if self.index > 0:
            return self.load_index(self.index - 1)
        self.load_index(0)
        return False

    def react(self, emoji):
        if not self.story_id:
            return None
        r = feed.react_to_story(self.story_id, emoji)
        self.last_reaction = str(emoji)
        self.reaction_status_lbl.setText(f"Отправлено {emoji}")
        self._refresh_social_labels()
        if self._on_change:
            try:
                self._on_change()
            except Exception:
                pass
        return r

    def send_reply(self, text=None):
        txt = str(self.reply_input.text() if text is None else text or "").strip()
        if not txt or not self.story_id:
            return None
        rep = feed.reply_to_story(self.story_id, txt)
        if rep is not None:
            self.reply_input.clear()
            self.reaction_status_lbl.setText("Ответ отправлен ✓")
            self._refresh_social_labels()
        return rep

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Right:
            self.next_story()
            return
        if ev.key() == Qt.Key_Left:
            self.prev_story()
            return
        if ev.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(ev)

    def _stop_video(self):
        try:
            self.player.stop()
            self.player.setSource(QUrl())
        except Exception:
            pass

    def closeEvent(self, ev):
        self.stop_timer()
        self._stop_video()
        super().closeEvent(ev)

    def close(self):
        self.stop_timer()
        self._stop_video()
        return super().close()

    def setModal(self, _modal):
        return None


# ---------------------------------------------------------------------------
# Конструктор новой истории
# ---------------------------------------------------------------------------

class StoryComposerDialog(QDialog):
    """Создание истории: фото, текст, стикер Hollow Smile и метаданные трека."""

    def __init__(self, parent=None, on_published=None):
        super().__init__(parent)
        self.setObjectName("storyComposer")
        self.setWindowTitle("+ История на 24 часа")
        self.setModal(False)
        self.setMinimumWidth(400)
        self.resize(460, 540)
        self.image_path = ""
        self.sticker = None
        self.on_published = on_published
        self.created_story = None

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(label("Новая история на 24 часа", "gold"))
        self.info_lbl = label("", "muted", True)
        lay.addWidget(self.info_lbl)

        self.preview_lbl = QLabel("Предпросмотр фото / стикера")
        self.preview_lbl.setAlignment(Qt.AlignCenter)
        self.preview_lbl.setFixedHeight(180)
        self.preview_lbl.setStyleSheet(
            f"background: {current_theme()['panel']}; border: 1px solid {current_theme()['glow']};"
            " border-radius: 10px;")
        lay.addWidget(self.preview_lbl)

        irow = QHBoxLayout()
        self.image_input = QLineEdit()
        self.image_input.setPlaceholderText("Путь к картинке (сжмётся до 1080 px и < 500 КБ)")
        self.image_input.textChanged.connect(self._on_image_text)
        self.btn_pick_image = QPushButton("Фото…")
        self.btn_pick_image.clicked.connect(self.pick_image)
        irow.addWidget(self.image_input, 1)
        irow.addWidget(self.btn_pick_image)
        lay.addLayout(irow)

        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText("Короткая подпись (до 220 символов)")
        self.text_input.setMaxLength(feed.STORY_MAX_TEXT)
        lay.addWidget(self.text_input)

        srow = QHBoxLayout()
        self.btn_sticker_hs = QPushButton("Стикер Hollow Smile")
        self.btn_sticker_hs.setObjectName("chip")
        self.btn_sticker_hs.clicked.connect(lambda _=False: self.set_sticker({
            "pack": feed.DEFAULT_STORY_STICKER["pack"],
            "id": feed.DEFAULT_STORY_STICKER["id"]}))
        self.btn_sticker = QPushButton("Выбрать стикер…")
        self.btn_sticker.setObjectName("chip")
        self.btn_sticker.clicked.connect(self.pick_sticker)
        self.btn_clear_sticker = QPushButton("Без стикера")
        self.btn_clear_sticker.setObjectName("chip")
        self.btn_clear_sticker.clicked.connect(lambda _=False: self.set_sticker(None))
        srow.addWidget(self.btn_sticker_hs)
        srow.addWidget(self.btn_sticker)
        srow.addWidget(self.btn_clear_sticker)
        lay.addLayout(srow)

        self.track_check = QCheckBox("Добавить «Слушает сейчас: исполнитель — трек» (только текст, без аудио)")
        self.track_check.setChecked(True)
        lay.addWidget(self.track_check)

        self.status_lbl = label("", "wallHint", True)
        lay.addWidget(self.status_lbl)
        lay.addStretch(1)

        brow = QHBoxLayout()
        self.btn_publish = QPushButton("Опубликовать историю")
        self.btn_publish.setObjectName("primary")
        self.btn_publish.clicked.connect(lambda _=False: self.publish())
        self.btn_cancel = QPushButton("Отмена")
        self.btn_cancel.clicked.connect(self.close)
        brow.addWidget(self.btn_cancel)
        brow.addStretch(1)
        brow.addWidget(self.btn_publish)
        lay.addLayout(brow)

        self.refresh_info()

    def refresh_info(self):
        left = max(0, feed.STORY_MAX_PER_USER - feed.stories_count(feed.MY_AUTHOR_ID))
        self.info_lbl.setText(
            f"Сейчас активно {feed.stories_count()} из {feed.STORY_MAX_PER_USER} историй · "
            f"можно добавить ещё {left}. Живёт 24 часа, картинка ≤ 1080 px и < 500 КБ.")

    def _on_image_text(self, txt):
        self.image_path = str(txt or "").strip()
        self._update_preview()

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Фото или видео для истории", "",
            "Медиа (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.mp4 *.mov *.webm *.mkv);;"
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;"
            "Видео (*.mp4 *.mov *.webm *.mkv);;Все файлы (*)")
        if path:
            self.set_image(path)

    def set_image(self, path):
        self.image_path = str(path or "")
        self.image_input.blockSignals(True)
        self.image_input.setText(self.image_path)
        self.image_input.blockSignals(False)
        self._update_preview()

    def set_sticker(self, sticker):
        self.sticker = dict(sticker) if sticker else None
        self._update_preview()

    def pick_sticker(self):
        chosen = StickerPicker.pick(self)
        if chosen:
            self.set_sticker(chosen)

    def _update_preview(self):
        pm = QPixmap()
        is_video = feed.is_video_path(self.image_path)
        if self.image_path and os.path.isfile(self.image_path) and not is_video:
            raw = QPixmap(self.image_path)
            if not raw.isNull():
                pm = raw.scaled(320, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        st_pm = _sticker_pixmap(self.sticker, 110)
        if pm.isNull() and not st_pm.isNull() and not is_video:
            pm = st_pm
        if not pm.isNull():
            self.preview_lbl.setPixmap(pm)
        else:
            self.preview_lbl.setPixmap(QPixmap())
            if is_video:
                self.preview_lbl.setText("🎬 Видео выбрано — будет опубликовано как видео-история")
            else:
                self.preview_lbl.setText("Фото/видео не выбрано — можно текст со стикером")

    def publish(self, image_path=None, text=None, sticker="keep", track="keep"):
        img = self.image_path if image_path is None else image_path
        txt = self.text_input.text() if text is None else text
        st = self.sticker if sticker == "keep" else sticker
        if track == "keep":
            tr = feed.current_track() if self.track_check.isChecked() else None
        else:
            tr = track
        media_type = "video" if (img and feed.is_video_path(img)) else None
        try:
            s = feed.create_story(
                image_path=img or None, text=txt or "", sticker=st,
                track=tr, include_track=bool(tr and track == "keep"),
                media_type=media_type)
        except (ValueError, OSError) as exc:
            self.status_lbl.setText(str(exc)[:160])
            return None
        self.created_story = s
        self.status_lbl.setText("История опубликована на 24 часа ✓")
        if self.on_published:
            try:
                self.on_published(s)
            except Exception:
                pass
        self.close()
        return s


# ---------------------------------------------------------------------------
# Карточка поста в «Ленте круга»
# ---------------------------------------------------------------------------

class FeedPostCard(QFrame):
    """Карточка поста ленты (стена, группа, ритуал, пост друга) с соц. кнопками."""

    def __init__(self, item, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.item = item
        self.item_key = str(item.get("key") or "")
        self.item_id = str(item.get("id") or "")
        self.origin = str(item.get("origin") or "wall")
        self.author_id = str(item.get("author_id") or "me")
        self.setObjectName("postCard")
        self.reaction_buttons = {}
        self.comment_rows_lay = None

        vl = QVBoxLayout(self)
        vl.setContentsMargins(14, 12, 14, 12)
        vl.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        av = QLabel()
        av_pm = _avatar_pixmap(self.author_id, 32)
        if not av_pm.isNull():
            av.setPixmap(av_pm.scaled(28, 28, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        av.setFixedSize(28, 28)
        head.addWidget(av)
        name_col = QVBoxLayout()
        name_col.setSpacing(1)
        self.author_lbl = label(str(item.get("author") or "Друг"), "title")
        self.origin_lbl = label(self._origin_text(item), "wallHint")
        name_col.addWidget(self.author_lbl)
        name_col.addWidget(self.origin_lbl)
        head.addLayout(name_col)
        head.addStretch(1)
        head.addWidget(label(fmt_date(item.get("ts")), "wallHint"))
        vl.addLayout(head)

        if item.get("kind") == "ritual":
            self.ritual_lbl = label("☽ Музыкальный ритуал", "gold")
            vl.addWidget(self.ritual_lbl)

        if item.get("text"):
            self.text_lbl = label(str(item["text"]), None, True)
            vl.addWidget(self.text_lbl)

        if item.get("sticker"):
            st_pm = _sticker_pixmap(item["sticker"], 128)
            if not st_pm.isNull():
                sl = QLabel()
                sl.setPixmap(st_pm)
                vl.addWidget(sl)

        img = str(item.get("image") or "")
        if img and os.path.isfile(img):
            if os.path.dirname(img) == feed.paths.FEED_CACHE:
                feed.touch_media(img)
            pm = QPixmap(img)
            if not pm.isNull():
                self.image_lbl = QLabel()
                self.image_lbl.setObjectName("postImage")
                scaled = pm.scaledToWidth(min(680, max(260, pm.width())), Qt.SmoothTransformation)
                if scaled.height() > 520:
                    scaled = pm.scaledToHeight(520, Qt.SmoothTransformation)
                self.image_lbl.setPixmap(scaled)
                vl.addWidget(self.image_lbl)

        if item.get("track_label"):
            self.track_lbl = label("♫ " + str(item["track_label"]), "gold", True)
            self.track_lbl.setToolTip("Метаданные трека (без аудиофайла в истории/ленте)")
            vl.addWidget(self.track_lbl)

        # Реакции (быстрые + существующие чипы)
        rrow = QHBoxLayout()
        rrow.setSpacing(6)
        reacted = set(item.get("reacted") or [])
        reactions = dict(item.get("reactions") or {})
        for emo in feed.REACTION_EMOJIS[:4]:
            cnt = int(reactions.get(emo) or 0)
            txt = f"{emo} {cnt}" if cnt else emo
            b = QPushButton(txt)
            b.setObjectName("chip")
            if emo in reacted:
                b.setStyleSheet(f"border: 1px solid {current_theme()['gold']}; color: {current_theme()['gold']};")
            b.clicked.connect(lambda _=False, e=emo: self.toggle_reaction(e))
            self.reaction_buttons[emo] = b
            rrow.addWidget(b)
        self.btn_react = QPushButton("＋")
        self.btn_react.setObjectName("chip")
        self.btn_react.setToolTip("Реакция")
        self.btn_react.clicked.connect(self.pick_more_reaction)
        self.reaction_buttons["more"] = self.btn_react
        rrow.addWidget(self.btn_react)
        rrow.addStretch(1)
        self.comments_count_lbl = label("", "wallHint")
        rrow.addWidget(self.comments_count_lbl)
        vl.addLayout(rrow)

        # Комментарии
        self.comments_box = QWidget()
        self.comment_rows_lay = QVBoxLayout(self.comments_box)
        self.comment_rows_lay.setContentsMargins(4, 0, 0, 0)
        self.comment_rows_lay.setSpacing(3)
        vl.addWidget(self.comments_box)
        self._render_comments()

        crow = QHBoxLayout()
        self.comment_input = QLineEdit()
        self.comment_input.setPlaceholderText("Написать комментарий…")
        self.comment_input.returnPressed.connect(self.submit_comment)
        self.btn_comment = QPushButton("Отправить")
        self.btn_comment.setObjectName("chip")
        self.btn_comment.clicked.connect(lambda _=False: self.submit_comment())
        crow.addWidget(self.comment_input, 1)
        crow.addWidget(self.btn_comment)
        vl.addLayout(crow)

    def _origin_text(self, item):
        ol = str(item.get("origin_label") or "")
        return ol if ol else "Лента круга"

    def _render_comments(self):
        while self.comment_rows_lay.count():
            it = self.comment_rows_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        comments = self.item.get("comments") or []
        for c in comments[-30:]:
            txt = f"{c.get('author') or 'Друг'}: {c.get('text') or ''}"
            lbl = label(txt, "wallHint", True)
            lbl.setStyleSheet("font-size: 12px;")
            self.comment_rows_lay.addWidget(lbl)
        self.comments_count_lbl.setText(f"💬 {len(comments)}" if comments else "Комментарии")

    def toggle_reaction(self, emoji):
        r = feed.toggle_reaction(self.item_key, emoji)
        # перечитаем карточку из общего потока (учитывает overlay для стен/групп)
        for it in feed.circle_feed():
            if it["key"] == self.item_key:
                self.item = it
                break
        else:
            self.item = dict(self.item)
            self.item["reactions"] = r
        # обновляем кнопки реакций на месте без перерисовки всей ленты
        reacted = set(self.item.get("reacted") or [])
        reactions = dict(self.item.get("reactions") or {})
        t = current_theme()
        for emo in feed.REACTION_EMOJIS[:4]:
            b = self.reaction_buttons.get(emo)
            if b is not None:
                cnt = int(reactions.get(emo) or 0)
                b.setText(f"{emo} {cnt}" if cnt else emo)
                b.setStyleSheet(f"border: 1px solid {t['gold']}; color: {t['gold']};"
                                if emo in reacted else "")
        return r

    def pick_more_reaction(self):
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        for emo in ("🖤", "✨", "🌙", "☠", "🕯", "🎧"):
            m.addAction(emo, lambda e=emo: self.toggle_reaction(e))
        m.exec(self.btn_react.mapToGlobal(self.btn_react.rect().bottomLeft()))

    def submit_comment(self, text=None):
        txt = str(self.comment_input.text() if text is None else text or "").strip()
        if not txt:
            return None
        c = feed.add_comment(self.item_key, txt)
        if c is not None:
            self.item.setdefault("comments", []).append(c)
            self.comment_input.clear()
            self._render_comments()
        return c


# ---------------------------------------------------------------------------
# Страница «Лента»
# ---------------------------------------------------------------------------

class FeedPage(BasePage):
    title = "Лента"

    def __init__(self, sig, parent=None):
        super().__init__(sig, parent)
        self.setObjectName("feedPage")
        self._bp_mode = "wide"
        self._last_feed_keys = []
        self.story_rings = []
        self.post_cards = []
        self.viewer = None
        self.story_composer = None

        try:
            feed.startup_cleanup()
        except Exception:
            pass

        self.header("Лента круга", "Истории 24 часа · посты друзей, групп и ритуала")

        # Полоса историй: [кружки ...] + кнопка «+ История»
        strip_wrap = QHBoxLayout()
        strip_wrap.setSpacing(8)
        self.stories_scroll = QScrollArea()
        self.stories_scroll.setObjectName("storiesScroll")
        self.stories_scroll.setWidgetResizable(True)
        self.stories_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.stories_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stories_scroll.setFrameShape(QFrame.NoFrame)
        self.stories_scroll.setStyleSheet("QScrollArea#storiesScroll { background: transparent; }")
        self.stories_host = QWidget()
        self.stories_host.setStyleSheet("background: transparent;")
        self.stories_lay = QHBoxLayout(self.stories_host)
        self.stories_lay.setContentsMargins(2, 2, 2, 2)
        self.stories_lay.setSpacing(6)
        self.stories_lay.addStretch(1)
        self.stories_scroll.setWidget(self.stories_host)
        self.stories_scroll.setFixedHeight(102)
        strip_wrap.addWidget(self.stories_scroll, 1)

        self.btn_add_story = QPushButton("+ История")
        self.btn_add_story.setObjectName("primary")
        self.btn_add_story.setMinimumHeight(40)
        self.btn_add_story.setToolTip("Опубликовать историю на 24 часа (до 3 одновременно)")
        self.btn_add_story.clicked.connect(lambda _=False: self.open_story_composer())
        strip_wrap.addWidget(self.btn_add_story, 0, Qt.AlignVCenter)
        self.layout_.addLayout(strip_wrap)

        # Тело: центральная колонка (композер + лента) | боковая панель
        self.body_widget = QWidget()
        self.body_lay = QHBoxLayout(self.body_widget)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        self.body_lay.setSpacing(14)
        self.layout_.addWidget(self.body_widget, 1)

        self.center_col = QWidget()
        self.main_lay = QVBoxLayout(self.center_col)
        self.main_lay.setContentsMargins(0, 0, 0, 0)
        self.main_lay.setSpacing(10)
        self.body_lay.addWidget(self.center_col, 1)

        # Композер поста
        self.composer_card = card()
        cl = QVBoxLayout(self.composer_card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)
        self.composer_input = QLineEdit()
        self.composer_input.setPlaceholderText("Что звучит в твоём круге? Пост для друзей, групп и ритуала…")
        self.composer_input.returnPressed.connect(lambda: self.publish_post())
        cl.addWidget(self.composer_input)
        self.att_lbl = label("", "wallHint")
        self.att_lbl.setVisible(False)
        cl.addWidget(self.att_lbl)

        self._post_image = ""
        self._post_sticker = None
        self._post_track = None
        crow = QHBoxLayout()
        self.btn_composer_image = QPushButton("🖼 Фото")
        self.btn_composer_image.setObjectName("chip")
        self.btn_composer_image.clicked.connect(lambda _=False: self.pick_post_image())
        self.btn_composer_sticker = QPushButton("✦ Стикер")
        self.btn_composer_sticker.setObjectName("chip")
        self.btn_composer_sticker.clicked.connect(lambda _=False: self.pick_post_sticker())
        self.btn_composer_track = QPushButton("♫ Сейчас играет")
        self.btn_composer_track.setObjectName("chip")
        self.btn_composer_track.clicked.connect(lambda _=False: self.attach_current_track())
        self.btn_clear_att = QPushButton("✕")
        self.btn_clear_att.setObjectName("chip")
        self.btn_clear_att.setToolTip("Убрать вложение")
        self.btn_clear_att.setVisible(False)
        self.btn_clear_att.clicked.connect(self.clear_attachments)
        self.btn_ritual = QPushButton("☽ Статус ритуала")
        self.btn_ritual.setObjectName("chip")
        self.btn_ritual.setToolTip("Опубликовать статус музыкального ритуала в ленту")
        self.btn_ritual.clicked.connect(lambda _=False: self.publish_ritual())
        self.btn_composer_publish = QPushButton("Опубликовать")
        self.btn_composer_publish.setObjectName("primary")
        self.btn_composer_publish.clicked.connect(lambda _=False: self.publish_post())
        for b in (self.btn_composer_image, self.btn_composer_sticker, self.btn_composer_track,
                  self.btn_clear_att, self.btn_ritual):
            crow.addWidget(b)
        crow.addStretch(1)
        crow.addWidget(self.btn_composer_publish)
        cl.addLayout(crow)
        self.main_lay.addWidget(self.composer_card)

        # Лента карточек
        self.feed_scroll = QScrollArea()
        self.feed_scroll.setObjectName("feedScroll")
        self.feed_scroll.setWidgetResizable(True)
        self.feed_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.feed_scroll.setFrameShape(QFrame.NoFrame)
        self.feed_scroll.setStyleSheet("QScrollArea#feedScroll { background: transparent; }")
        self.feed_host = QWidget()
        self.feed_host.setStyleSheet("background: transparent;")
        self.feed = QVBoxLayout(self.feed_host)
        self.feed.setContentsMargins(0, 0, 4, 0)
        self.feed.setSpacing(10)
        self.feed_scroll.setWidget(self.feed_host)
        self.main_lay.addWidget(self.feed_scroll, 1)

        # Боковая панель (переносится/перестраивается по брейкпоинтам)
        self.side_panel = QWidget()
        self.side_grid = QGridLayout(self.side_panel)
        self.side_grid.setContentsMargins(0, 0, 0, 0)
        self.side_grid.setSpacing(10)

        # 1) Круг друзей / подтверждение контактов
        self.friends_card = card()
        fl = QVBoxLayout(self.friends_card)
        fl.setContentsMargins(12, 10, 12, 10)
        fl.setSpacing(6)
        fl.addWidget(label("Круг друзей", "gold"))
        fl.addWidget(label("Только подтверждённые друзья обмениваются историями и постами по P2P.",
                           "wallHint", True))
        self.friends_list_lay = QVBoxLayout()
        self.friends_list_lay.setSpacing(4)
        fl.addLayout(self.friends_list_lay)
        self.friend_confirm_buttons = {}
        fadd = QHBoxLayout()
        self.friend_name_input = QLineEdit()
        self.friend_name_input.setPlaceholderText("Имя нового друга")
        self.btn_add_friend = QPushButton("＋ Друг")
        self.btn_add_friend.setObjectName("chip")
        self.btn_add_friend.clicked.connect(lambda _=False: self.add_friend_from_input())
        fadd.addWidget(self.friend_name_input, 1)
        fadd.addWidget(self.btn_add_friend)
        fl.addLayout(fadd)

        # 2) Музыкальный ритуал
        self.ritual_card = card()
        rl = QVBoxLayout(self.ritual_card)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(6)
        rl.addWidget(label("Музыкальный ритуал", "gold"))
        self.ritual_lbl = label("", "wallHint", True)
        rl.addWidget(self.ritual_lbl)
        self.btn_ritual_story = QPushButton("История с этим треком")
        self.btn_ritual_story.setObjectName("chip")
        self.btn_ritual_story.clicked.connect(lambda _=False: self.story_with_ritual())
        rl.addWidget(self.btn_ritual_story)

        # 3) Лимиты и кэш
        self.rules_card = card()
        rul = QVBoxLayout(self.rules_card)
        rul.setContentsMargins(12, 10, 12, 10)
        rul.setSpacing(4)
        rul.addWidget(label("Правила круга", "gold"))
        rul.addWidget(label("• До 3 историй · живут 24 часа\n"
                            "• Фото истории ≤1080 px и <500 КБ\n"
                            "• Фото поста ≤1.2 МБ\n"
                            "• Только метаданные трека", "wallHint", True))
        self.cache_lbl = label("", "wallHint", True)
        rul.addWidget(self.cache_lbl)

        self.adapt_to_width(self.width() or 1280)
        self.reload()

        # Фоновая проверка истёкших историй и обновление полосы по таймеру
        self.gc_timer = QTimer(self)
        self.gc_timer.setInterval(30_000)
        self.gc_timer.timeout.connect(self._periodic_gc)
        self.gc_timer.start()

    # --- компоновка по брейкпоинтам core/layout.py ---

    def adapt_to_width(self, w):
        mode = layout_mod.desktop_mode(w)
        self._bp_mode = mode
        diam, cell_w = {"wide": (62, 84), "compact": (56, 78), "narrow": (50, 70)}[mode]

        # Переносим side_panel либо в правую колонку (wide), либо под композер (compact/narrow)
        if mode == "wide":
            if self.side_panel.parentWidget() is not self.body_widget or self.body_lay.indexOf(self.side_panel) < 0:
                self.side_panel.setParent(self.body_widget)
                self.body_lay.addWidget(self.side_panel)
            self.side_panel.setFixedWidth(layout_mod.desktop_column_width("wide"))
            self.center_col.setMaximumWidth(16777215)
            self.center_col.setMinimumWidth(0)
            self.side_grid.removeWidget(self.friends_card)
            self.side_grid.removeWidget(self.ritual_card)
            self.side_grid.removeWidget(self.rules_card)
            self.side_grid.addWidget(self.friends_card, 0, 0)
            self.side_grid.addWidget(self.ritual_card, 1, 0)
            self.side_grid.addWidget(self.rules_card, 2, 0)
            self.rules_card.setVisible(True)
        else:
            if self.side_panel.parentWidget() is not self.center_col:
                self.side_panel.setParent(self.center_col)
                self.main_lay.insertWidget(1, self.side_panel)
            self.side_panel.setMinimumWidth(0)
            max_w = 740 if mode == "compact" else 16777215
            self.center_col.setMaximumWidth(16777215)
            self.side_panel.setMaximumWidth(max_w)
            self.side_grid.removeWidget(self.friends_card)
            self.side_grid.removeWidget(self.ritual_card)
            self.side_grid.removeWidget(self.rules_card)
            if mode == "compact":
                self.side_grid.addWidget(self.friends_card, 0, 0)
                self.side_grid.addWidget(self.ritual_card, 0, 1)
                self.side_grid.addWidget(self.rules_card, 1, 0, 1, 2)
                self.rules_card.setVisible(True)
                self.center_col.setMaximumWidth(900)
            else:
                self.side_grid.addWidget(self.friends_card, 0, 0)
                self.side_grid.addWidget(self.ritual_card, 1, 0)
                self.side_grid.addWidget(self.rules_card, 2, 0)
                self.rules_card.setVisible(False)
        self.side_panel.setVisible(True)

        # Короткие подписи кнопок в narrow
        narrow = mode == "narrow"
        self.btn_composer_image.setText("Фото" if narrow else "🖼 Фото")
        self.btn_composer_sticker.setText("Стикер" if narrow else "✦ Стикер")
        self.btn_composer_track.setText("Трек" if narrow else "♫ Сейчас играет")
        self.btn_ritual.setText("Ритуал" if narrow else "☽ Статус ритуала")

        for ring in self.story_rings:
            ring.set_metrics(diam, cell_w)
        self.stories_scroll.setFixedHeight(diam + 42)

    def refresh_theme(self):
        self.reload_stories()
        self.render_feed()

    def reload(self):
        self.reload_stories()
        self.render_feed()
        self._refresh_side_info()

    def _periodic_gc(self):
        try:
            stats = feed.cleanup()
            self.reload_stories()
            self._refresh_side_info()
            keys = [it["key"] for it in feed.circle_feed()]
            if keys != self._last_feed_keys or stats.get("stories_removed"):
                self.render_feed()
        except Exception:
            pass

    def _refresh_side_info(self):
        info = feed.current_ritual()
        self.ritual_lbl.setText(info["text"])
        sz_mb = feed.cache_size_bytes() / (1024 * 1024)
        lim_mb = feed.FEED_CACHE_MAX_BYTES / (1024 * 1024)
        self.cache_lbl.setText(f"Кэш медиа друзей: {sz_mb:.1f} / {lim_mb:.0f} МБ (LRU)")

        # Важно: строки — это виджеты-контейнеры (а не голые QHBoxLayout),
        # чтобы при перестройке takeAt().widget() находил и удалял их целиком
        # вместе с дочерними label/кнопками (иначе старые строки накладываются).
        while self.friends_list_lay.count():
            it = self.friends_list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.friend_confirm_buttons = {}
        pr = store.load_profile()
        for f in store.load_friends(pr):
            fid = f["id"]
            row_w = QWidget()
            row = QHBoxLayout(row_w)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            mark = "✓ " if f.get("confirmed") else "○ "
            nm = label(mark + str(f.get("name") or fid), None, False)
            nm.setMinimumWidth(0)
            nm.setToolTip("Подтверждённый друг" if f.get("confirmed") else "Не подтверждён — P2P закрыт")
            confirmed = bool(f.get("confirmed"))
            btn = QPushButton("Убрать" if confirmed else "Подтвердить")
            btn.setObjectName("chip")
            btn.setFixedHeight(28)
            btn.setToolTip("Убрать из круга (закрыть P2P-обмен)" if confirmed
                           else "Подтвердить друга и открыть P2P-обмен")
            btn.clicked.connect(lambda _=False, fid=fid, c=confirmed:
                                self.toggle_friend_confirmed(fid, not c))
            row.addWidget(nm, 1)
            row.addWidget(btn, 0)
            self.friends_list_lay.addWidget(row_w)
            self.friend_confirm_buttons[fid] = btn

    def toggle_friend_confirmed(self, fid, confirmed):
        store.set_friend_confirmed(fid, confirmed)
        self._refresh_side_info()
        self.sig.notify.emit("Друг подтверждён" if confirmed else "Доступ друга к P2P-ленте закрыт")

    def add_friend_from_input(self, name=None):
        nm = str(self.friend_name_input.text() if name is None else name or "").strip()
        if not nm:
            return None
        import uuid as _uuid
        fid = "friend_" + _uuid.uuid4().hex[:8]
        f = store.upsert_friend(fid, name=nm, confirmed=True,
                                note="Друг круга · подтверждён локально")
        self.friend_name_input.clear()
        self._refresh_side_info()
        self.sig.notify.emit(f"{f['name']} добавлен в подтверждённые друзья")
        return f

    # --- Истории ---

    def reload_stories(self):
        while self.stories_lay.count():
            it = self.stories_lay.takeAt(0)
            w = it.widget()
            if w is not None and w is not self.stories_host:
                w.deleteLater()
        self.story_rings = []
        diam, cell_w = {"wide": (62, 84), "compact": (56, 78), "narrow": (50, 70)}.get(self._bp_mode, (62, 84))

        add_ring = StoryRingButton(is_add=True)
        add_ring.set_metrics(diam, cell_w)
        add_ring.clicked.connect(lambda _=False: self.open_story_composer())
        self.stories_lay.addWidget(add_ring)
        self.story_rings.append(add_ring)
        self.add_story_ring = add_ring

        for g in feed.stories_by_author():
            ring = StoryRingButton(
                author_id=g["author_id"], author=g["author"],
                cover=g.get("cover"), unviewed=g["unviewed"], is_add=False)
            ring.set_metrics(diam, cell_w)
            ring.clicked.connect(lambda _=False, aid=g["author_id"]: self.open_story_viewer(aid))
            self.stories_lay.addWidget(ring)
            self.story_rings.append(ring)
        self.stories_lay.addStretch(1)
        self.stories_host.update()

    def open_story_composer(self):
        dlg = StoryComposerDialog(self, on_published=self._on_story_published)
        self.story_composer = dlg
        dlg.show()
        return dlg

    def _on_story_published(self, story):
        self.reload_stories()
        self.sig.notify.emit("История опубликована — исчезнет через 24 часа")

    def publish_story(self, text="", image_path=None, sticker=None, track=None, include_track=True):
        try:
            s = feed.create_story(image_path=image_path, text=text, sticker=sticker,
                                  track=track, include_track=include_track)
        except ValueError as exc:
            self.sig.notify.emit(str(exc))
            return None
        self.reload_stories()
        self.sig.notify.emit("История опубликована на 24 часа")
        return s

    def story_with_ritual(self):
        info = feed.current_ritual()
        return self.publish_story(
            text=info["status"], sticker={"pack": feed.DEFAULT_STORY_STICKER["pack"],
                                         "id": feed.DEFAULT_STORY_STICKER["id"]},
            track=info.get("track"), include_track=True)

    def open_story_viewer(self, author_id, index=0):
        if self.viewer is not None:
            try:
                self.viewer.close()
            except Exception:
                pass
        dlg = StoryViewerDialog(self, author_id=author_id, index=index,
                                on_change=self._on_viewer_change)
        self.viewer = dlg
        dlg.show()
        return dlg

    def _on_viewer_change(self):
        # обновим подсветку непросмотренных на полосе, не закрывая просмотрщик
        unviewed_by_author = {g["author_id"]: g["unviewed"] for g in feed.stories_by_author()}
        for ring in self.story_rings:
            if not ring.is_add and ring.author_id in unviewed_by_author:
                nu = unviewed_by_author[ring.author_id]
                if nu != ring.unviewed:
                    ring.unviewed = nu
                    ring.update()

    def close_viewer(self):
        if self.viewer is not None:
            self.viewer.close()
            self.viewer = None

    # --- Посты и лента ---

    def pick_post_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Картинка в пост", "",
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;Все файлы (*)")
        if path:
            self._post_image = path
            self._update_att_label()

    def pick_post_sticker(self):
        chosen = StickerPicker.pick(self)
        if chosen:
            self._post_sticker = chosen
            self._update_att_label()

    def attach_current_track(self):
        tr = feed.current_track()
        if not tr:
            self.sig.notify.emit("Сейчас плеер ничего не играет — метаданные трека недоступны")
            return
        self._post_track = tr
        self._update_att_label()

    def clear_attachments(self):
        self._post_image = ""
        self._post_sticker = None
        self._post_track = None
        self._update_att_label()

    def _update_att_label(self):
        parts = []
        if self._post_image:
            parts.append("Фото: " + os.path.basename(self._post_image))
        if self._post_sticker:
            parts.append("Стикер Hollow Smile")
        if self._post_track:
            parts.append(self._post_track.get("label") or "Трек")
        self.att_lbl.setText("Прикреплено: " + " · ".join(parts) if parts else "")
        self.att_lbl.setVisible(bool(parts))
        self.btn_clear_att.setVisible(bool(parts))

    def publish_post(self, text=None):
        txt = self.composer_input.text() if text is None else str(text or "")
        try:
            p = feed.publish_post(
                text=txt, image_path=self._post_image or None,
                sticker=self._post_sticker, track=self._post_track,
                include_track=False)
        except ValueError as exc:
            self.sig.notify.emit(str(exc))
            return None
        self.composer_input.clear()
        self.clear_attachments()
        self.render_feed()
        self.sig.notify.emit("Запись опубликована в Ленте круга")
        return p

    def publish_ritual(self):
        p = feed.publish_ritual_status()
        self.render_feed()
        self._refresh_side_info()
        self.sig.notify.emit("Статус ритуала опубликован в ленте")
        return p

    def render_feed(self):
        drafts = {pc.item_key: pc.comment_input.text() for pc in self.post_cards
                  if pc.comment_input.text().strip()}
        while self.feed.count():
            it = self.feed.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        items = feed.circle_feed()
        self._last_feed_keys = [it["key"] for it in items]
        self.post_cards = []
        if not items:
            empty = card()
            el = QVBoxLayout(empty)
            el.addWidget(label("Лента круга пока тиха…", "gold"))
            el.addWidget(label("Опубликуй пост выше, добавь друзей в круг или дождись их записей "
                               "с синхронизации — сюда попадают посты стен, групп и статусы ритуала.",
                               "wallHint", True))
            self.feed.addWidget(empty)
            self.feed.addStretch(1)
            return
        for it in items:
            pc = FeedPostCard(it, self)
            if it["key"] in drafts:
                pc.comment_input.setText(drafts[it["key"]])
            self.feed.addWidget(pc)
            self.post_cards.append(pc)
        self.feed.addStretch(1)
