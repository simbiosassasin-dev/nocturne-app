"""Вкладка «Профиль»: VK-подобная обложка, аватар-стикер, рамки, стена
с записями и реакциями-стикерами, колонка «Друзья».

Чат живёт отдельно в desktop/chat_ui.py, аватар — в desktop/avatar_ui.py,
выбор стикеров — в desktop/sticker_ui.py. Всё состояние локально
в ~/.local/share/nocturne/profile.json.
"""
import os
import time
import uuid

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, Signal
from PySide6.QtGui import (QColor, QIcon, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QPushButton,
                               QScrollArea, QSlider, QTextEdit, QVBoxLayout,
                               QWidget)

from core import assets_registry as ar
from core import player, store
from desktop import anim
from desktop.avatar_ui import Avatar, FRAMES
from desktop.contacts import FRIENDS, friend_avatar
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
        name = QLabel(str(f.get("name") or self._fid))
        name.setObjectName("friendName")
        note = QLabel(str(f.get("note") or ""))
        note.setObjectName("wallHint")
        tx.addWidget(name)
        tx.addWidget(note)
        lay.addLayout(tx, 1)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.activated.emit(self._fid)
        super().mousePressEvent(ev)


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

        # --- Друзья (компактная карточка вровень с блоком ввода поста) ---
        fr = card()
        fl = QVBoxLayout(fr)
        fl.setSpacing(6)
        fh = QHBoxLayout()
        fh.setSpacing(7)
        fh.addWidget(self._friends_icon())
        fh.addWidget(label("ДРУЗЬЯ", "gold"))
        fh.addStretch(1)
        fl.addLayout(fh)
        for sec, state in (("ОНЛАЙН", "online"), ("В ИГРЕ", "game"),
                           ("ОФЛАЙН", "offline")):
            members = [f for f in FRIENDS if f["state"] == state]
            if not members:
                continue                  # пустая категория не показывается
            fl.addWidget(label(sec, "muted"))
            for f in members:
                row = FriendRow(f)
                row.activated.connect(self.sig.open_chat.emit)
                fl.addWidget(row)
        fl.addStretch(1)
        fl.addWidget(label("Клик по другу открывает диалог", "wallHint"))
        fr.setFixedWidth(250)
        self._friends_card = fr
        body.addWidget(fr, 0, Qt.AlignTop)   # по высоте контента, не на всю строку
        self.layout_.addLayout(body, 1)

    def set_friends_visible(self, on):
        """Правая колонка «Друзья»: временно скрывается, когда справа
        открыта встроенная панель сервисов (чтобы не сжимать центр)."""
        card_w = getattr(self, "_friends_card", None)
        if card_w is not None:
            card_w.setVisible(bool(on))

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

    def save_nick(self):
        text = self.nick.text().strip()[:40] or "Избранное"
        if text != self.profile.get("nick"):
            self.profile["nick"] = text
            store.save_profile(self.profile)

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
        head.addWidget(label(self.profile.get("nick") or "Избранное", "title"))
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
        self._refresh_friends_icon()
