"""Вкладки «Профиль» и «Чат»: VK-подобная обложка, аватар-стикер, рамки,
стена с записями и реакциями-стикерами, колонка «Друзья» и личные сообщения.

Всё состояние живёт локально в ~/.local/share/nocturne/profile.json.
"""
import os
import time
import uuid

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, QTimer
from PySide6.QtGui import (QColor, QIcon, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPolygonF, QPixmap)
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListView, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QScrollArea, QSlider, QTextEdit,
                               QVBoxLayout, QWidget, QFileDialog)

from core import assets_registry as ar
from core import player, store
from desktop.views import BasePage, card, fmt_date, label

# --- Константы ---

COVER_GRADIENTS = {
    "blood": ("Кровавый закат", ("#3A0F16", "#7A1F2E", "#16090C")),
    "gold": ("Золотой ритуал", ("#2A1E0B", "#6B4E1E", "#14100A")),
    "night": ("Ночная мгла", ("#0D1118", "#22303F", "#0A0E14")),
    "velvet": ("Бархатная ночь", ("#241230", "#432456", "#160D1C")),
}

FRAMES = {
    "blood": "Кровавая луна",
    "gothic": "Готика",
    "neon": "Неон",
    "none": "Без рамки",
}

STATUSES = ["В сети", "Слушает ритуал", "В игре: Hollow Smile"]

FRIENDS = [
    {"id": "me", "name": "Избранное / Я", "state": "online", "note": "В сети"},
    {"id": "guide", "name": "Hollow Guide", "state": "game", "note": "В игре: Hollow Smile"},
]

GUIDE_STICKERS = [
    ("hollow_smile_solo", "01_privet"),
    ("hollow_smile_solo", "16_ulybnis"),
    ("hollow_smile_solo", "19_hollow_smile"),
    ("hollow_smile_duo", "01_nu_privet"),
]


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
        if self.spec.get("kind") == "image":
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
        if self.spec.get("kind") == "image" and self._img_pm is not None:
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


# --- Аватар с рамкой ---

class Avatar(QWidget):
    SIZE = 136

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.spec = {"kind": "sticker", "pack": "hollow_smile_solo", "id": "19_hollow_smile"}
        self.frame = "blood"
        self._pm_path = None
        self._pm = None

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
        w = self.SIZE
        inset = 8.0
        img_r = QRectF(inset, inset, w - 2 * inset, w - 2 * inset)
        ring_r = QRectF(4, 4, w - 8, w - 8)
        # картинка со скруглением
        clip = QPainterPath()
        clip.addRoundedRect(img_r, 18, 18)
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

        t = _theme()
        if self.frame == "blood":
            p.setPen(QPen(QColor("#A63A4A"), 4))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(ring_r, 24, 24)
            # золотой полумесяц на верхней кромке
            cres = QPainterPath()
            cres.addEllipse(QRectF(w / 2 - 9, 4 - 9, 18, 18))
            cres.addEllipse(QRectF(w / 2 - 4, 4 - 12, 18, 18))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#D4B06A"))
            p.drawPath(cres)
        elif self.frame == "gothic":
            p.setPen(QPen(QColor("#D4B06A"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(ring_r, 24, 24)
            p.setPen(QPen(QColor(t["glow"]), 1.5))
            p.drawRoundedRect(ring_r.adjusted(4, 4, -4, -4), 20, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#D4B06A"))
            for cx, cy in ((w / 2, ring_r.top()), (w / 2, ring_r.bottom()),
                           (ring_r.left(), w / 2), (ring_r.right(), w / 2)):
                p.drawPolygon(QPolygonF([QPointF(cx, cy - 5), QPointF(cx + 5, cy),
                                         QPointF(cx, cy + 5), QPointF(cx - 5, cy)]))
        elif self.frame == "neon":
            glow_c = QColor("#46E0FF")
            glow_c.setAlpha(70)
            p.setPen(QPen(glow_c, 9))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(ring_r, 24, 24)
            p.setPen(QPen(QColor("#46E0FF"), 3))
            p.drawRoundedRect(ring_r, 24, 24)
            p.setPen(QPen(QColor("#FF4DD8"), 3))
            p.drawArc(ring_r, 35 * 16, 50 * 16)
            p.drawArc(ring_r, 215 * 16, 50 * 16)
        # "none" — без рамки
        p.end()


# --- Выбор стикера ---

class StickerPicker(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Стикер")
        self.chosen = None
        lay = QVBoxLayout(self)
        lay.addWidget(label("Hollow Smile — 32 стикера", "gold"))
        self.listw = QListWidget()
        self.listw.setViewMode(QListView.IconMode)
        self.listw.setIconSize(QSize(64, 64))
        self.listw.setGridSize(QSize(92, 100))
        self.listw.setResizeMode(QListView.Adjust)
        self.listw.setMovement(QListView.Static)
        self.listw.setWrapping(True)
        for s in ar.all_stickers():
            pm = QPixmap(s["path"]).scaled(64, 64, Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation)
            item = QListWidgetItem(QIcon(pm), s["title"])
            item.setData(Qt.UserRole, {"pack": s["pack"], "id": s["id"]})
            item.setToolTip(f"{s['packName']} · {s['title']}")
            item.setTextAlignment(Qt.AlignHCenter)
            self.listw.addItem(item)
        self.listw.itemClicked.connect(self._pick)
        lay.addWidget(self.listw, 1)
        self.resize(620, 520)

    def _pick(self, item):
        self.chosen = item.data(Qt.UserRole)
        self.accept()

    @staticmethod
    def pick(parent=None):
        dlg = StickerPicker(parent)
        if dlg.exec() == QDialog.Accepted:
            return dlg.chosen
        return None


# --- Профиль ---

class ProfilePage(BasePage):
    title = "Профиль"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Мой профиль", "Обложка · аватар · рамка · стена · друзья")
        self.profile = store.load_profile()
        self._post_sticker = None
        self._post_track = None

        # --- Обложка + аватар + поля ---
        top = QVBoxLayout()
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
        self.nick = QLineEdit()
        self.nick.setObjectName("nickEdit")
        self.nick.setPlaceholderText("Ник")
        self.nick.editingFinished.connect(self.save_nick)
        info.addWidget(self.nick)
        mid = QHBoxLayout()
        self.status = QComboBox()
        self.status.addItems(STATUSES)
        self.status.currentIndexChanged.connect(self.save_status)
        self.status.setMaximumWidth(240)
        mid.addWidget(self.status)
        self.about = QLineEdit()
        self.about.setObjectName("aboutEdit")
        self.about.setPlaceholderText("О себе — пару слов о своём ритуале…")
        self.about.editingFinished.connect(self.save_about)
        mid.addWidget(self.about, 1)
        info.addLayout(mid)
        edits = QHBoxLayout()
        self.btn_cover = QPushButton("Обложка ▾")
        self.btn_cover.clicked.connect(self.menu_cover)
        self.btn_avatar = QPushButton("Аватар ▾")
        self.btn_avatar.clicked.connect(self.menu_avatar)
        self.btn_frame = QPushButton("Рамка ▾")
        self.btn_frame.clicked.connect(self.menu_frame)
        for b in (self.btn_cover, self.btn_avatar, self.btn_frame):
            edits.addWidget(b)
        self.offset_label = label("Сдвиг", "muted")
        edits.addWidget(self.offset_label)
        self.offset = QSlider(Qt.Horizontal)
        self.offset.setRange(-100, 100)
        self.offset.setFixedWidth(110)
        self.offset.valueChanged.connect(self.save_offset)
        edits.addWidget(self.offset)
        edits.addStretch(1)
        info.addLayout(edits)
        row.addLayout(info, 1)
        top.addLayout(row)
        self.layout_.addLayout(top)

        # --- Стена + друзья ---
        body = QHBoxLayout()
        left = QVBoxLayout()

        comp = card()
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

        # --- Друзья ---
        fr = card()
        fl = QVBoxLayout(fr)
        fl.setSpacing(6)
        fl.addWidget(label("ДРУЗЬЯ", "gold"))
        for sec, state in (("ОНЛАЙН", "online"), ("В ИГРЕ", "game"), ("ОФЛАЙН", "offline")):
            fl.addWidget(label(sec, "muted"))
            members = [f for f in FRIENDS if f["state"] == state]
            if not members:
                fl.addWidget(label("—", "muted"))
            for f in members:
                b = QPushButton(f"●  {f['name']}\n{f['note']}")
                b.setObjectName("friendBtn")
                b.setToolTip("Открыть диалог во вкладке «Чат»")
                b.clicked.connect(lambda _=False, fid=f["id"]: self.sig.open_chat.emit(fid))
                fl.addWidget(b)
        fl.addStretch(1)
        fl.addWidget(label("Клик по другу открывает диалог", "wallHint"))
        wfr = QWidget()
        wfr.setLayout(fl)
        wfr.setFixedWidth(250)
        body.addWidget(wfr)
        self.layout_.addLayout(body, 1)

        self.update_attach_preview()
        self.set_offset_visible(False)

    def set_offset_visible(self, on):
        self.offset.setVisible(on)
        self.offset_label.setVisible(on)

    # --- Сохранение полей ---

    def save_nick(self):
        text = self.nick.text().strip()[:40] or "Избранное"
        if text != self.profile.get("nick"):
            self.profile["nick"] = text
            store.save_profile(self.profile)

    def save_status(self, idx):
        text = STATUSES[max(0, min(idx, len(STATUSES) - 1))]
        if text != self.profile.get("status"):
            self.profile["status"] = text
            store.save_profile(self.profile)

    def save_about(self):
        text = self.about.text().strip()[:160]
        if text != self.profile.get("about"):
            self.profile["about"] = text
            store.save_profile(self.profile)

    def save_offset(self, value):
        spec = dict(self.profile.get("cover") or {})
        if spec.get("kind") == "image" and int(spec.get("offset") or 0) != value:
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
        m.exec(self.btn_cover.mapToGlobal(self.btn_cover.rect().bottomLeft()))

    def cover_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Картинка обложки", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.set_cover({"kind": "image", "path": path, "offset": 0})

    def set_cover(self, spec):
        self.profile["cover"] = spec
        store.save_profile(self.profile)
        self.cover.set_spec(spec)
        is_img = spec.get("kind") == "image"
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
        chosen = StickerPicker.pick(self)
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
        if chosen:
            self._post_sticker = chosen
            self.update_attach_preview()

    def attach_track(self):
        st = player.status()
        if not st.get("title"):
            self.sig.notify.emit("Ничего не играет — прикреплять нечего")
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

    def render_feed(self):
        while self.feed.count() > 1:
            it = self.feed.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        posts = self.profile.get("posts") or []
        if not posts:
            empty = label("На стене пока пусто — опубликуй первую запись", "muted")
            self.feed.insertWidget(0, empty)
            return
        for post in posts:
            self.feed.insertWidget(0, self.build_post(post))

    def build_post(self, post):
        c = card("postCard")
        vl = QVBoxLayout(c)
        vl.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label(self.profile.get("nick") or "Избранное", "title"))
        head.addWidget(label(fmt_date(post.get("ts")), "wallHint"))
        head.addStretch(1)
        if post.get("own", True):
            del_btn = QPushButton("✕ Удалить")
            del_btn.setFixedWidth(90)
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
        # реакции-стикеры
        rrow = QHBoxLayout()
        reactions = post.get("reactions") or {}
        for key in sorted(reactions, key=lambda k: -reactions[k]):
            pack, sid = ar.parse_key(key)
            path = ar.sticker_path(pack, sid)
            if not path:
                continue
            chip = QPushButton(str(reactions[key]))
            chip.setObjectName("chip")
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

    # --- Перезагрузка ---

    def reload(self):
        self.profile = store.load_profile()
        if self.nick.text() != self.profile.get("nick"):
            self.nick.setText(self.profile.get("nick") or "")
        status = self.profile.get("status") or STATUSES[0]
        idx = STATUSES.index(status) if status in STATUSES else 0
        self.status.blockSignals(True)
        self.status.setCurrentIndex(idx)
        self.status.blockSignals(False)
        if self.about.text() != self.profile.get("about"):
            self.about.setText(self.profile.get("about") or "")
        self.cover.set_spec(self.profile.get("cover"))
        self.avatar.set_spec(self.profile.get("avatar"))
        self.avatar.set_frame(self.profile.get("frame"))
        is_img = (self.profile.get("cover") or {}).get("kind") == "image"
        self.set_offset_visible(is_img)
        if is_img:
            self.offset.blockSignals(True)
            self.offset.setValue(int(self.profile["cover"].get("offset") or 0))
            self.offset.blockSignals(False)
        self.render_feed()

    def refresh_theme(self):
        self.cover.update()
        self.avatar.update()


# --- Чат ---

class ChatPage(BasePage):
    title = "Чат"

    def __init__(self, sig):
        super().__init__(sig)
        self.header("Личные сообщения", "Локально · тест-контакты Hollow Smile")
        self.fid = None
        self._guide_idx = 0

        body = QHBoxLayout()
        left = QVBoxLayout()
        self.dialogs = QListWidget()
        self.dialogs.currentRowChanged.connect(self._row_changed)
        for f in FRIENDS:
            item = QListWidgetItem(f"●  {f['name']}")
            item.setData(Qt.UserRole, f["id"])
            item.setToolTip(f["note"])
            self.dialogs.addItem(item)
        left.addWidget(self.dialogs)
        wleft = QWidget()
        wleft.setLayout(left)
        wleft.setFixedWidth(240)
        body.addWidget(wleft)

        right = QVBoxLayout()
        self.thread_title = label("Выбери диалог слева", "section")
        self.thread_status = label("", "muted")
        right.addWidget(self.thread_title)
        right.addWidget(self.thread_status)
        self.thread_scroll = QScrollArea()
        self.thread_scroll.setWidgetResizable(True)
        self.thread_host = QWidget()
        self.thread_vbox = QVBoxLayout(self.thread_host)
        self.thread_vbox.setContentsMargins(6, 8, 6, 8)
        self.thread_vbox.setSpacing(10)
        self.thread_vbox.addStretch(1)
        self.thread_scroll.setWidget(self.thread_host)
        right.addWidget(self.thread_scroll, 1)

        inp = QHBoxLayout()
        self.btn_sticker = QPushButton("✦ Стикер")
        self.btn_sticker.clicked.connect(self.send_sticker)
        inp.addWidget(self.btn_sticker)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Сообщение… (Enter — отправить)")
        self.input.returnPressed.connect(self.send)
        inp.addWidget(self.input, 1)
        send_btn = QPushButton("Отправить")
        send_btn.setObjectName("primary")
        send_btn.clicked.connect(self.send)
        inp.addWidget(send_btn)
        right.addLayout(inp)
        body.addLayout(right, 1)
        self.layout_.addLayout(body, 1)

    # --- Диалоги ---

    def _row_changed(self, row):
        item = self.dialogs.item(row)
        if item is None:
            return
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
        self.fid = fid
        self.render()

    def _friend(self, fid):
        for f in FRIENDS:
            if f["id"] == fid:
                return f
        return {"id": fid, "name": fid, "note": ""}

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
        text = self.input.text().strip()
        if not text or not self.fid:
            return
        self.input.clear()
        self._append(self.fid, {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "me": True,
            "text": text[:1000],
            "sticker": None,
        })
        if self.fid == "guide":
            QTimer.singleShot(900, self._guide_reply)

    def send_sticker(self):
        if not self.fid:
            self.sig.notify.emit("Сначала выбери диалог")
            return
        chosen = StickerPicker.pick(self)
        if not chosen:
            return
        self._append(self.fid, {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "me": True,
            "text": "",
            "sticker": chosen,
        })
        if self.fid == "guide":
            QTimer.singleShot(900, self._guide_reply)

    def _guide_reply(self):
        pack, sid = GUIDE_STICKERS[self._guide_idx % len(GUIDE_STICKERS)]
        self._guide_idx += 1
        self._append("guide", {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "me": False,
            "text": "",
            "sticker": {"pack": pack, "id": sid},
        })

    # --- Отрисовка ленты сообщений ---

    def render(self):
        while self.thread_vbox.count() > 1:
            it = self.thread_vbox.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self.fid:
            return
        friend = self._friend(self.fid)
        self.thread_title.setText(str(friend.get("name") or self.fid))
        self.thread_status.setText(str(friend.get("note") or ""))
        pr = store.load_profile()
        chats = pr.get("chats")
        thread = (chats or {}).get(self.fid) or []
        for m in thread:
            if not isinstance(m, dict):
                continue
            self.thread_vbox.insertWidget(self.thread_vbox.count() - 1,
                                          self.build_message(m))
        bar = self.thread_scroll.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def build_message(self, m):
        host = QWidget()
        hl = QHBoxLayout(host)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        mine = bool(m.get("me"))
        bubble = QWidget()
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(2)
        if m.get("sticker"):
            path = ar.sticker_path(m["sticker"].get("pack"), m["sticker"].get("id"))
            if path and os.path.isfile(path):
                pm = QPixmap(path)
                img = QLabel()
                img.setPixmap(pm.scaledToHeight(132, Qt.SmoothTransformation))
                bl.addWidget(img)
        else:
            txt = QLabel(str(m.get("text") or ""))
            txt.setWordWrap(True)
            txt.setMinimumWidth(170)
            txt.setMaximumWidth(440)
            txt.setObjectName("msgMine" if mine else "msgTheirs")
            bl.addWidget(txt)
        when = label(fmt_date(m.get("ts")), "wallHint")
        when.setAlignment(Qt.AlignRight if mine else Qt.AlignLeft)
        bl.addWidget(when)
        if mine:
            hl.addStretch(1)
            hl.addWidget(bubble)
        else:
            hl.addWidget(bubble)
            hl.addStretch(1)
        return host
