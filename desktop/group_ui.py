"""Страница локальной группы: блог с записями (Этап 6).

Группы живут в профиле (~/.local/share/nocturne/profile.json), картинки
копируются в profile_groups/<gid>/. Страница открывается кликом по плашке
«ГРУППЫ» в правой колонке профиля; назад — кнопка «← Профиль».
"""
import os
import time
import uuid

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QMenu, QPushButton,
                               QScrollArea, QTextEdit, QVBoxLayout, QWidget)

from core import player, store
from desktop.avatar_ui import Avatar
from desktop.views import BasePage, card, fmt_date, label


class GroupPage(BasePage):
    """Страница группы: шапка, композер записи и лента блога."""

    title = "Группа"

    def __init__(self, sig):
        super().__init__(sig)
        self._gid = None
        self._post_image = None
        self._post_track = None
        self._editing = None

        # --- Шапка сообщества: баннер-обложка + аватар + подписчики ---
        hero = card()
        hl_main = QVBoxLayout(hero)
        hl_main.setContentsMargins(0, 0, 0, 18)
        hl_main.setSpacing(14)

        self.cover_lbl = QLabel()
        self.cover_lbl.setFixedHeight(270)
        self.cover_lbl.setAlignment(Qt.AlignCenter)
        self.cover_lbl.setStyleSheet(
            "border-top-left-radius: 10px; border-top-right-radius: 10px; "
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 #26141c, stop:0.5 #17121b, stop:1 #2b1d12); "
            "border-bottom: 1px solid rgba(212, 175, 55, 70);"
        )
        cov_overlay = QHBoxLayout(self.cover_lbl)
        cov_overlay.setContentsMargins(12, 10, 12, 10)
        self.btn_back = QPushButton("← Профиль")
        self.btn_back.setObjectName("chip")
        self.btn_back.setToolTip("Вернуться в профиль")
        self.btn_back.clicked.connect(lambda: self.sig.open_profile.emit())
        cov_overlay.addWidget(self.btn_back, 0, Qt.AlignTop | Qt.AlignLeft)
        cov_overlay.addStretch(1)
        self.btn_change_cover = QPushButton("🖼 Сменить обложку")
        self.btn_change_cover.setObjectName("chip")
        self.btn_change_cover.setMinimumSize(165, 34)
        self.btn_change_cover.setStyleSheet("font-size: 12px; padding: 5px 12px;")
        self.btn_change_cover.clicked.connect(self.change_cover)
        cov_overlay.addWidget(self.btn_change_cover, 0, Qt.AlignTop | Qt.AlignRight)
        hl_main.addWidget(self.cover_lbl)

        head = QHBoxLayout()
        head.setContentsMargins(20, 8, 20, 6)
        head.setSpacing(16)
        self.avatar = Avatar(84)
        self.avatar.setCursor(Qt.PointingHandCursor)
        self.avatar.setToolTip("Нажмите, чтобы сменить аватарку группы")
        self.avatar.mousePressEvent = lambda _ev: self.change_avatar()
        head.addWidget(self.avatar)

        tx = QVBoxLayout()
        tx.setContentsMargins(0, 0, 0, 0)
        tx.setSpacing(6)
        self.name_lbl = label("Группа", "title")
        self.name_lbl.setStyleSheet("font-size: 19px; font-weight: bold;")
        self.desc_lbl = label("локальное сообщество", "wallHint", True)
        self.desc_lbl.setStyleSheet("font-size: 13px; color: #c8bfb5;")
        self.desc_lbl.setCursor(Qt.PointingHandCursor)
        self.desc_lbl.setToolTip("Нажмите, чтобы изменить БИО (описание) группы")
        self.desc_lbl.mousePressEvent = lambda _ev: self.edit_bio()
        self.stats_lbl = label("подписчиков: 1 · записей: 0", "gold")
        self.stats_lbl.setStyleSheet("font-size: 13px; font-weight: 600;")
        tx.addWidget(self.name_lbl)
        tx.addWidget(self.desc_lbl)
        tx.addWidget(self.stats_lbl)
        head.addLayout(tx, 1)

        actions_col = QVBoxLayout()
        actions_col.setSpacing(8)
        self.btn_sub = QPushButton("✓ Вы подписаны")
        self.btn_sub.setObjectName("primary")
        self.btn_sub.setMinimumSize(165, 36)
        self.btn_sub.setStyleSheet("font-size: 13px; font-weight: bold; padding: 6px 14px;")
        self.btn_sub.clicked.connect(self.toggle_subscribe)
        actions_col.addWidget(self.btn_sub)

        self.btn_change_avatar = QPushButton("✎ Сменить аватарку")
        self.btn_change_avatar.setObjectName("chip")
        self.btn_change_avatar.setMinimumSize(165, 34)
        self.btn_change_avatar.setStyleSheet("font-size: 12px; padding: 5px 12px;")
        self.btn_change_avatar.clicked.connect(self.change_avatar)
        actions_col.addWidget(self.btn_change_avatar)

        self.btn_edit_bio = QPushButton("✎ Изменить БИО")
        self.btn_edit_bio.setObjectName("chip")
        self.btn_edit_bio.setMinimumSize(165, 34)
        self.btn_edit_bio.setStyleSheet("font-size: 12px; padding: 5px 12px;")
        self.btn_edit_bio.clicked.connect(self.edit_bio)
        actions_col.addWidget(self.btn_edit_bio)
        head.addLayout(actions_col)

        hl_main.addLayout(head)
        self.layout_.addWidget(hero)

        # --- Композер записи ---
        comp = card()
        cl = QVBoxLayout(comp)
        cl.setSpacing(8)
        self.composer = QTextEdit()
        self.composer.setPlaceholderText(
            "Запись в блоге группы: текст, картинка или прикреплённый трек…")
        self.composer.setFixedHeight(64)
        cl.addWidget(self.composer)
        crow = QHBoxLayout()
        self.btn_image = QPushButton("🖼 Картинка")
        self.btn_image.clicked.connect(self.attach_image)
        self.btn_track = QPushButton("♫ Трек")
        self.btn_track.clicked.connect(self.menu_track)
        crow.addWidget(self.btn_image)
        crow.addWidget(self.btn_track)
        self.att_lbl = label("", "muted")
        crow.addWidget(self.att_lbl, 1)
        self.att_clear = QPushButton("✕")
        self.att_clear.setFixedWidth(34)
        self.att_clear.hide()
        self.att_clear.clicked.connect(self.clear_attach)
        crow.addWidget(self.att_clear)
        self.btn_cancel_edit = QPushButton("Отмена")
        self.btn_cancel_edit.hide()
        self.btn_cancel_edit.clicked.connect(self.cancel_edit)
        crow.addWidget(self.btn_cancel_edit)
        self.pub_btn = QPushButton("Опубликовать")
        self.pub_btn.setObjectName("primary")
        self.pub_btn.clicked.connect(self.publish)
        crow.addWidget(self.pub_btn)
        cl.addLayout(crow)
        self.layout_.addWidget(comp)

        # --- Лента записей ---
        self.feed_scroll = QScrollArea()
        self.feed_scroll.setWidgetResizable(True)
        self.feed_host = QWidget()
        self.feed = QVBoxLayout(self.feed_host)
        self.feed.setContentsMargins(0, 0, 0, 0)
        self.feed.setSpacing(10)
        self.feed.addStretch(1)
        self.feed_scroll.setWidget(self.feed_host)
        self.layout_.addWidget(self.feed_scroll, 1)

    # --- Открытие/перезагрузка ---

    def open_group(self, gid):
        self._gid = str(gid)
        self.reload()

    def reload(self):
        if not self._gid:
            return
        profile = store.load_profile()
        group = store.profile_group(profile, self._gid)
        if group is None:
            # группа удалена — возврат в профиль
            self._gid = None
            self.sig.open_profile.emit()
            return
        self.title = "Группа · " + str(group.get("name") or "")
        self.name_lbl.setText(str(group.get("name") or "Группа"))
        bio_txt = str(group.get("desc") or "").strip()
        self.desc_lbl.setText(bio_txt if bio_txt else "Нажмите, чтобы добавить описание (БИО) группы…")
        posts = group.get("posts") or []
        subs = store.profile_group_subscribers(profile, self._gid)
        self.stats_lbl.setText(f"подписчиков: {len(subs)}  ·  записей: {len(posts)}")
        is_sub = "me" in subs
        self.btn_sub.setText("✓ Вы подписаны" if is_sub else "+ Подписаться")
        self.btn_sub.setObjectName("primary" if is_sub else "chip")
        self.btn_sub.style().unpolish(self.btn_sub)
        self.btn_sub.style().polish(self.btn_sub)

        cover = str(group.get("cover") or "")
        if cover and os.path.isfile(cover):
            pm = QPixmap(cover)
            if not pm.isNull():
                scaled = pm.scaled(1280, 270, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self.cover_lbl.setPixmap(scaled)
        else:
            self.cover_lbl.clear()

        avatar = str(group.get("avatar") or "")
        if avatar and os.path.isfile(avatar):
            self.avatar.set_spec({"kind": "image", "path": avatar})
        else:
            self.avatar.set_spec({"kind": "sticker",
                                  "pack": "hollow_smile_solo",
                                  "id": "19_hollow_smile"})
        self.render_feed(group)

    def change_cover(self):
        if not self._gid:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать обложку группы", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        try:
            pr = store.load_profile()
            store.profile_group_set_media(pr, self._gid, cover=path)
            store.save_profile(pr)
            self.reload()
            self.sig.notify.emit("Обложка группы обновлена")
        except Exception:
            self.sig.notify.emit("Не удалось обновить обложку")

    def change_avatar(self):
        if not self._gid:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать аватарку группы", os.path.expanduser("~"),
            "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        try:
            pr = store.load_profile()
            store.profile_group_set_media(pr, self._gid, avatar=path)
            store.save_profile(pr)
            self.reload()
            self.sig.notify.emit("Аватарка группы обновлена")
        except Exception:
            self.sig.notify.emit("Не удалось обновить аватарку")

    def edit_bio(self):
        if not self._gid:
            return
        pr = store.load_profile()
        g = store.profile_group(pr, self._gid)
        if not g:
            return
        cur = str(g.get("desc") or "")
        text, ok = QInputDialog.getMultiLineText(
            self, "БИО группы", "Описание сообщества (до 1000 символов):", cur
        )
        if not ok:
            return
        g["desc"] = str(text or "").strip()[:1000]
        store.save_profile(pr)
        self.reload()
        self.sig.notify.emit("БИО группы обновлено")

    def toggle_subscribe(self):
        if not self._gid:
            return
        pr = store.load_profile()
        sub, cnt = store.profile_group_toggle_sub(pr, self._gid, "me")
        store.save_profile(pr)
        self.reload()
        self.sig.notify.emit("Вы подписались на группу" if sub else "Вы отписались от группы")

    def _author_name(self, profile):
        # Этап 7: автор записей — Имя/Фамилия (ник, «Мой профиль»)
        return store.profile_display_name(profile)

    # --- Записи: создание/редактирование/удаление ---

    def attach_image(self, path=None):
        """Картинка записи: копия в папку группы (profile_groups/<gid>/)."""
        if not self._gid:
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, "Картинка записи", os.path.expanduser("~"),
                "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        try:
            self._post_image = store.profile_group_image(self._gid, path)
        except Exception:
            self.sig.notify.emit("Не удалось скопировать картинку")
            return
        self.update_attach_preview()

    def menu_track(self):
        """Прикрепить трек: сейчас играет / из личной музыки профиля."""
        m = QMenu(self)
        playing = m.addAction("♪ Сейчас играет…")
        playing.triggered.connect(self.attach_playing_track)
        music = list(self.profile_music())
        if music:
            m.addSeparator()
            pick = m.addAction("♫ Из моей музыки…")
            pick.triggered.connect(self.attach_music_track)
        m.exec(self.btn_track.mapToGlobal(self.btn_track.rect().bottomLeft()))

    def profile_music(self):
        return list(store.load_profile().get("music") or [])

    def attach_playing_track(self):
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

    def attach_music_track(self):
        music = self.profile_music()
        names = []
        for t in music:
            n = str(t.get("title") or "Без названия")
            if t.get("artist"):
                n += " — " + str(t["artist"])
            names.append(n)
        if not names:
            return
        chosen, ok = QInputDialog.getItem(self, "Трек из личной музыки",
                                          "Выбери трек:", names, 0, False)
        if ok and 0 <= chosen < len(music):
            self._post_track = dict(music[chosen])
            self.update_attach_preview()

    def clear_attach(self):
        self._post_image = None
        self._post_track = None
        self.update_attach_preview()

    def update_attach_preview(self):
        if self._post_image:
            self.att_lbl.setText("🖼 " + os.path.basename(self._post_image))
        elif self._post_track:
            t = self._post_track
            self.att_lbl.setText(
                "♪ " + str(t.get("title") or "трек")
                + (" — " + str(t["artist"]) if t.get("artist") else ""))
        else:
            self.att_lbl.setText("")
        self.att_clear.setVisible(bool(self._post_image or self._post_track))

    def publish(self):
        """Публикация записи (или сохранение при редактировании)."""
        if not self._gid:
            return
        text = self.composer.toPlainText().strip()
        if not text and not self._post_image and not self._post_track:
            self.sig.notify.emit("Запись пуста — добавь текст, картинку или трек")
            return
        profile = store.load_profile()
        group = store.profile_group(profile, self._gid)
        if group is None:
            return
        if self._editing:
            changes = {"text": text[:2000]}
            if self._post_image:
                changes["image"] = self._post_image
            if self._post_track:
                changes["track"] = dict(self._post_track)
            ok = store.profile_group_edit_post(profile, self._gid,
                                               self._editing, changes)
            msg = "Запись обновлена" if ok else "Запись не найдена"
        else:
            post = {
                "id": uuid.uuid4().hex[:12],
                "ts": int(time.time()),
                "text": text[:2000],
                "image": self._post_image or "",
                "track": dict(self._post_track) if self._post_track else None,
                "author": self._author_name(profile),
            }
            store.profile_group_add_post(profile, self._gid, post)
            msg = "Запись опубликована в блоге группы"
        store.save_profile(profile)
        self._reset_composer()
        self.reload()
        self.sig.notify.emit(msg)

    def edit_post(self, pid):
        """Режим редактирования: содержимое поста уходит в композер."""
        profile = store.load_profile()
        group = store.profile_group(profile, self._gid)
        if group is None:
            return
        post = next((p for p in group.get("posts") or []
                     if str(p.get("id")) == str(pid)), None)
        if post is None:
            return
        self._reset_composer()
        self._editing = str(pid)
        self.composer.setPlainText(str(post.get("text") or ""))
        img = str(post.get("image") or "")
        if img and os.path.isfile(img):
            self._post_image = img
        if isinstance(post.get("track"), dict) and post.get("track"):
            self._post_track = dict(post["track"])
        self.update_attach_preview()
        self.btn_cancel_edit.show()
        self.pub_btn.setText("Сохранить")
        self.composer.setFocus()
        self.sig.notify.emit("Редактирование записи")

    def cancel_edit(self):
        self._reset_composer()
        self.sig.notify.emit("Редактирование отменено")

    def _reset_composer(self):
        self._editing = None
        self._post_image = None
        self._post_track = None
        self.composer.clear()
        self.att_lbl.setText("")
        self.att_clear.hide()
        self.btn_cancel_edit.hide()
        self.pub_btn.setText("Опубликовать")

    def delete_post(self, pid):
        profile = store.load_profile()
        if store.profile_group_delete_post(profile, self._gid, pid):
            store.save_profile(profile)
            if str(self._editing or "") == str(pid):
                self._reset_composer()
            self.reload()
            self.sig.notify.emit("Запись удалена")

    def play_post_track(self, track):
        if track and track.get("url"):
            self.sig.play_tracks.emit([track], 0)
        else:
            self.sig.notify.emit("У трека нет ссылки")

    # --- Отрисовка ленты ---

    def render_feed(self, group):
        while self.feed.count() > 1:
            it = self.feed.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        posts = group.get("posts") or []
        if not posts:
            self.feed.insertWidget(
                0, label("В блоге пока пусто — опубликуй первую запись", "muted"))
            return
        for post in reversed(posts):        # новые записи — сверху
            self.feed.insertWidget(0, self.build_post(post))

    def build_post(self, post):
        profile = store.load_profile()
        c = card("postCard")
        vl = QVBoxLayout(c)
        vl.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label(str(post.get("author") or self._author_name(profile)),
                             "title"))
        head.addWidget(label(fmt_date(post.get("ts")), "wallHint"))
        if post.get("edited"):
            head.addWidget(label("изменено", "wallHint"))
        head.addStretch(1)
        edit_btn = QPushButton("✎")
        edit_btn.setObjectName("chip")
        edit_btn.setToolTip("Редактировать запись")
        edit_btn.clicked.connect(lambda _=False, pid=post.get("id"):
                                 self.edit_post(pid))
        del_btn = QPushButton("✕")
        del_btn.setObjectName("chip")
        del_btn.setToolTip("Удалить запись")
        del_btn.clicked.connect(lambda _=False, pid=post.get("id"):
                                self.delete_post(pid))
        head.addWidget(edit_btn)
        head.addWidget(del_btn)
        vl.addLayout(head)
        if post.get("text"):
            vl.addWidget(label(post["text"], None, True))
        img = str(post.get("image") or "")
        if img and os.path.isfile(img):
            pm = QPixmap(img)
            if not pm.isNull():
                img_lbl = QLabel()
                img_lbl.setPixmap(pm.scaledToHeight(160, Qt.SmoothTransformation))
                vl.addWidget(img_lbl)
        if isinstance(post.get("track"), dict) and post.get("track"):
            t = post["track"]
            tb = QPushButton("▶ " + str(t.get("title") or "Без названия")
                             + (" — " + str(t["artist"]) if t.get("artist") else ""))
            tb.clicked.connect(lambda _=False, tt=t: self.play_post_track(tt))
            vl.addWidget(tb)
        return c
