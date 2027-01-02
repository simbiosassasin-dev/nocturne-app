"""Магазин стикеров Nocturne (Этап 14, Задача 3) — полноэкранная страница.

Открывается из левой навигации как плеер/лента (страница в QStackedWidget),
а не как узкая боковая панель. Три внутренние вкладки:

* Витрина — бесплатные фирменные и платные авторские паки;
* Мастерская — 10+ предложений художников, голосование 1..5, топ-5;
* Кабинет автора — подача пака на модерацию/голосование (50% автору).

Вся логика и персистентность — в :mod:`core.shop`; UI только рисует и вызывает
действия, после чего перестраивает себя.
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QScrollArea, QTabWidget,
                               QVBoxLayout, QWidget)

from core import assets_registry as ar
from core import shop
from desktop.views import BasePage, card, label


def _first_pixmap(pack):
    """Превью первого стикера фирменного пака (или None)."""
    real = pack.get("real_pack")
    if not real:
        return None
    try:
        for p in ar.load_packs():
            if p.get("id") == real and p.get("stickers"):
                path = p["stickers"][0].get("path")
                if path and os.path.isfile(path):
                    from PySide6.QtGui import QPixmap
                    pm = QPixmap(path)
                    if not pm.isNull():
                        return pm.scaled(56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except Exception:
        return None
    return None


class ShopPage(BasePage):
    title = "Магазин"

    def __init__(self, sig):
        super().__init__(sig)
        self.state = shop.load_state()
        self._archive_name = ""

        head = QHBoxLayout()
        head.addWidget(label("МАГАЗИН СТИКЕРОВ", "gold"))
        head.addStretch(1)
        self.balance_lbl = label("✦ " + str(sum(p.get("price", 0) for p in shop.list_packs()[:0]))
                                 or "✦ локальная коллекция", "muted")
        head.addWidget(self.balance_lbl)
        self.layout_.addLayout(head)

        self.tabs = QTabWidget()
        self.layout_.addWidget(self.tabs, 1)

        self.store_host = QWidget()
        sl = QVBoxLayout(self.store_host)
        sl.setContentsMargins(2, 6, 2, 6)
        self.store_box = QVBoxLayout()
        self.store_box.setSpacing(8)
        sl.addLayout(self.store_box)
        sl.addStretch(1)
        store_scroll = QScrollArea()
        store_scroll.setWidgetResizable(True)
        store_scroll.setFrameShape(QScrollArea.NoFrame)
        store_scroll.setWidget(self.store_host)
        self.tabs.addTab(store_scroll, "Витрина")

        self.vote_host = QWidget()
        vl = QVBoxLayout(self.vote_host)
        vl.setContentsMargins(2, 6, 2, 6)
        self.vote_summary = label("", "muted", True)
        vl.addWidget(self.vote_summary)
        self.vote_box = QVBoxLayout()
        self.vote_box.setSpacing(6)
        vl.addLayout(self.vote_box)
        vl.addStretch(1)
        vote_scroll = QScrollArea()
        vote_scroll.setWidgetResizable(True)
        vote_scroll.setFrameShape(QScrollArea.NoFrame)
        vote_scroll.setWidget(self.vote_host)
        self.tabs.addTab(vote_scroll, "Голосование · Мастерская")

        self.tabs.addTab(self._build_author_tab(), "Кабинет автора")

        self.refresh_store()
        self.refresh_votes()

    # --- Витрина --------------------------------------------------------

    def refresh_store(self):
        while self.store_box.count():
            it = self.store_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self.state = shop.load_state()
        for pack in shop.list_packs():
            self.store_box.addWidget(self._pack_card(pack))

    def _pack_card(self, pack):
        c = card()
        h = QHBoxLayout(c)
        h.setContentsMargins(12, 10, 12, 10)
        h.setSpacing(12)

        thumb = QLabel()
        thumb.setFixedSize(60, 60)
        pm = _first_pixmap(pack)
        if pm is not None:
            thumb.setPixmap(pm)
            thumb.setAlignment(Qt.AlignCenter)
        else:
            thumb.setText(pack.get("glyph", "★"))
            thumb.setAlignment(Qt.AlignCenter)
            thumb.setStyleSheet(
                f"background:{pack.get('color', '#555')};color:#fff;border-radius:14px;"
                "font-size:26px;font-weight:800;")
        h.addWidget(thumb)

        info = QVBoxLayout()
        info.setSpacing(2)
        title = QLabel(pack["title"])
        title.setStyleSheet("font-weight:800;font-size:14px;")
        author = QLabel(("Бесплатно · " if pack.get("price", 0) == 0 else f"{pack['price']} ✦ · ")
                        + str(pack.get("author", "")))
        author.setStyleSheet("color:#A99B90;font-size:11px;")
        desc = QLabel(pack.get("desc", ""))
        desc.setWordWrap(True)
        desc.setStyleSheet("color:#C9BDAE;font-size:11px;")
        info.addWidget(title)
        info.addWidget(author)
        info.addWidget(desc)
        h.addLayout(info, 1)

        owned = shop.is_owned(self.state, pack["id"])
        btn = QPushButton("✓ В коллекции" if owned else
                          ("Получить" if pack.get("price", 0) == 0 else f"Купить · {pack['price']} ✦"))
        btn.setObjectName("chip" if owned else "primary")
        btn.setEnabled(not owned)
        btn.setMinimumWidth(132)
        btn.clicked.connect(lambda _=False, pid=pack["id"]: self._obtain(pid))
        h.addWidget(btn, 0, Qt.AlignVCenter)
        return c

    def _obtain(self, pack_id):
        self.state, res = shop.obtain_pack(self.state, pack_id)
        if res.get("ok"):
            if self.sig and hasattr(self.sig, "notify"):
                pack = shop.get_pack(pack_id)
                self.sig.notify.emit(
                    f"«{pack['title']}» добавлен в панель стикеров"
                    + ("" if pack.get("real_pack") else " (локальный пак создан)"))
        self.refresh_store()

    # --- Голосование ----------------------------------------------------

    def refresh_votes(self):
        while self.vote_box.count():
            it = self.vote_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self.state = shop.load_state()
        chosen = len(self.state.get("my_votes", []))
        self.vote_summary.setText(
            f"Выбрано наборов: {chosen}/{shop.MAX_VOTES}. Топ-5 по итогам периода "
            "попадают в производство и продажу.")
        top_ids = {p["id"] for p in shop.top_proposals(self.state, 5)}
        for p in shop.list_proposals(self.state):
            self.vote_box.addWidget(self._vote_row(p, p["id"] in top_ids))

    def _vote_row(self, p, is_top):
        row = QFrame()
        row.setStyleSheet(
            "QFrame{background:rgba(255,255,255,0.03);border:1px solid "
            + ("rgba(201,162,75,.55)" if is_top else "rgba(255,255,255,.08)")
            + ";border-radius:10px;}")
        h = QHBoxLayout(row)
        h.setContentsMargins(10, 7, 10, 7)
        g = QLabel(p.get("glyph", "★"))
        g.setFixedSize(38, 38)
        g.setAlignment(Qt.AlignCenter)
        g.setStyleSheet(
            f"background:{p.get('color', '#555')};color:#fff;border-radius:10px;"
            "font-size:19px;font-weight:800;")
        h.addWidget(g)
        mid = QVBoxLayout()
        mid.setSpacing(2)
        name = QLabel(("🏆 " if is_top else "") + p["title"])
        name.setStyleSheet("font-weight:700;font-size:12px;")
        au = QLabel(f"{p.get('author','')} · {p['votes']} голосов")
        au.setStyleSheet("color:#A99B90;font-size:10px;")
        bar = QProgressBar()
        bar.setRange(0, max(350, p["votes"]))
        bar.setValue(p["votes"])
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        mid.addWidget(name)
        mid.addWidget(au)
        mid.addWidget(bar)
        h.addLayout(mid, 1)
        voted = p["id"] in self.state.get("my_votes", [])
        btn = QPushButton("✓ Выбран" if voted else "Голосовать")
        btn.setObjectName("chip" if voted else "primary")
        btn.setMinimumWidth(104)
        btn.clicked.connect(lambda _=False, pid=p["id"]: self._toggle_vote(pid))
        h.addWidget(btn, 0, Qt.AlignVCenter)
        return row

    def _toggle_vote(self, pid):
        self.state, res = shop.toggle_vote(self.state, pid)
        if not res.get("ok") and res.get("error") == "limit" and self.sig:
            self.sig.notify.emit(res.get("message", "Можно выбрать не более 5 наборов"))
        self.refresh_votes()

    # --- Кабинет автора -------------------------------------------------

    def _build_author_tab(self):
        host = QWidget()
        v = QVBoxLayout(host)
        form = card()
        fl = QVBoxLayout(form)
        fl.setSpacing(8)
        fl.addWidget(label("ЗАГРУЗИТЬ СВОЙ НАБОР СТИКЕРОВ", "gold"))
        self.au_title = QLineEdit()
        self.au_title.setPlaceholderText("Название пака")
        self.au_author = QLineEdit()
        self.au_author.setPlaceholderText("Ваш ник художника")
        self.au_desc = QLineEdit()
        self.au_desc.setPlaceholderText("Короткое описание (стиль, количество)")
        pick = QHBoxLayout()
        self.au_file = QLabel("Архив/PNG: не выбран")
        self.au_file.setStyleSheet("color:#A99B90;font-size:11px;")
        btn_file = QPushButton("Выбрать файл…")
        btn_file.setObjectName("chip")
        btn_file.clicked.connect(self._pick_archive)
        pick.addWidget(self.au_file, 1)
        pick.addWidget(btn_file)
        revenue = label(f"Условия монетизации: {shop.AUTHOR_SHARE} с каждой продажи "
                        "после прохождения голосования Мастерской и модерации.", "muted", True)
        submit = QPushButton("Отправить на модерацию / голосование")
        submit.setObjectName("primary")
        submit.clicked.connect(self._submit_author)
        for w in (self.au_title, self.au_author, self.au_desc):
            fl.addWidget(w)
        fl.addLayout(pick)
        fl.addWidget(revenue)
        fl.addWidget(submit)
        v.addWidget(form)
        v.addStretch(1)
        return host

    def _pick_archive(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Набор стикеров (ZIP/PNG)", "",
            "Стикеры (*.zip *.png);;Все файлы (*)")
        if path:
            self._archive_name = os.path.basename(path)
            self.au_file.setText("Архив/PNG: " + self._archive_name)

    def _submit_author(self):
        self.state, res = shop.submit_pack(
            self.state, self.au_title.text(), self.au_author.text(),
            self.au_desc.text(), archive_name=getattr(self, "_archive_name", ""))
        if res.get("ok"):
            if self.sig and hasattr(self.sig, "notify"):
                self.sig.notify.emit("Набор отправлен в Мастерскую на голосование")
            self.au_title.clear()
            self.au_desc.clear()
            self._archive_name = ""
            self.au_file.setText("Архив/PNG: не выбран")
            self.refresh_votes()
        elif self.sig:
            self.sig.notify.emit("Укажите название (минимум 2 символа)")
