"""Вкладка «Профиль»: VK-подобная обложка, аватар-стикер, рамки, стена
с записями и реакциями-стикерами, колонка «Друзья».

Чат живёт отдельно в desktop/chat_ui.py, аватар — в desktop/avatar_ui.py,
выбор стикеров — в desktop/sticker_ui.py. Всё состояние локально
в ~/.local/share/nocturne/profile.json.
"""
import json
import os
import time
import uuid

from PySide6.QtCore import (QEasingCurve, QParallelAnimationGroup,
                            QPropertyAnimation, Qt, QPointF, QRectF, QSize,
                            QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QIcon, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFrame,
                               QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QScrollArea, QSlider, QTextEdit,
                               QVBoxLayout, QWidget)

from core import assets_registry as ar
from core import badges as badges_mod
from core import friends as friends_mod
from core import layout as bp
from core import player, store, sync as sync_mod
from desktop import anim
from desktop.avatar_ui import Avatar, FRAMES
from desktop.contacts import FRIENDS, friend_avatar, friend_display, friend_note
from desktop.sticker_ui import EmojiPicker, StickerPicker, svg_icon
from desktop.views import BasePage, card, current_theme, fmt_date, label

FRIENDS_ICON = os.path.join(ar.ui_dir(), "icon_friends.svg")

# --- Константы ---

COVER_GRADIENTS = {
    "blood": ("Кровавый закат", ("#3A0F16", "#7A1F2E", "#16090C")),
    "gold": ("Золотой ритуал", ("#2A1E0B", "#6B4E1E", "#14100A")),
    "night": ("Ночная мгла", ("#0D1118", "#22303F", "#0A0E14")),
    "velvet": ("Бархатная ночь", ("#241230", "#432456", "#160D1C")),
}

STATUSES = ["В сети", "Слушает ритуал", "В игре: Hollow Smile"]


def _theme():
    from core.themes import theme
    return theme(store.load_prefs().get("theme", "gothic"))


# --- Обложка ---

class Cover(QWidget):
    def __init__(self, height=200, parent=None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.spec = {"kind": "gradient", "value": "blood"}
        self._img_path = None
        self._img_pm = None

    def set_spec(self, spec):
        self.spec = dict(spec or {"kind": "gradient", "value": "blood"})
        if self.spec.get("kind") in ("image", "video"):
            path = str(self.spec.get("path") or "")
            if path != self._img_path:
                self._img_path = path
                pm = QPixmap(path)
                self._img_pm = pm if not pm.isNull() else None
        else:
            self._img_path, self._img_pm = None, None
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.setClipPath(path)
        w, h = self.width(), self.height()
        if self.spec.get("kind") in ("image", "video") and self._img_pm is not None:
            pm = self._img_pm
            sc = max(w / pm.width(), h / pm.height())
            pw, ph = int(pm.width() * sc), int(pm.height() * sc)
            offset = int(self.spec.get("offset") or 0)
            y = int((h - ph) * (offset + 100) / 200)
            p.drawPixmap(int((w - pw) / 2), y, pm.scaled(pw, ph, Qt.IgnoreAspectRatio,
                                                          Qt.SmoothTransformation))
        else:
            colors = COVER_GRADIENTS.get(self.spec.get("value") or "",
                                         COVER_GRADIENTS["blood"])[1]
            g = QLinearGradient(0, 0, w, h)
            g.setColorAt(0.0, QColor(colors[0]))
            g.setColorAt(0.55, QColor(colors[1]))
            g.setColorAt(1.0, QColor(colors[2]))
            p.fillRect(self.rect(), g)
            # искры — лёгкие золотые точки для готической глубины
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#D4B06A"))
            for sx, sy, sr in ((0.12, 0.3, 2.0), (0.28, 0.72, 1.5), (0.72, 0.24, 2.4),
                               (0.88, 0.6, 1.6), (0.55, 0.85, 1.4), (0.42, 0.16, 1.8)):
                p.drawEllipse(QPointF(w * sx, h * sy), sr, sr)
        # затемнение снизу — читаемость контента под обложкой
        fade = QLinearGradient(0, h * 0.45, 0, h)
        fade.setColorAt(0, QColor(0, 0, 0, 0))
        fade.setColorAt(1, QColor(0, 0, 0, 90))
        p.fillRect(self.rect(), fade)
        p.setClipping(False)
        t = _theme()
        p.setPen(QPen(QColor(t["glow"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 14, 14)
        p.end()


# --- Строка друга ---

class FriendRow(QFrame):
    """Строка в колонке «Друзья»: мини-аватар с цветным индикатором
    статуса (зелёный — в сети, золотой — в игре, серый — офлайн), имя
    и заметка. Клик — открыть диалог во вкладке «Чат».
    """
    activated = Signal(str)

    def __init__(self, f, parent=None):
        super().__init__(parent)
        self.setObjectName("friendRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Открыть диалог во вкладке «Чат»")
        self._fid = str(f.get("id") or "")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 5)
        lay.setSpacing(8)
        spec, frame = friend_avatar(self._fid)
        av = Avatar(30)
        av.set_spec(spec)
        av.set_frame(frame)
        av.set_dot(f.get("state"))
        lay.addWidget(av)
        tx = QVBoxLayout()
        tx.setContentsMargins(0, 0, 0, 0)
        tx.setSpacing(0)
        # Этап 7: вместо «Избранное / Я» — Имя/Фамилия (ник, «Мой профиль»)
        self.name_lbl = QLabel(friend_display(self._fid))
        self.name_lbl.setObjectName("friendName")
        self.name_lbl.setWordWrap(True)              # длинное имя переносится, не обрезается
        self.note_lbl = QLabel(friend_note(self._fid))
        self.note_lbl.setObjectName("wallHint")
        self.note_lbl.setWordWrap(True)
        tx.addWidget(self.name_lbl)
        tx.addWidget(self.note_lbl)
        lay.addLayout(tx, 1)

    def refresh(self):
        """Перечитать Имя/Фамилию из профиля после редактирования (Этап 7)."""
        try:
            self.name_lbl.setText(friend_display(self._fid))
            self.note_lbl.setText(friend_note(self._fid))
        except RuntimeError:
            pass

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.activated.emit(self._fid)
        super().mousePressEvent(ev)


# --- Этап 6: Имя/Фамилия, строки колонки, диалоги ---

class NameDialog(QDialog):
    """Редактирование Имени и Фамилии профиля."""

    def __init__(self, first="", last="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Имя и фамилия")
        self.setMinimumWidth(380)
        vl = QVBoxLayout(self)
        vl.setSpacing(8)
        vl.addWidget(label("ИМЯ", "gold"))
        self.first = QLineEdit(str(first or ""))
        self.first.setPlaceholderText("Например, Елена")
        vl.addWidget(self.first)
        vl.addWidget(label("ФАМИЛИЯ", "gold"))
        self.last = QLineEdit(str(last or ""))
        self.last.setPlaceholderText("Например, Морозова")
        vl.addWidget(self.last)
        vl.addWidget(label("Имя и фамилия отображаются в шапке профиля", "muted"))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                              Qt.Horizontal, self)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        vl.addWidget(bb)


class ColRow(QFrame):
    """Строка правой колонки (Музыка/Группы): заголовок + подпись,
    клик выполняет действие (воспроизведение / открытие группы)."""
    clicked = Signal()

    def __init__(self, title, sub="", parent=None):
        super().__init__(parent)
        self.setObjectName("colRow")
        self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(6)
        tx = QVBoxLayout()
        tx.setContentsMargins(0, 0, 0, 0)
        tx.setSpacing(0)
        t = QLabel(str(title))
        t.setObjectName("friendName")
        t.setWordWrap(True)              # длинный заголовок не расширяет колонку
        tx.addWidget(t)
        self.sub_lbl = QLabel(str(sub or ""))
        self.sub_lbl.setObjectName("wallHint")
        self.sub_lbl.setWordWrap(True)
        tx.addWidget(self.sub_lbl)
        lay.addLayout(tx, 1)

    def set_sub(self, text):
        self.sub_lbl.setText(str(text or ""))

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(ev)


class MusicFullDialog(QDialog):
    """Полный список личной музыки профиля: воспроизведение и удаление."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.setWindowTitle("Личная музыка")
        self.resize(540, 430)
        vl = QVBoxLayout(self)
        self.listw = QListWidget()
        vl.addWidget(self.listw, 1)
        self.hint = label("", "muted")
        vl.addWidget(self.hint)
        row = QHBoxLayout()
        btn_play = QPushButton("▶ Играть")
        btn_play.clicked.connect(self.play_selected)
        btn_del = QPushButton("✕ Удалить")
        btn_del.clicked.connect(self.remove_selected)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.close)
        row.addWidget(btn_play)
        row.addWidget(btn_del)
        row.addStretch(1)
        row.addWidget(btn_close)
        vl.addLayout(row)
        self.listw.itemDoubleClicked.connect(lambda _=None: self.play_selected())
        self.reload()

    def reload(self):
        self.listw.clear()
        tracks = list(self.page.profile.get("music") or [])
        for t in tracks:
            name = str(t.get("title") or "Без названия")
            if t.get("artist"):
                name += " — " + str(t["artist"])
            if not store.profile_music_alive(t):
                name += "   ⚠ файл недоступен"
            it = QListWidgetItem(name)
            it.setData(Qt.UserRole, t)
            self.listw.addItem(it)
        self.hint.setText(
            f"{len(tracks)} треков · двойной клик — воспроизведение"
            if tracks else "Список пуст — добавь аудиофайлы в плашку «Музыка»")

    def _selected(self):
        it = self.listw.currentItem()
        return it.data(Qt.UserRole) if it else None

    def play_selected(self):
        t = self._selected()
        if t is None and self.listw.count() > 0:
            self.listw.setCurrentRow(0)
            t = self._selected()
        if t:
            self.page.play_music(t)

    def remove_selected(self):
        t = self._selected()
        if t:
            self.page.remove_music(t)
            self.reload()


class GroupDialog(QDialog):
    """Создание локальной группы: название, описание, опциональный аватар."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Новая группа")
        self.setMinimumWidth(430)
        self.avatar_path = ""
        vl = QVBoxLayout(self)
        vl.setSpacing(8)
        vl.addWidget(label("НАЗВАНИЕ", "gold"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Например, Ночной дневник")
        vl.addWidget(self.name)
        vl.addWidget(label("ОПИСАНИЕ", "gold"))
        self.desc = QTextEdit()
        self.desc.setPlaceholderText("Краткое описание сообщества…")
        self.desc.setFixedHeight(72)
        vl.addWidget(self.desc)
        h = QHBoxLayout()
        pick = QPushButton("Аватар…")
        pick.clicked.connect(self.pick_avatar)
        h.addWidget(pick)
        self.avatar_lbl = label("аватар не выбран", "wallHint")
        h.addWidget(self.avatar_lbl, 1)
        vl.addLayout(h)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                              Qt.Horizontal, self)
        bb.button(QDialogButtonBox.Ok).setText("Создать")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        vl.addWidget(bb)

    def pick_avatar(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Аватар группы", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.avatar_path = path
            self.avatar_lbl.setText(os.path.basename(path))


# --- Профиль ---

class BadgeButton(QPushButton):
    """Фирменный мини-бейдж верификации (YouTube/TikTok/Музыкант)."""

    def __init__(self, badge, compact=False, on_activate=None, parent=None):
        super().__init__(parent)
        self.badge = dict(badge or {})
        bid = self.badge.get("id")
        m = badges_mod.meta(bid) or {}
        self._url = str(self.badge.get("url") or "")
        self._on_activate = on_activate
        size = 18 if compact else 22
        glyph = m.get("glyph", "✓")
        color = m.get("color", "#555")
        fg = m.get("fg", "#fff")
        self.setText(glyph)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(m.get("tooltip", "Подтверждённый профиль"))
        self.setStyleSheet(
            f"QPushButton{{background:{color};color:{fg};border:none;"
            f"border-radius:{size // 2}px;font-size:{9 if compact else 11}px;"
            "font-weight:800;padding:0;}"
            "QPushButton:hover{border:1px solid rgba(255,255,255,0.65);}")
        self.clicked.connect(self._activate)

    def _activate(self):
        if callable(self._on_activate):
            self._on_activate(self.badge)
            return
        if self._url:
            QDesktopServices.openUrl(QUrl(self._url))


class AgentDialog(QDialog):
    """Локальная диагностика и помощь от встроенного Агента (без утечки данных)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("🛡 Агент-диагност Nocturne")
        self.setMinimumWidth(640)
        root = QVBoxLayout(self)
        root.setSpacing(8)

        root.addWidget(label("ЧТО ПОШЛО НЕ ТАК?", "gold"))
        self.desc = QTextEdit()
        self.desc.setPlaceholderText(
            "Опишите проблему: что нажали, что ожидали и что получилось. "
            "Личные данные указывать не нужно — отчёт будет обезличен.")
        self.desc.setFixedHeight(110)
        root.addWidget(self.desc)

        self.chk_report = QCheckBox("Приложить обезличенный технический отчёт (рекомендуется)")
        self.chk_report.setChecked(True)
        root.addWidget(self.chk_report)

        btns = QHBoxLayout()
        self.btn_preview = QPushButton("Предпросмотр отчёта")
        self.btn_preview.setObjectName("chip")
        self.btn_preview.clicked.connect(self._preview)
        btns.addWidget(self.btn_preview)
        self.btn_check = QPushButton("Проверить и отправить")
        self.btn_check.setObjectName("primary")
        self.btn_check.clicked.connect(self._run)
        btns.addWidget(self.btn_check)
        btns.addStretch(1)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

        root.addWidget(label("ОТВЕТ АГЕНТА", "gold"))
        self.result = QTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("Здесь появится совет или номер тикета…")
        self.result.setMinimumHeight(220)
        root.addWidget(self.result)

    def _preview(self):
        try:
            from core import watchdog as watchdog_mod
            diag = watchdog_mod.collect_diagnostics(include_network=True, include_logs=True)
            # Показываем уже санитизированный снимок (в нём нет личных полей).
            self.result.setPlainText(json.dumps(diag, ensure_ascii=False, indent=2))
        except Exception as exc:
            self.result.setPlainText("Не удалось собрать отчёт: " + str(exc)[:200])

    def _run(self):
        try:
            from core import watchdog as watchdog_mod
        except Exception as exc:
            self.result.setPlainText("Модуль диагностики недоступен: " + str(exc)[:200])
            return
        desc = self.desc.toPlainText().strip()
        self.result.setPlainText("Проверяю локальные логи и состояние…")
        QApplication.processEvents()
        try:
            res = watchdog_mod.diagnose_issue(desc, include_diagnostics=self.chk_report.isChecked())
        except Exception as exc:
            self.result.setPlainText("Ошибка диагностики: " + str(exc)[:300])
            return
        lines = [str(res.get("message") or "Готово.")]
        if res.get("ticket_id"):
            lines.append("")
            lines.append(f"Номер тикета: {res['ticket_id']} (сохранён локально в diagnostics/)")
        if self.chk_report.isChecked() and isinstance(res.get("diagnostics"), dict):
            d = res["diagnostics"]
            app = d.get("app") or {}
            net = d.get("network") or {}
            lines.append("")
            lines.append(f"Платформа: {app.get('platform')} · версия: {app.get('version')} · сеть: {'онлайн' if net.get('online') else 'офлайн/ограничена'}")
        self.result.setPlainText("\n".join(lines))


class BadgesDialog(QDialog):
    """Заявка на верификацию + owner-выдача подписанных бейджей."""

    def __init__(self, profile_page, parent=None):
        super().__init__(parent or profile_page)
        self.page = profile_page
        self.setWindowTitle("Верификация тематических значков")
        self.setMinimumWidth(580)
        self._code = badges_mod.new_verify_code()

        root = QVBoxLayout(self)
        root.setSpacing(9)

        root.addWidget(label("ПОДТВЕРЖДЁННЫЕ ЗНАЧКИ", "gold"))
        self.current_lbl = label("", "muted", True)
        root.addWidget(self.current_lbl)

        # --- Режим владельца/разработчика ---
        if badges_mod.can_issue_owner():
            owner_box = QFrame()
            ol = QHBoxLayout(owner_box)
            ol.setContentsMargins(8, 6, 8, 6)
            ol.addWidget(label("🔑 Режим владельца:", "gold"))
            for bid in badges_mod.BADGE_ORDER:
                b = QPushButton(badges_mod.meta(bid)["label"])
                b.setObjectName("chip")
                b.clicked.connect(lambda _=False, x=bid: self._owner_issue([x]))
                ol.addWidget(b)
            allb = QPushButton("Выдать все")
            allb.setObjectName("primary")
            allb.clicked.connect(lambda _=False: self._owner_issue(list(badges_mod.BADGE_ORDER)))
            ol.addWidget(allb)
            ol.addStretch(1)
            owner_box.setStyleSheet("QFrame{border:1px solid rgba(201,162,75,.45);border-radius:10px;}")
            root.addWidget(owner_box)

        root.addWidget(label("ЗАЯВКА НА ВЕРИФИКАЦИЮ", "gold"))
        self.platform = QComboBox()
        for bid in badges_mod.BADGE_ORDER:
            self.platform.addItem(badges_mod.meta(bid)["label"], bid)
        self.platform.currentIndexChanged.connect(self._refresh_hint)
        root.addWidget(self.platform)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Ссылка на канал / профиль / карточку артиста")
        root.addWidget(self.url_edit)

        code_row = QHBoxLayout()
        self.code_lbl = QLineEdit(self._code)
        self.code_lbl.setReadOnly(True)
        code_row.addWidget(self.code_lbl, 1)
        copy_btn = QPushButton("Копировать код")
        copy_btn.setObjectName("chip")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._code))
        code_row.addWidget(copy_btn)
        regen = QPushButton("Новый код")
        regen.setObjectName("chip")
        regen.clicked.connect(self._regen_code)
        code_row.addWidget(regen)
        root.addLayout(code_row)

        self.hint_lbl = label("", "muted", True)
        root.addWidget(self.hint_lbl)

        verify_btn = QPushButton("Проверить условия и подать заявку")
        verify_btn.setObjectName("primary")
        verify_btn.clicked.connect(self._verify)
        root.addWidget(verify_btn)

        if badges_mod.can_issue_owner():
            owner_btn = QPushButton("🔑 Выдать значок (Владелец)")
            owner_btn.setToolTip("Подписать и выдать выбранный значок напрямую в режиме владельца")
            owner_btn.clicked.connect(lambda: self._owner_issue([self.platform.currentData()]))
            root.addWidget(owner_btn)

        self.result_lbl = label("", "muted", True)
        root.addWidget(self.result_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

        self._refresh_current()
        self._refresh_hint()

    def _refresh_current(self):
        try:
            bs = badges_mod.get_badges(self.page.profile)
        except Exception:
            bs = []
        if bs:
            self.current_lbl.setText(" · ".join(
                f"{badges_mod.meta(b['id'])['glyph']} {badges_mod.meta(b['id'])['label']}"
                for b in bs))
        else:
            self.current_lbl.setText("Подтверждённых значков пока нет")

    def _refresh_hint(self):
        bid = self.platform.currentData()
        self.hint_lbl.setText(badges_mod.verification_instructions(bid, self._code))

    def _regen_code(self):
        self._code = badges_mod.new_verify_code()
        self.code_lbl.setText(self._code)
        self._refresh_hint()

    def _verify(self):
        bid = self.platform.currentData()
        url = self.url_edit.text().strip()
        self.result_lbl.setText("Проверяю страницу…")
        QApplication.processEvents()
        res = badges_mod.submit_verification(bid, url, self._code)
        if res.get("ok"):
            self.result_lbl.setText("✓ Значок подтверждён и подписан")
            try:
                self.page.profile = store.load_profile()
                self.page.render_badges()
            except Exception:
                pass
            self._refresh_current()
        else:
            self.result_lbl.setText("✗ " + str(res.get("reason") or "Отказ"))

    def _owner_issue(self, ids):
        try:
            badges_mod.issue_owner_badges([{"id": x, "url": ""} for x in ids])
            self.page.profile = store.load_profile()
            self.page.render_badges()
            self._refresh_current()
            self.result_lbl.setText("🔑 Владелец: значок выдан и подписан")
        except PermissionError:
            self.result_lbl.setText("✗ Нужен режим владельца (owner_key / developer_mode)")
        except Exception as exc:
            self.result_lbl.setText("✗ " + str(exc)[:120])


class FriendsHubDialog(QDialog):
    """Инвайт-код/QR, добавление друга по коду и входящие заявки (Этап 12)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Друзья Nocturne · приглашения")
        self.setMinimumWidth(520)
        self._code = ""
        self._qr_label = None

        root = QVBoxLayout(self)
        root.setSpacing(10)

        root.addWidget(label("МОЙ NOCTURNE ID (БЫСТРОЕ ДОБАВЛЕНИЕ)", "gold"))
        sid_row = QHBoxLayout()
        self.short_id_lbl = QLineEdit(friends_mod.my_short_id())
        self.short_id_lbl.setReadOnly(True)
        self.short_id_lbl.setStyleSheet("font-family: monospace; font-size: 15px; font-weight: bold; letter-spacing: 1px;")
        sid_row.addWidget(self.short_id_lbl, 1)
        btn_copy_sid = QPushButton("Скопировать ID")
        btn_copy_sid.setObjectName("chip")
        btn_copy_sid.clicked.connect(self.copy_short_id)
        sid_row.addWidget(btn_copy_sid)
        root.addLayout(sid_row)

        root.addWidget(label("МОЙ КОД ПРИГЛАШЕНИЯ / QR", "gold"))
        self.code_view = QTextEdit()
        self.code_view.setReadOnly(True)
        self.code_view.setFixedHeight(64)
        root.addWidget(self.code_view)

        row = QHBoxLayout()
        btn_copy = QPushButton("Скопировать код")
        btn_copy.setObjectName("chip")
        btn_copy.clicked.connect(self.copy_code)
        row.addWidget(btn_copy)
        self.btn_qr = QPushButton("Показать QR")
        self.btn_qr.setObjectName("chip")
        self.btn_qr.setCheckable(True)
        self.btn_qr.toggled.connect(self.toggle_qr)
        row.addWidget(self.btn_qr)
        row.addStretch(1)
        root.addLayout(row)

        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.hide()
        root.addWidget(self.qr_label)

        root.addWidget(label("ДОБАВИТЬ ДРУГА ПО NOCTURNE ID ИЛИ КОДУ", "gold"))
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("NCT-XXXX-XXXX или NOCTURNE-FRIEND-…")
        root.addWidget(self.code_input)
        send_row = QHBoxLayout()
        btn_send = QPushButton("Отправить заявку")
        btn_send.setObjectName("primary")
        btn_send.clicked.connect(self.send_request)
        send_row.addWidget(btn_send)
        self.status_lbl = label("", "muted", True)
        send_row.addWidget(self.status_lbl, 1)
        root.addLayout(send_row)

        root.addWidget(label("ВСЕ ДРУЗЬЯ", "gold"))
        self.friend_search = QLineEdit()
        self.friend_search.setPlaceholderText("Поиск по имени или ID…")
        self.friend_search.textChanged.connect(self.refresh_friends_tab)
        root.addWidget(self.friend_search)

        self.all_friends_box = QVBoxLayout()
        self.all_friends_box.setSpacing(6)
        fr_host = QWidget()
        fr_host.setLayout(self.all_friends_box)
        fr_scroll = QScrollArea()
        fr_scroll.setWidgetResizable(True)
        fr_scroll.setFrameShape(QScrollArea.NoFrame)
        fr_scroll.setMinimumHeight(140)
        fr_scroll.setWidget(fr_host)
        root.addWidget(fr_scroll, 1)

        root.addWidget(label("ВХОДЯЩИЕ ЗАЯВКИ", "gold"))
        self.requests_box = QVBoxLayout()
        self.requests_box.setSpacing(6)
        req_host = QWidget()
        req_host.setLayout(self.requests_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setMinimumHeight(150)
        scroll.setWidget(req_host)
        root.addWidget(scroll, 1)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.accept)
        close_row.addWidget(btn_close)
        root.addLayout(close_row)

        self._ensure_code()
        self.refresh_friends_tab()
        self.refresh_requests()

    # --- код / QR ---

    def _addresses(self):
        addrs = []
        try:
            cfg = sync_mod.load_config()
            port = int(cfg.get("port") or sync_mod.DEFAULT_PORT)
            lip = sync_mod.local_ip()
            if lip:
                addrs.append(f"http://{lip}:{port}")
            import socket
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip and not ip.startswith("127."):
                    u = f"http://{ip}:{port}"
                    if u not in addrs:
                        addrs.append(u)
            import urllib.request
            with urllib.request.urlopen("https://ipify.org", timeout=2.5) as r:
                pub = r.read().decode("utf-8", "ignore").strip()
                if pub and "." in pub:
                    u = f"http://{pub}:{port}"
                    if u not in addrs:
                        addrs.append(u)
        except Exception:
            pass
        return addrs

    def _ensure_code(self):
        if not self._code:
            st = friends_mod.load_state()
            code, _link, _inv = friends_mod.create_invite(st, addresses=self._addresses())
            friends_mod.save_state(st)
            self._code = code
        self.code_view.setPlainText(self._code)

    def copy_short_id(self):
        QApplication.clipboard().setText(friends_mod.my_short_id())
        self.status_lbl.setText("Nocturne ID скопирован")

    def copy_code(self):
        QApplication.clipboard().setText(self._code)
        self.status_lbl.setText("Код скопирован")

    def toggle_qr(self, on):
        if on:
            try:
                import io
                import qrcode
                qr = qrcode.QRCode(border=2, box_size=6)
                qr.add_data(self._code)
                qr.make(fit=True)
                img = qr.make_image(fill_color=(20, 12, 16), back_color="white")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                pm = QPixmap()
                pm.loadFromData(buf.getvalue(), "PNG")
                self.qr_label.setPixmap(pm.scaled(220, 220, Qt.KeepAspectRatio,
                                                  Qt.SmoothTransformation))
                self.qr_label.show()
                self.btn_qr.setText("Скрыть QR")
            except Exception:
                self.qr_label.setText("QR недоступен (нет библиотеки qrcode)")
                self.qr_label.show()
        else:
            self.qr_label.hide()
            self.btn_qr.setText("Показать QR")

    # --- отправка ---

    def _submit_invite_code(self, code):
        summary = friends_mod.invite_summary(code)
        if not summary:
            self.status_lbl.setText("Неверный код приглашения")
            return
        try:
            st = friends_mod.load_state()
            env = friends_mod.create_outgoing_request(
                st, code, message="Хочу добавить тебя в друзья Nocturne")
            friends_mod.save_state(st)
            if env.get("_recent_duplicate"):
                self.status_lbl.setText("Заявка уже отправляется — дождитесь ответа")
                return
            self.code_input.clear()
            self.status_lbl.setText("Заявка создана, отправляю…")
        except ValueError as exc:
            # ожидаемые бизнес-отказы (свой код и т.п.)
            self.status_lbl.setText(str(exc)[:120])
            return
        except Exception as exc:
            self.status_lbl.setText("Ошибка: " + str(exc)[:100])
            return

        def deliver():
            addrs = list(summary.get("addresses") or [])
            rel_fallback = "relay://" + friends_mod.node_to_short_id(env.get("to"))
            if rel_fallback not in addrs:
                addrs.append(rel_fallback)
            last_err = ""
            for base in addrs:
                try:
                    res = sync_mod.deliver_friend_request(base, env, timeout=6)
                    if isinstance(res, dict) and res.get("ok") is False:
                        continue
                    QTimer.singleShot(0, self, lambda: self.status_lbl.setText("✓ Заявка доставлена!"))
                    return
                except Exception as exc:
                    last_err = str(exc)[:60]
                    continue
            QTimer.singleShot(0, self, lambda: self.status_lbl.setText(
                f"✗ Не удалось доставить ({last_err or 'проверьте сеть'})"))

        import threading
        threading.Thread(target=deliver, daemon=True).start()

    def send_request(self):
        raw = (self.code_input.text() or "").strip()
        if not raw:
            self.status_lbl.setText("Введите Nocturne ID или код приглашения")
            return
        short_id = friends_mod.normalize_short_id(raw)
        if short_id:
            if getattr(self, "_friend_lookup_busy", False):
                return
            if short_id == friends_mod.my_short_id():
                self.status_lbl.setText("Это ваш собственный Nocturne ID")
                return
            self._friend_lookup_busy = True
            self.status_lbl.setText(f"Поиск {short_id} в сети…")
            import threading
            import traceback

            def lookup_and_send():
                try:
                    found = sync_mod.lookup_friend_by_short_id(short_id)
                    if isinstance(found, dict) and found.get("error") == "self":
                        QTimer.singleShot(0, self, lambda: self.status_lbl.setText(
                            "Это ваш собственный Nocturne ID"))
                    elif not found or not found.get("code"):
                        QTimer.singleShot(0, self, lambda: self.status_lbl.setText(
                            f"Пользователь {short_id} не найден (проверьте интернет/Wi-Fi, что у друга открыт Nocturne, или используйте полный код NOCTURNE-FRIEND-…)"))
                    else:
                        QTimer.singleShot(0, self, lambda c=found["code"]: self._submit_invite_code(c))
                except Exception as exc:
                    traceback.print_exc()
                    QTimer.singleShot(0, self, lambda msg=str(exc)[:90]: self.status_lbl.setText(
                        f"✗ Ошибка поиска {short_id}: {msg}"))
                finally:
                    def _finish():
                        self._friend_lookup_busy = False
                        try:
                            if self.status_lbl.text().startswith("Поиск "):
                                self.status_lbl.setText(
                                    f"Поиск {short_id} завершён без результата — попробуйте полный код NOCTURNE-FRIEND-…")
                        except Exception:
                            pass
                    QTimer.singleShot(0, self, _finish)
            threading.Thread(target=lookup_and_send, daemon=True).start()
            return
        self._submit_invite_code(raw)

    # --- входящие ---

    def _open_friend_chat(self, fid):
        par = self.parent()
        self.accept()
        if par is not None and hasattr(par, "sig") and hasattr(par.sig, "open_chat"):
            par.sig.open_chat.emit(fid)
        elif hasattr(self.parent(), "page") and hasattr(self.parent().page, "sig"):
            self.parent().page.sig.open_chat.emit(fid)

    def _remove_friend(self, fid):
        try:
            pr = store.load_profile()
            pr["friends"] = [f for f in (pr.get("friends") or []) if str(f.get("id")) != str(fid)]
            store.save_profile(pr)
        except Exception:
            pass
        self.refresh_friends_tab()

    def refresh_friends_tab(self):
        if not hasattr(self, "all_friends_box"):
            return
        self._clear_layout(self.all_friends_box)
        q = (self.friend_search.text() if hasattr(self, "friend_search") else "").strip().lower()
        rows = [dict(f) for f in FRIENDS]
        known = {str(f.get("id")) for f in rows}
        try:
            for f in store.load_friends():
                fid = str(f.get("id") or "")
                if not fid or fid in known:
                    continue
                known.add(fid)
                rows.append({
                    "id": fid,
                    "name": f.get("name") or fid,
                    "state": f.get("state") or "online",
                    "note": f.get("note") or ("Друг Nocturne" if f.get("confirmed") else "Заявка отправлена"),
                })
        except Exception:
            pass
        shown = 0
        for f in rows:
            fid = str(f.get("id") or "")
            name = friend_display(fid)
            note = friend_note(fid)
            if q and q not in name.lower() and q not in fid.lower() and q not in note.lower():
                continue
            shown += 1
            box = QFrame()
            box.setObjectName("card")
            hl = QHBoxLayout(box)
            hl.setContentsMargins(8, 6, 8, 6)
            hl.setSpacing(8)
            spec, frame = friend_avatar(fid)
            av = Avatar(30)
            av.set_spec(spec)
            av.set_frame(frame)
            av.set_dot(f.get("state"))
            hl.addWidget(av)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(label(name, "title"))
            col.addWidget(label(note, "muted"))
            hl.addLayout(col, 1)
            btn_chat = QPushButton("Написать")
            btn_chat.setObjectName("chip")
            btn_chat.clicked.connect(lambda _=False, x=fid: self._open_friend_chat(x))
            hl.addWidget(btn_chat)
            if fid not in ("me", "guide"):
                btn_del = QPushButton("✕")
                btn_del.setObjectName("chip")
                btn_del.setToolTip("Удалить из друзей")
                btn_del.setFixedWidth(30)
                btn_del.clicked.connect(lambda _=False, x=fid: self._remove_friend(x))
                hl.addWidget(btn_del)
            self.all_friends_box.addWidget(box)
        if not shown:
            self.all_friends_box.addWidget(label("Друзья не найдены", "muted"))

    def _clear_layout(self, lay):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def refresh_requests(self):
        self._clear_layout(self.requests_box)
        st = {}
        try:
            st = friends_mod.load_state()
            reqs = friends_mod.list_requests(st, "in", "pending")
        except Exception:
            reqs = []
        if not reqs:
            self.requests_box.addWidget(label("Входящих заявок пока нет", "muted", True))
        for r in reqs[:30]:
            rid = r["request_id"]
            row = QFrame()
            h = QHBoxLayout(row)
            h.setContentsMargins(8, 6, 8, 6)
            info = QVBoxLayout()
            info.setSpacing(1)
            info.addWidget(label(r.get("name") or rid, "title"))
            info.addWidget(label(str(r.get("message") or "Хочет добавить тебя в друзья")[:120],
                                 "muted", True))
            h.addLayout(info, 1)
            b_ok = QPushButton("Принять")
            b_ok.setObjectName("chip")
            b_ok.clicked.connect(lambda _=False, x=rid: self._accept(x))
            b_no = QPushButton("Отклонить")
            b_no.setObjectName("chip")
            b_no.clicked.connect(lambda _=False, x=rid: self._reject(x))
            b_block = QPushButton("🚫")
            b_block.setObjectName("chip")
            b_block.setFixedWidth(34)
            b_block.setToolTip("Заблокировать (заявки этого пользователя будут отклоняться)")
            b_block.clicked.connect(lambda _=False, x=rid: self._block(x))
            h.addWidget(b_ok)
            h.addWidget(b_no)
            h.addWidget(b_block)
            self.requests_box.addWidget(row)
        # Заблокированные узлы: компактный список с возможностью разблокировать.
        try:
            blocked = friends_mod.list_blocks(st)
        except Exception:
            blocked = []
        if blocked:
            self.requests_box.addWidget(label(f"ЗАБЛОКИРОВАНО · {len(blocked)}", "gold"))
            for node in blocked[:20]:
                brow = QFrame()
                bh = QHBoxLayout(brow)
                bh.setContentsMargins(8, 4, 8, 4)
                bh.addWidget(label("🚫 " + str(node)[:48], "muted"))
                bh.addStretch(1)
                b_un = QPushButton("Разблокировать")
                b_un.setObjectName("chip")
                b_un.clicked.connect(lambda _=False, x=node: self._unblock(x))
                bh.addWidget(b_un)
                self.requests_box.addWidget(brow)
        self.requests_box.addStretch(1)

    def _accept(self, rid):
        st = friends_mod.load_state()
        friends_mod.accept_request(st, rid)
        friends_mod.save_state(st)
        self.refresh_requests()
        self.status_lbl.setText("Друг добавлен")

    def _reject(self, rid):
        st = friends_mod.load_state()
        friends_mod.reject_request(st, rid)
        friends_mod.save_state(st)
        self.refresh_requests()

    def _block(self, rid):
        st = friends_mod.load_state()
        req = (st.get("requests") or {}).get(rid) or {}
        node = str(req.get("from_node") or "")
        if node:
            friends_mod.block_node(st, node)
            friends_mod.save_state(st)
            self.status_lbl.setText("Пользователь заблокирован")
        self.refresh_requests()

    def _unblock(self, node):
        st = friends_mod.load_state()
        friends_mod.unblock_node(st, node)
        friends_mod.save_state(st)
        self.refresh_requests()
        self.status_lbl.setText("Пользователь разблокирован")


class ProfilePage(BasePage):
    title = "Профиль"

    # Пороги и длительность компактного режима чтения (доступны и на классе).
    READ_ENTER = 320
    READ_EXIT = 160
    READ_DURATION = 240

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Мой профиль",
                    "Имя · Обложка · Аватар · Рамка · Стена · Друзья · Музыка · Группы")
        self.profile = store.load_profile()
        self._post_sticker = None
        self._post_track = None

        # --- Обложка + аватар + поля ---
        # Весь верхний блок профиля обёрнут в profile_head: в режиме чтения
        # стены он плавно схлопывается (maximumHeight + opacity).
        self.profile_head = QWidget()
        self.profile_head.setObjectName("profileHead")
        top = QVBoxLayout(self.profile_head)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(-52)                # аватар наезжает на обложку
        self.cover = Cover(172)
        top.addWidget(self.cover)

        row = QHBoxLayout()
        row.setSpacing(16)
        self.avatar = Avatar()
        row.addWidget(self.avatar)
        info = QVBoxLayout()
        info.setContentsMargins(0, 54, 0, 0)
        info.setSpacing(5)
        # Этап 7: крупный заголовок рядом с аватаром — Имя/Фамилия
        # (иначе ник или «Мой профиль»), а не legacy-заглушка «Избранное».
        trow = QHBoxLayout()
        trow.setSpacing(10)
        self.emblem_lbl = QLabel("")
        self.emblem_lbl.setObjectName("profileEmblem")
        self.emblem_lbl.hide()
        trow.addWidget(self.emblem_lbl, 0, Qt.AlignVCenter)
        self.header_title = QLabel("")
        self.header_title.setObjectName("profileName")
        self.header_title.setMinimumWidth(0)
        trow.addWidget(self.header_title, 1)
        # Тематические бейджи верификации справа от ника.
        self.badge_host = QWidget()
        bh = QHBoxLayout(self.badge_host)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(4)
        self.badge_layout = bh
        trow.addWidget(self.badge_host, 0, Qt.AlignVCenter)
        self.btn_short_id = QPushButton(f"ID: {friends_mod.my_short_id()}")
        self.btn_short_id.setObjectName("chip")
        self.btn_short_id.setToolTip("Ваш короткий Nocturne ID — нажмите, чтобы скопировать")
        self.btn_short_id.setStyleSheet("font-family: monospace; font-weight: bold;")
        self.btn_short_id.clicked.connect(self._copy_profile_short_id)
        trow.addWidget(self.btn_short_id, 0, Qt.AlignTop)
        self.btn_edit_name = QPushButton("✎ Имя")
        self.btn_edit_name.setObjectName("chip")
        self.btn_edit_name.setToolTip("Задать Имя и Фамилию")
        self.btn_edit_name.clicked.connect(self.edit_name)
        trow.addWidget(self.btn_edit_name, 0, Qt.AlignTop)
        self.btn_settings = QPushButton("⚙ Настройки")
        self.btn_settings.setObjectName("chip")
        self.btn_settings.setToolTip("Настройки, темы и синхронизация")
        self.btn_settings.clicked.connect(self._open_settings_page)
        trow.addWidget(self.btn_settings, 0, Qt.AlignTop)
        info.addLayout(trow)
        # Строка под заголовком: подсказка/полное имя (контракт Этапа 6)
        # и компактное редактирование ника.
        nrow = QHBoxLayout()
        nrow.setSpacing(8)
        self.full_name = label("", "title")
        nrow.addWidget(self.full_name, 1)
        nick_cap = label("Ник", "muted")
        nrow.addWidget(nick_cap, 0, Qt.AlignVCenter)
        self.nick = QLineEdit()
        self.nick.setObjectName("nickEditSmall")
        self.nick.setPlaceholderText("необязательно")
        self.nick.setMaximumWidth(160)
        self.nick.setMinimumHeight(28)
        self.nick.returnPressed.connect(self.save_nick)
        self.nick.editingFinished.connect(self.save_nick)
        nrow.addWidget(self.nick, 0, Qt.AlignVCenter)
        self.btn_save_nick = QPushButton("✓")
        self.btn_save_nick.setObjectName("primary")
        self.btn_save_nick.setToolTip("Применить ник")
        self.btn_save_nick.setFixedSize(36, 28)
        self.btn_save_nick.setStyleSheet("padding: 0px; font-weight: bold;")
        self.btn_save_nick.clicked.connect(self.save_nick)
        nrow.addWidget(self.btn_save_nick, 0, Qt.AlignVCenter)
        info.addLayout(nrow)
        mid = QHBoxLayout()
        self.status = QComboBox()
        self.status.addItems(STATUSES)
        self.status.setEditable(True)          # сюда вставляются эмодзи
        self.status.setInsertPolicy(QComboBox.NoInsert)
        self.status.currentTextChanged.connect(self.save_status)
        self.status.setMaximumWidth(240)
        mid.addWidget(self.status)
        self.btn_status_emoji = QPushButton("☺")
        self.btn_status_emoji.setObjectName("chip")
        self.btn_status_emoji.setToolTip("Вставить эмодзи в статус")
        self.btn_status_emoji.setFixedSize(34, 30)
        self.btn_status_emoji.clicked.connect(self.status_emoji)
        mid.addWidget(self.btn_status_emoji)
        self.about = QLineEdit()
        self.about.setObjectName("aboutEdit")
        self.about.setMaxLength(store.ABOUT_MAX_LEN)
        self.about.setPlaceholderText("О себе (до 5000 символов)…")
        self.about.editingFinished.connect(self.save_about)
        mid.addWidget(self.about, 1)
        self.btn_about_full = QPushButton("✎ О себе")
        self.btn_about_full.setObjectName("chip")
        self.btn_about_full.setToolTip("Полный редактор описания (до 5000 символов)")
        self.btn_about_full.clicked.connect(self.open_about_editor)
        mid.addWidget(self.btn_about_full)
        info.addLayout(mid)
        self.about_preview = label("", "muted", True)
        self.about_preview.hide()
        info.addWidget(self.about_preview)
        edits = QHBoxLayout()
        self.btn_cover = QPushButton("Обложка ▾")
        self.btn_cover.clicked.connect(self.menu_cover)
        self.btn_avatar = QPushButton("Аватар ▾")
        self.btn_avatar.clicked.connect(self.menu_avatar)
        self.btn_frame = QPushButton("Рамка ▾")
        self.btn_frame.clicked.connect(self.menu_frame)
        self.btn_emblem = QPushButton("✦ Значок ▾")
        self.btn_emblem.setToolTip("Значок профиля: бесплатные и персонаж Hollow Smile")
        self.btn_emblem.clicked.connect(self.menu_emblem)
        self.btn_badges = QPushButton("✓ Бейджи")
        self.btn_badges.setToolTip("Значки YouTube / TikTok / Музыкант")
        self.btn_badges.clicked.connect(self.open_badges_editor)
        for b in (self.btn_cover, self.btn_avatar, self.btn_frame):
            edits.addWidget(b)
        self.offset_label = label("Сдвиг", "muted")
        edits.addWidget(self.offset_label)
        self.offset = QSlider(Qt.Horizontal)
        self.offset.setRange(-100, 100)
        self.offset.setFixedWidth(96)
        self.offset.valueChanged.connect(self.save_offset)
        edits.addWidget(self.offset)
        edits.addStretch(1)
        info.addLayout(edits)

        edits2 = QHBoxLayout()
        edits2.setSpacing(6)
        edits2.addWidget(self.btn_emblem)
        edits2.addWidget(self.btn_badges)
        self.btn_agent = QPushButton("🛡 Сообщить Агенту")
        self.btn_agent.setObjectName("chip")
        self.btn_agent.setToolTip("Сообщить Агенту: локальная диагностика и помощь")
        self.btn_agent.clicked.connect(self.open_agent_dialog)
        edits2.addWidget(self.btn_agent)
        edits2.addStretch(1)
        info.addLayout(edits2)
        row.addLayout(info, 1)
        top.addLayout(row)
        self.layout_.addWidget(self.profile_head)

        # --- Стена + друзья ---
        body = QHBoxLayout()
        left = QVBoxLayout()

        # Компактная мини-плашка режима чтения (появляется над стеной).
        self._build_reading_bar(left)

        comp = card()
        self.composer_card = comp
        cl = QVBoxLayout(comp)
        cl.setSpacing(8)
        self.composer = QTextEdit()
        self.composer.setPlaceholderText("Что у тебя на душе? Музыка, мысли, тихий ужас…")
        self.composer.setFixedHeight(64)
        cl.addWidget(self.composer)
        crow = QHBoxLayout()
        self.btn_att_sticker = QPushButton("✦ Стикер")
        self.btn_att_sticker.clicked.connect(self.attach_sticker)
        self.btn_att_track = QPushButton("♫ Трек")
        self.btn_att_track.clicked.connect(self.attach_track)
        crow.addWidget(self.btn_att_sticker)
        crow.addWidget(self.btn_att_track)
        self.att_sticker_lbl = QLabel()
        self.att_sticker_lbl.setFixedSize(30, 30)
        crow.addWidget(self.att_sticker_lbl)
        self.att_lbl = label("", "muted")
        crow.addWidget(self.att_lbl, 1)
        self.att_clear = QPushButton("✕")
        self.att_clear.setFixedWidth(34)
        self.att_clear.clicked.connect(self.clear_attach)
        self.att_clear.hide()
        crow.addWidget(self.att_clear)
        pub = QPushButton("Опубликация")
        pub.setObjectName("primary")
        pub.clicked.connect(self.publish)
        crow.addWidget(pub)
        cl.addLayout(crow)
        left.addWidget(comp)

        lbar = QHBoxLayout()
        lbar.addWidget(label("Стена", "section"))
        lbar.addStretch(1)
        left.addLayout(lbar)

        self.feed_scroll = QScrollArea()
        self.feed_scroll.setWidgetResizable(True)
        self.feed_host = QWidget()
        self.feed = QVBoxLayout(self.feed_host)
        self.feed.setContentsMargins(0, 0, 0, 0)
        self.feed.setSpacing(10)
        self.feed.addStretch(1)
        self.feed_scroll.setWidget(self.feed_host)
        left.addWidget(self.feed_scroll, 1)
        body.addLayout(left, 1)

        # --- Режим компактного чтения стены (больше 5 постов) ---
        # Гистерезис порогов + блокировка повторного переключения на время
        # анимации защищают от «дребезга» и мигания из-за изменения высоты.
        self.READ_ENTER = 320
        self.READ_EXIT = 160
        self.READ_DURATION = 240
        self._reading_mode = False
        self._chrome_busy = False
        self._restoring_scroll = False
        self._scroll_settle_until = 0.0
        self._wall_post_count = 0
        self._chrome_group = None
        self._chrome_effects = {}
        self._chrome_heights = {}
        self._right_width = 250
        try:
            self.feed_scroll.verticalScrollBar().valueChanged.connect(
                self._on_wall_scroll)
        except Exception:
            pass

        # --- Правая колонка: Друзья, Музыка, Группы (Этап 6) ---
        # Карточки объединены в один скроллируемый столбец: при открытии
        # панели сервисов скрывается и возвращается целиком. Этап 7:
        # на узком окне (< 1000 px) карточки перетекают в ленту профиля.
        fr = card()
        fl = QVBoxLayout(fr)
        fl.setSpacing(6)
        fh = QHBoxLayout()
        fh.setSpacing(7)
        fh.addWidget(self._friends_icon())
        self.friends_title_lbl = label("ДРУЗЬЯ", "gold")
        fh.addWidget(self.friends_title_lbl)
        fh.addStretch(1)
        self.btn_invite_friends = QPushButton("✦ Пригласить")
        self.btn_invite_friends.setObjectName("chip")
        self.btn_invite_friends.setToolTip("Код приглашения, QR и заявки в друзья")
        self.btn_invite_friends.clicked.connect(self.open_friends_hub)
        fh.addWidget(self.btn_invite_friends)
        fl.addLayout(fh)
        self._friends_list_box = QVBoxLayout()
        self._friends_list_box.setSpacing(4)
        fl.addLayout(self._friends_list_box)
        self._rebuild_friends_list()
        fl.addStretch(1)
        self.friends_more = QPushButton("Открыть полный список →")
        self.friends_more.setObjectName("nav")
        self.friends_more.clicked.connect(self.open_friends_hub)
        fl.addWidget(self.friends_more)
        self._friends_card = fr
        music_card = self._build_music_card()
        groups_card = self._build_groups_card()

        self.right_col = QWidget()
        self.right_col.setObjectName("rightCol")
        col_scroll = QScrollArea()
        col_scroll.setWidgetResizable(True)
        col_scroll.setFrameShape(QScrollArea.NoFrame)
        col_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # колонка 250 px
        col_host = QWidget()
        rc = QVBoxLayout(col_host)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.setSpacing(12)
        rc.addWidget(fr)                    # «Друзья» — сверху колонки
        rc.addWidget(music_card)
        rc.addWidget(groups_card)
        rc.addStretch(1)
        col_scroll.setWidget(col_host)
        col_lay = QVBoxLayout(self.right_col)
        col_lay.setContentsMargins(0, 0, 0, 0)
        col_lay.setSpacing(0)
        col_lay.addWidget(col_scroll, 1)
        self.right_col.setFixedWidth(250)
        body.addWidget(self.right_col)      # во всю высоту строки
        self.body = body                    # для брейкпоинтов Этапа 7
        self._col_layout = rc               # раскладка колонки (возврат из ленты)
        self.layout_.addLayout(body, 1)

        # --- Брейкпоинты Этапа 7 (core.layout) ---
        self._col_cards = [fr, music_card, groups_card]   # карточки колонки
        self._bp_mode = None                # текущий режим раскладки
        self._col_visible = True            # видимость колонки (панель ВК)
        self.update_name_label()

    # --- Брейкпоинты Этапа 7 (core.layout) ---

    def adapt_to_width(self, window_width):
        """Умное заполнение правой колонки по ширине окна:

        - ≥ 1320 px: три колонки, колонка 250–280 px (wide);
        - 1000–1319 px: компактная колонка 220–240 px (compact);
        - < 1000 px: «Друзья · Музыка · Группы» перетекают в низ
          центральной ленты внутрь общего вертикального QScrollArea
          (narrow) — центр не сжимается в узкую полосу и не наложится.
        """
        mode = bp.desktop_mode(window_width)
        if (mode == self._bp_mode
                or not hasattr(self, "_col_cards")
                or not hasattr(self, "body")):
            return
        self._bp_mode = mode
        if mode == "narrow":
            self.body.removeWidget(self.right_col)
            self.right_col.hide()
            idx = max(0, self.feed.count() - 1)      # перед stretch-пространством
            for w in self._col_cards:                # порядок: Друзья, Музыка, Группы
                self.feed.insertWidget(idx, w)
                idx += 1
        else:
            for w in self._col_cards:                # возврат из ленты в колонку
                self.feed.removeWidget(w)
            for i, w in enumerate(self._col_cards):
                self._col_layout.insertWidget(i, w)
            self.right_col.setFixedWidth(bp.desktop_column_width(mode))
            self.body.addWidget(self.right_col)
        self._apply_col_visibility()

    def _apply_col_visibility(self):
        """Скрытие/возврат колонки — целиком (wide/compact) или карточек
        в ленте (narrow), в зависимости от открытой панели сервисов."""
        on = self._col_visible
        if self._bp_mode == "narrow":
            for w in self._col_cards:
                w.setVisible(on)
        else:
            for w in self._col_cards:
                w.setVisible(True)       # внутри колонки всё видимо
            self.right_col.setVisible(on)

    def set_friends_visible(self, on):
        """Правая колонка (Друзья · Музыка · Группы): целиком скрывается,
        когда справа открыта встроенная панель сервисов (чтобы не сжимать
        центр дважды), и возвращается при закрытии панели."""
        self._col_visible = bool(on)
        self._apply_col_visibility()

    def _friend_rows(self):
        """Статические встроенные контакты + принятые друзья из profile.json."""
        rows = [dict(f) for f in FRIENDS]
        known = {str(f.get("id")) for f in rows}
        try:
            for f in store.load_friends():
                fid = str(f.get("id") or "")
                if not fid or fid in known:
                    continue
                known.add(fid)
                rows.append({
                    "id": fid,
                    "name": f.get("name") or fid,
                    "state": f.get("state") or "online",
                    "note": f.get("note") or "Друг Nocturne",
                })
        except Exception:
            pass
        return rows

    def _rebuild_friends_list(self):
        box = getattr(self, "_friends_list_box", None)
        if box is None:
            return
        rows = self._friend_rows()
        real_cnt = len([r for r in rows if r.get("id") not in ("me", "guide")])
        total_cnt = len(rows)
        cnt_text = f"ДРУЗЬЯ · {real_cnt}" if real_cnt > 0 else f"ДРУЗЬЯ · {total_cnt}"
        if hasattr(self, "friends_title_lbl"):
            self.friends_title_lbl.setText(cnt_text)
        try:
            pending_n = friends_mod.pending_incoming_count(friends_mod.load_state())
            if hasattr(self, "btn_invite_friends"):
                self.btn_invite_friends.setText(f"✦ Заявки ({pending_n})" if pending_n else "✦ Пригласить")
        except Exception:
            pass
        while box.count():
            it = box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        for sec, state in (("ОНЛАЙН", "online"), ("В ИГРЕ", "game"),
                           ("ОФЛАЙН", "offline")):
            members = [f for f in self._friend_rows() if f["state"] == state]
            if not members:
                continue
            box.addWidget(label(sec, "muted"))
            for f in members:
                row = FriendRow(f)
                row.activated.connect(self.sig.open_chat.emit)
                box.addWidget(row)

    def open_friends_hub(self):
        dlg = FriendsHubDialog(self.window() or self)
        dlg.exec()
        self._rebuild_friends_list()
        try:
            win = self.window()
            if hasattr(win, "reload_all"):
                win.reload_all()
        except Exception:
            pass

    def _friends_icon(self):
        """Векторная иконка раздела «Друзья» в заголовке колонки."""
        lbl = QLabel()
        dpr = lbl.devicePixelRatioF()
        pm = svg_icon(FRIENDS_ICON, current_theme()["gold"], 15, dpr)
        pm = QPixmap(pm)
        pm.setDevicePixelRatio(dpr)
        lbl.setPixmap(pm)
        lbl.setFixedSize(15, 15)
        self._friends_lbl = lbl
        return lbl

    def _refresh_friends_icon(self):
        lbl = getattr(self, "_friends_lbl", None)
        if lbl is None:
            return
        dpr = lbl.devicePixelRatioF()
        pm = QPixmap(svg_icon(FRIENDS_ICON, current_theme()["gold"], 15, dpr))
        pm.setDevicePixelRatio(dpr)
        lbl.setPixmap(pm)

        self.update_attach_preview()
        self.set_offset_visible(False)

    def set_offset_visible(self, on):
        self.offset.setVisible(on)
        self.offset_label.setVisible(on)

    # --- Сохранение полей ---

    def _copy_profile_short_id(self):
        sid = friends_mod.my_short_id()
        QApplication.clipboard().setText(sid)
        if hasattr(self, "sig") and hasattr(self.sig, "notify"):
            self.sig.notify.emit(f"Nocturne ID скопирован: {sid}")

    def save_nick(self):
        text = self.nick.text().strip()[:40] or "Мой профиль"
        self.nick.setText(text)
        if text != self.profile.get("nick"):
            self.profile["nick"] = text
            store.save_profile(self.profile)
            if hasattr(self, "update_name_label"):
                self.update_name_label()
            if hasattr(self, "sig") and hasattr(self.sig, "notify"):
                self.sig.notify.emit("Ник обновлён")
        self.nick.clearFocus()

    # --- Имя/Фамилия (Этап 6) ---

    def update_name_label(self):
        """Актуальные Имя и Фамилия в шапке профиля (Этап 6 + Этап 7)."""
        first = str(self.profile.get("first_name") or "").strip()
        last = str(self.profile.get("last_name") or "").strip()
        full = (first + " " + last).strip()
        nick = str(self.profile.get("nick") or "").strip()
        # Legacy-заглушки старой карточки и служебное «Мой профиль» не должны
        # протекать в подпись @nick (иначе после ввода Имени видно
        # «Иван Петров · @Избранное», а до ввода — «@Избранное» вместо подсказки).
        if nick in ("Избранное", "Избранное / Я", "Мой профиль"):
            nick = ""
        if nick:
            sub = f"@{nick}" if (not full or full == nick) else f"{full} · @{nick}"
        else:
            sub = full or "Имя и фамилия не заданы"
        self.full_name.setText(sub)
        self.full_name.setObjectName("title" if (full or nick) else "muted")
        self.full_name.style().unpolish(self.full_name)
        self.full_name.style().polish(self.full_name)
        # Крупный заголовок: Имя/Фамилия → ник → «Мой профиль»
        # (legacy «Избранное» как ник не показываем).
        self._header_title_full = store.profile_display_name(self.profile)
        self.header_title.setText(self._header_title_full)
        self._elide_header_title()
        self.render_badges()
        rb_name = getattr(self, "rb_name", None)
        if rb_name is not None:
            rb_name.setText(str(self._header_title_full or "Мой профиль"))

    def _elide_header_title(self):
        """Длинное имя/ник обрезается многоточием, а не ломает раскладку."""
        lbl = getattr(self, "header_title", None)
        if lbl is None:
            return
        text = getattr(self, "_header_title_full", None) or lbl.text()
        avail = max(60, lbl.width() - 4)
        fm = lbl.fontMetrics()
        lbl.setText(fm.elidedText(str(text), Qt.ElideRight, avail))

    def render_badges(self):
        """Перестраивает ряд тематических бейджей рядом с именем."""
        lay = getattr(self, "badge_layout", None)
        if lay is None:
            return
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        try:
            badges = badges_mod.get_badges(self.profile)
        except Exception:
            badges = []
        for b in badges:
            lay.addWidget(BadgeButton(b, on_activate=self._badge_activated))
        # компактные бейджи в мини-плашке режима чтения
        mini = getattr(self, "rb_badge_layout", None)
        if mini is not None:
            while mini.count():
                it = mini.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.deleteLater()
            for b in badges:
                mini.addWidget(BadgeButton(b, compact=True,
                                           on_activate=self._badge_activated))

    def _badge_activated(self, badge):
        bid = str((badge or {}).get("id") or "")
        url = str((badge or {}).get("url") or "")
        if url:
            QDesktopServices.openUrl(QUrl(url))
            return
        if bid == badges_mod.BADGE_MUSICIAN:
            try:
                self.open_music_full()
            except Exception:
                self.open_player_page()

    def open_badges_editor(self):
        dlg = BadgesDialog(self, self.window() or self)
        dlg.exec()

    def open_agent_dialog(self):
        dlg = AgentDialog(self.window() or self)
        dlg.exec()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        win = self.window()
        if win is not None:
            self.adapt_to_width(win.width())         # брейкпоинты по ширине окна
        self._elide_header_title()

    def edit_name(self):
        """Диалог редактирования Имени и Фамилии."""
        dlg = NameDialog(self.profile.get("first_name"),
                         self.profile.get("last_name"), self)
        if dlg.exec():
            self.set_name(dlg.first.text(), dlg.last.text())

    def set_name(self, first, last):
        """Сохранение Имени/Фамилии в локальный профиль и обновление шапки."""
        first = str(first or "").strip()[:30]
        last = str(last or "").strip()[:40]
        if (first == str(self.profile.get("first_name") or "")
                and last == str(self.profile.get("last_name") or "")):
            return
        self.profile["first_name"] = first
        self.profile["last_name"] = last
        store.save_profile(self.profile)
        self.update_name_label()
        self.refresh_friend_rows()
        self.sig.notify.emit("Имя и фамилия сохранены" if (first or last)
                             else "Имя и фамилия очищены")

    def refresh_friend_rows(self):
        """Карточки контактов в колонке «Друзья» перечитывают имена (Этап 7)."""
        for row in self.findChildren(FriendRow):
            row.refresh()

    def save_status(self, text):
        text = str(text or "").strip()[:60]
        if text and text != self.profile.get("status"):
            self.profile["status"] = text
            store.save_profile(self.profile)

    def status_emoji(self):
        """Эмодзи в статус профиля (вставляется текстом в combo)."""
        ch = EmojiPicker.pick(self)
        if ch:
            self.status.setFocus()
            self.status.lineEdit().insert(ch)

    def _open_settings_page(self):
        win = self.window()
        if win is not None and hasattr(win, "select"):
            win.select("settings")

    def _refresh_emblem_badge(self):
        em = store.get_profile_emblem(self.profile.get("emblem"))
        icon = em.get("icon") or ""
        if icon:
            self.emblem_lbl.setText(icon)
            tier = "Персонаж Hollow Smile" if em.get("tier") == "character" else "Бесплатный значок"
            self.emblem_lbl.setToolTip(f"{em.get('title')} ({tier})")
            self.emblem_lbl.show()
        else:
            self.emblem_lbl.hide()

    def _refresh_about_preview(self):
        txt = str(self.profile.get("about") or "").strip()
        if len(txt) > 90 or "\n" in txt:
            self.about_preview.setText(txt[:420] + ("…" if len(txt) > 420 else ""))
            self.about_preview.show()
        else:
            self.about_preview.hide()

    def menu_emblem(self):
        m = QMenu(self)
        m.addSection("Бесплатные значки")
        for eid, em in store.PROFILE_EMBLEMS.items():
            if em.get("tier") != "free":
                continue
            p = f"{em['icon']} " if em.get("icon") else ""
            a = m.addAction(f"{p}{em['title']}")
            a.setCheckable(True)
            a.setChecked((self.profile.get("emblem") or "none") == eid)
            a.triggered.connect(lambda _=False, k=eid: self.set_emblem(k))
        m.addSection("Персонаж (Hollow Smile)")
        for eid, em in store.PROFILE_EMBLEMS.items():
            if em.get("tier") != "character":
                continue
            a = m.addAction(f"{em['icon']} {em['title']}")
            a.setCheckable(True)
            a.setChecked((self.profile.get("emblem") or "none") == eid)
            a.triggered.connect(lambda _=False, k=eid: self.set_emblem(k))
        m.exec(self.btn_emblem.mapToGlobal(self.btn_emblem.rect().bottomLeft()))

    def set_emblem(self, emblem_id):
        self.profile["emblem"] = emblem_id if emblem_id in store.PROFILE_EMBLEMS else "none"
        store.save_profile(self.profile)
        self._refresh_emblem_badge()
        self.sig.notify.emit("Значок профиля обновлён")

    def open_about_editor(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Описание профиля (до 5000 символов)")
        dlg.resize(520, 340)
        vl = QVBoxLayout(dlg)
        ed = QTextEdit()
        ed.setPlainText(str(self.profile.get("about") or ""))
        vl.addWidget(ed, 1)
        cnt = label(f"{len(ed.toPlainText())} / {store.ABOUT_MAX_LEN}", "muted")
        def _chg():
            t = ed.toPlainText()
            if len(t) > store.ABOUT_MAX_LEN:
                ed.blockSignals(True)
                ed.setPlainText(t[:store.ABOUT_MAX_LEN])
                ed.blockSignals(False)
                t = ed.toPlainText()
            cnt.setText(f"{len(t)} / {store.ABOUT_MAX_LEN}")
        ed.textChanged.connect(_chg)
        row = QHBoxLayout()
        row.addWidget(cnt, 1)
        b1, b2 = QPushButton("Сохранить"), QPushButton("Отмена")
        b1.clicked.connect(dlg.accept)
        b2.clicked.connect(dlg.reject)
        row.addWidget(b1)
        row.addWidget(b2)
        vl.addLayout(row)
        if dlg.exec():
            txt = ed.toPlainText()[:store.ABOUT_MAX_LEN]
            self.profile["about"] = txt
            store.save_profile(self.profile)
            self.about.setText(txt.replace("\n", " "))
            self._refresh_about_preview()
            self.sig.notify.emit("Описание сохранено")

    def save_about(self):
        text = self.about.text().strip()[:store.ABOUT_MAX_LEN]
        if text != self.profile.get("about"):
            self.profile["about"] = text
            store.save_profile(self.profile)
            self._refresh_about_preview()

    def save_offset(self, value):
        spec = dict(self.profile.get("cover") or {})
        if spec.get("kind") in ("image", "video") and int(spec.get("offset") or 0) != value:
            spec["offset"] = int(value)
            self.profile["cover"] = spec
            store.save_profile(self.profile)
            self.cover.set_spec(spec)

    # --- Меню оформления ---

    def menu_cover(self):
        m = QMenu(self)
        for key, (name, _c) in COVER_GRADIENTS.items():
            a = m.addAction(name)
            a.triggered.connect(lambda _=False, k=key:
                                self.set_cover({"kind": "gradient", "value": k}))
        m.addSeparator()
        img = m.addAction("Своя картинка…")
        img.triggered.connect(self.cover_image)
        vid = m.addAction("🎬 Видео на обложку…")
        vid.triggered.connect(self.cover_video)
        m.exec(self.btn_cover.mapToGlobal(self.btn_cover.rect().bottomLeft()))

    def cover_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Картинка обложки", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.set_cover({"kind": "image", "path": path, "offset": 0})

    def cover_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Видео для обложки", os.path.expanduser("~"),
            "Видео и GIF (*.mp4 *.webm *.mkv *.mov *.avi *.gif)")
        if path:
            try:
                import shutil
                media_dir = os.path.join(paths.home_dir(), "profile_media")
                os.makedirs(media_dir, exist_ok=True)
                ext = os.path.splitext(path)[1].lower() or ".mp4"
                dest = os.path.join(media_dir, f"cover_video{ext}")
                if os.path.abspath(path) != os.path.abspath(dest):
                    shutil.copy2(path, dest)
                path = dest
            except Exception:
                pass
            self.set_cover({"kind": "video", "path": path, "offset": 0})

    def set_cover(self, spec):
        self.profile["cover"] = spec
        store.save_profile(self.profile)
        self.cover.set_spec(spec)
        is_img = spec.get("kind") in ("image", "video")
        self.set_offset_visible(is_img)
        if is_img:
            self.offset.blockSignals(True)
            self.offset.setValue(int(spec.get("offset") or 0))
            self.offset.blockSignals(False)
        self.sig.notify.emit("Обложка обновлена")

    def menu_avatar(self):
        m = QMenu(self)
        st = m.addAction("Стикер Hollow Smile…")
        st.triggered.connect(self.avatar_sticker)
        img = m.addAction("Своя картинка…")
        img.triggered.connect(self.avatar_image)
        m.exec(self.btn_avatar.mapToGlobal(self.btn_avatar.rect().bottomLeft()))

    def avatar_sticker(self):
        chosen = StickerPicker.pick(self, emoji=False)   # аватар — только образ
        if chosen:
            self.set_avatar({"kind": "sticker", **chosen})

    def avatar_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Картинка аватара", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.set_avatar({"kind": "image", "path": path})

    def set_avatar(self, spec):
        self.profile["avatar"] = spec
        store.save_profile(self.profile)
        self.avatar.set_spec(spec)
        self.sig.notify.emit("Аватар обновлён")

    def menu_frame(self):
        m = QMenu(self)
        for key, name in FRAMES.items():
            a = m.addAction(name)
            a.triggered.connect(lambda _=False, k=key: self.set_frame(k))
        m.exec(self.btn_frame.mapToGlobal(self.btn_frame.rect().bottomLeft()))

    def set_frame(self, key):
        self.profile["frame"] = key
        store.save_profile(self.profile)
        self.avatar.set_frame(key)
        self.sig.notify.emit(f"Рамка: {FRAMES.get(key, key)}")

    # --- Записи на стене ---

    def attach_sticker(self):
        chosen = StickerPicker.pick(self)
        if not chosen:
            return
        if chosen.get("pack") == "emoji":
            # обычное эмодзи — сразу текстом в запись
            self.composer.insertPlainText(str(chosen.get("id")))
            self.composer.setFocus()
            return
        self._post_sticker = chosen
        self.update_attach_preview()

    def attach_track(self):
        st = player.status()
        if not st.get("title"):
            self.sig.notify.emit("Сейчас ничего не играет")
            return
        self._post_track = {
            "title": st.get("title") or "",
            "artist": st.get("artist") or "",
            "url": st.get("url") or "",
            "source": st.get("source") or "",
        }
        self.update_attach_preview()

    def clear_attach(self):
        self._post_sticker = None
        self._post_track = None
        self.update_attach_preview()

    def update_attach_preview(self):
        if self._post_sticker:
            path = ar.sticker_path(self._post_sticker.get("pack"),
                                   self._post_sticker.get("id"))
            pm = QPixmap(path) if path else QPixmap()
            if not pm.isNull():
                self.att_sticker_lbl.setPixmap(pm.scaled(30, 30, Qt.KeepAspectRatio,
                                                         Qt.SmoothTransformation))
            self.att_sticker_lbl.setVisible(not pm.isNull())
            self.att_lbl.setText("стикер прикреплён")
        elif self._post_track:
            self.att_sticker_lbl.clear()
            self.att_lbl.setText("♪ " + self._post_track["title"] +
                                 (" — " + self._post_track["artist"]
                                  if self._post_track["artist"] else ""))
        else:
            self.att_sticker_lbl.clear()
            self.att_lbl.setText("")
        self.att_clear.setVisible(bool(self._post_sticker or self._post_track))

    def publish(self):
        text = self.composer.toPlainText().strip()
        if not text and not self._post_sticker and not self._post_track:
            self.sig.notify.emit("Запись пуста — добавь текст, стикер или трек")
            return
        post = {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "text": text[:2000],
            "sticker": dict(self._post_sticker) if self._post_sticker else None,
            "track": dict(self._post_track) if self._post_track else None,
            "reactions": {},
        }
        self.profile["posts"].insert(0, post)
        store.save_profile(self.profile)
        self.composer.clear()
        self.clear_attach()
        self._anim_first = True
        self.render_feed()
        self.sig.notify.emit("Запись опубликована на стене")

    def delete_post(self, pid):
        self.profile["posts"] = [p for p in self.profile["posts"]
                                 if str(p.get("id")) != str(pid)]
        store.save_profile(self.profile)
        self.render_feed()
        self.sig.notify.emit("Запись удалена")

    def react(self, pid, key):
        for p in self.profile["posts"]:
            if str(p.get("id")) == str(pid):
                reactions = p.get("reactions")
                if not isinstance(reactions, dict):
                    reactions = {}
                reactions[key] = int(reactions.get(key) or 0) + 1
                p["reactions"] = reactions
                break
        store.save_profile(self.profile)
        self.render_feed()

    def add_reaction(self, pid):
        chosen = StickerPicker.pick(self)
        if chosen:
            self.react(pid, ar.sticker_key(chosen.get("pack"), chosen.get("id")))

    def play_post_track(self, post):
        t = post.get("track")
        if t and t.get("url"):
            self.sig.play_tracks.emit([t], 0)
        else:
            self.sig.notify.emit("У трека нет ссылки")

    # --- Отрисовка стены ---

    def _in_feed(self, w):
        """Карточки правой колонки живут в ленте на узком окне (Этап 7)
        и не должны удаляться вместе с записями стены."""
        return any(w is c for c in self._col_cards)

    def render_feed(self):
        # чистим только записи стены: карточки колонки (narrow) не трогаем
        i = 0
        while i < self.feed.count():
            it = self.feed.itemAt(i)
            w = it.widget()
            if w is None or self._in_feed(w):
                i += 1
                continue
            self.feed.takeAt(i)
            w.deleteLater()
        posts = self.profile.get("posts") or []
        self._wall_post_count = len(posts)
        if not posts:
            empty = label("На стене пока пусто — опубликуй первую запись", "muted")
            self.feed.insertWidget(0, empty)
            self._on_posts_count_changed()
            return
        self._on_posts_count_changed()
        animate = getattr(self, "_anim_first", False)
        self._anim_first = False
        first = None
        for post in reversed(posts):        # новые записи — сверху
            card_w = self.build_post(post)
            self.feed.insertWidget(0, card_w)
            if first is None:
                first = card_w
        if animate and first is not None:
            anim.fade_in(first, 180)         # плавное появление новой записи

    def build_post(self, post):
        c = card("postCard")
        vl = QVBoxLayout(c)
        vl.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label(store.profile_display_name(self.profile), "title"))
        head.addWidget(label(fmt_date(post.get("ts")), "wallHint"))
        head.addStretch(1)
        if post.get("own", True):
            del_btn = QPushButton("✕ Удалить")
            del_btn.setObjectName("delPost")
            del_btn.clicked.connect(lambda _=False, pid=post.get("id"):
                                    self.delete_post(pid))
            head.addWidget(del_btn)
        vl.addLayout(head)
        if post.get("text"):
            vl.addWidget(label(post["text"], None, True))
        if post.get("sticker"):
            path = ar.sticker_path(post["sticker"].get("pack"),
                                   post["sticker"].get("id"))
            if path and os.path.isfile(path):
                pm = QPixmap(path)
                lbl = QLabel()
                lbl.setPixmap(pm.scaledToHeight(128, Qt.SmoothTransformation))
                vl.addWidget(lbl)
        if post.get("track"):
            t = post["track"]
            tb = QPushButton("▶ " + (t.get("title") or "Без названия") +
                             (" — " + t["artist"] if t.get("artist") else ""))
            tb.clicked.connect(lambda _=False, p=post: self.play_post_track(p))
            vl.addWidget(tb)
        # реакции-стикеры и обычные эмодзи
        rrow = QHBoxLayout()
        reactions = post.get("reactions") or {}
        for key in sorted(reactions, key=lambda k: -reactions[k]):
            pack, sid = ar.parse_key(key)
            path = None if pack == "emoji" else ar.sticker_path(pack, sid)
            if pack != "emoji" and not path:
                continue
            chip = QPushButton(f"{sid} {reactions[key]}" if pack == "emoji"
                               else str(reactions[key]))
            chip.setObjectName("chip")
            if path:
                chip.setIcon(QIcon(QPixmap(path).scaled(20, 20, Qt.KeepAspectRatio,
                                                         Qt.SmoothTransformation)))
                chip.setIconSize(QSize(20, 20))
            chip.setToolTip("Ещё раз!")
            chip.clicked.connect(lambda _=False, pid=post.get("id"), k=key:
                                 self.react(pid, k))
            rrow.addWidget(chip)
        add = QPushButton("＋ Реакция")
        add.setObjectName("chip")
        add.clicked.connect(lambda _=False, pid=post.get("id"):
                            self.add_reaction(pid))
        rrow.addWidget(add)
        rrow.addStretch(1)
        vl.addLayout(rrow)
        return c

    # --- Компактный режим чтения стены (плавное скрытие шапки/колонки) ---

    _QWIDGET_MAX = 16777215

    def _build_reading_bar(self, left_layout):
        """Тонкая плашка, появляющаяся сверху стены в режиме чтения."""
        self.reading_bar = QFrame()
        self.reading_bar.setObjectName("readingBar")
        self.reading_bar.setMaximumHeight(0)
        self.reading_bar.hide()
        rb = QHBoxLayout(self.reading_bar)
        rb.setContentsMargins(12, 4, 12, 4)
        rb.setSpacing(9)
        self.rb_avatar = Avatar(30)
        rb.addWidget(self.rb_avatar, 0, Qt.AlignVCenter)
        self.rb_name = QLabel("Мой профиль")
        self.rb_name.setObjectName("readingName")
        rb.addWidget(self.rb_name, 0, Qt.AlignVCenter)
        self.rb_badge_host = QWidget()
        self.rb_badge_layout = QHBoxLayout(self.rb_badge_host)
        self.rb_badge_layout.setContentsMargins(0, 0, 0, 0)
        self.rb_badge_layout.setSpacing(3)
        rb.addWidget(self.rb_badge_host, 0, Qt.AlignVCenter)
        self.rb_wall = QLabel("Стена (0)")
        self.rb_wall.setObjectName("readingWall")
        rb.addWidget(self.rb_wall, 0, Qt.AlignVCenter)
        rb.addStretch(1)
        self.rb_top = QPushButton("↑ Наверх к профилю")
        self.rb_top.setObjectName("chip")
        self.rb_top.setCursor(Qt.PointingHandCursor)
        self.rb_top.clicked.connect(self.scroll_wall_to_top)
        rb.addWidget(self.rb_top, 0, Qt.AlignVCenter)
        left_layout.addWidget(self.reading_bar)
        self._style_reading_bar()

    def _style_reading_bar(self):
        bar = getattr(self, "reading_bar", None)
        if bar is None:
            return
        try:
            t = current_theme() or {}
        except Exception:
            t = {}
        ink = t.get("panel2") or t.get("panel") or "#21151B"
        gold = t.get("gold") or "#D4B06A"
        bone = t.get("bone") or "#ECE2D2"
        ash = t.get("ash") or "#A99B90"
        bar.setStyleSheet(
            f"QFrame#readingBar {{ background: {ink}; border: 1px solid {gold}55;"
            " border-radius: 12px; }"
            f"QLabel#readingName {{ color: {bone}; font-size: 13px; font-weight: 700; }}"
            f"QLabel#readingWall {{ color: {ash}; font-size: 11px; }}"
        )

    def _opacity_effect(self, widget):
        eff = self._chrome_effects.get(id(widget))
        if eff is None:
            eff = QGraphicsOpacityEffect(widget)
            eff.setOpacity(1.0)
            widget.setGraphicsEffect(eff)
            self._chrome_effects[id(widget)] = eff
        return eff

    def _sync_reading_bar(self):
        n = int(getattr(self, "_wall_post_count", 0) or 0)
        lbl = getattr(self, "rb_wall", None)
        if lbl is not None:
            lbl.setText(f"Стена ({n})")
        name = getattr(self, "_header_title_full", None) or self.header_title.text()
        if getattr(self, "rb_name", None) is not None:
            self.rb_name.setText(str(name or "Мой профиль"))
        av = getattr(self, "rb_avatar", None)
        if av is not None:
            try:
                av.set_spec(self.profile.get("avatar"))
                av.set_frame(self.profile.get("frame"))
            except Exception:
                pass

    def _on_posts_count_changed(self):
        self._sync_reading_bar()
        # Посты удалили и их стало <= 5 — плавно возвращаем полный вид,
        # чтобы не оставить шапку/колонку схлопнутыми.
        if self._wall_post_count <= 5 and getattr(self, "_reading_mode", False):
            self.set_reading_mode(False)

    def _on_wall_scroll(self, value):
        # Гистерезис + защита от дребезга: пока идёт анимация высоты/ширины
        # или программный скролл наверх, значение не может повторно переключить
        # режим (схлопывание находится вне feed_scroll, но на всякий случай
        # исключаем и обратную связь от изменения высоты области просмотра).
        if (getattr(self, "_chrome_busy", False)
                or getattr(self, "_restoring_scroll", False)
                or time.monotonic() < getattr(self, "_scroll_settle_until", 0.0)):
            return
        if self._reading_mode:
            if value < self.READ_EXIT:
                self.set_reading_mode(False)
        elif self._wall_post_count > 5 and value > self.READ_ENTER:
            self.set_reading_mode(True)

    def _header_widgets(self):
        out = []
        for name in ("profile_head", "composer_card"):
            w = getattr(self, name, None)
            if isinstance(w, QWidget):
                out.append(w)
        return out

    def _right_panel(self):
        rc = getattr(self, "right_col", None)
        if rc is None:
            return None
        # В узком режиме Этапа 7 правая колонка убрана, карточки переехали в ленту.
        if getattr(self, "_bp_mode", None) == "narrow":
            return None
        return rc

    def set_reading_mode(self, on):
        on = bool(on)
        if on == getattr(self, "_reading_mode", False) and not self._chrome_busy:
            return
        self._reading_mode = on
        self._chrome_busy = True
        old = getattr(self, "_chrome_group", None)
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass

        group = QParallelAnimationGroup(self)
        # Длительность группы определяется дочерними анимациями; общий setDuration
        # у QAnimationGroup отсутствует в Qt.
        ease = QEasingCurve(QEasingCurve.OutCubic)

        def add_fade(widget, start, end):
            eff = self._opacity_effect(widget)
            eff.setOpacity(start)
            a = QPropertyAnimation(eff, b"opacity", self)
            a.setDuration(self.READ_DURATION)
            a.setEasingCurve(ease)
            a.setStartValue(float(start))
            a.setEndValue(float(end))
            group.addAnimation(a)
            return eff

        if on:
            self._sync_reading_bar()
            # Верхний блок профиля + форма поста: maximumHeight и opacity → 0.
            for w in self._header_widgets():
                if w.isHidden():
                    w.show()
                h = max(1, int(w.height()))
                self._chrome_heights[id(w)] = h
                w.setMaximumHeight(h)
                add_fade(w, 1.0, 0.0)
                ah = QPropertyAnimation(w, b"maximumHeight", self)
                ah.setDuration(self.READ_DURATION)
                ah.setEasingCurve(ease)
                ah.setStartValue(h)
                ah.setEndValue(0)
                group.addAnimation(ah)
            # Правая колонка: maximumWidth и opacity → 0.
            rc = self._right_panel()
            if rc is not None:
                rc.show()
                w0 = max(1, int(rc.width() or rc.maximumWidth() or 250))
                self._right_width = w0
                rc.setMinimumWidth(0)
                rc.setMaximumWidth(w0)
                add_fade(rc, 1.0, 0.0)
                aw = QPropertyAnimation(rc, b"maximumWidth", self)
                aw.setDuration(self.READ_DURATION)
                aw.setEasingCurve(ease)
                aw.setStartValue(w0)
                aw.setEndValue(0)
                group.addAnimation(aw)
            # Мини-плашка: плавно разворачивается по высоте и проявляется.
            bar = self.reading_bar
            bar.show()
            bar.setMaximumHeight(0)
            add_fade(bar, 0.0, 1.0)
            bh = QPropertyAnimation(bar, b"maximumHeight", self)
            bh.setDuration(self.READ_DURATION)
            bh.setEasingCurve(ease)
            bh.setStartValue(0)
            bh.setEndValue(46)
            group.addAnimation(bh)
        else:
            # Возврат верхнего блока.
            for w in self._header_widgets():
                w.show()
                h = int(self._chrome_heights.get(id(w)) or 0)
                if h <= 1:
                    h = max(1, int(w.sizeHint().height()))
                w.setMaximumHeight(0)
                add_fade(w, 0.0, 1.0)
                ah = QPropertyAnimation(w, b"maximumHeight", self)
                ah.setDuration(self.READ_DURATION)
                ah.setEasingCurve(ease)
                ah.setStartValue(0)
                ah.setEndValue(h)
                group.addAnimation(ah)
            # Возврат правой колонки.
            rc = self._right_panel()
            if rc is not None:
                rc.show()
                w0 = int(getattr(self, "_right_width", 250) or 250)
                rc.setMinimumWidth(0)
                rc.setMaximumWidth(0)
                add_fade(rc, 0.0, 1.0)
                aw = QPropertyAnimation(rc, b"maximumWidth", self)
                aw.setDuration(self.READ_DURATION)
                aw.setEasingCurve(ease)
                aw.setStartValue(0)
                aw.setEndValue(w0)
                group.addAnimation(aw)
            # Плашка сворачивается и исчезает.
            bar = self.reading_bar
            add_fade(bar, 1.0, 0.0)
            bh = QPropertyAnimation(bar, b"maximumHeight", self)
            bh.setDuration(self.READ_DURATION)
            bh.setEasingCurve(ease)
            bh.setStartValue(46)
            bh.setEndValue(0)
            group.addAnimation(bh)

        def _finished():
            self._chrome_busy = False
            # Схлопывание шапки меняет высоту области стены, из-за чего Qt может
            # программно зажать scroll-значение. Даём layout'у устаканиться и
            # игнорируем эти ложные valueChanged чуть дольше анимации.
            self._scroll_settle_until = time.monotonic() + 0.30
            bar_eff = self._chrome_effects.get(id(self.reading_bar))
            if self._reading_mode:
                for w in self._header_widgets():
                    w.hide()
                rc = self._right_panel()
                if rc is not None:
                    rc.hide()
                self.reading_bar.setMaximumHeight(46)
                if bar_eff is not None:
                    bar_eff.setOpacity(1.0)
            else:
                for w in self._header_widgets():
                    w.show()
                    w.setMaximumHeight(self._QWIDGET_MAX)
                    eff = self._chrome_effects.get(id(w))
                    if eff is not None:
                        eff.setOpacity(1.0)
                rc = self._right_panel()
                if rc is not None:
                    # Сначала возвращаем ограничения/непрозрачность, а видимость
                    # ниже применяем с учётом панели сервисов (_col_visible).
                    rc.setMinimumWidth(0)
                    rc.setMaximumWidth(self._QWIDGET_MAX)
                    rc.setFixedWidth(int(getattr(self, "_right_width", 250) or 250))
                    eff = self._chrome_effects.get(id(rc))
                    if eff is not None:
                        eff.setOpacity(1.0)
                try:
                    self._apply_col_visibility()
                except Exception:
                    if rc is not None:
                        rc.show()
                self.reading_bar.hide()
                self.reading_bar.setMaximumHeight(0)
                if bar_eff is not None:
                    bar_eff.setOpacity(1.0)

        group.finished.connect(_finished)
        self._chrome_group = group
        group.start()

    def scroll_wall_to_top(self):
        """Кнопка мини-плашки: возвращает полный профиль и плавно крутит
        стену к началу."""
        bar = self.feed_scroll.verticalScrollBar()
        self._restoring_scroll = True
        try:
            self.set_reading_mode(False)
        except Exception:
            pass
        anim = QPropertyAnimation(bar, b"value", self)
        anim.setDuration(320)
        anim.setEasingCurve(QEasingCurve(QEasingCurve.OutCubic))
        anim.setStartValue(int(bar.value()))
        anim.setEndValue(0)

        def _clear_guard():
            self._restoring_scroll = False

        anim.finished.connect(_clear_guard)
        anim.start()
        self._scroll_top_anim = anim

    # --- Этап 6: плашки «МУЗЫКА» и «ГРУППЫ» правой колонки ---

    def _build_music_card(self):
        """Плашка «МУЗЫКА» — личный плейлист профиля."""
        c = card()
        ml = QVBoxLayout(c)
        ml.setSpacing(6)
        h = QHBoxLayout()
        h.setSpacing(7)
        h.addWidget(label("♫", "gold"))
        h.addWidget(label("МУЗЫКА", "gold"))
        h.addStretch(1)
        add = QPushButton("+ Добавить")
        add.setObjectName("chip")
        add.setToolTip("Загрузить аудиофайлы (.mp3, .flac, .ogg, .wav) "
                       "в личную музыку профиля")
        # Важно: clicked испускает bool (checked), а add_music(files) принимает
        # список путей — прямое соединение передало бы False в files и диалог
        # не открылся бы (Этап 7, реальный клик мышью).
        add.clicked.connect(lambda _checked=False: self.add_music())
        self.btn_music_add = add
        h.addWidget(add)
        # Задача 3: вход в полноценный плеер/очередь теперь живёт в Профиле.
        open_player = QPushButton("▶ Плеер")
        open_player.setObjectName("chip")
        open_player.setToolTip("Открыть плеер, очередь и источники музыки")
        open_player.clicked.connect(lambda _checked=False: self.open_player_page())
        self.btn_open_player = open_player
        h.addWidget(open_player)
        for txt, key in [("♫ Плейлисты", "playlists"), ("⚯ Источники", "sources")]:
            btn = QPushButton(txt)
            btn.setObjectName("chip")
            btn.clicked.connect(lambda _=False, k=key: self.window().select(k) if hasattr(self.window(), "select") else None)
            h.addWidget(btn)
        ml.addLayout(h)
        self.music_list = QVBoxLayout()
        self.music_list.setSpacing(4)
        ml.addLayout(self.music_list, 1)
        self.music_hint = label("Пока пусто — добавь аудиофайлы", "wallHint", True)
        ml.addWidget(self.music_hint)
        self.music_more = QPushButton("Открыть полный список →")
        self.music_more.setObjectName("nav")
        self.music_more.clicked.connect(self.open_music_full)
        ml.addWidget(self.music_more)
        return c

    def _build_groups_card(self):
        """Плашка «ГРУППЫ» — локальные сообщества и блоги."""
        c = card()
        gl = QVBoxLayout(c)
        gl.setSpacing(6)
        h = QHBoxLayout()
        h.setSpacing(7)
        h.addWidget(label("◈", "gold"))
        h.addWidget(label("ГРУППЫ", "gold"))
        h.addStretch(1)
        add = QPushButton("+ Создать")
        add.setObjectName("chip")
        add.setToolTip("Создать локальную группу: название, описание, аватар")
        add.clicked.connect(self.create_group)
        self.btn_group_add = add
        h.addWidget(add)
        gl.addLayout(h)
        self.groups_list = QVBoxLayout()
        self.groups_list.setSpacing(4)
        gl.addLayout(self.groups_list, 1)
        self.groups_hint = label("Локальные сообщества: стена и записи", "wallHint", True)
        gl.addWidget(self.groups_hint)
        return c

    def render_music(self):
        """Компактный список треков профиля (первые 5, клик — плеер)."""
        while self.music_list.count():
            it = self.music_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        tracks = list(self.profile.get("music") or [])
        for t in tracks[:5]:
            alive = store.profile_music_alive(t)
            title = str(t.get("title") or "Без названия")
            if t.get("artist"):
                title += " — " + str(t["artist"])
            row_w = ColRow(title,
                           "файл недоступен" if not alive else "локальный файл")
            row_w.clicked.connect(lambda _=False, tt=t: self.play_music(tt))
            self.music_list.addWidget(row_w)
        self.music_hint.setText(
            f"{len(tracks)} треков · клик — воспроизведение"
            if tracks else "Пока пусто — добавь аудиофайлы")
        self.music_more.setVisible(bool(tracks))

    def add_music(self, files=None):
        """+ Добавить: загрузка локальных аудиофайлов в личную музыку
        (копируются в папку профиля profile_music/)."""
        # Защита от сигнала clicked(bool): bool не является списком путей.
        if files is not None and not isinstance(files, (list, tuple)):
            files = None
        if files is None:
            files, _ = QFileDialog.getOpenFileNames(
                self, "Добавить в личную музыку", os.path.expanduser("~"),
                "Аудиофайлы (*.mp3 *.flac *.ogg *.wav *.m4a *.opus *.aac *.mp4 *.webm *.m4a *.opus *.aac *.mp4 *.webm);;Все файлы (*)")
        if not files:
            return
        added = store.profile_add_music(self.profile, files)
        store.save_profile(self.profile)
        self.render_music()
        self.sig.notify.emit(
            f"Добавлено в личную музыку: {len(added)}" if added
            else "Ничего не добавлено (форматы: mp3, flac, ogg, wav, m4a, mp4, m4a, mp4)")

    def open_player_page(self):
        """Открывает страницу плеера/очереди и при необходимости загружает туда треки профиля."""
        q = player.load_queue()
        tracks = [t for t in (self.profile.get("music") or []) if store.profile_music_alive(t)]
        if not (q.get("items") or []) and tracks:
            self.sig.play_tracks.emit(tracks, 0)
        win = self.window()
        select = getattr(win, "select", None)
        if callable(select):
            select("queue")

    def play_music(self, track):
        """Клик по треку — воспроизведение всей личной музыки начиная с выбранного трека."""
        if not store.profile_music_alive(track):
            self.sig.notify.emit("Файл трека недоступен")
            return
        tracks = [t for t in (self.profile.get("music") or []) if store.profile_music_alive(t)]
        if not tracks:
            self.sig.play_tracks.emit([track], 0)
            return
        tid = str((track or {}).get("id") or "")
        idx = next((i for i, x in enumerate(tracks) if str(x.get("id") or "") == tid), 0)
        self.sig.play_tracks.emit(tracks, idx)

    def remove_music(self, track):
        key = str((track or {}).get("id") or "")
        self.profile["music"] = [t for t in self.profile.get("music") or []
                                 if str(t.get("id")) != key]
        store.save_profile(self.profile)
        self.render_music()
        self.sig.notify.emit("Трек убран из личной музыки")

    def open_music_full(self):
        """Полный список личной музыки (отдельный диалог)."""
        dlg = MusicFullDialog(self, self.window())
        dlg.exec()

    def render_groups(self):
        """Список созданных групп в плашке (клик — страница блога)."""
        while self.groups_list.count():
            it = self.groups_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        groups = list(self.profile.get("groups") or [])
        for g in groups[:5]:
            sub = str(g.get("desc") or "").strip()
            if not sub:
                sub = f"записей: {len(g.get('posts') or [])}"
            elif len(sub) > 46:            # описание обрезается с многоточием
                sub = sub[:45] + "…"
            row_w = ColRow(str(g.get("name") or "Группа"), sub)
            row_w.setToolTip(str(g.get("desc") or "Открыть страницу группы"))
            row_w.clicked.connect(
                lambda _=False, gid=str(g.get("id")): self.sig.open_group.emit(gid))
            self.groups_list.addWidget(row_w)
        self.groups_hint.setText(
            f"{len(groups)} групп · клик — открыть блог"
            if groups else "Пока пусто — создай первую группу")

    def create_group(self):
        """+ Создать: диалог названия/описания/аватара → локальная группа."""
        dlg = GroupDialog(self)
        if not dlg.exec():
            return
        name = dlg.name.text().strip()
        if not name:
            self.sig.notify.emit("У группы должно быть название")
            return
        gid = store.profile_create_group(self.profile, name,
                                         dlg.desc.toPlainText().strip(),
                                         dlg.avatar_path)
        store.save_profile(self.profile)
        self.render_groups()
        self.sig.notify.emit(f"Группа «{name}» создана")
        self.sig.open_group.emit(gid)       # сразу открываем страницу блога

    # --- Перезагрузка ---

    def reload(self):
        self.profile = store.load_profile()
        if self.nick.text() != self.profile.get("nick"):
            self.nick.setText(self.profile.get("nick") or "")
        status = self.profile.get("status") or STATUSES[0]
        self.status.blockSignals(True)
        if status in STATUSES:
            self.status.setCurrentIndex(STATUSES.index(status))
        else:
            self.status.setEditText(status)     # свой статус (с эмодзи)
        self.status.blockSignals(False)
        if self.about.text() != (self.profile.get("about") or ""):
            self.about.setText(self.profile.get("about") or "")
        self._refresh_about_preview()
        self._refresh_emblem_badge()
        self.cover.set_spec(self.profile.get("cover"))
        self.avatar.set_spec(self.profile.get("avatar"))
        self.avatar.set_frame(self.profile.get("frame"))
        rb_av = getattr(self, "rb_avatar", None)
        if rb_av is not None:
            rb_av.set_spec(self.profile.get("avatar"))
            rb_av.set_frame(self.profile.get("frame"))
        self._sync_reading_bar()
        is_img = (self.profile.get("cover") or {}).get("kind") == "image"
        self.set_offset_visible(is_img)
        if is_img:
            self.offset.blockSignals(True)
            self.offset.setValue(int(self.profile["cover"].get("offset") or 0))
            self.offset.blockSignals(False)
        self.render_feed()
        self.update_name_label()             # Этап 6: Имя/Фамилия в шапке
        self.refresh_friend_rows()           # Этап 7: актуальные имена в «Друзьях»
        self.render_music()                  # Этап 6: плашка «Музыка»
        self.render_groups()                 # Этап 6: плашка «Группы»

    def refresh_theme(self):
        self.cover.update()
        self.avatar.update()
        self._refresh_friends_icon()
        self._style_reading_bar()
        rb = getattr(self, "reading_bar", None)
        if rb is not None:
            rb.update()
