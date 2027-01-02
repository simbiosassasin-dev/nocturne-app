"""Мобильный интерфейс Nocturne на Flet (вертикальный экран смартфона).

Повторяет классический интерфейс Nocturne 2.12: соборная палитра по умолчанию,
вкладки Плеер / Поиск / История / Вкусы / Плейлисты / Профиль / Синхронизация,
плеер с очередью и сохранёнными ссылками, поиск с рекомендациями, плейлисты,
анализ прослушивания и синхронизация с ПК. Данные и воспроизведение идут через
общее ядро core/ и FletAudioBackend (flet_audio).
"""
import asyncio
import inspect
import json
import logging
import os
import sys
import threading
import time
import traceback
import uuid

import flet as ft

from core import (assets_registry as ar, badges as badges_mod,
                  emoji as emoji_core, feed, friends as friends_mod, guide as guide_mod, relay as relay_mod,
                  layout as layout_mod, paths, player, search as search_mod,
                  seasons, shop as shop_mod, store, sync as sync_mod, themes,
                  updater)

try:
    from audio import FletAudioBackend
except ImportError:
    from phone.audio import FletAudioBackend

# Карточки профиля (Имя/Фамилия, музыка, группы) — общие хелперы core/store
try:
    import profile_cards
except ImportError:
    from phone import profile_cards

log = logging.getLogger("nocturne.phone")

# Общий предел ожидания ответа поиска друга по короткому коду в UI (сек).
FRIEND_LOOKUP_TIMEOUT = 18.0


# Задача 3: отдельный пункт «Плеер» убран из меню — плеер встроен в
# Профиль → «Моя музыка» (см. _profile_section_controls и _tab_player).
# Маршрут "player" сохранён внутренне для совместимости вызовов.
TABS = [
    ("profile", "Профиль", "☥"),
    ("friends", "Друзья", "👥"),
    ("feed", "Лента", "◌"),
    ("search", "Поиск", "⌕"),
    ("history", "История", "☾"),
    ("services", "Сервисы", "❖"),
]

# Иконки нижней навигации (Этап 7, мобильный режим < 700 px)
TAB_ICONS = {
    "profile": ft.Icons.PERSON,
    "friends": ft.Icons.PEOPLE,
    "feed": ft.Icons.DYNAMIC_FEED,
    "search": ft.Icons.SEARCH,
    "history": ft.Icons.HISTORY,
    "prefs": ft.Icons.TUNE,
    "playlists": ft.Icons.LIBRARY_MUSIC,
    "services": ft.Icons.APPS,
    "sync": ft.Icons.SYNC,
}

# Компактные мобильные сервисы (Этап 10): вместо QtWebEngine-панелей ПК
# на телефоне — лёгкие карточки, открывающие мобильные веб-версии.
MOBILE_SERVICES = [
    {"id": "vk", "name": "ВКонтакте", "glyph": "VK",
     "desc": "Музыка, клипы и сообщества vk.com", "url": "https://m.vk.com/",
     "color": "#4C75A3"},
    {"id": "telegram", "name": "Telegram", "glyph": "✈",
     "desc": "Каналы и чаты, веб-версия Telegram", "url": "https://web.telegram.org/",
     "color": "#37AEE2"},
    {"id": "youtube", "name": "YouTube", "glyph": "▶",
     "desc": "Клипы и полные треки на m.youtube.com", "url": "https://m.youtube.com/",
     "color": "#FF4444"},
    {"id": "ytmusic", "name": "YouTube Music", "glyph": "♫",
     "desc": "Музыкальные подборки и релизы", "url": "https://music.youtube.com/",
     "color": "#C84242"},
]

PROFILE_SECTIONS = [
    ("profile", "Профиль", "☥"),
    ("playlists", "Плейлисты", "≡"),
    ("analysis", "Анализ", "◈"),
    ("music", "Моя музыка", "♫"),
]

# Ширина правой колонки «Друзья · Музыка · Группы» в планшетном режиме (Этап 7)
PROFILE_SIDE_WIDTH = 300

THEME_META = {
    "gothic": ("Готика", "♱", "Тёмный бордовый, золото, классический Nocturne."),
    "cathedral": ("Собор", "✠", "Холодный камень, сталь и лунный свет."),
    "velvet": ("Бархат", "☾", "Фиолетовый неон, мистический клубный вайб."),
    "emerald": ("Изумруд", "⚔", "Тёмно-зелёный, алхимия и спокойная глубина."),
}

DEFAULT_FAV_GENRES = (
    "фонк, дарквейв, рок, поп, джаз, хип-хоп, металл, электроника, рэп, инди"
)
DEFAULT_FAV_ARTISTS = "The Weeknd, Miyagi, Скриптонит"
PROFILE_RUNES = ["☥", "♱", "☾", "✦", "⚔", "🜏", "✠", "☠"]
DANGER = "#E07A7A"

DEMO_TRACKS = [
    {
        "id": "demo:soundhelix-1",
        "title": "Nocturne Demo — I",
        "artist": "SoundHelix",
        "dur": 372,
        "url": "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3",
        "source": "url",
        "thumb": "",
    },
    {
        "id": "demo:soundhelix-2",
        "title": "Nocturne Demo — II",
        "artist": "SoundHelix",
        "dur": 425,
        "url": "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-2.mp3",
        "source": "url",
        "thumb": "",
    },
    {
        "id": "demo:soundhelix-3",
        "title": "Nocturne Demo — III",
        "artist": "SoundHelix",
        "dur": 343,
        "url": "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-3.mp3",
        "source": "url",
        "thumb": "",
    },
]


def fmt_time(sec):
    sec = max(0, int(sec or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def fmt_dur(sec):
    sec = max(0, int(sec or 0))
    if sec < 3600:
        return f"{sec // 60} мин"
    return f"{sec // 3600} ч {sec % 3600 // 60} мин"


def _story_left_label(story):
    left = int((story or {}).get("expires") or 0) - int(time.time())
    return "осталось " + fmt_dur(max(0, left))


def hexrgba(color, alpha=1.0):
    c = (color or "#C9D6E5").lstrip("#")
    return ft.Colors.with_opacity(alpha, "#" + c)


def parse_csv(text):
    out = []
    seen = set()
    for part in str(text or "").split(","):
        val = part.strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            out.append(val)
    return out


def track_active(st, item):
    if not st or st.get("state") == "stopped":
        return False
    if not item:
        return False
    sid = str(st.get("id") or "")
    surl = str(st.get("url") or "")
    iid = str(item.get("id") or "")
    iurl = str(item.get("url") or "")
    return bool((sid and iid and sid == iid) or (surl and iurl and surl == iurl))


def source_name(url):
    u = str(url or "")
    if "dzcdn.net" in u:
        return "Deezer превью"
    if "soundhelix.com" in u:
        return "Демо трек"
    if not u:
        return "—"
    return "Прямая ссылка/браузер"


def source_domain(url):
    u = str(url or "")
    if not u:
        return "—"
    try:
        return u.split("/")[2]
    except Exception:
        return u


class NocturneApp:
    def __init__(self, page: ft.Page):
        self.page = page
        paths.ensure_dirs()

        raw_prefs = store.load_json(paths.PREFS, {})
        if not isinstance(raw_prefs, dict):
            raw_prefs = {}
        prefs = store.load_prefs()

        theme_id = raw_prefs.get("theme")
        if theme_id not in themes.THEMES:
            theme_id = "cathedral"
            store.save_prefs({"theme": theme_id})
        self._theme_id = theme_id
        # Этап 10: режим dark/light (пергаментная светлая палитра — в core.themes)
        self._theme_mode = themes.active_mode()
        self._palette = themes.active_palette(theme_id)

        self.fav_genres = str(raw_prefs["favGenres"]) if "favGenres" in raw_prefs else DEFAULT_FAV_GENRES
        self.fav_artists = str(raw_prefs["favArtists"]) if "favArtists" in raw_prefs else DEFAULT_FAV_ARTISTS
        if "favGenres" not in raw_prefs:
            store.save_prefs({"favGenres": self.fav_genres})
        if "favArtists" not in raw_prefs:
            store.save_prefs({"favArtists": self.fav_artists})

        self.profile_name = str(raw_prefs.get("profileName") or "Мой профиль")
        self.profile_bio = str(raw_prefs.get("profileBio") or "Слушаю музыку в Nocturne")
        self.profile_rune = str(raw_prefs.get("rune") or "☥")
        if "rune" not in raw_prefs:
            store.save_prefs({"rune": self.profile_rune})

        try:
            self._volume = max(0, min(100, int(prefs.get("volume", 100))))
        except Exception:
            self._volume = 100
        try:
            self.queue_limit = int(raw_prefs["queueLimit"]) if "queueLimit" in raw_prefs else 50
        except Exception:
            self.queue_limit = 50
        if self.queue_limit < 10:
            self.queue_limit = 50

        # Задача 3: плеер переехал в Профиль → «Моя музыка».
        self.tab = "profile"
        self.profile_section = str(raw_prefs.get("profileSection") or "music")
        if self.profile_section not in [x[0] for x in PROFILE_SECTIONS]:
            self.profile_section = "music"
        self.selected_playlist = str(raw_prefs.get("selectedPlaylist") or "")

        # --- Этап 7: адаптивная раскладка Flet (mobile < 700 / tablet ≥ 700) ---
        self.layout_mode = layout_mod.flet_mode(getattr(page, "width", 0) or 0)
        self._expanded_card = None      # раскрытие карточки в мобильной ленте
        self.group_form_open = False    # форма создания группы
        self.music_add_open = False    # форма добавления аудио в «Мою музыку»
        self.friends_hub_open = False  # Этап 12: инвайт/заявки в карточке Друзья
        self.badges_editor_open = False  # Этап 13: редактор бейджей профиля
        self.friend_code_draft = ""
        self.friend_searching = False
        self.friend_lookup_status = ""
        self.friend_lookup_result = None
        self._friend_code_input = None
        self._friend_search_btn = None
        self._friend_search_btn_text = None
        self._friend_status_lbl = None
        self._friend_result_box = None
        # Состояние камеры: флаг True выставляется ТОЛЬКО после await camera.initialize().
        self.camera_initialized = False
        self._qr_camera_initialized = False
        self._qr_scanning_active = False
        self._qr_scan_busy = False
        self._qr_camera_overlay = None
        self._qr_camera_ctl = None
        self._qr_status_text = None
        self._qr_scan_btn = None
        self._camera_overlay = None
        self._camera_ctl = None
        self._camera_recording = False
        self._permission_handler = None
        self._friend_code_cache = None
        self._friend_qr_png = None
        self._friend_qr_shown = False
        self.group_view = None          # открытая группа (блог) или None
        self.group_name_draft = ""
        self.group_desc_draft = ""
        self.post_draft = ""            # текст записи в композере блога
        self._post_image = None         # прикреплённая картинка записи
        self._post_track = None         # прикреплённый трек записи
        self.track_picker_open = False  # выбор трека из «Моей музыки»
        self._editing_post = None       # правится запись блога (✎) или None
        # Этап 11 (фикс Android): FilePicker — сервис, а не контрол в overlay.
        # Отдельный пикер на каждый канал выбора, чтобы on_result однозначно
        # знал назначение (фото истории/ленты/поста или аудио).
        self._file_pickers = {}
        self._pick_channel = None
        # --- Этап 8: «Лента круга» и «Истории на 24 часа» ---
        self.feed_draft = ""
        self.feed_image = None
        self.feed_sticker = None
        self.story_form_open = False
        self.story_image = None; self.story_media_type = "image"
        self.story_text_draft = ""
        self.story_sticker = None
        self.story_track_on = True
        self.story_view = None          # {"author_id", "index"} открытого просмотра
        self.comment_drafts = {}
        self._story_counter = None     # ft.Text со счётчиком символов истории
        # --- Этап 10: мобильный пикер стикеров/эмодзи и полноэкранный просмотр ---
        self.sticker_picker_target = None   # "feed" | "story" | None
        self.sticker_picker_tab = "hollow_smile_solo"
        self._story_overlay = None          # ft.Container в page.overlay (реальное приложение)
        self.watchdog_open = False          # Профиль → «🛡 Агент-диагност»
        self._wd_desc = ""
        self._wd_attach = True
        self._wd_result = ""
        self._wd_ticket = None
        self._phone_metrics = layout_mod.phone_metrics(getattr(page, "width", 0) or 0)
        # Имя/Фамилия профиля (сохраняются через profile_cards.save_name)
        _prof = store.load_profile()
        self.first_name = str(_prof.get("first_name") or "")
        self.last_name = str(_prof.get("last_name") or "")

        self.query = ""
        self.last_query = ""
        results = store.load_json(paths.RESULTS, [])
        self.results = results if isinstance(results, list) else []
        self.shown_query = store.text_read(paths.QUERY, "") or ""
        self.searching = False
        self.search_msg = ""
        self._search_seq = 0
        self.selected_genres = []
        self.selected_artist = ""

        self.source_label = ""
        self.source_url = ""
        self.src_msg = ""
        self.preview_id = ""
        self.new_playlist_name = ""

        self.sync_cfg = sync_mod.load_config()
        self.sync_url_value = str(self.sync_cfg.get("server_url") or "")
        self.sync_code_value = ""
        self.sync_msg = ""
        self.discovered = []
        self._sync_client = None

        self._seeking = False
        self._clipboard = None
        self._busy = False
        self._last_sig = None
        self._pending = False
        self._pending_force = False
        self._redraw_lock = threading.Lock()
        self._live_slider = None
        self._live_pos = None
        self._live_dur = None
        self._live_progress = None
        self._live_cover_text = None
        self._live_cover_box = None
        self._st = {}
        self._queue = {"items": [], "index": -1}

        t = self._palette
        page.title = "Nocturne"
        page.padding = 0
        page.spacing = 0
        page.bgcolor = t["ink"]
        page.theme_mode = (ft.ThemeMode.LIGHT if self._theme_mode == themes.LIGHT_MODE
                          else ft.ThemeMode.DARK)
        try:
            page.theme = ft.Theme(color_scheme_seed=t["gold"])
        except Exception:
            pass

        self.backend = FletAudioBackend(page, on_ui_change=self.request_redraw)
        player.set_backend(self.backend)
        player.set_sync_hook(self._data_changed)
        try:
            self.backend.set_volume(self._volume)
        except Exception:
            pass
        # Регистрируем FilePicker-сервисы до первой отрисовки страницы, чтобы
        # их id уже были известны клиенту и кнопки с action=PickFiles работали.
        self._init_file_pickers()
        try:
            self._relay_listener = relay_mod.RelayListener().start()
        except Exception:
            self._relay_listener = None

        # Постоянный заголовок: обновляется без пересборки поля ввода.
        self.header_rune_text = ft.Text(self.profile_rune, size=24, color=t["gold"])
        self.header_title_text = ft.Text("NOCTURNE", size=18, weight=ft.FontWeight.W_700,
                                         color=t["bone"], no_wrap=True)
        self.header_sub_text = ft.Text("", size=11, color=t["ash"], max_lines=1,
                                       no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
        self.header_status_text = ft.Text("тишина", size=11, color=t["gold"],
                                          no_wrap=True, text_align=ft.TextAlign.CENTER)
        self.header_status_box = ft.Container(
            content=self.header_status_text,
            padding=ft.Padding.symmetric(horizontal=9, vertical=5),
            border_radius=14,
            alignment=ft.Alignment(0, 0),
        )
        self.header_identity = ft.Container(
            content=ft.Row([
                self.header_rune_text,
                ft.Column([
                    self.header_title_text,
                    self.header_sub_text,
                ], spacing=0, expand=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            expand=True,
            on_click=lambda e: self.switch_tab("profile"),
            padding=ft.Padding(0, 0, 6, 0),
        )
        # Этап 10: компактный переключатель dark/light в шапке
        self.theme_mode_btn = ft.Container(
            content=ft.Text("☀️" if self._theme_mode == themes.DARK_MODE else "🌙",
                            size=16, text_align=ft.TextAlign.CENTER),
            width=38, height=38,
            alignment=ft.Alignment(0, 0),
            border_radius=12,
            bgcolor=hexrgba(t["panel2"], 0.72),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.30)),
            on_click=self._on_toggle_theme,
            tooltip="Переключить тёмную/светлую тему",
        )
        self.header = ft.Container(
            content=ft.Row([
                self.header_identity,
                self.header_status_box,
                self.theme_mode_btn,
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(14, 12, 14, 12),
            border_radius=16,
            border=ft.Border.all(1, hexrgba(t["gold"], 0.28)),
            gradient=ft.LinearGradient(
                begin=ft.Alignment(-1, -1), end=ft.Alignment(1, 1),
                colors=[t["glow"], t["panel"], t["ink"]],
            ),
        )

        self.tabs_row = ft.Row(controls=[], scroll=ft.ScrollMode.AUTO, spacing=6)
        self.tabs_box = ft.Container(
            content=self.tabs_row,
            padding=ft.Padding(12, 8, 12, 6),
        )

        self.body = ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, spacing=10)
        self.body_box = ft.Container(
            content=self.body,
            expand=True,
            padding=ft.Padding(12, 6, 12, 14),
        )

        # Этап 7: мини-плеер (над нижней панелью) и нижняя навигация
        self.mini_player = ft.Container(visible=False)
        self.nav_bar = self._build_nav_bar()
        self.root = ft.SafeArea(
            content=ft.Column([self.header, self.tabs_box, self.body_box,
                               self.mini_player, self.nav_bar],
                              expand=True, spacing=0),
            expand=True,
            avoid_intrusions_top=True,
            avoid_intrusions_bottom=True,
            avoid_intrusions_left=True,
            avoid_intrusions_right=True,
            maintain_bottom_view_padding=False,
        )
        page.add(self.root)
        self._wire_resize()               # page.width / on_resize (Этап 7)
        self._apply_layout()

        self._start_sync_client()
        self.redraw()

    # --- общая инфраструктура ---

    def _colors(self):
        return self._palette

    def _theme_name(self):
        return themes.THEMES.get(self._theme_id, themes.THEMES["cathedral"]).get("name", "Собор")

    def _active_tab(self):
        # Внутренний маршрут "player" больше не является пунктом меню:
        # подсвечиваем вкладку «Профиль» (музыка встроена в её раздел).
        if self.tab == "player":
            return "profile"
        if self.tab == "profile" and self.profile_section == "playlists":
            return "playlists"
        return self.tab

    def _open_music_section(self):
        """Открыть встроенный музыкальный раздел Профиля (бывшая вкладка Плеер)."""
        self.tab = "profile"
        self.profile_section = "music"

    def _genres(self):
        return parse_csv(self.fav_genres)

    def _artists(self):
        return parse_csv(self.fav_artists)

    def _quick_query(self):
        genres = []
        selected_lower = {x.lower() for x in self.selected_genres}
        for g in self._genres():
            if g.lower() in selected_lower:
                genres.append(g)
        parts = [self.selected_artist] if self.selected_artist else []
        parts.extend(genres)
        return " ".join(x for x in parts if x).strip()

    def _persist_ui_state(self, **vals):
        try:
            store.save_prefs(vals)
        except Exception:
            pass

    # --- Этап 7: адаптивная раскладка (page.width / on_resize) ---

    def _wire_resize(self):
        """Подписка на изменение ширины окна: flet 1.x — on_resize,
        свежие версии — on_resized (см. core.layout)."""
        for name in ("on_resized", "on_resize"):
            if hasattr(self.page, name):
                try:
                    setattr(self.page, name, self._on_resize)
                    return
                except Exception:
                    continue

    def _on_resize(self, e=None):
        """Брейкпоинты Flet: < 700 px — мобильный (нижняя навигация,
        карточки в ленту профиля), ≥ 700 px — планшет (2 колонки)."""
        width = getattr(e, "width", None)
        if width is None:
            width = getattr(self.page, "width", 0)
        mode = layout_mod.flet_mode(width)
        changed = mode != self.layout_mode
        self.layout_mode = mode
        self._phone_metrics = layout_mod.phone_metrics(width)
        if changed:
            self._apply_layout()
        self.request_redraw(force=True)

    def _apply_layout(self):
        """Переключение между мобильной и планшетной раскладкой:
        мобильная — верхние вкладки скрыты, закреплены мини-плеер
        и нижняя навигация (NavigationBar) над SafeArea.

        Этап 10: дополнительно ужаты отступы на 360 dp (compact), чтобы
        карточки и поля не вызывали горизонтального переполнения."""
        mobile = self.layout_mode == "mobile"
        self.tabs_box.visible = not mobile
        self.nav_bar.visible = mobile
        self.mini_player.visible = mobile
        m = getattr(self, "_phone_metrics", None) or layout_mod.phone_metrics(
            390 if mobile else 800)
        try:
            self.body_box.padding = ft.Padding(
                m["gutter"], 6, m["gutter"], 14)
        except Exception:
            pass
        try:
            self.nav_bar.height = m["nav_height"]
        except Exception:
            pass
        self._sync_nav_index()

    def _sync_nav_index(self):
        try:
            keys = [t[0] for t in TABS]
            self.nav_bar.selected_index = keys.index(self._active_tab())
        except Exception:
            pass

    def _build_nav_bar(self):
        """Нижняя навигация (мобильный режим < 700 px, Этап 7)."""
        t = self._colors()
        destinations = [
            ft.NavigationBarDestination(icon=TAB_ICONS.get(tid, ft.Icons.CIRCLE),
                                        label=lbl)
            for tid, lbl, _mark in TABS
        ]
        return ft.NavigationBar(
            destinations=destinations,
            selected_index=0,
            on_change=self._on_nav_change,
            bgcolor=t["panel"],
            elevation=6,
            # На узких экранах (360 dp) показываем подпись только выбранной
            # вкладки — 9 направлений не переполняют нижнюю панель.
            label_behavior=ft.NavigationBarLabelBehavior.ONLY_SHOW_SELECTED,
        )

    def _on_nav_change(self, e):
        idx = getattr(e, "selected_index", None)
        if idx is None:
            idx = getattr(getattr(e, "control", None), "selected_index", None)
        if idx is None:
            return
        try:
            tab = TABS[int(idx)][0]
        except Exception:
            return
        if tab != self._active_tab():
            self.switch_tab(tab)

    def _mini_row(self, st):
        """Контент мини-плеера: закреплён над нижней панелью (мобильный)."""
        t = self._colors()
        state = st.get("state") or "stopped"
        playing = state == "playing"
        has_track = bool(st.get("title"))
        title = str(st.get("title") or "Ничего не играет")
        sub = str(st.get("artist") or "Nocturne") if has_track \
            else "выбери трек во вкладке «Поиск»"
        cover = ft.Container(
            content=ft.Text(self.profile_rune if has_track else "☾", size=15,
                            color=t["gold"], text_align=ft.TextAlign.CENTER),
            width=36, height=36,
            alignment=ft.Alignment(0, 0),
            border_radius=10,
            border=ft.Border.all(1, hexrgba(t["gold"], 0.35)),
            bgcolor=hexrgba(t["blood"], 0.22),
        )
        play = self._icon_btn(
            ft.Icons.PAUSE if playing else ft.Icons.PLAY_ARROW,
            self._on_toggle, tone="primary", size=40, icon_size=18, radius=12)
        nxt = self._icon_btn(ft.Icons.SKIP_NEXT, self._on_next,
                             size=40, icon_size=18, radius=12)
        repeat = self._repeat_icon_btn(st, size=36, icon_size=17)
        row = ft.Row([
            cover,
            ft.Column([
                ft.Text(title, size=12, weight=ft.FontWeight.W_600,
                        color=t["bone"], max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                self._muted(sub, size=10, max_lines=1),
            ], spacing=1, expand=True),
            repeat, play, nxt,
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Container(
            content=row,
            padding=ft.Padding(12, 8, 12, 8),
            bgcolor=t["panel"],
            border=ft.Border.all(1, hexrgba(t["gold"], 0.22)),
            on_click=lambda e: self._open_music_section(),
            tooltip="Открыть «Мою музыку»",
        )

    # --- безопасная перерисовка ---

    def request_redraw(self, force=False):
        """Планирует перерисовку из любого потока, объединяя частые события."""
        with self._redraw_lock:
            if force:
                self._pending_force = True
            if self._pending:
                return
            self._pending = True
        try:
            self.page.run_task(self._async_redraw)
        except Exception:
            with self._redraw_lock:
                self._pending = False
            try:
                self._redraw_impl(force)
            except Exception:
                pass

    async def _async_redraw(self):
        try:
            await asyncio.sleep(0.04)
            with self._redraw_lock:
                force = self._pending_force
                self._pending_force = False
                self._pending = False
            self._redraw_impl(force)
        except Exception:
            with self._redraw_lock:
                self._pending = False

    def _data_changed(self):
        """Вызывается core.player / синхронизацией при изменении данных."""
        self.request_redraw(force=True)

    def redraw(self):
        self._redraw_impl(True)

    def _status_signature(self, st, q):
        return (
            st.get("state"), st.get("id"), st.get("url"), st.get("title"),
            int(st.get("dur") or 0), bool(st.get("cached")),
            len(q.get("items") or []), int(q.get("index", -1)),
        )

    def _redraw_impl(self, force=False):
        st = player.status()
        q = player.load_queue()
        sig = self._status_signature(st, q)
        if not force and sig == self._last_sig:
            # Слайдер/время живут в полном плеере, встроенном в Профиль→Музыка.
            music_open = self.tab == "player" or (
                self.tab == "profile" and self.profile_section == "music")
            if music_open:
                self._update_live(st)
            return
        self._last_sig = sig
        self._st = st
        self._queue = q
        t = self._colors()
        try:
            self.page.bgcolor = t["ink"]
        except Exception:
            pass
        self._update_header(st)
        self.tabs_row.controls = self._build_tabs()
        self._live_slider = None
        self._live_pos = None
        self._live_dur = None
        self._live_progress = None
        self._live_cover_text = None
        self._live_cover_box = None
        self.body.controls = self._build_tab_content(st, q)
        try:
            self.body.update()
        except Exception:
            pass
        try:
            self.tabs_row.update()
        except Exception:
            pass
        try:
            self.header.update()
        except Exception:
            pass
        # Этап 7: мини-плеер и индекс нижней навигации
        self._sync_nav_index()
        try:
            self.nav_bar.update()
        except Exception:
            pass
        try:
            self.mini_player.content = self._mini_row(st)
            self.mini_player.visible = self.layout_mode == "mobile"
            self.mini_player.update()
        except Exception:
            pass

    def _update_header(self, st):
        t = self._colors()
        state = st.get("state")
        status = "играет" if state == "playing" else ("пауза" if state == "paused" else "тишина")
        self.header_rune_text.value = self.profile_rune
        self.header_rune_text.color = t["gold"]
        self.header_title_text.color = t["bone"]
        self.header_sub_text.value = f"{self._profile_display_name()} • тема: {self._theme_name()}"
        self.header_sub_text.color = t["ash"]
        self.header_status_text.value = status
        self.header_status_text.color = t["gold"]
        self.header_status_box.bgcolor = hexrgba(t["gold"], 0.08)
        self.header_status_box.border = ft.Border.all(1, hexrgba(t["gold"], 0.30))
        self.header.border = ft.Border.all(1, hexrgba(t["gold"], 0.28))
        self.header.gradient = ft.LinearGradient(
            begin=ft.Alignment(-1, -1), end=ft.Alignment(1, 1),
            colors=[t["glow"], t["panel"], t["ink"]],
        )
        btn = getattr(self, "theme_mode_btn", None)
        if btn is not None:
            try:
                btn.content.value = "☀️" if self._theme_mode == themes.DARK_MODE else "🌙"
                btn.bgcolor = hexrgba(t["panel2"], 0.72)
                btn.border = ft.Border.all(1, hexrgba(t["gold"], 0.30))
            except Exception:
                pass

    # --- Этап 10: переключатель dark / light (пергаментная палитра) ---

    def _on_toggle_theme(self, e=None):
        self.toggle_theme()

    def toggle_theme(self):
        new_mode = (themes.LIGHT_MODE if self._theme_mode == themes.DARK_MODE
                    else themes.DARK_MODE)
        return self.set_theme_mode(new_mode)

    def set_theme_mode(self, mode):
        mode = themes.set_mode(mode)  # сохраняет theme_mode в prefs.json
        self._theme_mode = mode
        self._palette = themes.active_palette(self._theme_id)
        t = self._colors()
        try:
            self.page.bgcolor = t["ink"]
            self.page.theme_mode = (ft.ThemeMode.LIGHT if mode == themes.LIGHT_MODE
                                   else ft.ThemeMode.DARK)
            self.page.theme = ft.Theme(color_scheme_seed=t["gold"])
        except Exception:
            pass
        nav = getattr(self, "nav_bar", None)
        if nav is not None:
            try:
                nav.bgcolor = t["panel"]
            except Exception:
                pass
        btn = getattr(self, "theme_mode_btn", None)
        if btn is not None:
            try:
                btn.content.value = "🌙" if mode == themes.LIGHT_MODE else "☀️"
                btn.bgcolor = hexrgba(t["panel2"], 0.72)
                btn.border = ft.Border.all(1, hexrgba(t["gold"], 0.30))
            except Exception:
                pass
        self.toast("Светлая пергаментная тема" if mode == themes.LIGHT_MODE
                   else "Тёмная готическая тема")
        self.request_redraw(force=True)
        return mode

    # --- Этап 11: режим сезонного оформления (auto/none/new_year/halloween) ---

    def set_season_mode(self, mode, e=None):
        """Сохраняет режим сезона в общий prefs.json (ключ season_mode)."""
        mode = seasons.save_mode(mode)
        active = seasons.active_season(mode=mode)
        if active:
            self.toast("Сезон: " + str(active.get("name") or mode))
        elif mode == seasons.MODE_NONE:
            self.toast("Сезонные эффекты отключены")
        else:
            self.toast("Сезон: автоматически по дате")
        self.request_redraw(force=True)
        return mode

    def _update_live(self, st):
        if self._seeking:
            return
        pos = max(0, int(st.get("pos") or 0))
        dur = max(0, int(st.get("dur") or 0))
        changed = []
        if self._live_slider is not None and dur > 0:
            try:
                self._live_slider.max = max(1, dur)
                self._live_slider.value = min(pos, max(1, dur))
                self._live_slider.update()
            except Exception:
                pass
        if self._live_progress is not None and dur > 0:
            try:
                self._live_progress.value = max(0.0, min(1.0, pos / dur))
                self._live_progress.update()
            except Exception:
                pass
        if self._live_pos is not None:
            self._live_pos.value = fmt_time(pos) if dur > 0 else "--:--"
            changed.append(self._live_pos)
        if self._live_dur is not None:
            self._live_dur.value = fmt_time(dur) if dur > 0 else "--:--"
            changed.append(self._live_dur)
        for c in changed:
            try:
                c.update()
            except Exception:
                pass

    def _build_tabs(self):
        t = self._colors()
        active = self._active_tab()
        chips = []
        for tid, label, mark in TABS:
            on = tid == active
            chips.append(ft.Container(
                content=ft.Row([
                    ft.Text(mark, size=12, color=t["gold"] if on else t["ash"], no_wrap=True),
                    ft.Text(label, size=12, color=t["bone"] if on else t["ash"],
                            weight=ft.FontWeight.W_600 if on else ft.FontWeight.NORMAL,
                            no_wrap=True, max_lines=1),
                ], spacing=5, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                border_radius=10,
                bgcolor=hexrgba(t["blood"], 0.24) if on else hexrgba(t["panel"], 0.72),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.55) if on else hexrgba(t["ash"], 0.18)),
                on_click=lambda e, key=tid: self.switch_tab(key),
            ))
        return chips

    def switch_tab(self, tab):
        if tab == "player":
            # Обратная совместимость: старые вызовы ведём в Профиль → Музыка.
            self._open_music_section()
        elif tab == "playlists":
            self.tab = "profile"
            self.profile_section = "playlists"
        elif tab == "profile":
            self.tab = "profile"
            if self.profile_section == "playlists":
                self.profile_section = "profile"
        else:
            self.tab = tab
        try:
            self.page.run_task(self.body.scroll_to, offset=0, duration=120)
        except Exception:
            pass
        self.redraw()

    def _build_tab_content(self, st, q):
        if self.tab == "player":
            return self._tab_player(st, q)
        if self.tab == "search":
            return self._tab_search(st)
        if self.tab == "history":
            return self._tab_history(st)
        if self.tab == "prefs":
            return self._tab_prefs()
        if self.tab == "friends":
            return [self._card_friends()]
        if self.tab == "profile":
            return self._tab_profile(st, q)
        if self.tab == "feed":
            return self._tab_feed(st, q)
        if self.tab == "services":
            return self._tab_services()
        return self._tab_sync()

    # --- общие виджеты ---

    def toast(self, text):
        t = self._colors()
        try:
            self.page.show_dialog(ft.SnackBar(
                content=ft.Text(str(text)[:180], color=t["bone"]),
                bgcolor=t["panel2"],
                duration=2200,
            ))
        except Exception:
            pass

    def _section(self, text, trailing=None):
        t = self._colors()
        row = [
            ft.Text("✦", size=12, color=t["gold"], no_wrap=True),
            ft.Text(str(text).upper(), size=11, weight=ft.FontWeight.W_700,
                    color=t["gold"], no_wrap=True, max_lines=1),
            ft.Container(expand=True, height=1, bgcolor=hexrgba(t["gold"], 0.22)),
        ]
        if trailing is not None:
            row.append(trailing)
        return ft.Row(row, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _muted(self, text, size=12, color=None, max_lines=2, align=None):
        return ft.Text(str(text or ""), size=size, color=color or self._colors()["ash"],
                       max_lines=max_lines, text_align=align)

    def _card(self, content, pad=14, highlight=False, gradient=False, on_tap=None,
              border_color=None, bgcolor=None, key=None):
        t = self._colors()
        kwargs = {
            "content": content,
            "padding": pad,
            "border_radius": 14,
            "border": ft.Border.all(1, border_color or hexrgba(t["gold"], 0.28 if highlight else 0.18)),
        }
        if key is not None:
            kwargs["key"] = key
        if gradient:
            kwargs["gradient"] = ft.LinearGradient(
                begin=ft.Alignment(-1, -1), end=ft.Alignment(1, 1),
                colors=[t["glow"], t["panel"], t["ink"]],
            )
            kwargs["bgcolor"] = None
        else:
            kwargs["bgcolor"] = bgcolor or (hexrgba(t["panel2"], 0.78) if highlight else hexrgba(t["panel"], 0.88))
        if on_tap is not None:
            kwargs["on_click"] = on_tap
        return ft.Container(**kwargs)

    def _btn(self, label, on_click=None, tone="plain", height=38, expand=False, width=None,
             text_size=12, icon=None, bold=False, radius=10, action=None):
        t = self._colors()
        if tone == "primary":
            bg, border, fg = hexrgba(t["blood"], 0.55), hexrgba(t["gold"], 0.45), t["bone"]
        elif tone == "gold":
            bg, border, fg = hexrgba(t["gold"], 0.10), hexrgba(t["gold"], 0.30), t["gold"]
        elif tone == "muted":
            bg, border, fg = hexrgba(t["panel2"], 0.50), hexrgba(t["ash"], 0.18), t["ash"]
        elif tone == "danger":
            bg, border, fg = hexrgba(DANGER, 0.10), hexrgba(DANGER, 0.30), DANGER
        elif tone == "solid":
            bg, border, fg = t["gold"], t["gold"], t["ink"]
        else:
            bg, border, fg = hexrgba(t["panel2"], 0.76), hexrgba(t["ash"], 0.22), t["bone"]
        items = []
        if icon is not None:
            items.append(ft.Icon(icon, size=16, color=fg))
        items.append(ft.Text(label, size=text_size, color=fg,
                             weight=ft.FontWeight.W_700 if bold else ft.FontWeight.W_500,
                             no_wrap=True, max_lines=1, text_align=ft.TextAlign.CENTER))
        kwargs = {
            "content": ft.Row(items, spacing=5, tight=True, alignment=ft.MainAxisAlignment.CENTER,
                              vertical_alignment=ft.CrossAxisAlignment.CENTER),
            "height": height,
            "padding": ft.Padding.symmetric(horizontal=8, vertical=0),
            "alignment": ft.Alignment(0, 0),
            "border_radius": radius,
            "bgcolor": bg,
            "border": ft.Border.all(1, border),
        }
        # Кнопка может либо слать клик в Python, либо нести клиентское действие
        # (например PickFiles), которое выполняется внутри жеста на Android.
        if on_click is not None:
            kwargs["on_click"] = on_click
        if action is not None:
            kwargs["action"] = action
        if expand:
            kwargs["expand"] = True
        if width is not None:
            kwargs["width"] = width
        return ft.Container(**kwargs)

    def _icon_btn(self, icon, on_click, tone="plain", size=48, icon_size=22,
                  radius=14, tooltip=None):
        t = self._colors()
        if tone == "primary":
            bg, border, fg = hexrgba(t["blood"], 0.55), hexrgba(t["gold"], 0.50), t["gold"]
        elif tone == "danger":
            bg, border, fg = hexrgba(DANGER, 0.08), hexrgba(DANGER, 0.28), DANGER
        elif tone == "gold":
            bg, border, fg = hexrgba(t["gold"], 0.08), hexrgba(t["gold"], 0.22), t["gold"]
        else:
            bg, border, fg = hexrgba(t["panel2"], 0.80), hexrgba(t["ash"], 0.22), t["bone"]
        return ft.Container(
            content=ft.Icon(icon, size=icon_size, color=fg),
            width=size, height=size,
            alignment=ft.Alignment(0, 0),
            border_radius=radius,
            bgcolor=bg,
            border=ft.Border.all(1, border),
            on_click=on_click,
            tooltip=tooltip,
        )

    def _repeat_icon_btn(self, st, size=48, icon_size=22):
        """Кнопка цикла повтора off → all → one с различимым значком и подсказкой."""
        mode = str((st or {}).get("repeat") or player.get_repeat())
        if mode == player.REPEAT_ONE:
            icon, tone, tip = ft.Icons.REPEAT_ONE, "gold", "Повтор одного трека (1): вкл"
        elif mode == player.REPEAT_ALL:
            icon, tone, tip = ft.Icons.REPEAT, "gold", "Повтор всего списка: вкл"
        else:
            icon, tone, tip = ft.Icons.REPEAT, "plain", "Повтор: выкл (off → все → один)"
        return self._icon_btn(icon, self._on_cycle_repeat, tone=tone,
                              size=size, icon_size=icon_size, radius=max(10, size // 3),
                              tooltip=tip)

    def _input(self, value="", placeholder="", on_change=None, on_submit=None,
               height=44, expand=False, keyboard_type=None, max_length=None,
               text_size=14, autofocus=False):
        t = self._colors()
        kw = {
            "value": str(value or ""),
            "hint_text": placeholder,
            "hint_style": ft.TextStyle(color=hexrgba(t["ash"], 0.72), size=12),
            "height": height,
            "text_size": text_size,
            "color": t["bone"],
            "cursor_color": t["gold"],
            "filled": True,
            "fill_color": hexrgba(t["panel2"], 0.72),
            "border": {
                ft.ControlState.DEFAULT: ft.OutlineInputBorder(
                    side=ft.BorderSide(1, hexrgba(t["gold"], 0.22)),
                    border_radius=10,
                ),
                ft.ControlState.FOCUSED: ft.OutlineInputBorder(
                    side=ft.BorderSide(1, t["gold"]),
                    border_radius=10,
                ),
            },
            "content_padding": ft.Padding.symmetric(horizontal=10, vertical=8),
            "dense": True,
            "on_change": on_change,
            "on_submit": on_submit,
            "expand": expand,
            "autofocus": autofocus,
        }
        if keyboard_type is not None:
            kw["keyboard_type"] = keyboard_type
        if max_length is not None:
            kw["max_length"] = max_length
        return ft.TextField(**kw)

    def _flow(self, controls, spacing=8):
        return ft.Row(controls, wrap=True, spacing=spacing, run_spacing=spacing,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _empty(self, glyph, title, subtitle):
        t = self._colors()
        return self._card(ft.Column([
            ft.Text(glyph, size=28, color=t["gold"], text_align=ft.TextAlign.CENTER),
            ft.Text(title, size=15, weight=ft.FontWeight.W_700, color=t["bone"],
                    text_align=ft.TextAlign.CENTER),
            self._muted(subtitle, size=12, align=ft.TextAlign.CENTER, max_lines=4),
        ], spacing=7, horizontal_alignment=ft.CrossAxisAlignment.CENTER), pad=18)

    def _metric(self, label, value, value_size=19):
        t = self._colors()
        return ft.Container(
            content=ft.Column([
                ft.Text(str(value), size=value_size, weight=ft.FontWeight.W_700,
                        color=t["gold"], max_lines=1, no_wrap=True),
                self._muted(label, size=10, max_lines=1),
            ], spacing=2),
            padding=ft.Padding(9, 9, 9, 9),
            border_radius=12,
            bgcolor=hexrgba(t["panel2"], 0.65),
            border=ft.Border.all(1, hexrgba(t["ash"], 0.14)),
            expand=True,
        )

    def _active_playlist(self, playlists=None):
        pls = playlists if playlists is not None else store.load_playlists()
        if not pls:
            return None
        for p in pls:
            if str(p.get("id")) == self.selected_playlist:
                return p
        return pls[0]

    def _selected_or_pref_playlist(self):
        pls = store.load_playlists()
        active = self._active_playlist(pls)
        if active and self.selected_playlist != active.get("id"):
            self.selected_playlist = str(active.get("id") or "")
            self._persist_ui_state(selectedPlaylist=self.selected_playlist)
        return pls, active

    def _start_play(self, items, index, paused=False, go_player=True):
        items = [x for x in (items or []) if isinstance(x, dict)]
        if not items:
            return
        index = max(0, min(int(index or 0), len(items) - 1))
        payload = {"items": items, "index": index}
        b64 = store.b64e(json.dumps(payload, ensure_ascii=False))
        try:
            if paused:
                q = {"items": items, "index": index}
                player.save_queue(q)
                ok = player.play_track(items[index], q, index, paused=True)
            else:
                ok = player.playqueue(b64)
            if ok is False:
                self.toast("Не удалось запустить трек")
                return
            if go_player:
                self._open_music_section()
            self.redraw()
            self.request_redraw(force=True)
        except Exception as exc:
            self.toast("Ошибка запуска: " + str(exc)[:100])

    def _add_to_active_playlist(self, item):
        pls, active = self._selected_or_pref_playlist()
        if not active:
            self.tab = "profile"
            self.profile_section = "playlists"
            self.toast("Сначала создай плейлист")
            self.redraw()
            return False
        pid = str(active.get("id") or "")
        name = active.get("name") or "Плейлист"
        try:
            added = store.pl_add(pid, item)
        except Exception as exc:
            self.toast("Ошибка плейлиста: " + str(exc)[:100])
            return False
        if added:
            self.toast("Добавлено в «" + str(name) + "»")
        else:
            self.toast("Уже есть в «" + str(name) + "»")
        self.request_redraw(force=True)
        return bool(added)

    # --- общие элементы списков ---

    def _track_row(self, item, items, index, st, mode="result", on_delete=None):
        t = self._colors()
        active = track_active(st, item)
        playing = st.get("state") == "playing"
        title = item.get("title") or item.get("url") or "Без названия"
        artist = item.get("artist") or "Неизвестный исполнитель"
        dur = int(item.get("dur") or 0)
        sub = artist + (f"  ·  {fmt_time(dur)}" if dur > 0 else "")

        if mode in ("queue", "playlist", "library"):
            mark = "♫" if active and playing else str(index + 1)
        elif mode == "history":
            mark = "♫" if active and playing else "↺"
        else:
            mark = "♫" if active and playing else "♪"

        left = ft.Container(
            content=ft.Text(mark, size=12, color=t["gold"] if active else t["ash"],
                            weight=ft.FontWeight.W_700, text_align=ft.TextAlign.CENTER),
            width=40, height=40,
            border_radius=9,
            alignment=ft.Alignment(0, 0),
            bgcolor=hexrgba(t["blood"], 0.28) if active else hexrgba(t["gold"], 0.08),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.45) if active else hexrgba(t["gold"], 0.18)),
        )

        info_controls = [
            ft.Text(title, size=13, weight=ft.FontWeight.W_600 if active else ft.FontWeight.W_500,
                    color=t["gold"] if active else t["bone"], max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS),
            self._muted(sub, size=11, max_lines=1),
        ]
        if mode == "history":
            tags = []
            tags.append(ft.Text("офлайн" if item.get("cached") else "онлайн", size=10,
                                color=t["gold"] if item.get("cached") else t["ash"]))
            if item.get("source"):
                tags.append(ft.Text(str(item.get("source"))[:18], size=10,
                                    color=hexrgba(t["ash"], 0.85)))
            info_controls.append(ft.Row(tags, spacing=8))
        elif item.get("cached"):
            info_controls[1] = self._muted(sub + "  ·  офлайн", size=11, max_lines=1)

        if mode == "playlist" and on_delete is not None:
            right = self._btn("✕", on_delete, tone="danger", width=32, height=32,
                              text_size=13, radius=8)
        else:
            label = ("Играет" if playing else "Пауза") if active else "Играть"
            plus_btn = ft.Container(
                content=ft.Text("+", size=17, color=t["gold"], text_align=ft.TextAlign.CENTER),
                width=30, height=30,
                alignment=ft.Alignment(0, 0),
                border_radius=8,
                bgcolor=hexrgba(t["panel2"], 0.65),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.22)),
                on_click=lambda e, it=item: self._add_to_active_playlist(it),
            )
            right = ft.Column([
                ft.Text(label, size=10, color=t["gold"] if active else hexrgba(t["ash"], 0.9),
                        max_lines=1, no_wrap=True),
                plus_btn,
            ], spacing=5, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True)

        row = ft.Row([
            left,
            ft.Column(info_controls, spacing=2, expand=True),
            right,
        ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER)

        return self._card(
            row,
            pad=ft.Padding(10, 8, 8, 8),
            highlight=active,
            border_color=hexrgba(t["gold"], 0.52 if active else 0.14),
            bgcolor=hexrgba(t["blood"], 0.20) if active else hexrgba(t["panel"], 0.74),
            on_tap=lambda e, arr=list(items or []), idx=index: self._start_play(arr, idx),
        )

    def _url_btn(self, label, url, expand=True, height=34):
        t = self._colors()
        c = ft.Container(
            content=ft.Text(label, size=11, color=t["ash"], text_align=ft.TextAlign.CENTER,
                            no_wrap=True, max_lines=1),
            height=height,
            padding=ft.Padding.symmetric(horizontal=8, vertical=0),
            alignment=ft.Alignment(0, 0),
            border_radius=10,
            bgcolor=hexrgba(t["panel2"], 0.50),
            border=ft.Border.all(1, hexrgba(t["ash"], 0.18)),
            url=url,
        )
        if expand:
            c.expand = True
        return c

    def _status_pill_text(self, active):
        if not active:
            return "Играть"
        return "Играет" if self._st.get("state") == "playing" else "Пауза"

    # --- вкладка Плеер ---

    def _tab_player(self, st, q):
        t = self._colors()
        state = st.get("state") or "stopped"
        playing = state == "playing"
        paused = state == "paused"
        stopped = not playing and not paused
        items = q.get("items") or []
        idx = int(q.get("index", -1))
        has_queue = len(items) > 0
        has_track = (not stopped) or bool(st.get("url"))
        dur = int(st.get("dur") or 0)
        pos = max(0, min(int(st.get("pos") or 0), dur if dur > 0 else 0))
        out = []

        cover_text = ft.Text(self.profile_rune if has_track else "☾", size=34,
                             color=t["gold"], text_align=ft.TextAlign.CENTER)
        cover_status = ft.Text("звучит" if playing else ("пауза" if paused else "тишина"),
                               size=10, color=t["ash"], text_align=ft.TextAlign.CENTER)
        self._live_cover_text = cover_status
        cover = ft.Container(
            content=ft.Column([cover_text, cover_status], spacing=4,
                              alignment=ft.MainAxisAlignment.CENTER,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            width=112, height=112,
            alignment=ft.Alignment(0, 0),
            border_radius=18,
            border=ft.Border.all(1, hexrgba(t["gold"], 0.28)),
            gradient=ft.RadialGradient(
                center=ft.Alignment(-0.35, -0.30), radius=0.90,
                colors=[t["glow"], t["panel2"], t["ink"]],
            ),
        )

        queue_line = (
            f"Очередь готова • {len(items)} трек(ов)" if has_queue
            else "Отдельный плеер внутри приложения"
        )
        hero_children = [
            ft.Row([
                self._muted("Сейчас играет", size=11, max_lines=1),
                ft.Container(expand=True),
                ft.Text(f"{idx + 1 if idx >= 0 else 0}/{len(items)}", size=11,
                        color=t["gold"], no_wrap=True),
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([
                cover,
                ft.Column([
                    ft.Text(st.get("title") if has_track and st.get("title") else "Трек не выбран",
                            size=16, weight=ft.FontWeight.W_700, color=t["bone"],
                            max_lines=3, overflow=ft.TextOverflow.ELLIPSIS),
                    self._muted(
                        (st.get("artist") or "Неизвестный исполнитель") if has_track
                        else "Открой вкладку «Поиск» и нажми на трек.",
                        size=12, max_lines=2,
                    ),
                    ft.Text(queue_line, size=11, color=hexrgba(t["gold"], 0.85), max_lines=2),
                ], spacing=5, expand=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]

        # Прогресс и время
        slider_enabled = has_track and dur > 0
        slider = ft.Slider(
            min=0, max=max(1, dur), value=min(pos, max(1, dur)),
            active_color=t["gold"], inactive_color=hexrgba(t["ash"], 0.20),
            thumb_color=t["gold"],
            disabled=not slider_enabled,
            on_change_start=self._on_seek_start,
            on_change=self._on_slider_drag,
            on_change_end=self._on_seek_end,
        )
        self._live_slider = slider
        progress = slider

        self._live_pos = ft.Text(fmt_time(pos) if dur > 0 else "--:--", size=11,
                                 color=t["ash"], no_wrap=True)
        self._live_dur = ft.Text(fmt_time(dur) if dur > 0 else "--:--", size=11,
                                 color=t["ash"], no_wrap=True)
        hero_children.append(ft.Column([
            progress,
            ft.Row([self._live_pos, ft.Container(expand=True), self._live_dur]),
            ft.Row([
                self._btn("-15с", lambda e: self._seek_rel(-15), tone="plain",
                          height=34, expand=True, text_size=11),
                self._btn("+15с", lambda e: self._seek_rel(15), tone="plain",
                          height=34, expand=True, text_size=11),
                self._btn("В начало", lambda e: self._seek_abs(0), tone="gold",
                          height=34, expand=True, text_size=11),
            ], spacing=7),
        ], spacing=3))

        # Главные кнопки управления
        hero_children.append(ft.Row([
            self._icon_btn(ft.Icons.SKIP_PREVIOUS, self._on_prev, size=48, icon_size=22),
            self._icon_btn(ft.Icons.PAUSE if playing else ft.Icons.PLAY_ARROW,
                           self._on_toggle, tone="primary", size=58, icon_size=28, radius=18),
            self._icon_btn(ft.Icons.SKIP_NEXT, self._on_next, size=48, icon_size=22),
            self._repeat_icon_btn(st, size=48, icon_size=22),
            self._icon_btn(ft.Icons.STOP, self._on_stop, tone="danger", size=48, icon_size=21),
        ], spacing=8, alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER))

        hero_children.append(ft.Row([
            self._btn("+ Трек", self._on_add_current, tone="gold", height=40,
                      expand=True, text_size=12),
            self._btn("К поиску", lambda e: self.switch_tab("search"), tone="gold",
                      height=40, expand=True, text_size=12),
        ], spacing=8))

        # Громкость
        vol_slider = ft.Slider(
            min=0, max=100, value=self._volume,
            active_color=t["gold"], inactive_color=hexrgba(t["ash"], 0.20),
            thumb_color=t["gold"], on_change_end=self._on_volume,
        )
        hero_children.append(ft.Row([
            ft.Icon(ft.Icons.VOLUME_UP, size=18, color=t["ash"]),
            ft.Container(content=vol_slider, expand=True),
        ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))

        out.append(self._card(ft.Column(hero_children, spacing=12), pad=16,
                              gradient=True, border_color=hexrgba(t["gold"], 0.22)))

        # Сохранённые ссылки на музыку
        sources = store.load_sources()
        full = len(sources) >= paths.MAX_SOURCES
        out.append(self._section("Ссылки на музыку"))
        label_input = self._input(
            value=self.source_label, placeholder="напр. Мой фонк-микс",
            on_change=self._on_source_label_change, height=40, text_size=13,
        )
        url_input = self._input(
            value=self.source_url, placeholder="https://...",
            on_change=self._on_source_url_change, height=40, text_size=13,
            keyboard_type=ft.KeyboardType.URL,
        )
        src_children = [
            self._muted("Сохрани ссылку и подпись — потом переключайся между ними. До 15 ссылок.", size=12),
            ft.Row([
                ft.Text("Подпись", size=11, color=t["gold"], no_wrap=True),
                ft.Container(content=label_input, expand=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([
                ft.Text("Ссылка", size=11, color=t["gold"], no_wrap=True),
                ft.Container(content=url_input, expand=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([
                self._btn("Лимит 15" if full else "Добавить ссылку",
                          self._on_source_add, tone="primary" if not full else "muted",
                          height=38, expand=True, text_size=12),
                ft.Text(f"{len(sources)} / {paths.MAX_SOURCES}", size=11,
                        color=t["ash"], no_wrap=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]
        msg = str(self.src_msg or store.text_read(paths.SRC_MSG, "") or "").strip()
        if msg:
            src_children.append(ft.Text(msg, size=11, color=t["gold"], max_lines=2))
        out.append(self._card(ft.Column(src_children, spacing=8), pad=14,
                              border_color=hexrgba(t["gold"], 0.22)))

        if not sources:
            out.append(self._card(self._muted(
                "Сохранённых ссылок пока нет. Добавь одну — она появится здесь с подписью.", size=12), pad=14))
        else:
            for sc in sources:
                out.append(self._source_card(sc))

        # Очередь
        out.append(self._section(
            "Очередь",
            trailing=self._btn("+ Трек", self._on_add_current, tone="gold",
                               height=28, text_size=10, radius=8),
        ))
        if not has_queue:
            out.append(self._card(ft.Column([
                ft.Text("Очередь пуста", size=14, weight=ft.FontWeight.W_600, color=t["bone"]),
                self._muted("Открой «Поиск», найди треки и тапни по нужному — он включится, а список станет очередью.", size=12),
            ], spacing=5), pad=14))
        else:
            out.append(ft.Row([
                self._muted(f"В очереди {len(items)} трек(ов) • сейчас {idx + 1 if idx >= 0 else '—'}", size=11, max_lines=1),
                ft.Container(expand=True),
                self._btn("С начала", self._on_play_queue, tone="primary",
                          height=28, text_size=10, radius=8),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            for i, item in enumerate(items):
                out.append(self._track_row(item, items, i, st, mode="queue"))

        out.append(self._muted(
            "Плеер внутри приложения (flet_audio). Поиск: Deezer (обычно доступны превью 30с) + прямые ссылки. Если поиск пустой — нажми «Загрузить тестовые треки».",
            size=11, max_lines=4))
        return out

    def _source_card(self, sc):
        t = self._colors()
        sid = str(sc.get("id") or "")
        label = sc.get("label") or "Ссылка"
        count = int(sc.get("count") or 0)
        children = [
            ft.Row([
                ft.Text(label, size=14, weight=ft.FontWeight.W_600, color=t["bone"],
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                ft.Text(f"{count} трек.", size=11, color=t["gold"], no_wrap=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self._muted(sc.get("url") or "", size=11, max_lines=1),
            ft.Row([
                self._btn("Играть", lambda e, s=sid: self._on_source_load(s, True),
                          tone="primary", height=34, expand=True, text_size=11, radius=9),
                self._btn("Скрыть" if self.preview_id == sid else "Песни",
                          lambda e, s=sid: self._toggle_preview(s),
                          tone="plain", height=34, expand=True, text_size=11, radius=9),
                self._btn("Обновить", lambda e, s=sid: self._on_source_refresh(s),
                          tone="plain", height=34, expand=True, text_size=11, radius=9),
                self._btn("✕", lambda e, s=sid: self._on_source_delete(s),
                          tone="danger", width=34, height=34, text_size=12, radius=9),
            ], spacing=7),
        ]
        if self.preview_id == sid:
            preview = list(sc.get("preview") or [])
            preview_controls = []
            for p in preview[:12]:
                title = p.get("title") or "Без названия"
                artist = p.get("artist") or ""
                preview_controls.append(self._muted(
                    title + (f" · {artist}" if artist else ""), size=11, max_lines=1))
            if count > len(preview):
                preview_controls.append(self._muted(
                    f"…и ещё {count - len(preview)}", size=10, max_lines=1))
            if not preview_controls:
                preview_controls.append(self._muted("Превью пока недоступно.", size=11))
            preview_controls.append(self._btn(
                "Взять в плеер", lambda e, s=sid: self._on_source_load(s, False),
                tone="gold", height=32, expand=True, text_size=11, radius=9))
            children.append(ft.Container(
                content=ft.Column(preview_controls, spacing=4),
                padding=ft.Padding(10, 8, 10, 8),
                border_radius=10,
                bgcolor=hexrgba(t["panel2"], 0.65),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.20)),
            ))
        return self._card(ft.Column(children, spacing=8), pad=12,
                          border_color=hexrgba(t["gold"], 0.20))

    # --- вкладка Поиск ---

    def _tab_search(self, st):
        t = self._colors()
        out = []
        search_field = self._input(
            value=self.query,
            placeholder="Трек, исполнитель или ссылка...",
            on_change=self._on_query_change,
            on_submit=self._on_search_submit,
            height=44, expand=True, text_size=13,
        )
        genre_chips = []
        selected_lower = {x.lower() for x in self.selected_genres}
        genres = self._genres()
        for g in genres:
            active = g.lower() in selected_lower
            genre_chips.append(ft.Container(
                content=ft.Text(g, size=11, color=t["gold"] if active else t["bone"],
                                no_wrap=True, max_lines=1),
                padding=ft.Padding.symmetric(horizontal=11, vertical=8),
                border_radius=17,
                border=ft.Border.all(1, hexrgba(t["gold"], 0.55) if active else hexrgba(t["ash"], 0.20)),
                bgcolor=hexrgba(t["blood"], 0.28) if active else hexrgba(t["panel2"], 0.80),
                on_click=lambda e, genre=g.lower(): self._toggle_genre(genre),
            ))
        artist_chips = []
        for a in self._artists():
            active = self.selected_artist.lower() == a.lower()
            artist_chips.append(ft.Container(
                content=ft.Text(a, size=11, color=t["gold"] if active else t["bone"],
                                no_wrap=True, max_lines=1),
                padding=ft.Padding.symmetric(horizontal=11, vertical=8),
                border_radius=17,
                border=ft.Border.all(1, hexrgba(t["gold"], 0.55) if active else hexrgba(t["ash"], 0.20)),
                bgcolor=hexrgba(t["blood"], 0.28) if active else hexrgba(t["panel2"], 0.80),
                on_click=lambda e, artist=a: self._toggle_artist(artist),
            ))

        search_children = [
            self._section("Поиск музыки"),
            ft.Row([
                search_field,
                self._btn("Найти", self._on_search_button, tone="primary",
                          width=78, height=44, text_size=12, bold=True),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([
                self._btn("Вставить ссылку", self._on_paste_search, tone="plain",
                          height=36, expand=True, text_size=11),
                self._btn("Сброс", self._on_reset_search, tone="muted",
                          width=78, height=36, text_size=11),
            ], spacing=8),
            ft.Row([
                self._url_btn("Открыть YouTube", "https://m.youtube.com/"),
                self._url_btn("Открыть YT Music", "https://music.youtube.com/"),
            ], spacing=8),
            self._muted(
                "Можно слушать из обычного браузера: скопируй ссылку на песню или на страницу со списком песен (например muzofond.fm/collections/...) и нажми «Вставить ссылку».",
                size=11, max_lines=3),
        ]
        quick = self._quick_query()
        if quick:
            selected_parts = []
            if self.selected_artist:
                selected_parts.append(self.selected_artist)
            active_genres = [g for g in genres if g.lower() in selected_lower]
            selected_parts.extend(active_genres)
            search_children.append(ft.Row([
                self._muted("Выбрано:", size=11, max_lines=1),
                ft.Text(", ".join(selected_parts), size=11, color=t["gold"], max_lines=1, expand=True),
                ft.Text("сбросить", size=11, color=t["ash"],
                        on_tap=lambda e: self._clear_selection()),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))

        search_children.append(self._section("Жанры (можно выбрать несколько)"))
        if genre_chips:
            search_children.append(self._flow(genre_chips))
        else:
            search_children.append(self._muted("Добавь любимые жанры во вкладке «Вкусы».", size=11))
        search_children.append(self._section("Исполнители"))
        if artist_chips:
            search_children.append(self._flow(artist_chips))
        else:
            search_children.append(self._muted("Добавь любимых исполнителей во вкладке «Вкусы».", size=11))
        out.append(self._card(ft.Column(search_children, spacing=9), pad=13,
                              border_color=hexrgba(t["gold"], 0.18)))

        # Результаты
        shown = (self.shown_query or self.query or "").strip()
        header_row = ft.Row([
            ft.Text(("РЕЗУЛЬТАТЫ: " + shown) if shown else "РЕЗУЛЬТАТЫ", size=11,
                    weight=ft.FontWeight.W_700, color=t["gold"], no_wrap=True,
                    overflow=ft.TextOverflow.ELLIPSIS, expand=True),
            self._btn("очистить", self._on_clear_results, tone="muted",
                      height=26, text_size=10, radius=8) if self.results else ft.Container(width=0),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        out.append(header_row)

        if self.searching:
            out.append(self._card(ft.Row([
                ft.ProgressBar(width=24, color=t["gold"], bgcolor=hexrgba(t["ash"], 0.18)),
                ft.Text("Ищу музыку…", size=13, color=t["gold"]),
            ], spacing=10), pad=12))
        elif self.search_msg:
            out.append(self._card(self._muted(self.search_msg, size=12), pad=12))

        if not self.results and not self.searching:
            demo_btn = self._btn("Загрузить тестовые треки", self._load_demo_tracks,
                                 tone="gold", height=38, text_size=12)
            out.append(self._card(ft.Column([
                ft.Text("☾", size=28, color=t["gold"], text_align=ft.TextAlign.CENTER),
                ft.Text("Пока ничего не найдено", size=15, weight=ft.FontWeight.W_700,
                        color=t["bone"], text_align=ft.TextAlign.CENTER),
                self._muted(
                    "Нажми на жанр/исполнителя выше или введи запрос и нажми «Найти». Потом тапни по треку, чтобы включить.",
                    size=12, align=ft.TextAlign.CENTER, max_lines=4),
                demo_btn,
            ], spacing=8, horizontal_alignment=ft.CrossAxisAlignment.CENTER), pad=18))
        else:
            for i, item in enumerate(self.results):
                out.append(self._track_row(item, self.results, i, st, mode="result"))

        # Рекомендации
        an = store.analysis()
        top_names = [str(a.get("name") or "") for a in (an.get("topArtists") or [])[:4]]
        suggest_queries = []
        for qv in top_names + genres:
            if qv and qv not in suggest_queries:
                suggest_queries.append(qv)
        can_recommend = int(an.get("total") or 0) > 0
        rec_children = [
            self._section("Для вас"),
            ft.Text("Похоже на то, что слушаете", size=12, color=t["bone"]),
        ]
        if not can_recommend:
            rec_children.append(self._muted(
                "Включи пару треков — здесь появятся подсказки по твоим артистам и жанрам.", size=12))
        elif suggest_queries:
            rec_children.append(self._flow([
                ft.Container(
                    content=ft.Text(qv, size=11, color=t["bone"], no_wrap=True, max_lines=1),
                    padding=ft.Padding.symmetric(horizontal=11, vertical=8),
                    border_radius=17,
                    border=ft.Border.all(1, hexrgba(t["gold"], 0.28)),
                    bgcolor=hexrgba(t["panel2"], 0.80),
                    on_click=lambda e, qq=qv: self._search_text(qq),
                )
                for qv in suggest_queries[:14]
            ]))
        rec_children.append(ft.Row([
            self._btn("Микс по артистам", self._on_smart_mix, tone="primary",
                      height=42, expand=True, text_size=11),
            self._btn("Вам может понравиться", self._on_smart_suggest, tone="primary",
                      height=42, expand=True, text_size=11),
        ], spacing=8))
        rec_children.append(self._muted(
            "Подборки учитывают историю и не включают треки, которые ты уже слушал.", size=11, max_lines=2))
        out.append(self._card(ft.Column(rec_children, spacing=9), pad=14,
                              border_color=hexrgba(t["gold"], 0.20)))
        return out

    # --- вкладка История ---

    def _tab_history(self, st):
        t = self._colors()
        hist = store.load_history()
        out = [self._card(ft.Column([
            ft.Row([
                ft.Text("✦", size=12, color=t["gold"]),
                ft.Text("ИСТОРИЯ ПРОСЛУШИВАНИЯ", size=11, weight=ft.FontWeight.W_700,
                        color=t["gold"], no_wrap=True, expand=True),
                self._btn("очистить", self._on_clear_history, tone="muted",
                          height=28, text_size=10, radius=8) if hist else ft.Container(width=0),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self._muted(
                "Здесь треки, которые ты слушал. Если трек уже сохранён локально — он помечен как «офлайн» и запустится без интернета.",
                size=12, max_lines=4),
        ], spacing=8), pad=14)]
        if not hist:
            out.append(self._empty("☾", "История пока пустая",
                                   "Включи любой трек во вкладке «Поиск» или «Плеер», и он появится здесь."))
        else:
            for i, item in enumerate(hist):
                out.append(self._track_row(item, hist, i, st, mode="history"))
        return out

    # --- вкладка Вкусы ---

    def _check_phone_updates(self, e=None):
        import threading
        self._upd_status_txt = "Проверяем сборки на GitHub…"
        self.redraw()

        def _work():
            try:
                rels = updater.fetch_releases(asset_name="Nocturne.apk")
            except Exception as exc:
                rels = exc

            def _apply():
                if isinstance(rels, Exception):
                    self._upd_status_txt = f"Ошибка проверки: {rels}"
                elif not rels:
                    self._upd_status_txt = "Подходящих APK-сборок пока нет"
                else:
                    self._upd_releases = rels
                    self._upd_status_txt = f"Найдено сборок: {len(rels)} (выбери нужную ниже)"
                self.redraw()

            try:
                self.page.run_thread(_apply)
            except Exception:
                _apply()

        threading.Thread(target=_work, daemon=True).start()

    def _download_phone_release(self, item):
        import threading
        self._upd_status_txt = f"Скачиваем {item.get('name')}…"
        self.redraw()

        def _work():
            try:
                dest = updater.download_release_asset(item)
            except Exception as exc:
                dest = exc

            def _done():
                if isinstance(dest, Exception):
                    self._upd_status_txt = f"Ошибка скачивания: {dest}"
                else:
                    self._upd_status_txt = f"APK сохранён: {dest}. Открываем установку…"
                    opened = False
                    try:
                        self.page.launch_url("file://" + dest)
                        opened = True
                    except Exception:
                        opened = False
                    if not opened and item.get("download_url"):
                        try:
                            self.page.launch_url(str(item["download_url"]))
                            self._upd_status_txt = "Открыта загрузка APK в браузере для установки"
                        except Exception:
                            pass
                self.redraw()

            try:
                self.page.run_thread(_done)
            except Exception:
                _done()

        threading.Thread(target=_work, daemon=True).start()

    def _tab_prefs(self):
        t = self._colors()
        cur_bi = updater.installed_build_info()
        cur_ver = f"Текущая сборка: {cur_bi.get('tag') or 'локальная'}" + (f" ({cur_bi['sha'][:7]})" if cur_bi.get("sha") else "")
        upd_status = getattr(self, "_upd_status_txt", cur_ver)
        rels = getattr(self, "_upd_releases", [])
        rel_rows = []
        for r in rels[:10]:
            badge = "★ Актуальная" if r.get("is_latest") else f"↩ {r.get('published_at')}"
            sha_s = f" [{r['sha'][:7]}]" if r.get("sha") else ""
            rel_rows.append(ft.Row([
                ft.Text(f"{badge}: {r.get('name')}{sha_s}", size=11, color=t["bone"],
                        expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                self._btn("⬇ Ставить", lambda e, it=r: self._download_phone_release(it),
                          tone="gold" if r.get("is_latest") else "muted", height=32, text_size=10),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))

        upd_card = self._card(ft.Column([
            self._card_head(ft.Icons.SYSTEM_UPDATE, "Обновления и откат версий"),
            self._muted(upd_status, size=11, max_lines=2),
            self._btn("⟳ Проверить актуальную и прошлые версии", self._check_phone_updates,
                      tone="gold", height=36, expand=True, text_size=11),
            *rel_rows,
        ], spacing=6), pad=13, border_color=hexrgba(t["gold"], 0.24))

        sync_nav_card = self._card(ft.Column([
            self._card_head(ft.Icons.SYNC, "Синхронизация устройств"),
            ft.Row([
                self._muted("Общий аккаунт по Wi-Fi с ПК: код сопряжения, история и плейлисты.",
                            size=11, max_lines=2),
                self._btn("⇄ Открыть", lambda e: self.switch_tab("sync"),
                          tone="gold", height=36, text_size=11),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=6), pad=13, border_color=hexrgba(t["gold"], 0.24))
        # Этап 10: переключатель тёмной/светлой (пергаментной) темы
        is_light = self._theme_mode == themes.LIGHT_MODE
        theme_card = self._card(ft.Column([
            self._card_head(ft.Icons.DARK_MODE if not is_light else ft.Icons.LIGHT_MODE,
                            "Оформление"),
            ft.Row([
                ft.Column([
                    ft.Text("Светлая пергаментная тема" if is_light else "Тёмная готическая тема",
                            size=13, weight=ft.FontWeight.W_700, color=t["bone"]),
                    self._muted("Бордо и античное золото на тёплом пергаменте"
                                if is_light else "Фирменный тёмный фон Nocturne",
                                size=11, max_lines=2),
                ], spacing=2, expand=True),
                self._btn("🌙 Тёмная" if is_light else "☀️ Светлая",
                          self._on_toggle_theme, tone="gold", height=38, text_size=11),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=8), pad=13, border_color=hexrgba(t["gold"], 0.24))
        # Этап 11: сезонное оформление — общий с ПК ключ prefs season_mode.
        # На телефоне переключатель задаёт режим; снег/искры рисует десктопный
        # оверлей, а даты и активный сезон считает общий core/seasons.py.
        season_mode = seasons.get_mode()
        season_active = seasons.active_season(mode=season_mode)
        if season_active:
            season_status = str(season_active.get("badge")
                                or season_active.get("name") or "")
        elif season_mode == seasons.MODE_AUTO:
            season_status = "Авто: сейчас вне праздничных дат"
        else:
            season_status = "Сезонные эффекты отключены"
        season_buttons = []
        for m, lbl in (
            (seasons.MODE_AUTO, "Авто по дате"),
            (seasons.MODE_NONE, "Выкл"),
            (seasons.MODE_NEW_YEAR, "❄ Новый год"),
            (seasons.MODE_HALLOWEEN, "🎃 Хэллоуин"),
        ):
            season_buttons.append(self._btn(
                lbl, lambda e, mm=m: self.set_season_mode(mm),
                tone="gold" if season_mode == m else "plain",
                height=34, text_size=11))
        season_card = self._card(ft.Column([
            self._card_head(ft.Icons.AC_UNIT, "Сезонное оформление"),
            self._muted("❄ Новый год: 20 дек – 14 янв  ·  🎃 Хэллоуин: 24 окт – 3 ноя. "
                        "На ПК поверх окна идут лёгкие снег/искры без перехвата кликов.",
                        size=10, max_lines=3),
            ft.Row(season_buttons, spacing=6, wrap=True, run_spacing=6),
            ft.Text(season_status, size=11, weight=ft.FontWeight.W_700,
                    color=t["gold"]),
        ], spacing=8), pad=13, border_color=hexrgba(t["gold"], 0.24))
        genres_field = self._input(
            value=self.fav_genres, placeholder="фонк, рок, джаз...",
            on_change=self._on_fav_genres_change, height=44, text_size=13,
        )
        artists_field = self._input(
            value=self.fav_artists, placeholder="Исполнитель 1, Исполнитель 2...",
            on_change=self._on_fav_artists_change, height=44, text_size=13,
        )
        out = [theme_card, season_card, self._card(ft.Column([
            self._section("Предпочтения"),
            self._muted(
                "Укажи любимые жанры и исполнителей. Они появятся как быстрые кнопки на вкладке Поиск.",
                size=12, max_lines=3),
            ft.Text("Любимые жанры (через запятую)", size=11, color=t["bone"]),
            genres_field,
            ft.Text("Любимые исполнители (через запятую)", size=11, color=t["bone"]),
            artists_field,
            ft.Container(height=1, bgcolor=hexrgba(t["gold"], 0.14)),
            ft.Text("Как пользоваться", size=12, color=t["gold"]),
            self._muted(
                "1) Открой «Поиск». 2) Нажми на жанр/исполнителя или введи запрос. 3) Нажми «Найти». 4) Тапни по треку — он начнёт играть.",
                size=12, max_lines=4),
            self._muted("Можно вставить прямую ссылку на аудио/видео в поиск.", size=12, max_lines=2),
            ft.Row([
                self._btn("Сохранить", self._on_save_prefs, tone="primary",
                          height=40, expand=True, text_size=12),
                self._btn("К поиску", lambda e: self.switch_tab("search"), tone="gold",
                          height=40, expand=True, text_size=12),
            ], spacing=8),
        ], spacing=9), pad=14, border_color=hexrgba(t["gold"], 0.20))]
        return [upd_card] + out

    # --- вкладка Профиль / Плейлисты / Анализ / Моя музыка ---

    def _profile_display_name(self):
        # Этап 7: Имя/Фамилия из profile.json → имя из настроек → «Мой профиль»
        name = profile_cards.display_name()
        if name and name != "Мой профиль":
            return name
        return (self.profile_name or "").strip() or "Мой профиль"

    def _profile_display_bio(self):
        return (self.profile_bio or "").strip() or "Добавь описание профиля"

    def _profile_section_controls(self, st, q):
        """Содержимое выбранной секции профиля (кроме карточек колонки)."""
        if self.profile_section == "playlists":
            return self._profile_playlists(st)
        if self.profile_section == "analysis":
            return self._profile_analysis()
        if self.profile_section == "music":
            pl_bar = ft.Row([
                self._btn("≡ Открыть плейлисты",
                          lambda e: self._select_profile_section("playlists"),
                          tone="gold", height=36, text_size=11, expand=True),
            ], spacing=8)
            return [pl_bar] + list(self._tab_player(st, q)) + list(self._profile_music(st))
        return self._profile_main(st, q)

    def _tab_profile(self, st, q):
        t = self._colors()
        sub_buttons = []
        for sid, label, mark in PROFILE_SECTIONS:
            on = self.profile_section == sid
            sub_buttons.append(ft.Container(
                content=ft.Row([
                    ft.Text(mark, size=11, color=t["gold"] if on else t["ash"], no_wrap=True),
                    ft.Text(label, size=11, color=t["bone"] if on else t["ash"],
                            no_wrap=True, max_lines=1),
                ], spacing=4, tight=True, alignment=ft.MainAxisAlignment.CENTER,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER),
                height=38,
                padding=ft.Padding.symmetric(horizontal=9, vertical=0),
                alignment=ft.Alignment(0, 0),
                border_radius=10,
                border=ft.Border.all(1, hexrgba(t["gold"], 0.55) if on else hexrgba(t["ash"], 0.18)),
                bgcolor=hexrgba(t["blood"], 0.24) if on else hexrgba(t["panel"], 0.72),
                on_click=lambda e, key=sid: self._select_profile_section(key),
            ))
        nav = ft.Row(sub_buttons, spacing=6, scroll=ft.ScrollMode.AUTO)

        # --- Этап 7: адаптивная сетка профиля (core.layout) ---
        # ≥ 700 px — две колонки: контент слева, «Друзья · Музыка · Группы»
        # справа (PROFILE_SIDE_WIDTH); открытый блог/форма группы живут
        # в основной (левой) колонке. < 700 px — карточки вертикальным
        # стеком в ленте профиля с компактным превью и кнопкой раскрытия.
        overlays = self._profile_overlays()
        if self.layout_mode == "tablet":
            left = ft.Column([nav] + self._profile_section_controls(st, q)
                             + overlays, spacing=10, expand=True)
            side = ft.Column(self._profile_cards(), spacing=10,
                             width=PROFILE_SIDE_WIDTH)
            return [ft.Row([left, side], spacing=12,
                           vertical_alignment=ft.CrossAxisAlignment.START)]
        out = [nav]
        out.extend(self._profile_cards())       # «Друзья · Музыка · Группы»
        out.extend(overlays)                    # форма/блог — в ленте
        out.extend(self._profile_section_controls(st, q))
        return out

    # --- карточки «Друзья · Музыка · Группы» (Этап 6/7) ---

    def _profile_cards(self):
        """Карточки профиля: «Друзья · Музыка · Группы · Магазин»."""
        return [self._card_friends(), self._card_music(), self._card_groups(),
                self._shop_entry_card()]

    def _card_head(self, icon, title, count=None, actions=None):
        t = self._colors()
        row = [
            ft.Icon(icon, size=16, color=t["gold"]),
            ft.Text(title, size=13, weight=ft.FontWeight.W_700, color=t["bone"],
                    expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        ]
        if count is not None:
            row.append(ft.Text(str(count), size=11, color=t["ash"], no_wrap=True))
        for a in (actions or []):
            row.append(a)
        return ft.Row(row, spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _card_open(self, key):
        """Мобильное превью карточки раскрыто кнопкой (Этап 7)."""
        return self.layout_mode == "mobile" and self._expanded_card == key

    def _expand_btn(self, key, total, all_label):
        t = self._colors()
        open_ = self._expanded_card == key
        icon = ft.Icons.EXPAND_LESS if open_ else ft.Icons.EXPAND_MORE
        label = "свернуть" if open_ else f"{all_label} ({total})"
        return ft.TextButton(
            content=ft.Row([
                ft.Icon(icon, size=15, color=t["gold"]),
                ft.Text(label, size=11, color=t["gold"], max_lines=1),
            ], spacing=3, tight=True, alignment=ft.MainAxisAlignment.CENTER),
            on_click=lambda e, k=key: self._toggle_card(k),
        )

    def _toggle_card(self, key):
        self._expanded_card = None if self._expanded_card == key else str(key)
        self.redraw()

    # --- Этап 8: «Лента круга» и «Истории на 24 часа» (паритет с ПК) ---

    def _safe_redraw(self):
        try:
            self.redraw()
        except Exception:
            pass

    def _flet_image(self, path, height=240, fit=None):
        """Локальная картинка для Flet (байты в src — работает и в APK, и в web)."""
        p = str(path or "")
        if not p or not os.path.isfile(p):
            return None
        try:
            raw = open(p, "rb").read()
            if len(raw) > feed.POST_IMAGE_MAX_BYTES * 2:
                raw = feed.compress_image(raw, 1080, feed.STORY_MAX_BYTES)
            return ft.Image(src=raw, height=height, fit=fit or ft.BoxFit.COVER,
                            border_radius=10)
        except Exception:
            return None

    # --- Этап 12, Задача 4: видео-истории и камера ---

    def _story_media_flet(self, story, height=360):
        """Картинка → ft.Image; видео → flet_video.Video (или аккуратный fallback)."""
        s = story or {}
        path = str(s.get("image") or "")
        is_video = s.get("media_type") == "video" or feed.is_video_path(path)
        if is_video and path:
            return self._story_video_flet(path, height=height)
        return self._flet_image(path, height=height, fit=ft.BoxFit.CONTAIN)

    def _story_video_flet(self, path, height=360):
        t = self._colors()
        fallback = ft.Container(
            content=ft.Column([
                ft.Text("🎬 Видео-история", size=14, weight=ft.FontWeight.W_700,
                        color=t["gold"]),
                ft.Text(os.path.basename(path), size=9, color=t["ash"], max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text("Видеоплеер недоступен в этой сборке", size=9, color=t["ash"]),
            ], spacing=4, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            height=height, alignment=ft.Alignment(0, 0), border_radius=12,
            bgcolor=hexrgba(t["panel2"], 0.7), padding=12)
        try:
            import flet_video as fv
        except Exception:
            return fallback
        try:
            video = fv.Video(
                playlist=[fv.VideoMedia(resource=path)],
                autoplay=True, muted=True, volume=0,
                fit=ft.BoxFit.CONTAIN, height=height, controls=True)
            self._story_video_ctl = video

            def toggle_mute(e, v=video, btn=None):
                try:
                    v.muted = not bool(getattr(v, "muted", True))
                    v.volume = 0 if v.muted else 100
                    v.update()
                    if e is not None and getattr(e, "control", None) is not None:
                        e.control.icon = (ft.Icons.VOLUME_OFF if v.muted
                                          else ft.Icons.VOLUME_UP)
                        e.control.update()
                except Exception:
                    pass

            mute = ft.IconButton(ft.Icons.VOLUME_OFF, icon_color=t["gold"],
                                 icon_size=20, tooltip="Звук видео",
                                 on_click=toggle_mute)
            return ft.Column([video, ft.Row([mute], alignment=ft.MainAxisAlignment.END)],
                             spacing=2)
        except Exception:
            return fallback

    async def _video_stop_async(self):
        v = getattr(self, "_story_video_ctl", None)
        if v is None:
            return
        for meth in ("pause", "stop"):
            try:
                r = getattr(v, meth)()
                if asyncio.iscoroutine(r):
                    await r
            except Exception:
                pass
        self._story_video_ctl = None

    def _stop_story_video(self):
        try:
            self.page.run_task(self._video_stop_async)
        except Exception:
            self._story_video_ctl = None

    def _save_captured_media(self, data, ext):
        if not data:
            return None
        try:
            d = os.path.join(paths.home_dir(), "picked")
            os.makedirs(d, exist_ok=True)
            fp = os.path.join(d, f"camera_{int(time.time()*1000)}.{ext}")
            with open(fp, "wb") as f:
                f.write(bytes(data))
            return fp
        except Exception:
            return None

    def _close_camera_story(self, e=None):
        self.camera_initialized = False
        host = getattr(self, "_camera_overlay", None)
        camera = getattr(self, "_camera_ctl", None)
        if camera is not None:
            self._schedule_coro(self._release_camera_async, camera)
        if host is not None:
            try:
                if host in self.page.overlay:
                    self.page.overlay.remove(host)
                self.page.update()
            except Exception:
                pass
        self._camera_overlay = None
        self._camera_ctl = None
        self._camera_recording = False

    def _open_camera_story(self, e=None):
        """Съёмка фото/видео с камеры устройства (flet-camera + Android intent).

        Контрол Camera сначала монтируется на страницу и отрисовывается через
        page.update(), и только затем запрашивается разрешение и вызывается
        camera.initialize(). До завершения initialize() захват заблокирован.
        """
        try:
            import flet_camera as fc
        except Exception:
            self.toast("Камера недоступна в этой сборке — используйте «Галерея»")
            return
        self._close_camera_story()
        t = self._colors()
        status = ft.Text("Подготовка камеры…", size=11, color=t["ash"])
        camera = None
        try:
            camera = fc.Camera()
            self._camera_ctl = camera
        except Exception as exc:
            self.toast("Не удалось открыть камеру: " + str(exc)[:80])
            return

        def use_file(path, is_video):
            if not path:
                self.toast("Не удалось получить файл с камеры")
                return
            self.story_image = path
            self.story_media_type = "video" if is_video else "image"
            self._close_camera_story()
            self.toast("Видео с камеры добавлено" if is_video else "Фото с камеры добавлено")
            self._safe_redraw()

        def _require_ready():
            if not getattr(self, "camera_initialized", False):
                status.value = "Камера ещё инициализируется — подождите пару секунд…"
                self._safe_update_widget(status)
                self._safe_page_update()
                return False
            return True

        async def take_photo(e=None):
            if not _require_ready():
                return
            try:
                data = await self._camera_capture_bytes(camera)
                use_file(self._save_captured_media(data, "jpg"), False)
            except Exception as exc:
                log.warning("story take_picture failed: %r", exc)
                status.value = "Фото: " + self._human_camera_error(exc)
                self._safe_update_widget(status)
                self._safe_page_update()

        async def toggle_video(e=None):
            if not _require_ready():
                return
            try:
                recording = getattr(self, "_camera_recording", False)
                if not recording:
                    await camera.start_video_recording()
                    self._camera_recording = True
                    status.value = "Идёт запись видео…"
                    self._safe_update_widget(status)
                else:
                    data = await camera.stop_video_recording()
                    self._camera_recording = False
                    use_file(self._save_captured_media(data, "mp4"), True)
            except Exception as exc:
                log.warning("story video recording failed: %r", exc)
                self._camera_recording = False
                status.value = "Видео: " + self._human_camera_error(exc)
                self._safe_update_widget(status)
                self._safe_page_update()

        self._story_take_photo = take_photo
        self._story_toggle_video = toggle_video
        host = ft.Container(
            left=0, top=0, right=0, bottom=0, bgcolor="#070506",
            content=ft.Column([
                ft.Row([
                    ft.Text("📷 Камера истории", size=14, weight=ft.FontWeight.W_700,
                            color=t["bone"], expand=True),
                    self._icon_btn(ft.Icons.CLOSE, self._close_camera_story,
                                   size=36, icon_size=18),
                ]),
                ft.Container(content=camera, expand=True, border_radius=14,
                             clip_behavior=ft.ClipBehavior.ANTI_ALIAS),
                status,
                ft.Row([
                    self._btn("📸 Фото", lambda e: self._schedule_coro(take_photo),
                              tone="gold", height=42, expand=True),
                    self._btn("🎥 Видео", lambda e: self._schedule_coro(toggle_video),
                              tone="primary", height=42, expand=True),
                ], spacing=8),
            ], spacing=8),
            padding=14)
        self._camera_overlay = host
        try:
            self.page.overlay.append(host)
        except Exception:
            pass
        # 1) Сначала монтируем Camera в дерево страницы и отправляем patch клиенту.
        self._safe_page_update()

        # 2) Только после монтирования запускаем проверку прав и initialize().
        async def init_story_camera():
            preset = getattr(getattr(fc, "ResolutionPreset", None), "HIGH", None)
            ok = await self._initialize_camera_async(
                camera, status_ctrl=status, enable_audio=True,
                resolution_preset=preset, is_qr=False,
                owner_check=lambda: self._camera_overlay is host and self._camera_ctl is camera,
            )
            if not ok:
                self.camera_initialized = False

        self._schedule_coro(init_story_camera)

    def _feed_open_story_form(self, e=None):
        self.story_form_open = not getattr(self, "story_form_open", False)
        if not self.story_form_open:
            self.story_image = None; self.story_media_type = "image"
        self._safe_redraw()

    def _feed_close_story_form(self, e=None):
        self.story_form_open = False
        self._safe_redraw()

    def _story_limit(self):
        try:
            return int(getattr(feed, "STORY_MAX_TEXT", 220) or 220)
        except Exception:
            return 220

    def _story_counter_text(self):
        """Отдельный счётчик символов под полем подписи истории (Этап 11)."""
        limit = self._story_limit()
        n = len(getattr(self, "story_text_draft", "") or "")
        self._story_counter = ft.Text(
            f"{n}/{limit}", size=10, color=self._colors()["ash"],
            text_align=ft.TextAlign.RIGHT)
        return self._story_counter

    def _on_story_text_change(self, e):
        """Живое обновление счётчика без полной перестройки формы (без потери фокуса)."""
        limit = self._story_limit()
        val = str(getattr(getattr(e, "control", None), "value", "") or "")
        if len(val) > limit:
            val = val[:limit]
            try:
                e.control.value = val
            except Exception:
                pass
        self.story_text_draft = val
        counter = getattr(self, "_story_counter", None)
        if counter is not None:
            try:
                counter.value = f"{len(val)}/{limit}"
                counter.update()
            except Exception:
                pass

    def _feed_open_story_view(self, author_id, index=0):
        stories = feed.active_stories(str(author_id))
        if not stories:
            self.toast("Нет активных историй — все истекли")
            self._safe_redraw()
            return None
        idx = max(0, min(int(index), len(stories) - 1))
        feed.mark_story_viewed(stories[idx]["id"])
        self.story_view = {"author_id": str(author_id), "index": idx}
        self._present_story_overlay()
        self._safe_redraw()
        return self.story_view

    def _feed_close_story_view(self, e=None):
        self.story_view = None
        self._dismiss_story_overlay()
        self._safe_redraw()

    def _feed_story_step(self, delta, e=None):
        sv = getattr(self, "story_view", None)
        if not sv:
            return None
        stories = feed.active_stories(sv.get("author_id"))
        if not stories:
            self.story_view = None
            self._dismiss_story_overlay()
            self._safe_redraw()
            return None
        idx = int(sv.get("index") or 0) + int(delta)
        if idx < 0:
            idx = 0
        if idx >= len(stories):
            self.story_view = None
            self._dismiss_story_overlay()
            self._safe_redraw()
            return None
        feed.mark_story_viewed(stories[idx]["id"])
        self.story_view = {"author_id": sv["author_id"], "index": idx}
        self._present_story_overlay()
        self._safe_redraw()
        return self.story_view

    def publish_story_from_form(self, text=None, image=None, sticker="keep",
                                track=None, include_track=None):
        txt = getattr(self, "story_text_draft", "") if text is None else str(text or "")
        img = getattr(self, "story_image", None) if image is None else image
        st = getattr(self, "story_sticker", None) if sticker == "keep" else sticker
        if include_track is None:
            include_track = bool(getattr(self, "story_track_on", True))
        tr = track if track is not None else (feed.current_track() if include_track else None)
        media_type = str(getattr(self, "story_media_type", "") or "").lower()
        if img and not media_type:
            media_type = "video" if feed.is_video_path(img) else "image"
        try:
            s = feed.create_story(image_path=img, text=txt, sticker=st,
                                  track=tr, include_track=False,
                                  media_type=media_type or None)
        except (ValueError, OSError) as exc:
            self.toast(str(exc)[:140])
            return None
        self.story_text_draft = ""
        self.story_image = None; self.story_media_type = "image"
        self.story_sticker = None
        self.story_form_open = False
        self.toast("История опубликована на 24 часа")
        self._safe_redraw()
        return s

    def publish_feed_post(self, text=None, image=None, sticker="keep", track=None):
        txt = getattr(self, "feed_draft", "") if text is None else str(text or "")
        img = getattr(self, "feed_image", None) if image is None else image
        st = getattr(self, "feed_sticker", None) if sticker == "keep" else sticker
        try:
            p = feed.publish_post(text=txt, image_path=img, sticker=st, track=track)
        except ValueError as exc:
            self.toast(str(exc))
            return None
        self.feed_draft = ""
        self.feed_image = None
        self.feed_sticker = None
        self.toast("Запись опубликована в Ленте круга")
        self._safe_redraw()
        return p

    def _feed_story_react(self, emoji, story_id):
        feed.react_to_story(story_id, emoji)
        self._safe_redraw()

    def _feed_story_reply(self, story_id):
        drafts = getattr(self, "comment_drafts", None)
        if drafts is None:
            drafts = self.comment_drafts = {}
        key = f"reply:{story_id}"
        txt = str(drafts.get(key) or "").strip()
        if not txt:
            return None
        rep = feed.reply_to_story(story_id, txt)
        if rep:
            drafts[key] = ""
            self.toast("Ответ отправлен")
            self._safe_redraw()
        return rep

    def _feed_post_react(self, key, emoji):
        feed.toggle_reaction(key, emoji)
        self._safe_redraw()

    def _feed_post_comment(self, key):
        drafts = getattr(self, "comment_drafts", None)
        if drafts is None:
            drafts = self.comment_drafts = {}
        txt = str(drafts.get(key) or "").strip()
        if not txt:
            return None
        c = feed.add_comment(key, txt)
        if c:
            drafts[key] = ""
            self._safe_redraw()
        return c

    def _feed_publish_ritual(self, e=None):
        feed.publish_ritual_status()
        self.toast("Статус ритуала в ленте")
        self._safe_redraw()

    # --- Этап 10: мобильный пикер стикеров Hollow Smile и эмодзи ---

    # Канонические подписи фирменных паков; остальные (магазин/сообщество)
    # подхватываются из assets_registry автоматически.
    STICKER_TAB_LABELS = {
        "hollow_smile_solo": "Соло",
        "hollow_smile_duo": "Дуэт",
        "smile_play": "Smile Play",
    }
    STICKER_TAB_ORDER = ("hollow_smile_solo", "hollow_smile_duo", "smile_play")

    def _sticker_tabs(self):
        """[(pack_id, подпись)] для всех установленных паков + «Эмодзи».

        Купленные в Магазине паки материализуются в <home>/assets/stickers и
        после сброса кэша реестра видны здесь без перезапуска приложения.
        """
        tabs = []
        seen = set()
        packs = []
        try:
            packs = ar.load_packs() or []
        except Exception:
            packs = []
        by_id = {p.get("id"): p for p in packs if p.get("id")}
        for pid in self.STICKER_TAB_ORDER:
            if pid in by_id:
                tabs.append((pid, self.STICKER_TAB_LABELS.get(pid, pid)))
                seen.add(pid)
        for p in packs:
            pid = p.get("id")
            if not pid or pid in seen:
                continue
            name = str(p.get("name") or pid)
            tabs.append((pid, name[:16]))
            seen.add(pid)
        if not tabs:
            # реестр недоступен — сохраняем базовую навигацию
            tabs = [(pid, self.STICKER_TAB_LABELS[pid])
                    for pid in self.STICKER_TAB_ORDER]
        tabs.append(("emoji", "Эмодзи"))
        return tabs

    def _open_sticker_picker(self, target, e=None):
        self.sticker_picker_target = str(target or "feed")
        valid = {tid for tid, _lbl in self._sticker_tabs()}
        if self.sticker_picker_tab not in valid:
            self.sticker_picker_tab = "hollow_smile_solo" \
                if "hollow_smile_solo" in valid else next(iter(valid), "emoji")
        self._safe_redraw()

    def _close_sticker_picker(self, e=None):
        self.sticker_picker_target = None
        self._safe_redraw()

    def _set_sticker_picker_tab(self, tab, e=None):
        self.sticker_picker_tab = str(tab)
        self._safe_redraw()

    def _pick_sticker_item(self, pack=None, sid=None, emoji=None):
        target = self.sticker_picker_target or "feed"
        if emoji is not None:
            if target == "story":
                self.story_text_draft = (getattr(self, "story_text_draft", "") or "") + emoji
            else:
                self.feed_draft = (getattr(self, "feed_draft", "") or "") + emoji
        else:
            st = {"pack": str(pack), "id": str(sid)}
            if target == "story":
                self.story_sticker = st
            else:
                self.feed_sticker = st
        self.sticker_picker_target = None
        self.toast("Стикер добавлен" if emoji is None else "Эмодзи добавлен в текст")
        self._safe_redraw()

    def _sticker_picker_panel(self):
        """Нижняя мобильная панель выбора: все установленные паки + эмодзи."""
        t = self._colors()
        tab = self.sticker_picker_tab or "hollow_smile_solo"
        tab_defs = self._sticker_tabs()
        if tab not in {tid for tid, _l in tab_defs}:
            tab = tab_defs[0][0]
            self.sticker_picker_tab = tab
        tabs = []
        for tid, lbl in tab_defs:
            on = tab == tid
            tabs.append(ft.Container(
                content=ft.Text(lbl, size=11, no_wrap=True,
                                color=t["gold"] if on else t["ash"],
                                weight=ft.FontWeight.W_700 if on else ft.FontWeight.NORMAL),
                padding=ft.Padding.symmetric(horizontal=12, vertical=7),
                border_radius=11,
                bgcolor=hexrgba(t["blood"], 0.26) if on else hexrgba(t["panel2"], 0.7),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.5) if on
                                     else hexrgba(t["ash"], 0.2)),
                on_click=lambda e, k=tid: self._set_sticker_picker_tab(k),
            ))
        cells = []
        if tab == "emoji":
            for ch in emoji_core.all_emojis()[:131]:
                cells.append(ft.Container(
                    content=ft.Text(ch, size=21, text_align=ft.TextAlign.CENTER),
                    width=42, height=42, border_radius=10,
                    alignment=ft.Alignment(0, 0),
                    on_click=lambda e, c=ch: self._pick_sticker_item(emoji=c),
                ))
            grid = ft.Row(cells, wrap=True, spacing=2, run_spacing=2)
        else:
            items = [s for s in ar.all_stickers() if s.get("pack") == tab]
            for s in items:
                img = self._flet_image(s.get("path"), height=58, fit=ft.BoxFit.CONTAIN)
                cells.append(ft.Container(
                    content=img or ft.Text("✦", size=26, color=t["gold"]),
                    width=74, height=74, border_radius=12,
                    padding=4, alignment=ft.Alignment(0, 0),
                    bgcolor=hexrgba(t["panel2"], 0.55),
                    border=ft.Border.all(1, hexrgba(t["gold"], 0.16)),
                    on_click=lambda e, p=s["pack"], i=s["id"]:
                        self._pick_sticker_item(p, i),
                ))
            grid = ft.Row(cells, wrap=True, spacing=6, run_spacing=6)
        return self._card(ft.Column([
            ft.Row([
                ft.Text("Стикеры Nocturne", size=13, weight=ft.FontWeight.W_700,
                        color=t["gold"], expand=True),
                self._icon_btn(ft.Icons.CLOSE, self._close_sticker_picker,
                               size=32, icon_size=16),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row(tabs, spacing=6, scroll=ft.ScrollMode.AUTO),
            ft.Container(
                content=ft.Column([grid], scroll=ft.ScrollMode.AUTO),
                height=248,
                padding=ft.Padding(2, 4, 2, 2),
            ),
        ], spacing=9), pad=12, border_color=hexrgba(t["gold"], 0.4))

    def _stories_strip_flet(self):
        t = self._colors()
        compact = getattr(self, "layout_mode", "mobile") == "mobile"
        d = 52 if compact else 62
        groups = feed.stories_by_author()
        rings = []

        # Кружок «+ История»
        add_inner = ft.Container(
            content=ft.Text("＋", size=24, color=t["gold"],
                            text_align=ft.TextAlign.CENTER),
            width=d, height=d, border_radius=d,
            alignment=ft.Alignment(0, 0),
            bgcolor=hexrgba(t["panel2"], 0.95),
            border=ft.Border.all(2, t["blood"]),
        )
        rings.append(ft.Container(
            content=ft.Column([
                add_inner,
                ft.Text("История", size=10, color=t["gold"], max_lines=1,
                        text_align=ft.TextAlign.CENTER),
            ], spacing=3, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            width=d + 14, on_click=self._feed_open_story_form,
        ))

        for g in groups:
            aid = g["author_id"]
            ring_color = t["gold"] if g["unviewed"] else hexrgba(t["ash"], 0.45)
            glyph = "☥" if aid == "me" else ("☠" if aid == "guide" else "✦")
            circle = ft.Container(
                content=ft.Container(
                    content=ft.Text(glyph, size=20, color=t["gold"],
                                    text_align=ft.TextAlign.CENTER),
                    width=d - 8, height=d - 8, border_radius=d,
                    alignment=ft.Alignment(0, 0),
                    bgcolor=t["panel2"],
                    border=ft.Border.all(2, t["panel"]),
                ),
                width=d, height=d, border_radius=d + 4,
                alignment=ft.Alignment(0, 0),
                border=ft.Border.all(2, ring_color),
            )
            # бейдж числа историй (≤ 3)
            name = "Мои" if aid == "me" else str(g["author"])
            cap = ft.Row([
                ft.Text(name, size=10, color=t["bone"] if g["unviewed"] else t["ash"],
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ], alignment=ft.MainAxisAlignment.CENTER, tight=True)
            col = ft.Column([
                circle,
                cap,
                ft.Text(f"{g['count']}/{feed.STORY_MAX_PER_USER}" + (" · нов." if g["unviewed"] else ""),
                        size=9, color=t["gold"] if g["unviewed"] else t["ash"],
                        text_align=ft.TextAlign.CENTER, max_lines=1),
            ], spacing=3, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER)
            rings.append(ft.Container(content=col, width=d + 14,
                                      on_click=lambda e, a=aid: self._feed_open_story_view(a, 0)))

        strip = ft.Row(rings, spacing=8, scroll=ft.ScrollMode.AUTO,
                       vertical_alignment=ft.CrossAxisAlignment.START)
        return self._card(ft.Column([
            self._section("Истории · 24 часа",
                          trailing=self._btn("+ История", self._feed_open_story_form,
                                             tone="gold", height=32, text_size=11)),
            strip,
        ], spacing=10), pad=12 if compact else 14)

    def _story_form_flet(self):
        t = self._colors()
        left = max(0, feed.STORY_MAX_PER_USER - feed.stories_count())
        att = []
        if getattr(self, "story_image", None):
            is_v = getattr(self, "story_media_type", "") == "video" or \
                feed.is_video_path(self.story_image)
            att.append(ft.Text("🎬 Видео прикреплено" if is_v else "🖼 Фото прикреплено",
                               size=11, color=t["gold"]))
        st_sel = getattr(self, "story_sticker", None)
        if st_sel:
            att.append(ft.Row([
                ft.Text("✦ Стикер: " + str(st_sel.get("id") or "Hollow Smile"),
                        size=11, color=t["gold"], expand=True, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                self._btn("✕ убрать",
                          lambda e: (setattr(self, "story_sticker", None),
                                     self._safe_redraw()),
                          tone="muted", height=28, text_size=10),
            ], spacing=6))
        cols = [
            self._card_head(ft.Icons.AUTO_STORIES, "Новая история на 24 часа",
                            actions=[self._icon_btn(ft.Icons.CLOSE, self._feed_close_story_form,
                                                    size=32, icon_size=16)]),
            self._muted(f"Активно {feed.stories_count()} из {feed.STORY_MAX_PER_USER} · "
                        f"свободно {left}. Фото ≤1080 px/<500 КБ, видео до ~60 МБ "
                        f"(mp4/mov/webm/mkv). Только друзьям."),
            # Собственный счётчик символов вынесен под поле: встроенный счётчик
            # max_length в тесном TextField(height=42) накладывался на текст.
            self._input(value=getattr(self, "story_text_draft", ""),
                        placeholder="Короткая подпись (до 220 символов)",
                        on_change=self._on_story_text_change,
                        height=42),
            ft.Row([
                ft.Container(expand=True),
                self._story_counter_text(),
            ], spacing=6),
            ft.Row([
                self._btn("🖼 Галерея (фото/видео)",
                          action=self._pick_action("story_image"),
                          tone="plain", height=34, text_size=11),
                self._btn("📷 Камера", self._open_camera_story,
                          tone="plain", height=34, text_size=11),
                self._btn("Стикер / эмодзи",
                          lambda e: self._open_sticker_picker("story"),
                          tone="gold", height=34, text_size=11),
            ], spacing=6, wrap=True),
            ft.Checkbox(label="Трек сейчас («Слушает сейчас…», без аудио)",
                        value=bool(getattr(self, "story_track_on", True)),
                        on_change=lambda e: setattr(self, "story_track_on", bool(e.control.value)),
                        label_style=ft.TextStyle(size=11, color=t["ash"])),
            ft.Column(att, spacing=4) if att else ft.Container(height=0),
            self._btn("Опубликовать историю",
                      lambda e: self.publish_story_from_form(),
                      tone="primary", height=40, bold=True),
        ]
        form = self._card(ft.Column(cols, spacing=8))
        if getattr(self, "sticker_picker_target", None) == "story":
            return ft.Column([form, self._sticker_picker_panel()], spacing=8)
        return form

    # --- Этап 10: полноэкранный мобильный просмотрщик историй ---

    def _ensure_story_overlay(self):
        """Лениво создаёт полноэкранный слой в page.overlay (реальное Flet-приложение)."""
        host = getattr(self, "_story_overlay", None)
        if host is not None:
            return host
        try:
            host = ft.Container(
                visible=False, left=0, top=0, right=0, bottom=0,
                bgcolor="#0B0709",
                content=ft.Container(),
            )
            self.page.overlay.append(host)
            self._story_overlay = host
            return host
        except Exception:
            return None

    def _present_story_overlay(self):
        self._stop_story_video()
        view = self._story_fullscreen_flet()
        host = self._ensure_story_overlay()
        if host is None or view is None:
            return False
        try:
            host.content = view
            host.visible = True
            self.page.update()
            return True
        except Exception:
            return False

    def _dismiss_story_overlay(self):
        self._stop_story_video()
        host = getattr(self, "_story_overlay", None)
        if host is None:
            return
        try:
            host.visible = False
            host.content = ft.Container()
            self.page.update()
        except Exception:
            pass

    def _feed_story_sticker_react(self, story_id, pack, sid):
        try:
            feed.react_to_story(story_id, sticker={"pack": pack, "id": sid})
        except Exception:
            pass
        # обновляем и оверлей, и встроенную карточку
        self._present_story_overlay()
        self._safe_redraw()

    def _story_fullscreen_flet(self):
        """Полноэкранный просмотр: прогресс сверху, тапы по левой/правой
        частям экрана, быстрые реакции (эмодзи + стикеры Hollow Smile) и ответ."""
        t = self._colors()
        sv = getattr(self, "story_view", None)
        if not sv:
            return None
        stories = feed.active_stories(sv.get("author_id"))
        if not stories:
            return None
        idx = max(0, min(int(sv.get("index") or 0), len(stories) - 1))
        s = stories[idx]
        sid = s["id"]
        n = len(stories)

        # --- верхний прогресс: сегменты + общий ProgressBar ---
        segments = []
        for i in range(n):
            frac = 1.0 if i < idx else (0.5 if i == idx else 0.0)
            segments.append(ft.Container(
                expand=True, height=3, border_radius=2,
                bgcolor=hexrgba(t["gold"], 0.95) if i <= idx else hexrgba(t["ash"], 0.30),
            ))
        progress = ft.ProgressBar(
            value=round((idx + 1) / float(n), 3), color=t["gold"],
            bgcolor=hexrgba(t["ash"], 0.25), height=3)

        head = ft.Row([
            ft.Column([
                ft.Text(str(s.get("author") or sv.get("author_id")), size=14,
                        weight=ft.FontWeight.W_700, color=t["bone"], max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                self._muted(_story_left_label(s), size=10),
            ], spacing=1, expand=True),
            ft.Text(f"{idx + 1}/{n}", size=11, color=t["gold"]),
            self._icon_btn(ft.Icons.CLOSE, self._feed_close_story_view,
                           size=36, icon_size=18),
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)

        # --- медиа/текст/стикер/трек ---
        media = []
        img = self._story_media_flet(s, height=360)
        if img is not None:
            media.append(img)
        else:
            st = s.get("sticker")
            st_img = None
            if st:
                try:
                    p = ar.sticker_path(str(st.get("pack") or ""), str(st.get("id") or ""))
                    st_img = self._flet_image(p, height=150, fit=ft.BoxFit.CONTAIN)
                except Exception:
                    st_img = None
            media.append(ft.Container(
                content=st_img or ft.Text("✦", size=64, color=t["gold"],
                                          text_align=ft.TextAlign.CENTER),
                height=190, alignment=ft.Alignment(0, 0)))
        if s.get("text"):
            media.append(ft.Text(str(s["text"]), size=15, color=t["bone"],
                                 text_align=ft.TextAlign.CENTER))
        if s.get("track_label"):
            media.append(ft.Text("♫ " + str(s["track_label"]), size=11,
                                 color=t["gold"], max_lines=2,
                                 text_align=ft.TextAlign.CENTER))
        media_col = ft.Column(media, spacing=10,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              alignment=ft.MainAxisAlignment.CENTER)

        # зоны тапов: левая треть — назад, правые две трети — вперёд
        tap_zones = ft.Row([
            ft.GestureDetector(
                content=ft.Container(expand=True, bgcolor="#00000000"),
                on_tap=lambda e: self._feed_story_step(-1)),
            ft.GestureDetector(
                content=ft.Container(expand=True, bgcolor="#00000000"),
                on_tap=lambda e: self._feed_story_step(1)),
        ], spacing=0, expand=True)

        stage = ft.Stack([
            ft.Container(content=media_col, expand=True,
                         alignment=ft.Alignment(0, 0),
                         padding=ft.Padding(8, 8, 8, 8)),
            tap_zones,
        ], expand=True)

        # --- быстрые реакции: эмодзи + стикеры Hollow Smile ---
        emoji_btns = []
        for emo in feed.REACTION_EMOJIS[:4]:
            emoji_btns.append(self._btn(
                emo, lambda e, em=emo, x=sid: self._feed_story_react(em, x),
                tone="plain", height=36, width=44, text_size=15))
        sticker_btns = []
        for pack, sid_st in (("hollow_smile_solo", "19_hollow_smile"),
                             ("hollow_smile_solo", "01_privet"),
                             ("hollow_smile_solo", "16_ulybnis")):
            try:
                p = ar.sticker_path(pack, sid_st)
                pm = self._flet_image(p, height=30, fit=ft.BoxFit.CONTAIN)
            except Exception:
                pm = None
            sticker_btns.append(ft.Container(
                content=pm or ft.Text("✦", size=20),
                width=42, height=42, border_radius=21,
                alignment=ft.Alignment(0, 0),
                bgcolor=hexrgba(t["panel2"], 0.8),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.3)),
                on_click=lambda e, x=sid, pk=pack, si=sid_st:
                    self._feed_story_sticker_react(x, pk, si),
            ))
        reactions = ft.Row(
            emoji_btns + [ft.Container(width=6)] + sticker_btns,
            spacing=6, wrap=True, alignment=ft.MainAxisAlignment.CENTER)

        drafts = getattr(self, "comment_drafts", None)
        if drafts is None:
            drafts = self.comment_drafts = {}
        rkey = f"reply:{sid}"
        reply_row = ft.Row([
            ft.Container(expand=True, content=self._input(
                value=drafts.get(rkey, ""), placeholder="Ответить автору…",
                height=42, text_size=12,
                on_change=lambda e, k=rkey: drafts.__setitem__(k, e.control.value or ""),
                on_submit=lambda e, x=sid: self._feed_story_reply(x))),
            self._btn("➤", lambda e, x=sid: self._feed_story_reply(x),
                      tone="primary", height=42, width=48),
        ], spacing=8)

        body = ft.Container(
            expand=True,
            bgcolor=t["ink"],
            content=ft.SafeArea(
                content=ft.Column([
                    ft.Column([
                        ft.Row(segments, spacing=3),
                        progress,
                    ], spacing=4),
                    head,
                    ft.Container(content=stage, expand=True),
                    reactions,
                    reply_row,
                ], spacing=10, expand=True),
                avoid_intrusions_top=True, avoid_intrusions_bottom=True,
                avoid_intrusions_left=True, avoid_intrusions_right=True,
            ),
            padding=ft.Padding(10, 8, 10, 10),
        )
        return body

    def _story_viewer_flet(self):
        t = self._colors()
        sv = getattr(self, "story_view", None)
        if not sv:
            return None
        stories = feed.active_stories(sv.get("author_id"))
        if not stories:
            return None
        idx = max(0, min(int(sv.get("index") or 0), len(stories) - 1))
        s = stories[idx]
        frac = (idx + 1) / float(len(stories))
        bar = ft.ProgressBar(value=round(frac, 3), color=t["gold"], bgcolor=t["panel2"], height=5)
        img = self._story_media_flet(s, height=240)
        if img is None:
            img = ft.Container(
                content=ft.Text("✦", size=40, color=t["gold"], text_align=ft.TextAlign.CENTER),
                height=110, border_radius=12, alignment=ft.Alignment(0, 0),
                bgcolor=hexrgba(t["panel2"], 0.7),
            )
        st_lbl = ""
        if s.get("sticker"):
            st_lbl = "✦ Стикер: " + str(s["sticker"].get("id") or "Hollow Smile")
        drafts = getattr(self, "comment_drafts", None)
        if drafts is None:
            drafts = self.comment_drafts = {}
        rkey = f"reply:{s['id']}"
        rep_row = ft.Row([
            ft.Container(
                expand=True,
                content=self._input(
                    value=drafts.get(rkey, ""), placeholder="Ответить автору…", height=38,
                    on_change=lambda e, k=rkey: drafts.__setitem__(k, e.control.value or "")),
            ),
            self._btn("Отправить", lambda e, sid=s["id"]: self._feed_story_reply(sid),
                      tone="primary", height=38, text_size=11),
        ], spacing=6)
        rxn = ft.Row([
            self._btn(emo, lambda e, em=emo, sid=s["id"]: self._feed_story_react(em, sid),
                      tone="plain", height=30, text_size=12)
            for emo in feed.REACTION_EMOJIS[:4]
        ], spacing=6)
        cols = [
            bar,
            ft.Row([
                ft.Text(f"{s.get('author')} · {idx + 1}/{len(stories)}", size=13,
                        weight=ft.FontWeight.W_700, color=t["bone"], expand=True),
                self._muted(_story_left_label(s)),
                self._icon_btn(ft.Icons.CLOSE, self._feed_close_story_view,
                               size=32, icon_size=16),
            ], spacing=6),
            img,
        ]
        if s.get("text"):
            cols.append(ft.Text(s["text"], size=13, color=t["bone"], max_lines=4))
        if st_lbl:
            cols.append(ft.Text(st_lbl, size=11, color=t["gold"]))
        if s.get("track_label"):
            cols.append(ft.Text("♫ " + s["track_label"], size=11, color=t["gold"], max_lines=2))
        cols.append(rxn)
        if s.get("replies"):
            cols.append(self._muted(f"Ответов: {len(s['replies'])}", size=10))
        cols.extend([
            rep_row,
            ft.Row([
                self._btn("‹ Пред.", lambda e: self._feed_story_step(-1),
                          tone="muted", height=32, text_size=11),
                self._btn("След. ›", lambda e: self._feed_story_step(1),
                          tone="muted", height=32, text_size=11),
            ], spacing=8),
        ])
        return self._card(ft.Column(cols, spacing=8), highlight=True, border_color=t["gold"])

    def _feed_composer_flet(self):
        t = self._colors()
        att = []
        if getattr(self, "feed_image", None):
            att.append(ft.Text("🖼 Фото выбрано", size=11, color=t["gold"]))
        fst = getattr(self, "feed_sticker", None)
        if fst:
            att.append(ft.Row([
                ft.Text("✦ Стикер: " + str(fst.get("id") or "Hollow Smile"),
                        size=11, color=t["gold"], expand=True, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                self._btn("✕ убрать",
                          lambda e: (setattr(self, "feed_sticker", None),
                                     self._safe_redraw()),
                          tone="muted", height=28, text_size=10),
            ], spacing=6))
        cols = [
            self._section("Запись в круг"),
            self._input(value=getattr(self, "feed_draft", ""),
                        placeholder="Поделись с друзьями, группами или ритуалом…",
                        on_change=lambda e: setattr(self, "feed_draft", e.control.value or "")),
            ft.Row([
                self._btn("Фото", action=self._pick_action("feed_image"),
                          height=34, text_size=11),
                self._btn("Стикер / эмодзи",
                          lambda e: self._open_sticker_picker("feed"),
                          height=34, text_size=11),
                self._btn("☽ Ритуал", self._feed_publish_ritual,
                          tone="gold", height=34, text_size=11),
            ], spacing=6, wrap=True),
            ft.Column(att, spacing=4) if att else ft.Container(height=0),
            self._btn("Опубликовать", lambda e: self.publish_feed_post(),
                      tone="primary", height=40, bold=True),
        ]
        composer = self._card(ft.Column(cols, spacing=8))
        if getattr(self, "sticker_picker_target", None) == "feed":
            return ft.Column([composer, self._sticker_picker_panel()], spacing=8)
        return composer

    def _feed_post_card_flet(self, item):
        t = self._colors()
        t_col = t
        key = str(item.get("key"))
        rows = [
            ft.Row([
                ft.Column([
                    ft.Text(str(item.get("author") or "Друг"), size=13,
                            weight=ft.FontWeight.W_700, color=t_col["bone"], max_lines=1),
                    ft.Text(str(item.get("origin_label") or ""), size=10,
                            color=t_col["gold"], max_lines=1),
                ], spacing=2, tight=True, expand=True),
                self._muted(time.strftime("%d.%m %H:%M", time.localtime(int(item.get("ts") or 0))),
                            size=10, max_lines=1),
            ], spacing=8),
        ]
        if item.get("kind") == "ritual":
            rows.append(ft.Text("☽ Музыкальный ритуал", size=11, color=t_col["gold"]))
        if item.get("text"):
            rows.append(ft.Text(str(item["text"]), size=13, color=t_col["bone"]))
        img = self._flet_image(item.get("image"), height=210, fit=ft.BoxFit.COVER)
        if img is not None:
            rows.append(img)
        if item.get("track_label"):
            rows.append(ft.Text("♫ " + str(item["track_label"]), size=11, color=t_col["gold"]))
        reacted = set(item.get("reacted") or [])
        reactions = item.get("reactions") or {}
        chips = []
        for emo in feed.REACTION_EMOJIS[:4]:
            cnt = int(reactions.get(emo) or 0)
            lbl = f"{emo} {cnt}" if cnt else emo
            chips.append(self._btn(
                lbl, lambda e, k=key, em=emo: self._feed_post_react(k, em),
                tone="gold" if emo in reacted else "plain", height=30, text_size=11))
        rows.append(ft.Row(chips, spacing=5, wrap=True))
        comments = item.get("comments") or []
        for c in comments[-3:]:
            rows.append(self._muted(f"{c.get('author')}: {c.get('text')}", size=11, max_lines=2))
        drafts = getattr(self, "comment_drafts", None)
        if drafts is None:
            drafts = self.comment_drafts = {}
        rows.append(ft.Row([
            ft.Container(
                expand=True,
                content=self._input(
                    value=drafts.get(key, ""), placeholder="Комментарий…", height=36,
                    on_change=lambda e, k=key: drafts.__setitem__(k, e.control.value or "")),
            ),
            self._btn("→", lambda e, k=key: self._feed_post_comment(k),
                      tone="gold", height=36, width=44),
        ], spacing=6))
        return self._card(ft.Column(rows, spacing=8), pad=12)

    def _tab_feed(self, st, q):
        t = self._colors()
        mode = getattr(self, "layout_mode", "mobile")
        out = []
        viewer = self._story_viewer_flet()
        if viewer is not None:
            out.append(viewer)
        out.append(self._stories_strip_flet())
        if getattr(self, "story_form_open", False):
            out.append(self._story_form_flet())
        out.append(self._feed_composer_flet())

        items = feed.circle_feed()
        cards = [self._feed_post_card_flet(it) for it in items]
        if mode == "tablet":
            # Планшет (≥ 700 px): информационная панель круга + 2 колонки карточек
            side = ft.Column([
                self._card(ft.Column([
                    self._card_head(ft.Icons.GROUPS, "Круг друзей"),
                    self._muted("P2P-обмен историями и постами — только с подтверждёнными друзьями."),
                    self._muted(f"Активных историй: {len(feed.active_stories())}"),
                    self._muted("Лимит кэша медиа: 500 МБ (LRU)."),
                ], spacing=6), pad=12),
                self._card(ft.Column([
                    self._card_head(ft.Icons.MUSIC_NOTE, "Ритуал сейчас"),
                    self._muted(feed.current_ritual()["text"], color=t["gold"], max_lines=3),
                ], spacing=6), pad=12),
            ], spacing=10, width=250)
            left = [self._section(f"Лента круга · {len(items)}")]
            if not cards:
                left.append(self._inline_empty("◌", "Пока тихо — опубликуй первый пост круга"))
            else:
                col1 = cards[0::2]
                col2 = cards[1::2]
                left.append(ft.Row([
                    ft.Column(col1, spacing=10, expand=True,
                              alignment=ft.MainAxisAlignment.START),
                    ft.Column(col2, spacing=10, expand=True,
                              alignment=ft.MainAxisAlignment.START),
                ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START))
            out.append(ft.Row([
                ft.Column(left, spacing=10, expand=True,
                          alignment=ft.MainAxisAlignment.START),
                side,
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START))
        else:
            out.append(self._section(f"Лента круга · {len(items)}"))
            if not cards:
                out.append(self._inline_empty("◌", "Опубликуй первый пост — его увидят только друзья круга"))
            out.extend(cards)
        return out

    def _contact_avatar(self, fid):
        """Локальный аватар-руна вместо Qt-аватаров десктопа."""
        t = self._colors()
        glyph = "☥" if fid == "me" else "☠"
        return ft.Container(
            content=ft.Text(glyph, size=13, color=t["gold"],
                            text_align=ft.TextAlign.CENTER),
            width=28, height=28,
            alignment=ft.Alignment(0, 0),
            border_radius=9,
            bgcolor=hexrgba(t["blood"], 0.26),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.35)),
        )

    def _card_friends(self):
        """Карточка «Друзья»: у «me» — Имя/Фамилия из profile.json (Этап 7)."""
        t = self._colors()
        items = profile_cards.contacts()
        shown = items if self._card_open("friends") else items[:5]
        rows = []
        for fid, name, note in shown:
            rows.append(ft.Container(
                content=ft.Row([
                    self._contact_avatar(fid),
                    ft.Column([
                        ft.Text(name, size=12, weight=ft.FontWeight.W_600,
                                color=t["bone"], max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(note, size=10, color=t["ash"], max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=1, expand=True),
                    ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, size=14, color=t["gold"]),
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding.symmetric(horizontal=6, vertical=4),
                border_radius=8,
                on_click=lambda e, x=fid: self._mobile_open_chat(x),
            ))
        body = ft.Column(rows, spacing=7) if rows else \
            self._inline_empty("☎", "Контактов пока нет")
        actions = []
        pending_n = 0
        try:
            st_f = friends_mod.load_state()
            reqs_in = friends_mod.list_requests(st_f, "in", "pending")
            pending_n = len(reqs_in)
            seen = getattr(self, "_mobile_seen_reqs", None)
            if seen is None:
                self._mobile_seen_reqs = {r["request_id"] for r in reqs_in}
            else:
                for r in reqs_in:
                    rid = r.get("request_id")
                    if rid and rid not in seen:
                        seen.add(rid)
                        sender = r.get("name") or "Пользователь"
                        self.toast(f"✦ Заявка в друзья от {sender}")
        except Exception:
            pending_n = 0
        actions.append(self._icon_btn(
            ft.Icons.QR_CODE_2, self._friend_toggle_hub, tone="gold",
            size=34, icon_size=17, radius=10, tooltip="Пригласить друга по коду"))
        actions.append(self._icon_btn(
            ft.Icons.MAIL_OUTLINE if not pending_n else ft.Icons.MARK_EMAIL_UNREAD,
            self._friend_toggle_hub, tone="gold" if pending_n else "plain",
            size=34, icon_size=17, radius=10,
            tooltip=f"Заявки в друзья ({pending_n})"))
        if len(items) > 5:
            actions.append(self._expand_btn("friends", len(items), "все друзья"))
        children = [
            self._card_head(ft.Icons.PERSON_ADD, "Друзья", len(items), actions),
            body,
        ]
        if getattr(self, "mobile_chat_fid", None):
            children.append(self._mobile_chat_panel())
        if getattr(self, "friends_hub_open", False) or getattr(self, "tab", "") == "friends":
            children.append(self._friends_hub_panel())
        else:
            children.append(self._btn(
                "Все друзья и приглашения →", self._friend_toggle_hub,
                tone="plain", height=32, text_size=11, radius=9))
        return self._card(ft.Column(children, spacing=9), pad=13)

    # --- Этап 12: инвайт-коды и заявки в друзья (Flet) ---

    def _mobile_open_chat(self, fid, e=None):
        if getattr(self, "mobile_chat_fid", None) == fid:
            self.mobile_chat_fid = None
        else:
            self.mobile_chat_fid = fid
            self.friends_hub_open = False
        self.request_redraw(force=True)

    def _mobile_chat_on_change(self, e):
        self.mobile_chat_draft = str(getattr(e.control, "value", "") or "")

    def _mobile_append_msg(self, fid, msg):
        # Атомарный append под блокировкой: ответы гида приходят из потоков.
        try:
            store.append_chat_message(fid, msg, limit=200)
        except Exception:
            # последний рубеж: никогда не роняем чат из-за записи истории
            try:
                pr = store.load_profile()
                chats = pr.setdefault("chats", {})
                arr = chats.setdefault(fid, [])
                arr.append(msg)
                chats[fid] = arr[-200:]
                store.save_profile(pr)
            except Exception:
                pass

    def _mobile_send_chat(self, e=None):
        fid = getattr(self, "mobile_chat_fid", None)
        text = str(getattr(self, "mobile_chat_draft", "") or "").strip()
        if not fid or not text:
            return
        self.mobile_chat_draft = ""
        self._mobile_append_msg(fid, {
            "id": uuid.uuid4().hex[:12],
            "ts": int(time.time()),
            "me": True,
            "text": text[:1000],
            "sticker": None,
        })
        if fid == "guide":
            self._guide_typing = True
            idx = getattr(self, "_mobile_guide_idx", 0)
            self._mobile_guide_idx = idx + 1
            try:
                history = list(store.load_profile().get("chats", {}).get("guide") or [])
            except Exception:
                history = []

            def worker():
                res = guide_mod.generate_reply(text, history=history, idx=idx)
                self._guide_typing = False
                reply_txt = str(res.get("text") or "").strip()
                stk = res.get("sticker")
                if reply_txt:
                    self._mobile_append_msg("guide", {
                        "id": uuid.uuid4().hex[:12],
                        "ts": int(time.time()),
                        "me": False,
                        "text": reply_txt,
                        "sticker": None,
                    })
                if stk:
                    self._mobile_append_msg("guide", {
                        "id": uuid.uuid4().hex[:12],
                        "ts": int(time.time()),
                        "me": False,
                        "text": "",
                        "sticker": {"pack": stk[0], "id": stk[1]},
                    })
                self.request_redraw(force=True)

            threading.Thread(target=worker, daemon=True).start()
        self.request_redraw(force=True)

    def _mobile_chat_panel(self):
        t = self._colors()
        fid = getattr(self, "mobile_chat_fid", None)
        cname = profile_cards.friend_name(fid)
        msgs = []
        try:
            msgs = list(store.load_profile().get("chats", {}).get(fid) or [])[-12:]
        except Exception:
            msgs = []
        bubbles = []
        for m in msgs:
            is_me = bool(m.get("me"))
            body_txt = str(m.get("text") or "").strip()
            if not body_txt and m.get("sticker"):
                body_txt = "✦ [Стикер Hollow Smile]"
            if not body_txt:
                continue
            bubbles.append(ft.Row([
                ft.Container(
                    content=ft.Text(body_txt, size=11, color=t["bone"], selectable=True),
                    padding=ft.Padding.symmetric(horizontal=10, vertical=7),
                    border_radius=10,
                    bgcolor=hexrgba(t["blood"], 0.35) if is_me else hexrgba(t["panel2"], 0.85),
                    border=ft.Border.all(1, hexrgba(t["gold"], 0.25 if is_me else 0.14)),
                )
            ], alignment=ft.MainAxisAlignment.END if is_me else ft.MainAxisAlignment.START))
        if getattr(self, "_guide_typing", False) and fid == "guide":
            bubbles.append(ft.Text("Hollow Guide печатает…", size=10, color=t["gold"], italic=True))
        if not bubbles:
            bubbles.append(ft.Text("Сообщений пока нет — напиши первым!", size=10, color=t["ash"]))
        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Text(f"Диалог: {cname}", size=11, weight=ft.FontWeight.W_700,
                            color=t["gold"], expand=True),
                    self._btn("Закрыть", lambda e: self._mobile_open_chat(fid),
                              tone="plain", height=26, text_size=10, radius=7),
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Column(bubbles, spacing=5),
                ft.Row([
                    ft.Container(
                        content=self._input(
                            value=getattr(self, "mobile_chat_draft", ""),
                            placeholder="Сообщение…",
                            on_change=self._mobile_chat_on_change,
                            height=36, text_size=11,
                        ),
                        expand=True,
                    ),
                    self._btn("➤", self._mobile_send_chat, tone="primary",
                              height=36, text_size=12, radius=9),
                ], spacing=6),
            ], spacing=7),
            padding=10, border_radius=12,
            bgcolor=hexrgba(t["panel2"], 0.55),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.24)),
        )

    def _decode_qr_from_bytes(self, raw_bytes):
        if not raw_bytes:
            return ""
        try:
            import io
            from PIL import Image, ImageOps
        except Exception as exc:
            log.debug("PIL недоступна для декодирования QR: %r", exc)
            return ""
        try:
            im = Image.open(io.BytesIO(bytes(raw_bytes)))
            im.load()
            rgb = im.convert("RGB")
            max_side = max(rgb.size) if rgb.size else 0
            if max_side > 1280:
                ratio = 1280.0 / float(max_side)
                rgb = rgb.resize((max(1, int(rgb.width * ratio)),
                                  max(1, int(rgb.height * ratio))))
        except Exception as exc:
            log.debug("Не удалось открыть изображение QR: %r", exc)
            return ""

        # 1) pyzbar (в Android-сборке Flet libzbar поставляется пакетом flet-libzbar).
        try:
            from pyzbar.pyzbar import decode as zbar_decode
            gray = ImageOps.grayscale(rgb)
            auto_gray = ImageOps.autocontrast(gray)
            variants = [rgb, gray, auto_gray]
            for angle in (90, 180, 270):
                variants.append(rgb.rotate(angle, expand=True))
            for variant in variants:
                try:
                    res = zbar_decode(variant)
                except Exception as exc:
                    log.debug("zbar decode attempt failed: %r", exc)
                    break
                for item in (res or []):
                    val = item.data.decode("utf-8", "ignore").strip()
                    if val:
                        return val
        except Exception as exc:
            log.debug("pyzbar недоступен/ошибка: %r", exc)

        # 2) OpenCV QRCodeDetector — запасной декодер, если модуль cv2 доступен.
        try:
            import cv2
            import numpy as np
            arr = np.array(rgb)
            bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
            val, _pts, _straight = cv2.QRCodeDetector().detectAndDecode(bgr)
            if val:
                return str(val).strip()
        except Exception as exc:
            log.debug("cv2 QR fallback недоступен/ошибка: %r", exc)
        return ""

    def _decode_qr_from_file(self, file_path):
        try:
            with open(file_path, "rb") as f:
                return self._decode_qr_from_bytes(f.read())
        except Exception:
            return ""

    @staticmethod
    def _safe_update_widget(ctrl):
        if ctrl is None:
            return
        try:
            ctrl.update()
        except Exception:
            pass

    def _safe_page_update(self):
        try:
            self.page.update()
        except Exception as exc:
            log.debug("page.update failed: %r", exc)

    @staticmethod
    def _human_camera_error(exc):
        text = str(exc or "")[:160]
        low = text.lower()
        if "not initialized" in low:
            return "камера ещё не инициализирована — повторите через пару секунд"
        if "permission" in low or "denied" in low or "разреш" in low:
            return "нет доступа к камере — разрешите камеру в настройках телефона"
        if "in use" in low or "busy" in low or "max_cameras" in low:
            return "камера занята другим приложением — закройте его и повторите"
        return text or "неизвестная ошибка камеры"

    def _create_permission_handler(self):
        """Создаёт/возвращает сервис PermissionHandler и enum-типы разрешений.

        Поддерживает API flet-permission-handler 1.2 (Permission.CAMERA) и
        альтернативное имя PermissionType.CAMERA (или ft.PermissionHandler в будущих Flet).
        """
        PH = None
        PermEnum = None
        StatusEnum = None
        try:
            import flet_permission_handler as fph
            PH = getattr(fph, "PermissionHandler", None)
            PermEnum = (getattr(fph, "Permission", None)
                        or getattr(fph, "PermissionType", None))
            StatusEnum = getattr(fph, "PermissionStatus", None)
        except Exception:
            pass
        if PH is None:
            PH = getattr(ft, "PermissionHandler", None)
            PermEnum = (PermEnum or getattr(ft, "PermissionType", None)
                        or getattr(ft, "Permission", None))
            StatusEnum = StatusEnum or getattr(ft, "PermissionStatus", None)
        if PH is None:
            return None, None, None
        perm_cam = getattr(PermEnum, "CAMERA", None) if PermEnum is not None else None
        ph = getattr(self, "_permission_handler", None)
        if ph is None or not isinstance(ph, PH):
            try:
                ph = PH()
            except Exception as exc:
                log.warning("PermissionHandler() не создался: %r", exc)
                return None, perm_cam, StatusEnum
            self._permission_handler = ph
        return ph, perm_cam, StatusEnum

    def _platform_supports_permissions(self):
        """PermissionHandler в Flet поддерживается на Android/iOS/Windows/Web."""
        try:
            plat = getattr(self.page, "platform", None)
            web = bool(getattr(self.page, "web", False))
            supported = [
                ft.PagePlatform.ANDROID, ft.PagePlatform.ANDROID_TV,
                ft.PagePlatform.IOS, ft.PagePlatform.WINDOWS,
            ]
            if plat is not None and not web and plat not in supported:
                return False
        except Exception:
            pass
        return True

    async def _ensure_camera_permission(self):
        """Проверяет и при необходимости запрашивает PermissionType.CAMERA / Permission.CAMERA.

        Возвращает (ok: bool, message: str). При отказе ok=False, и вызывающий код
        НЕ должен вызывать camera.initialize().
        """
        ph, perm_cam, StatusEnum = self._create_permission_handler()
        if ph is None or perm_cam is None:
            log.warning("PermissionHandler недоступен — полагаемся на диалог ОС камеры")
            return True, ""
        if not self._platform_supports_permissions():
            log.info("PermissionHandler не поддерживается на этой платформе — пропускаем")
            return True, ""

        def _granted(st):
            if st is None:
                return False
            if StatusEnum is not None:
                try:
                    if st == getattr(StatusEnum, "GRANTED", object()):
                        return True
                except Exception:
                    pass
            return str(getattr(st, "value", st)).strip().lower() == "granted"

        def _permanently_denied(st):
            val = str(getattr(st, "value", st)).strip().lower()
            if val in ("permanentlydenied", "permanently_denied", "permanently-denied"):
                return True
            if StatusEnum is not None:
                try:
                    return st == getattr(StatusEnum, "PERMANENTLY_DENIED", object())
                except Exception:
                    return False
            return False

        try:
            self._attach_page_service(ph)
            # page.update() обязателен до обращения к сервису, чтобы клиент узнал его id.
            self._safe_page_update()

            st = await asyncio.wait_for(ph.get_status(perm_cam), timeout=8.0)
            if _granted(st):
                return True, ""
            st = await asyncio.wait_for(ph.request(perm_cam), timeout=15.0)
            if _granted(st):
                return True, ""
            if _permanently_denied(st):
                return False, (
                    "Нет доступа к камере: разрешение запрещено. Откройте настройки Android → "
                    "Приложения → Nocturne → Разрешения → Камера, либо выберите QR из галереи."
                )
            return False, (
                "Нет разрешения на камеру. Разрешите доступ к камере для Nocturne "
                "в настройках телефона или выберите QR-код из галереи."
            )
        except ft.FletUnsupportedPlatformException as exc:
            log.info("PermissionHandler unsupported: %r", exc)
            return True, ""
        except asyncio.TimeoutError:
            log.warning("Запрос разрешения камеры завис (таймаут)")
            return False, (
                "Запрос разрешения камеры не получил ответа от системы. "
                "Разрешите камеру в настройках Android или выберите QR из галереи."
            )
        except Exception as exc:
            msg = str(exc or "")
            low = msg.lower()
            log.warning("Ошибка PermissionHandler: %r", exc)
            # Техническая недоступность сервиса (сервис ещё не привязан/не поддерживается ОС) —
            # не мешаем попытке initialize(); явные отказы/ошибки разрешений блокируем.
            if any(k in low for k in ("unsupported", "unknown control", "not registered",
                                      "must be added to the page", "no page")):
                return True, ""
            return False, ("Не удалось проверить разрешение камеры: " + msg[:100]
                           + ". Проверьте настройки или выберите QR из галереи.")

    async def _initialize_camera_async(self, camera, status_ctrl=None, enable_audio=False,
                                       resolution_preset=None, is_qr=False,
                                       owner_check=None):
        """Проверяет права и вызывает camera.initialize() ПОСЛЕ монтирования контрола.

        camera_initialized становится True ТОЛЬКО после успешного завершения
        await camera.initialize(). Любая ошибка/отказ прав гасит флаг и выводит
        понятный текст в status_ctrl.
        """
        def _set_status(text):
            if status_ctrl is not None:
                try:
                    status_ctrl.value = text
                except Exception:
                    pass
                self._safe_update_widget(status_ctrl)
            self._safe_page_update()

        self.camera_initialized = False
        if is_qr or camera is getattr(self, "_qr_camera_ctl", None):
            self._qr_camera_initialized = False

        try:
            perm_ok, perm_msg = await self._ensure_camera_permission()
        except Exception as exc:
            log.exception("Проверка разрешения камеры упала: %r", exc)
            perm_ok, perm_msg = False, "Ошибка проверки доступа к камере: " + str(exc)[:80]
        if not perm_ok:
            self.camera_initialized = False
            if is_qr or camera is getattr(self, "_qr_camera_ctl", None):
                self._qr_camera_initialized = False
            _set_status(perm_msg or "Нет доступа к камере — разрешите камеру в настройках телефона")
            return False

        # Короткая пауза после page.update(), чтобы нативный PlatformView успел смонтироваться.
        await asyncio.sleep(0.25)
        if callable(owner_check) and not owner_check():
            return False

        try:
            import flet_camera as fc
            cameras = await asyncio.wait_for(camera.get_available_cameras(), timeout=8.0)
            if not cameras:
                raise RuntimeError("камера не найдена на устройстве")
            back_enum = getattr(getattr(fc, "CameraLensDirection", None), "BACK", None)

            def _is_back(d):
                ld = d.get("lens_direction") if isinstance(d, dict) else getattr(d, "lens_direction", None)
                if back_enum is not None and ld == back_enum:
                    return True
                return str(getattr(ld, "value", ld) or "").lower() == "back"

            desc = next((d for d in cameras if _is_back(d)), cameras[0])
            preset = resolution_preset
            if preset is None:
                preset = getattr(getattr(fc, "ResolutionPreset", None), "MEDIUM", None)

            _set_status("Включаем камеру…")
            try:
                init_coro = camera.initialize(desc, preset, enable_audio=enable_audio)
            except TypeError:
                try:
                    init_coro = camera.initialize(desc, preset)
                except TypeError:
                    init_coro = camera.initialize(desc)
            await asyncio.wait_for(init_coro, timeout=20.0)
        except asyncio.TimeoutError:
            self.camera_initialized = False
            if is_qr or camera is getattr(self, "_qr_camera_ctl", None):
                self._qr_camera_initialized = False
            log.error("Таймаут camera.initialize()")
            _set_status("Камера не отвечает (таймаут). Закройте и откройте сканер заново или выберите QR из галереи.")
            return False
        except Exception as exc:
            self.camera_initialized = False
            if is_qr or camera is getattr(self, "_qr_camera_ctl", None):
                self._qr_camera_initialized = False
            log.error("camera.initialize failed: %r", exc)
            traceback.print_exc()
            _set_status("Ошибка камеры: " + self._human_camera_error(exc))
            return False

        if callable(owner_check) and not owner_check():
            # Пользователь закрыл экран, пока инициализация шла — камера уже не нужна.
            self.camera_initialized = False
            self._qr_camera_initialized = False
            self._schedule_coro(self._release_camera_async, camera)
            return False

        # Флаг переводится в True строго ПОСЛЕ успешного await camera.initialize().
        self.camera_initialized = True
        if is_qr or camera is getattr(self, "_qr_camera_ctl", None):
            self._qr_camera_initialized = True
        _set_status("Наведите камеру на QR-код друга…" if is_qr else "Камера готова")
        return True

    async def _camera_capture_bytes(self, camera):
        """Делает снимок через take_picture() (или capture_image(), если метод так назван)."""
        if camera is None:
            raise RuntimeError("Камера не создана")
        method = getattr(camera, "take_picture", None) or getattr(camera, "capture_image", None)
        if not callable(method):
            raise RuntimeError("Метод захвата кадра недоступен в flet-camera")
        return await asyncio.wait_for(method(), timeout=8.0)

    async def _release_camera_async(self, camera):
        """Мягко останавливает потоки/превью камеры. Несуществующие методы пропускаются."""
        for name in ("stop_image_stream", "pause_preview", "dispose", "close"):
            meth = getattr(camera, name, None)
            if not callable(meth):
                continue
            try:
                res = meth()
                if inspect.isawaitable(res):
                    await asyncio.wait_for(res, timeout=3.0)
            except Exception as exc:
                log.debug("camera.%s during release failed: %r", name, exc)

    def _close_qr_scanner(self, e=None):
        self._qr_scanning_active = False
        self.camera_initialized = False
        self._qr_camera_initialized = False
        self._qr_scan_busy = False
        camera = getattr(self, "_qr_camera_ctl", None)
        if camera is not None:
            # Освобождаем камеру в фоне цикла страницы, не блокируя закрытие экрана.
            self._schedule_coro(self._release_camera_async, camera)
        host = getattr(self, "_qr_camera_overlay", None)
        if host is not None:
            try:
                if host in self.page.overlay:
                    self.page.overlay.remove(host)
            except Exception:
                pass
            self._safe_page_update()
        self._qr_camera_overlay = None
        self._qr_camera_ctl = None
        self._qr_status_text = None
        self._qr_scan_btn = None

    async def _qr_scan_once(self, manual=False):
        """Один захват кадра и попытка декодировать QR.

        Строго блокируется, пока camera_initialized == False (фоновый цикл и кнопка).
        """
        if not getattr(self, "_qr_scanning_active", False):
            return False
        if not (getattr(self, "camera_initialized", False)
                and getattr(self, "_qr_camera_initialized", False)):
            if manual:
                if self._qr_status_text is not None:
                    self._qr_status_text.value = "Камера ещё не готова — подождите завершения инициализации…"
                    self._safe_update_widget(self._qr_status_text)
                    self._safe_page_update()
            return False
        if getattr(self, "_qr_scan_busy", False):
            return False

        self._qr_scan_busy = True
        try:
            data = await self._camera_capture_bytes(getattr(self, "_qr_camera_ctl", None))
            try:
                code = await asyncio.to_thread(self._decode_qr_from_bytes, data)
            except Exception:
                code = self._decode_qr_from_bytes(data)
            if not getattr(self, "_qr_scanning_active", False):
                return False
            if code:
                cam_to_stop = getattr(self, "_qr_camera_ctl", None)
                self._close_qr_scanner()
                if cam_to_stop is not None:
                    try:
                        await asyncio.wait_for(self._release_camera_async(cam_to_stop), timeout=4.0)
                    except Exception as exc:
                        log.debug("QR camera release after scan failed: %r", exc)
                self.friend_code_draft = code
                if self._friend_code_input is not None:
                    try:
                        self._friend_code_input.value = code
                        self._safe_update_widget(self._friend_code_input)
                    except Exception:
                        pass
                self.friends_hub_open = True
                self.toast("QR-код считан — ищу друга…")
                self._friend_send_request()
                return True
            if self._qr_status_text is not None:
                self._qr_status_text.value = "QR пока не распознан — держите камеру ровнее и ближе к коду…"
                self._safe_update_widget(self._qr_status_text)
            return False
        except asyncio.TimeoutError:
            log.warning("Таймаут снимка камеры (take_picture)")
            if self._qr_status_text is not None:
                self._qr_status_text.value = "Камера долго отвечает — повторите снимок или выберите QR из галереи"
                self._safe_update_widget(self._qr_status_text)
            return False
        except Exception as exc:
            log.warning("QR scan take_picture failed: %r", exc)
            traceback.print_exc()
            if self._qr_status_text is not None:
                self._qr_status_text.value = "Ошибка снимка: " + self._human_camera_error(exc)
                self._safe_update_widget(self._qr_status_text)
            return False
        finally:
            self._qr_scan_busy = False

    def _qr_manual_scan(self, e=None):
        """Кнопка «📸 Сканировать сейчас» — заблокирована, пока камера не инициализирована."""
        if not (getattr(self, "camera_initialized", False)
                and getattr(self, "_qr_camera_initialized", False)):
            if self._qr_status_text is not None:
                self._qr_status_text.value = "Камера ещё инициализируется — дождитесь статуса «Наведите камеру…»"
                self._safe_update_widget(self._qr_status_text)
                self._safe_page_update()
            return False
        self._schedule_coro(self._qr_scan_once, True)
        return True

    def _start_qr_auto_scan(self):
        """Неблокирующий фоновый цикл авто-сканирования (запускается только после initialize)."""
        if not getattr(self, "_qr_scanning_active", False):
            return
        if not getattr(self, "camera_initialized", False):
            return

        async def auto_scan_loop():
            await asyncio.sleep(1.0)
            while (getattr(self, "_qr_scanning_active", False)
                   and getattr(self, "camera_initialized", False)
                   and getattr(self, "_qr_camera_initialized", False)):
                try:
                    await self._qr_scan_once(False)
                except Exception as exc:
                    log.warning("auto_scan_loop iteration error: %r", exc)
                await asyncio.sleep(1.2)

        try:
            self.page.run_task(auto_scan_loop)
        except Exception as exc:
            log.debug("auto_scan_loop не запущен: %r", exc)

    def _open_qr_scanner(self, e=None):
        """Открывает камеру телефона/планшета для сканирования QR-кода друга.

        Порядок строгий:
        1) Camera добавляется в overlay страницы и вызывается page.update();
        2) ПОСЛЕ монтирования запускается проверка разрешения и camera.initialize();
        3) camera_initialized=True и кнопка «Сканировать сейчас» активируются только
           после успешного await camera.initialize().
        """
        try:
            import flet_camera as fc
        except Exception:
            self.toast("Камера недоступна — выберите QR из галереи")
            return

        # Если прошлый сканер ещё открыт — аккуратно закрываем его перед новым.
        if getattr(self, "_qr_camera_overlay", None) is not None:
            self._close_qr_scanner()

        t = self._colors()
        status = ft.Text("Запрос разрешения и подготовка камеры…", size=12, color=t["gold"],
                         text_align=ft.TextAlign.CENTER)
        try:
            camera = fc.Camera()
        except Exception as exc:
            self.toast("Не удалось запустить камеру: " + str(exc)[:80])
            return

        self._qr_camera_ctl = camera
        self._qr_status_text = status
        self.camera_initialized = False
        self._qr_camera_initialized = False
        self._qr_scanning_active = True
        self._qr_scan_busy = False

        scan_btn = self._btn("📸 Сканировать сейчас", self._qr_manual_scan,
                             tone="gold", height=42, expand=True)
        scan_btn.disabled = True
        scan_btn.opacity = 0.5
        self._qr_scan_btn = scan_btn

        def _open_gallery(e=None):
            # Закрываем камеру и освобождаем ресурс параллельно с клиентским PickFiles.
            self._close_qr_scanner()

        host = ft.Container(
            left=0, top=0, right=0, bottom=0, bgcolor="#070506",
            padding=14,
            content=ft.Column([
                ft.Row([
                    ft.Text("📷 Сканер QR-кода друга", size=15,
                            weight=ft.FontWeight.W_700, color=t["bone"], expand=True),
                    self._icon_btn(ft.Icons.CLOSE, self._close_qr_scanner,
                                   size=36, icon_size=18),
                ]),
                ft.Container(
                    content=camera,
                    expand=True,
                    border_radius=14,
                    border=ft.Border.all(2, hexrgba(t["gold"], 0.55)),
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                ),
                status,
                ft.Row([
                    scan_btn,
                    self._btn("🖼 Из галереи",
                              on_click=_open_gallery,
                              action=self._pick_action("qr_image"),
                              tone="plain", height=42, expand=True),
                ], spacing=8),
            ], spacing=10),
        )
        self._qr_camera_overlay = host

        # Шаг 1: монтируем контрол Camera на страницу и отправляем обновление клиенту.
        try:
            self.page.overlay.append(host)
        except Exception as exc:
            log.warning("Не удалось добавить overlay сканера: %r", exc)
        self._safe_page_update()

        # Шаг 2: ТОЛЬКО после монтирования запрашиваем разрешение и инициализируем камеру.
        async def init_qr_camera():
            preset = getattr(getattr(fc, "ResolutionPreset", None), "MEDIUM", None)
            ok = await self._initialize_camera_async(
                camera, status_ctrl=status, enable_audio=False,
                resolution_preset=preset, is_qr=True,
                owner_check=lambda: (
                    self._qr_camera_overlay is host
                    and self._qr_camera_ctl is camera
                    and getattr(self, "_qr_scanning_active", False)
                ),
            )
            if ok and self._qr_camera_overlay is host and self.camera_initialized:
                if self._qr_scan_btn is not None:
                    self._qr_scan_btn.disabled = False
                    self._qr_scan_btn.opacity = 1.0
                    self._safe_update_widget(self._qr_scan_btn)
                self._safe_page_update()
                self._start_qr_auto_scan()
            else:
                # При отказе в разрешении или ошибке инициализации кнопка остаётся заблокированной.
                self.camera_initialized = False
                self._qr_camera_initialized = False
                if self._qr_scan_btn is not None:
                    self._qr_scan_btn.disabled = True
                    self._qr_scan_btn.opacity = 0.5
                    self._safe_update_widget(self._qr_scan_btn)
                self._safe_page_update()

        self._schedule_coro(init_qr_camera)

    def _friend_toggle_hub(self, e=None):
        self.friends_hub_open = not getattr(self, "friends_hub_open", False)
        self._friend_qr_shown = False
        self.request_redraw(force=True)

    def _friend_invite_code(self):
        if not self._friend_code_cache:
            addrs = []
            try:
                cfg = sync_mod.load_config()
                port = int(cfg.get("port") or sync_mod.DEFAULT_PORT)
                addrs = [f"http://{sync_mod.local_ip()}:{port}"]
            except Exception:
                addrs = []
            st = friends_mod.load_state()
            code, _link, _inv = friends_mod.create_invite(st, addresses=addrs)
            friends_mod.save_state(st)
            self._friend_code_cache = code
        return self._friend_code_cache

    def _friend_qr_bytes(self):
        if self._friend_qr_png is None:
            try:
                import io
                import qrcode
                qr = qrcode.QRCode(border=2, box_size=8)
                qr.add_data(self._friend_invite_code())
                qr.make(fit=True)
                img = qr.make_image(fill_color=(20, 12, 16), back_color="white")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                self._friend_qr_png = buf.getvalue()
            except Exception:
                return None
        return self._friend_qr_png

    async def _copy_text(self, text):
        try:
            clip = self._clipboard_service()
            await clip.set(str(text or ""))
            self.toast("Скопировано")
        except Exception:
            self.toast("Не удалось скопировать — выделите код вручную")

    def _friend_copy_short_id(self, e=None):
        sid = friends_mod.my_short_id()
        try:
            self.page.run_task(self._copy_text, sid)
        except Exception:
            self.toast("ID: " + sid)

    def _friend_copy_code(self, e=None):
        try:
            self.page.run_task(self._copy_text, self._friend_invite_code())
        except Exception:
            self.toast("Код: " + self._friend_invite_code()[:24] + "…")

    def _friend_toggle_qr(self, e=None):
        self._friend_qr_shown = not getattr(self, "_friend_qr_shown", False)
        self.request_redraw(force=True)

    def _friend_on_code_change(self, e):
        self.friend_code_draft = str(getattr(e.control, "value", "") or "")
        if not self.friend_searching and (self.friend_lookup_result or self.friend_lookup_status):
            self.friend_lookup_result = None
            self.friend_lookup_status = ""
            self._refresh_friend_search_ui()

    def _friend_submit_invite(self, code):
        summary = friends_mod.invite_summary(code)
        if not summary:
            self.friend_searching = False
            self.friend_lookup_status = "Неверный код приглашения"
            self.friend_lookup_result = {
                "found": False,
                "message": "Неверный код приглашения",
                "detail": "Проверьте код NCT-XXXX-XXXX или скопируйте полный код NOCTURNE-FRIEND-… целиком.",
            }
            self._refresh_friend_search_ui()
            self.toast("Неверный код приглашения")
            return
        try:
            st = friends_mod.load_state()
            avatar = None
            try:
                pr = store.load_profile()
                avatar, frame = pr.get("avatar"), pr.get("frame") or "none"
            except Exception:
                frame = "none"
            env = friends_mod.create_outgoing_request(
                st, code, message="Хочу добавить тебя в друзья Nocturne",
                avatar=avatar, frame=frame)
            friends_mod.save_state(st)
            duplicate = bool(env.get("_recent_duplicate"))
            self.friend_code_draft = ""
            if self._friend_code_input is not None:
                try:
                    self._friend_code_input.value = ""
                except Exception:
                    pass
            if duplicate:
                self.friend_lookup_status = "Заявка уже отправлялась этому пользователю"
                self.friend_lookup_result = None
                self._refresh_friend_search_ui()
                self.toast("Заявка уже отправляется — дождитесь ответа")
                self.request_redraw(force=True)
                return
            self.friend_lookup_status = "✓ Заявка создана — отправляю другу…"
            self.friend_lookup_result = None
            self._refresh_friend_search_ui()
            self.toast("Заявка создана — отправляю…")

            def deliver():
                addrs = list(summary.get("addresses") or [])
                rel_fallback = "relay://" + friends_mod.node_to_short_id(env.get("to"))
                if rel_fallback not in addrs:
                    addrs.append(rel_fallback)
                for base in addrs:
                    try:
                        res = sync_mod.deliver_friend_request(base, env, timeout=6)
                        if isinstance(res, dict) and res.get("ok") is False:
                            continue
                        self.friend_lookup_status = "✓ Заявка в друзья доставлена!"
                        self._ui_call(self._refresh_friend_search_ui)
                        self._toast_bg("✓ Заявка в друзья доставлена!")
                        return
                    except Exception:
                        continue
                self.friend_lookup_status = "Заявка сохранена, доставка через интернет повторится при подключении"
                self._ui_call(self._refresh_friend_search_ui)
                self._toast_bg("✗ Не удалось доставить заявку напрямую — проверьте интернет")

            threading.Thread(target=deliver, daemon=True).start()
            self.request_redraw(force=True)
        except ValueError as exc:
            # ожидаемые бизнес-отказы (свой код, неверные данные)
            self.friend_lookup_status = str(exc)[:140]
            self.friend_lookup_result = {"found": False, "message": str(exc)[:140]}
            self._refresh_friend_search_ui()
            self.toast(str(exc)[:120])
        except Exception as exc:
            log.error("friend invite create failed: %r", exc)
            traceback.print_exc()
            self.friend_lookup_status = "Не удалось создать заявку"
            self.friend_lookup_result = {
                "found": False,
                "message": "Не удалось создать заявку",
                "detail": str(exc)[:140],
            }
            self._refresh_friend_search_ui()
            self.toast("Не удалось создать заявку: " + str(exc)[:80])

    def _lookup_friend_network(self, short_id):
        """Сетевой вызов ядра (выполняется в фоновом потоке через asyncio.to_thread)."""
        return sync_mod.lookup_friend_by_short_id(short_id)

    async def _friend_lookup_async(self, short_id):
        """Асинхронный поиск друга по короткому ID с таймаутом, логированием и finally.

        Результат («найден» с карточкой профиля или «не найден» / ошибка) всегда
        отрисовывается в контейнере результата и подтверждается page.update().
        Флаг friend_searching гарантированно сбрасывается в блоке finally.
        """
        self.friend_searching = True
        if not self.friend_lookup_status:
            self.friend_lookup_status = f"Поиск {short_id} в сети…"
        self._refresh_friend_search_ui()
        try:
            found = await asyncio.wait_for(
                asyncio.to_thread(self._lookup_friend_network, short_id),
                timeout=FRIEND_LOOKUP_TIMEOUT,
            )
        except asyncio.TimeoutError:
            log.error("Поиск друга %s превысил таймаут %.1fс", short_id, FRIEND_LOOKUP_TIMEOUT)
            traceback.print_exc()
            self.friend_lookup_status = f"Поиск {short_id}: время ожидания истекло"
            self.friend_lookup_result = {
                "found": False, "short_id": short_id,
                "message": f"Поиск {short_id} занял слишком много времени",
                "detail": "Проверьте подключение к интернету или отправьте полный код NOCTURNE-FRIEND-…",
            }
        except Exception as exc:
            log.exception("Поиск друга %s завершился исключением", short_id)
            traceback.print_exc()
            self.friend_lookup_status = f"Ошибка поиска {short_id}"
            self.friend_lookup_result = {
                "found": False, "short_id": short_id,
                "message": f"Ошибка при поиске {short_id}: {str(exc)[:90]}",
                "detail": "Попробуйте ещё раз, проверьте интернет или используйте полный код приглашения.",
            }
        else:
            if isinstance(found, dict) and found.get("error") == "self":
                self.friend_lookup_status = "Это ваш собственный Nocturne ID"
                self.friend_lookup_result = {
                    "found": False, "short_id": short_id,
                    "message": "Это ваш собственный Nocturne ID",
                    "detail": "Нельзя добавить себя в друзья — введите код другого пользователя.",
                }
            elif isinstance(found, dict) and found.get("code"):
                name = str(found.get("name") or "Пользователь Nocturne").strip() or "Пользователь Nocturne"
                sid = str(found.get("short_id") or short_id)
                self.friend_lookup_status = f"✓ Найден пользователь: {name} ({sid})"
                self.friend_lookup_result = {
                    "found": True, "name": name, "short_id": sid,
                    "code": str(found["code"]),
                    "addresses": list(found.get("addresses") or []),
                }
                self.toast(f"Найден {name} ({sid})")
            else:
                self.friend_lookup_status = f"Пользователь {short_id} не найден"
                self.friend_lookup_result = {
                    "found": False, "short_id": short_id,
                    "message": f"Пользователь {short_id} не найден в сети",
                    "detail": (
                        "Проверьте правильность кода, интернет на обоих телефонах и что у друга "
                        "открыто приложение Nocturne. Если вы не в одной Wi-Fi сети — попросите "
                        "полный код NOCTURNE-FRIEND-… или QR."
                    ),
                }
        finally:
            # Гарантированный сброс статуса «поиск идёт» и отрисовка итога в UI страницы.
            self.friend_searching = False
            self._refresh_friend_search_ui()

    def _friend_result_content(self):
        t = self._colors()
        if self.friend_searching and not self.friend_lookup_result:
            return ft.Container(
                content=ft.Row([
                    ft.ProgressRing(width=16, height=16, color=t["gold"]),
                    ft.Text(self.friend_lookup_status or f"Поиск идёт…",
                            size=11, color=t["gold"], expand=True),
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=10, border_radius=12,
                bgcolor=hexrgba(t["panel2"], 0.65),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.25)),
            )
        res = self.friend_lookup_result
        if res and res.get("found") and res.get("code"):
            name = str(res.get("name") or "Пользователь Nocturne")
            sid = str(res.get("short_id") or "")
            code = str(res["code"])
            return ft.Container(
                content=ft.Column([
                    ft.Row([
                        ft.Container(
                            content=ft.Icon(ft.Icons.PERSON, size=20, color=t["gold"]),
                            width=38, height=38, border_radius=19,
                            bgcolor=hexrgba(t["gold"], 0.14),
                            alignment=ft.Alignment(0, 0),
                        ),
                        ft.Column([
                            ft.Text(name, size=13, weight=ft.FontWeight.W_700,
                                    color=t["bone"], max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Text(sid, size=11, color=t["gold"], selectable=True),
                        ], spacing=2, expand=True),
                    ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Text("Пользователь найден. Нажмите «Отправить заявку», чтобы добавить его в друзья.",
                            size=10, color=t["ash"]),
                    self._btn("Отправить заявку",
                              lambda e, c=code: self._friend_submit_invite(c),
                              tone="gold", height=34, text_size=11),
                ], spacing=6),
                padding=10, border_radius=12,
                bgcolor=hexrgba(t["panel2"], 0.85),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.45)),
            )
        if res:
            msg = str(res.get("message") or "Пользователь не найден")
            detail = str(res.get("detail") or "")
            rows = [ft.Text(msg, size=11, weight=ft.FontWeight.W_600,
                            color=t["bone"], selectable=True)]
            if detail:
                rows.append(ft.Text(detail, size=10, color=t["ash"]))
            return ft.Container(
                content=ft.Column(rows, spacing=4),
                padding=10, border_radius=12,
                bgcolor=hexrgba(t["panel2"], 0.7),
                border=ft.Border.all(1, hexrgba(DANGER, 0.38)),
            )
        if self.friend_lookup_status:
            return ft.Container(
                content=ft.Text(self.friend_lookup_status, size=11, color=t["gold"]),
                padding=8, border_radius=10,
                bgcolor=hexrgba(t["panel2"], 0.5),
            )
        return None

    def _refresh_friend_search_ui(self):
        """Обновляет виджеты статуса/результата и вызывает page.update() страницы."""
        t = self._colors()
        lbl = getattr(self, "_friend_status_lbl", None)
        if lbl is not None:
            try:
                lbl.value = self.friend_lookup_status or ""
                lbl.visible = bool(self.friend_lookup_status)
                lbl.color = t["gold"]
            except Exception:
                pass
            self._safe_update_widget(lbl)

        box = getattr(self, "_friend_result_box", None)
        if box is not None:
            try:
                content = self._friend_result_content()
                box.content = content
                box.visible = content is not None
            except Exception as exc:
                log.warning("Не удалось обновить контейнер результата поиска: %r", exc)
            self._safe_update_widget(box)

        btn = getattr(self, "_friend_search_btn", None)
        if btn is not None:
            try:
                btn.disabled = bool(self.friend_searching)
                btn.opacity = 0.6 if self.friend_searching else 1.0
            except Exception:
                pass
            self._safe_update_widget(btn)

        txt = getattr(self, "_friend_search_btn_text", None)
        if txt is not None:
            try:
                txt.value = "Поиск идёт…" if self.friend_searching else "Отправить заявку"
            except Exception:
                pass
            self._safe_update_widget(txt)

        self._safe_page_update()

    def _friend_send_request(self, e=None):
        raw = (self.friend_code_draft or "").strip()
        if not raw:
            self.friend_searching = False
            self.friend_lookup_status = "Введите Nocturne ID или код приглашения"
            self.friend_lookup_result = {
                "found": False,
                "message": "Пустой код друга",
                "detail": "Введите NCT-XXXX-XXXX или полный код NOCTURNE-FRIEND-… — либо отсканируйте QR.",
            }
            self._refresh_friend_search_ui()
            self.toast("Введите Nocturne ID или код приглашения")
            return

        short_id = friends_mod.normalize_short_id(raw)
        if not short_id:
            self._friend_submit_invite(raw)
            return

        try:
            own_id = friends_mod.my_short_id()
        except Exception:
            own_id = ""
        if short_id == own_id:
            self.friend_searching = False
            self.friend_lookup_status = "Это ваш собственный Nocturne ID"
            self.friend_lookup_result = {
                "found": False, "short_id": short_id,
                "message": "Это ваш собственный Nocturne ID",
                "detail": "Введите код другого пользователя — нельзя добавить себя в друзья.",
            }
            self._refresh_friend_search_ui()
            self.toast("Это ваш собственный Nocturne ID")
            return

        if getattr(self, "friend_searching", False):
            return  # защита от повторного нажатия, пока идёт поиск

        self.friend_code_draft = short_id
        if self._friend_code_input is not None:
            try:
                self._friend_code_input.value = short_id
            except Exception:
                pass
        self.friend_searching = True
        self.friend_lookup_status = f"Поиск {short_id} идёт… (локальная сеть и интернет)"
        self.friend_lookup_result = None
        if self._friend_result_box is None:
            self.friends_hub_open = True
            self.request_redraw(force=True)
        self._refresh_friend_search_ui()
        self.toast(f"Поиск {short_id}…")

        # Асинхронный поиск с таймаутом и гарантированным сбросом загрузки в finally.
        self._schedule_coro(self._friend_lookup_async, short_id)

    def _friend_accept(self, rid, e=None):
        try:
            st = friends_mod.load_state()
            res = friends_mod.accept_request(st, rid)
            friends_mod.save_state(st)
            self.toast("Заявка принята — друг добавлен")
        except Exception as exc:
            self.toast("Ошибка принятия: " + str(exc)[:80])
        self.request_redraw(force=True)

    def _friend_reject(self, rid, e=None):
        try:
            st = friends_mod.load_state()
            friends_mod.reject_request(st, rid)
            friends_mod.save_state(st)
            self.toast("Заявка отклонена")
        except Exception:
            pass
        self.request_redraw(force=True)

    def _friend_block(self, rid, e=None):
        try:
            st = friends_mod.load_state()
            req = (st.get("requests") or {}).get(rid) or {}
            node = str(req.get("from_node") or "")
            if not node:
                self.toast("Не удалось определить пользователя")
                return
            friends_mod.block_node(st, node)
            friends_mod.save_state(st)
            self.toast("Пользователь заблокирован: его заявки и сообщения отклоняются")
        except Exception as exc:
            self.toast("Ошибка блокировки: " + str(exc)[:80])
        self.request_redraw(force=True)

    def _friend_unblock(self, node, e=None):
        try:
            st = friends_mod.load_state()
            friends_mod.unblock_node(st, node)
            friends_mod.save_state(st)
            self.toast("Пользователь разблокирован")
        except Exception:
            pass
        self.request_redraw(force=True)

    def _friends_hub_panel(self):
        t = self._colors()
        code = self._friend_invite_code()
        incoming = []
        try:
            st = friends_mod.load_state()
            incoming = friends_mod.list_requests(st, "in", "pending")
        except Exception:
            st = {}
        short_id = friends_mod.my_short_id()
        blocks = [
            ft.Container(
                content=ft.Column([
                    ft.Text("Мой Nocturne ID", size=11, weight=ft.FontWeight.W_700,
                            color=t["gold"]),
                    ft.Row([
                        ft.Text(short_id, size=14, selectable=True,
                                weight=ft.FontWeight.W_700, color=t["bone"], expand=True),
                        self._btn("Скопировать ID", self._friend_copy_short_id, tone="gold",
                                  height=30, text_size=10, radius=8),
                    ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ], spacing=4),
                padding=10, border_radius=12,
                bgcolor=hexrgba(t["panel2"], 0.6),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.28)),
            ),
            ft.Container(
                content=ft.Column([
                    ft.Text("Полный код приглашения / QR", size=11, weight=ft.FontWeight.W_700,
                            color=t["gold"]),
                    ft.Text(code, size=8, selectable=True, color=t["bone"],
                            max_lines=4, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Row([
                        self._btn("Скопировать", self._friend_copy_code, tone="gold",
                                  height=30, text_size=10, radius=8),
                        self._btn("QR-код", self._friend_toggle_qr, tone="plain",
                                  height=30, text_size=10, radius=8),
                    ], spacing=6, wrap=True),
                    ((lambda qb: ft.Image(src=qb, width=176, height=176, border_radius=10)
                      if qb else ft.Text("QR-код недоступен, используйте текстовый код выше",
                                         size=10, color=t["bone"]))(self._friend_qr_bytes())
                     if getattr(self, "_friend_qr_shown", False) else ft.Container(height=0)),
                ], spacing=6),
                padding=10, border_radius=12,
                bgcolor=hexrgba(t["panel2"], 0.6),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.22)),
            ),
            ft.Text("Добавить друга по Nocturne ID, QR или коду", size=11,
                    weight=ft.FontWeight.W_700, color=t["gold"]),
            ft.Row([
                self._btn("📷 Сканировать QR", self._open_qr_scanner,
                          tone="gold", height=34, text_size=11, expand=True),
                self._btn("🖼 QR из фото", action=self._pick_action("qr_image"),
                          tone="plain", height=34, text_size=11),
            ], spacing=6),
            self._input(value=self.friend_code_draft,
                        placeholder="NCT-XXXX-XXXX или NOCTURNE-FRIEND-…",
                        on_change=self._friend_on_code_change,
                        on_submit=self._friend_send_request, height=40, text_size=10),
            self._btn("Отправить заявку", self._friend_send_request, tone="primary",
                      height=36, text_size=11),
        ]
        code_input = blocks[-2]
        search_btn = blocks[-1]
        try:
            code_input.on_change = self._friend_on_code_change
        except Exception:
            pass
        self._friend_code_input = code_input
        self._friend_search_btn = search_btn
        search_btn.disabled = bool(self.friend_searching)
        search_btn.opacity = 0.6 if self.friend_searching else 1.0
        btn_txt = None
        try:
            for item in reversed(getattr(search_btn.content, "controls", []) or []):
                if isinstance(item, ft.Text):
                    btn_txt = item
                    break
        except Exception:
            btn_txt = None
        if btn_txt is not None and self.friend_searching:
            btn_txt.value = "Поиск идёт…"
        self._friend_search_btn_text = btn_txt

        self._friend_status_lbl = ft.Text(
            self.friend_lookup_status or "", size=11, color=t["gold"],
            weight=ft.FontWeight.W_600, visible=bool(self.friend_lookup_status))
        _initial_result = self._friend_result_content()
        self._friend_result_box = ft.Container(
            content=_initial_result, visible=_initial_result is not None)
        blocks.extend([self._friend_status_lbl, self._friend_result_box])
        if incoming:
            blocks.append(ft.Text(f"Входящие заявки ({len(incoming)})", size=11,
                                  weight=ft.FontWeight.W_700, color=t["gold"]))
            for r in incoming[:10]:
                rid = r["request_id"]
                blocks.append(ft.Container(
                    content=ft.Row([
                        ft.Column([
                            ft.Text(r.get("name") or rid, size=12,
                                    weight=ft.FontWeight.W_600, color=t["bone"],
                                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Text(str(r.get("message") or "Хочет добавить тебя в друзья")[:80],
                                    size=10, color=t["ash"], max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                        ], spacing=1, expand=True),
                        self._btn("Принять", lambda e, x=rid: self._friend_accept(x),
                                  tone="gold", height=30, text_size=10, radius=8),
                        self._btn("Отклонить", lambda e, x=rid: self._friend_reject(x),
                                  tone="plain", height=30, text_size=10, radius=8),
                        self._icon_btn(ft.Icons.BLOCK,
                                       lambda e, x=rid: self._friend_block(x),
                                       size=30, icon_size=15, tooltip="Заблокировать"),
                    ], spacing=5, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    padding=8, border_radius=10,
                    bgcolor=hexrgba(t["panel2"], 0.5),
                    border=ft.Border.all(1, hexrgba(t["gold"], 0.16)),
                ))
        else:
            blocks.append(self._muted("Входящих заявок пока нет", size=10))
        blocked = list(st.get("blocks") or []) if isinstance(st, dict) else []
        if blocked:
            blocks.append(ft.Text(f"Заблокировано ({len(blocked)})", size=11,
                                  weight=ft.FontWeight.W_700, color=t["blood"]))
            for node in blocked[:10]:
                blocks.append(ft.Row([
                    ft.Text("🚫 " + str(node)[:24], size=10, color=t["ash"], expand=True,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    self._btn("Разблокировать",
                              lambda e, x=node: self._friend_unblock(x),
                              tone="plain", height=28, text_size=9, radius=8),
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        return ft.Container(content=ft.Column(blocks, spacing=8), padding=2)

    def _card_music(self):
        """Карточка «Моя музыка»: добавление аудио и запуск (Этап 6/7)."""
        t = self._colors()
        all_tracks = profile_cards.music_tracks()
        tracks = profile_cards.music_preview(
            limit=None if self._card_open("music") else 3)
        rows = []
        for i, tr in enumerate(tracks):
            alive = tr["alive"]
            rows.append(ft.Row([
                ft.Icon(ft.Icons.MUSIC_NOTE if alive else ft.Icons.WARNING,
                        size=15, color=t["gold"] if alive else t["ash"]),
                ft.Column([
                    ft.Text(tr["title"], size=12, weight=ft.FontWeight.W_600,
                            color=t["bone"] if alive else t["ash"], max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(tr["artist"] or "—", size=10, color=t["ash"],
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ], spacing=1, expand=True),
                ft.IconButton(ft.Icons.PLAY_ARROW, icon_size=17,
                              icon_color=t["gold"], tooltip="Слушать",
                              on_click=lambda e, arr=all_tracks, idx=i:
                                  self._start_play(arr, idx, go_player=False)),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        body = ft.Column(rows, spacing=7) if rows else \
            self._inline_empty("♫", "Добавь аудио в коллекцию")
        actions = [ft.IconButton(ft.Icons.ADD, icon_size=18,
                                 icon_color=t["gold"], tooltip="Добавить аудио",
                                 on_click=lambda e: self._open_music_add_form())]
        if len(all_tracks) > 3:
            actions.append(self._expand_btn("music", len(all_tracks), "вся музыка"))
        return self._card(ft.Column([
            self._card_head(ft.Icons.LIBRARY_MUSIC, "Моя музыка",
                            len(all_tracks), actions),
            body,
        ], spacing=9), pad=13)

    def _card_groups(self):
        """Карточка «Группы»: создание и посты/блог (Этап 6/7)."""
        t = self._colors()
        gs = profile_cards.groups_preview()
        shown = gs if self._card_open("groups") else gs[:2]
        rows = []
        for g in shown:
            desc = g["desc"] or f"записей: {g['post_count']}"
            rows.append(ft.TextButton(
                content=ft.Row([
                    ft.Icon(ft.Icons.GROUP, size=16, color=t["gold"]),
                    ft.Column([
                        ft.Text(g["name"], size=12, weight=ft.FontWeight.W_600,
                                color=t["bone"], max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(desc, size=10, color=t["ash"], max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=1, expand=True),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=t["ash"]),
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                on_click=lambda e, gid=g["id"]: self._open_group_view(gid),
            ))
        body = ft.Column(rows, spacing=4) if rows else \
            self._inline_empty("⚔", "Создай первую группу — личный блог")
        actions = [ft.IconButton(ft.Icons.ADD, icon_size=18,
                                 icon_color=t["gold"], tooltip="Создать группу",
                                 on_click=lambda e: self._toggle_group_form())]
        if len(gs) > 2:
            actions.append(self._expand_btn("groups", len(gs), "все группы"))
        return self._card(ft.Column([
            self._card_head(ft.Icons.GROUP, "Группы", len(gs), actions),
            body,
        ], spacing=9), pad=13)

    def _profile_overlays(self):
        """Формы добавления музыки/создания группы и открытый блог.

        В планшетной раскладке (≥700 dp) эти блоки живут в левой основной
        колонке, а кнопки «+» — в правой колонке карточек, поэтому после
        открытия формы мы дополнительно прокручиваем к ней тело страницы.
        """
        out = []
        if getattr(self, "music_add_open", False):
            out.append(self._music_add_form())
        if self.group_form_open:
            out.append(self._group_form())
        if self.group_view:
            out.append(self._group_view_ui())
        if getattr(self, "watchdog_open", False):
            out.append(self._watchdog_panel())
        return out

    # --- Агент-диагност (локальная диагностика без утечек) ---

    def _toggle_watchdog(self, e=None):
        self.watchdog_open = not getattr(self, "watchdog_open", False)
        if self.watchdog_open:
            self.profile_section = "profile"
        self.redraw()

    def _wd_preview(self, e=None):
        try:
            from core import watchdog as watchdog_mod
            diag = watchdog_mod.collect_diagnostics(include_network=True, include_logs=True)
            import json as _json
            self._wd_result = _json.dumps(diag, ensure_ascii=False, indent=2)[:6000]
            self._wd_ticket = None
        except Exception as exc:
            self._wd_result = "Не удалось собрать отчёт: " + str(exc)[:160]
        self.redraw()

    def _wd_run(self, e=None):
        try:
            from core import watchdog as watchdog_mod
        except Exception as exc:
            self._wd_result = "Модуль диагностики недоступен: " + str(exc)[:160]
            self.redraw()
            return
        desc = str(getattr(self, "_wd_desc", "") or "").strip()
        try:
            res = watchdog_mod.diagnose_issue(
                desc, include_diagnostics=bool(getattr(self, "_wd_attach", True)))
        except Exception as exc:
            self._wd_result = "Ошибка диагностики: " + str(exc)[:200]
            self._wd_ticket = None
            self.redraw()
            return
        msg = str(res.get("message") or "Готово.")
        tid = res.get("ticket_id")
        if tid:
            msg += f"\n\nНомер тикета: {tid} (сохранён локально в diagnostics/)"
        self._wd_ticket = tid
        self._wd_result = msg
        self.redraw()

    def _watchdog_panel(self):
        t = self._colors()
        result_txt = str(getattr(self, "_wd_result", "") or "")
        children = [
            self._section("🛡 Агент-диагност",
                          trailing=self._btn("✕", lambda e: (setattr(self, "watchdog_open", False), self.redraw()),
                                             tone="muted", height=30, width=36, text_size=13)),
            self._muted("Что пошло не так? Опиши шаги — имена, ссылки и коды будут скрыты.",
                        size=11, max_lines=2),
            ft.TextField(
                value=str(getattr(self, "_wd_desc", "") or ""),
                multiline=True, min_lines=3, max_lines=6,
                hint_text="Что пошло не так?",
                text_size=13, color=t["bone"],
                on_change=lambda e: setattr(self, "_wd_desc", str(e.control.value or "")[:1000]),
            ),
            ft.Checkbox(
                label="Приложить обезличенный технический отчёт",
                value=bool(getattr(self, "_wd_attach", True)),
                on_change=lambda e: setattr(self, "_wd_attach", bool(e.control.value)),
            ),
            ft.Row([
                self._btn("Предпросмотр", self._wd_preview, tone="plain",
                          height=40, expand=True, text_size=11),
                self._btn("Проверить", self._wd_run, tone="primary",
                          height=40, expand=True, text_size=12),
            ], spacing=8),
        ]
        if result_txt:
            children.append(ft.Container(
                content=ft.Text(result_txt, size=12, color=t["bone"], selectable=True),
                padding=10, border_radius=10,
                bgcolor=hexrgba(t["panel2"], 0.78),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.25)),
            ))
        return self._card(ft.Column(children, spacing=10), pad=14,
                          highlight=bool(getattr(self, "_wd_ticket", None)))

    def _inline_empty(self, glyph, text):
        """Компактная пустая подсказка внутри карточки."""
        t = self._colors()
        return ft.Row([
            ft.Text(glyph, size=14, color=t["gold"]),
            ft.Text(text, size=11, color=t["ash"], max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS, expand=True),
        ], spacing=7, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    # --- Этап 13: тематические бейджи верификации ---

    def _badge_row(self, badges=None, size=20):
        """Мини-бейджи YouTube/TikTok/Музыкант рядом с именем (Flet)."""
        if badges is None:
            try:
                badges = badges_mod.get_badges()
            except Exception:
                badges = []
        controls = []
        for b in badges or []:
            bid = str((b or {}).get("id") or "")
            m = badges_mod.meta(bid)
            if not m:
                continue
            url = str((b or {}).get("url") or "")
            tip = m.get("tooltip", "Подтверждённый профиль")
            controls.append(ft.Container(
                content=ft.Text(m.get("glyph", "✓"), size=max(8, int(size * 0.52)),
                                color=m.get("fg", "#fff"), weight=ft.FontWeight.W_800,
                                text_align=ft.TextAlign.CENTER),
                width=size, height=size, border_radius=size // 2,
                alignment=ft.Alignment(0, 0), bgcolor=m.get("color", "#555"),
                tooltip=tip, url=(url or None), ink=bool(url),
                on_click=lambda e, mm=m, u=url: self._on_badge_tap(mm, u),
            ))
        return ft.Row(controls, spacing=4, tight=True,
                      vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _on_badge_tap(self, meta, url):
        name = (meta or {}).get("label", "Профиль")
        tip = (meta or {}).get("tooltip", "Подтверждённый профиль")
        if url:
            self.toast(f"{tip} · открываю ссылку")
            return  # Container(url=...) сам открывает ссылку на клиенте
        if (meta or {}).get("id") == badges_mod.BADGE_MUSICIAN:
            self.toast("Подтверждённый музыкант · раздел «Моя музыка»")
            try:
                self._open_music_section()
            except Exception:
                pass
        else:
            self.toast(tip)

    def _toggle_badges_editor(self, e=None):
        self.badges_editor_open = not getattr(self, "badges_editor_open", False)
        if self.badges_editor_open:
            self._verify_platform = getattr(self, "_verify_platform", None) or badges_mod.BADGE_TIKTOK
            self._verify_code = getattr(self, "_verify_code", None) or badges_mod.new_verify_code()
            self._verify_url = getattr(self, "_verify_url", "")
            self._verify_result = ""
        self.request_redraw(force=True)

    def _verify_set_platform(self, bid, e=None):
        self._verify_platform = bid
        self.request_redraw(force=True)

    def _verify_regen_code(self, e=None):
        self._verify_code = badges_mod.new_verify_code()
        self.request_redraw(force=True)

    def _verify_copy_code(self, e=None):
        try:
            self.page.run_task(self._copy_text, self._verify_code)
        except Exception:
            self.toast("Код: " + str(getattr(self, "_verify_code", "")))

    def _verify_url_change(self, e):
        self._verify_url = str(getattr(e.control, "value", "") or "")

    def _verify_submit(self, e=None):
        bid = getattr(self, "_verify_platform", badges_mod.BADGE_TIKTOK)
        url = (getattr(self, "_verify_url", "") or "").strip()
        code = getattr(self, "_verify_code", "")
        self._verify_result = "Проверяю…"
        self.request_redraw(force=True)

        def work():
            try:
                res = badges_mod.submit_verification(bid, url, code)
            except Exception as exc:
                res = {"ok": False, "reason": str(exc)[:120]}
            self._verify_result = ("✓ " + res.get("reason", "Готово")) if res.get("ok") \
                else ("✗ " + str(res.get("reason") or "Отказ"))
            if res.get("ok"):
                try:
                    self.profile = store.load_profile()
                except Exception:
                    pass
            self.request_redraw(force=True)

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _owner_issue_all(self, e=None):
        try:
            badges_mod.issue_owner_badges([{"id": x, "url": ""} for x in badges_mod.BADGE_ORDER])
            self.profile = store.load_profile()
            self.toast("🔑 Владелец: все значки подписаны")
        except PermissionError:
            self.toast("Нужен режим владельца (owner_key / developer_mode)")
        except Exception as exc:
            self.toast("Ошибка owner-выдачи: " + str(exc)[:80])
        self.request_redraw(force=True)

    def _badges_editor_panel(self):
        t = self._colors()
        bid = getattr(self, "_verify_platform", badges_mod.BADGE_TIKTOK)
        code = getattr(self, "_verify_code", "")
        url = getattr(self, "_verify_url", "")
        result = getattr(self, "_verify_result", "")
        chips = []
        for x in badges_mod.BADGE_ORDER:
            m = badges_mod.meta(x)
            on = x == bid
            chips.append(self._btn(
                ("✓ " if on else "") + m["label"],
                lambda e, xx=x: self._verify_set_platform(xx),
                tone="gold" if on else "plain", height=30, text_size=10, radius=8))
        rows = [
            ft.Row(chips, spacing=6, wrap=True),
            self._input(value=url, placeholder=badges_mod.meta(bid).get("url_hint")
                        or "Ссылка на профиль/артиста",
                        on_change=self._verify_url_change, height=40, text_size=11),
            ft.Container(
                content=ft.Column([
                    ft.Text("Код подтверждения:", size=10, color=t["ash"]),
                    ft.Text(code, size=11, selectable=True, color=t["gold"],
                            weight=ft.FontWeight.W_700),
                ], spacing=2),
                padding=8, border_radius=10,
                bgcolor=hexrgba(t["panel2"], 0.6),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.22))),
            ft.Row([
                self._btn("Копировать код", self._verify_copy_code, tone="plain",
                          height=30, text_size=10, radius=8),
                self._btn("Новый код", self._verify_regen_code, tone="plain",
                          height=30, text_size=10, radius=8),
            ], spacing=6, wrap=True),
            self._muted(badges_mod.verification_instructions(bid, code), size=10, max_lines=4),
            self._btn("Проверить условия и подать заявку", self._verify_submit,
                      tone="primary", height=40, text_size=12),
        ]
        if result:
            rows.append(ft.Text(result, size=11, color=t["gold"], selectable=True))
        if badges_mod.can_issue_owner():
            rows.append(self._btn("🔑 Выдать все (owner)", self._owner_issue_all,
                                  tone="gold", height=34, text_size=11))
        return ft.Column(rows, spacing=8)

    # --- Этап 14, Задача 3: Магазин стикеров (полноэкранный) ---

    def _shop_entry_card(self):
        t = self._colors()
        return self._card(ft.Column([
            self._card_head(ft.Icons.STOREFRONT, "Магазин стикеров"),
            self._muted("Витрина фирменных и авторских паков, Мастерская голосования "
                         "художников и загрузка своего набора.", size=11, max_lines=2),
            self._btn("🛍 Открыть Магазин", self._open_shop, tone="gold",
                      height=38, text_size=12),
        ], spacing=8), pad=13)

    def _open_shop(self, e=None):
        self.shop_tab = getattr(self, "shop_tab", "store")
        host = ft.Container(left=0, top=0, right=0, bottom=0, bgcolor="#0B0709",
                            padding=12, content=self._shop_screen())
        self._shop_overlay = host
        try:
            self.page.overlay.append(host)
            self.page.update()
        except Exception:
            pass

    def _close_shop(self, e=None):
        host = getattr(self, "_shop_overlay", None)
        if host is not None:
            try:
                self.page.overlay.remove(host)
                self.page.update()
            except Exception:
                pass
        self._shop_overlay = None

    def _shop_refresh(self):
        host = getattr(self, "_shop_overlay", None)
        if host is not None:
            host.content = self._shop_screen()
            try:
                self.page.update()
            except Exception:
                pass

    def _shop_switch(self, tab, e=None):
        self.shop_tab = tab
        self._shop_refresh()

    def _shop_obtain(self, pid, e=None):
        st = shop_mod.load_state()
        _st, res = shop_mod.obtain_pack(st, pid)
        if res.get("ok"):
            self.toast("Пак добавлен в панель стикеров" if not res.get("already")
                       else "Пак уже в коллекции")
        self._shop_refresh()

    def _shop_vote(self, pid, e=None):
        st = shop_mod.load_state()
        st, res = shop_mod.toggle_vote(st, pid)
        if not res.get("ok") and res.get("error") == "limit":
            self.toast(res.get("message", "Не более 5 наборов"))
        self._shop_refresh()

    def _shop_submit(self, e=None):
        st = shop_mod.load_state()
        st, res = shop_mod.submit_pack(
            st, getattr(self, "shop_title", ""), getattr(self, "shop_author", ""),
            getattr(self, "shop_desc", ""))
        if res.get("ok"):
            self.toast("Набор отправлен в Мастерскую")
            self.shop_title = self.shop_author = self.shop_desc = ""
        else:
            self.toast("Укажите название (≥2 символов)")
        self._shop_refresh()

    def _shop_screen(self):
        t = self._colors()
        tab = getattr(self, "shop_tab", "store")
        tabs = [("store", "Витрина"), ("vote", "Голосование"), ("author", "Автор")]
        seg = ft.Row([
            self._btn(lbl, lambda e, k=k: self._shop_switch(k),
                      tone="gold" if tab == k else "plain", height=32, text_size=10, radius=9)
            for k, lbl in tabs
        ], spacing=6, wrap=True)
        if tab == "vote":
            body = self._shop_vote_view()
        elif tab == "author":
            body = self._shop_author_view()
        else:
            body = self._shop_store_view()
        return ft.Column([
            ft.Row([
                ft.Text("🛍 Магазин", size=16, weight=ft.FontWeight.W_800,
                        color=t["bone"], expand=True),
                self._icon_btn(ft.Icons.CLOSE, self._close_shop, size=34, icon_size=17),
            ]),
            seg,
            ft.Container(content=ft.Column([body], scroll=ft.ScrollMode.AUTO),
                         expand=True),
        ], spacing=8)

    def _shop_store_view(self):
        t = self._colors()
        st = shop_mod.load_state()
        out = []
        for p in shop_mod.list_packs():
            owned = shop_mod.is_owned(st, p["id"])
            action = self._btn(
                "✓" if owned else ("Получить" if p.get("price", 0) == 0 else f"{p['price']}✦"),
                None if owned else (lambda e, pid=p["id"]: self._shop_obtain(pid)),
                tone="plain" if owned else "gold", height=32, text_size=10, radius=8)
            out.append(ft.Container(
                content=ft.Row([
                    ft.Container(ft.Text(p.get("glyph", "★"), size=22, color="#fff",
                                         weight=ft.FontWeight.W_800, text_align="center"),
                                 width=48, height=48, border_radius=13,
                                 alignment=ft.Alignment(0, 0), bgcolor=p.get("color", "#555")),
                    ft.Column([
                        ft.Text(p["title"], size=13, weight=ft.FontWeight.W_700,
                                color=t["bone"], max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(f"{p.get('author','')} · {p.get('stickers','')} стикеров · "
                                + ("бесплатно" if p.get("price", 0) == 0 else f"{p['price']} ✦"),
                                size=10, color=t["ash"], max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                    ], spacing=2, expand=True),
                    action,
                ], spacing=9, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=9, border_radius=12,
                bgcolor=hexrgba(t["panel2"], 0.55),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.16))))
        return ft.Column(out, spacing=7)

    def _shop_vote_view(self):
        t = self._colors()
        st = shop_mod.load_state()
        chosen = len(st.get("my_votes", []))
        out = [self._muted(f"Отмечено {chosen}/{shop_mod.MAX_VOTES}. Топ-5 попадают в продажу. "
                           "Голосуйте за 1–5 наборов.", size=10)]
        top = {p["id"] for p in shop_mod.top_proposals(st, 5)}
        for p in shop_mod.list_proposals(st):
            voted = p["id"] in st.get("my_votes", [])
            out.append(ft.Container(
                content=ft.Column([
                    ft.Row([
                        ft.Container(ft.Text(p.get("glyph", "★"), size=18, color="#fff",
                                             weight=ft.FontWeight.W_800, text_align="center"),
                                     width=38, height=38, border_radius=10,
                                     alignment=ft.Alignment(0, 0), bgcolor=p.get("color", "#555")),
                        ft.Column([
                            ft.Text(("🏆 " if p["id"] in top else "") + p["title"], size=12,
                                    weight=ft.FontWeight.W_700, color=t["bone"], max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS),
                            ft.Text(f"{p.get('author','')} · {p['votes']} голосов",
                                    size=9, color=t["ash"]),
                        ], spacing=1, expand=True),
                        self._btn("✓" if voted else "Голос",
                                  lambda e, pid=p["id"]: self._shop_vote(pid),
                                  tone="plain" if voted else "gold", height=30,
                                  text_size=10, radius=8),
                    ], spacing=8),
                    ft.ProgressBar(value=min(1.0, p["votes"] / 350.0),
                                   color=t["gold"], bgcolor=hexrgba(t["ash"], 0.25),
                                   height=5),
                ], spacing=5),
                padding=8, border_radius=10,
                bgcolor=hexrgba(t["panel2"], 0.45),
                border=ft.Border.all(1, hexrgba(t["gold"], 0.14))))
        return ft.Column(out, spacing=6)

    def _shop_author_view(self):
        t = self._colors()

        def setf(attr):
            def h(e):
                setattr(self, attr, str(e.control.value or ""))
            return h

        return ft.Column([
            self._muted("Загрузите свой набор (PNG с прозрачным фоном или ZIP). "
                         f"Монетизация: {shop_mod.AUTHOR_SHARE} после голосования и модерации.",
                         size=10, max_lines=4),
            self._input(value=getattr(self, "shop_title", ""), placeholder="Название пака",
                        on_change=setf("shop_title"), height=40, text_size=12),
            self._input(value=getattr(self, "shop_author", ""), placeholder="Ваш ник",
                        on_change=setf("shop_author"), height=40, text_size=12),
            self._input(value=getattr(self, "shop_desc", ""), placeholder="Описание / стиль",
                        on_change=setf("shop_desc"), height=40, text_size=12),
            self._btn("Отправить на модерацию / голосование", self._shop_submit,
                      tone="primary", height=42, text_size=12),
        ], spacing=8)

    def _profile_main(self, st, q):
        t = self._colors()
        out = []
        genres = self._genres()
        artists = self._artists()
        queue_len = len(q.get("items") or [])
        pr_data = store.load_profile()
        cur_em = store.get_profile_emblem(pr_data.get("emblem"))
        em_icon = (cur_em.get("icon") or "")
        cur_status = str(pr_data.get("status") or "В сети")
        cur_about = str(pr_data.get("about") or self.profile_bio or "")
        hero = self._card(ft.Column([
            self._section("Профиль",
                          trailing=self._btn("⚙ Настройки", lambda e: self.switch_tab("prefs"),
                                             tone="gold", height=32, text_size=11)),
            ft.Row([
                ft.Container(
                    content=ft.Text(self.profile_rune, size=32, color=t["gold"],
                                    text_align=ft.TextAlign.CENTER),
                    width=68, height=68,
                    alignment=ft.Alignment(0, 0),
                    border_radius=22,
                    border=ft.Border.all(1, hexrgba(t["gold"], 0.35)),
                    gradient=ft.RadialGradient(
                        center=ft.Alignment(0.35, 0.30), radius=0.90,
                        colors=[t["glow"], t["panel2"], t["ink"]],
                    ),
                ),
                ft.Column([
                    ft.Row([
                        *([ft.Text(em_icon, size=18, color=t["gold"], no_wrap=True)] if em_icon else []),
                        ft.Text(self._profile_display_name(), size=17,
                                weight=ft.FontWeight.W_700, color=t["bone"],
                                max_lines=1, expand=True,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        self._badge_row(),
                    ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Row([
                        ft.Text(f"● {cur_status}", size=11, color=t["gold"], max_lines=1),
                        self._btn(f"ID: {friends_mod.my_short_id()}", self._friend_copy_short_id,
                                  tone="gold", height=24, text_size=10, radius=7),
                    ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER, wrap=True),
                    self._muted(cur_about or "Добавь описание профиля (до 5000 символов)",
                                size=12, max_lines=4),
                ], spacing=4, expand=True),
            ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([
                self._metric("Жанры", str(len(genres))),
                self._metric("Исполнители", str(len(artists))),
                self._metric("В очереди", str(queue_len)),
            ], spacing=8),
        ], spacing=12), pad=16, gradient=True, border_color=hexrgba(t["gold"], 0.22))
        out.append(hero)

        # Имя и Фамилия (Этап 6/7): видны в карточке «Друзья» и в блоге
        out.append(self._card(ft.Column([
            self._section("Имя и Фамилия"),
            self._muted("Так тебя видят в карточке «Друзья» и в записях групп.",
                        size=11, max_lines=2),
            ft.Row([
                ft.Column([
                    ft.Text("Имя", size=11, color=t["bone"], max_lines=1),
                    self._input(value=self.first_name, placeholder="Имя",
                                on_change=self._on_first_name_change,
                                height=42, text_size=13),
                ], spacing=4, expand=True),
                ft.Column([
                    ft.Text("Фамилия", size=11, color=t["bone"], max_lines=1),
                    self._input(value=self.last_name, placeholder="Фамилия",
                                on_change=self._on_last_name_change,
                                height=42, text_size=13),
                ], spacing=4, expand=True),
            ], spacing=8),
            self._btn("Сохранить имя", self._on_save_name, tone="primary",
                      height=40, expand=True, text_size=12),
        ], spacing=9), pad=14))

        # Статус, значок профиля (бесплатные / Hollow Smile) и описание (до 5000 символов)
        def _set_st(val):
            p = store.load_profile()
            p["status"] = str(val or "В сети")[:80]
            store.save_profile(p)
            self.redraw()

        def _set_em(eid):
            p = store.load_profile()
            p["emblem"] = eid
            store.save_profile(p)
            self.toast("Значок профиля обновлён")
            self.redraw()

        def _save_bio():
            p = store.load_profile()
            txt = str(getattr(self, "_bio_draft", cur_about))[:store.ABOUT_MAX_LEN]
            p["about"] = txt
            store.save_profile(p)
            self.profile_bio = txt
            self.toast("Описание профиля сохранено")
            self.redraw()

        st_chips = [
            self._btn(f"{s['icon']} {s['label']}", lambda e, lbl=s["label"]: _set_st(lbl),
                      tone="gold" if cur_status == s["label"] else "muted",
                      height=32, text_size=11)
            for s in store.PROFILE_STATUSES
        ]
        em_chips = [
            self._btn(f"{em['icon']} {em['title']}" if em["icon"] else em["title"],
                      lambda e, k=eid: _set_em(k),
                      tone="gold" if (pr_data.get("emblem") or "none") == eid else "muted",
                      height=32, text_size=11)
            for eid, em in store.PROFILE_EMBLEMS.items()
        ]
        bio_val = str(getattr(self, "_bio_draft", cur_about))[:store.ABOUT_MAX_LEN]
        out.append(self._card(ft.Column([
            self._section("Статус, значок и описание"),
            self._muted("Статус в сети:", size=11),
            ft.Row(st_chips, spacing=6, scroll=ft.ScrollMode.AUTO),
            self._muted("Значок профиля (бесплатные и персонаж Hollow Smile):", size=11),
            ft.Row(em_chips, spacing=6, scroll=ft.ScrollMode.AUTO),
            self._muted(f"О себе ({len(bio_val)} / {store.ABOUT_MAX_LEN}):", size=11),
            ft.TextField(
                value=bio_val,
                multiline=True,
                min_lines=3,
                max_lines=6,
                max_length=store.ABOUT_MAX_LEN,
                hint_text="Расскажи о себе, музыке и интересах (до 5000 символов)…",
                on_change=lambda e: setattr(self, "_bio_draft", (e.control.value or "")[:store.ABOUT_MAX_LEN]),
            ),
            self._btn("Сохранить описание", lambda e: _save_bio(),
                      tone="primary", height=38, expand=True, text_size=12),
        ], spacing=8), pad=14))

        # Этап 13: тематические значки верификации
        badge_children = [
            self._card_head(ft.Icons.VERIFIED, "Значки верификации"),
            self._muted("YouTube, TikTok и статус музыканта — значки появятся справа от имени.",
                         size=11, max_lines=2),
            self._btn("Настроить значки", self._toggle_badges_editor, tone="gold",
                      height=36, text_size=11),
        ]
        if getattr(self, "badges_editor_open", False):
            badge_children.append(self._badges_editor_panel())
        out.append(self._card(ft.Column(badge_children, spacing=8), pad=14))

        # Агент-диагност: локальная проверка, без отправки приватных данных.
        out.append(self._card(ft.Column([
            self._section("Агент-диагност"),
            ft.Text("🛡 Агент-диагност", size=14, weight=ft.FontWeight.W_700,
                    color=t["bone"], max_lines=1),
            self._muted(
                "Поможет разобраться с ошибкой локально. Личные данные (имена, чаты, коды) "
                "маскируются и никуда не отправляются.", size=11, max_lines=3),
            self._btn("🛡 Сообщить Агенту", self._toggle_watchdog, tone="gold",
                      height=38, expand=True, text_size=12),
        ], spacing=8), pad=14))

        rune_picker = []
        for r in PROFILE_RUNES:
            active = r == self.profile_rune
            rune_picker.append(ft.Container(
                content=ft.Text(r, size=19, color=t["gold"] if active else t["bone"],
                                text_align=ft.TextAlign.CENTER),
                width=42, height=42,
                alignment=ft.Alignment(0, 0),
                border_radius=10,
                border=ft.Border.all(1, hexrgba(t["gold"], 0.60) if active else hexrgba(t["ash"], 0.18)),
                bgcolor=hexrgba(t["blood"], 0.28) if active else hexrgba(t["panel2"], 0.70),
                on_click=lambda e, rr=r: self._on_rune_change(rr),
            ))
        out.append(self._card(ft.Column([
            self._section("Оформление профиля"),
            ft.Text("Имя", size=11, color=t["bone"]),
            self._input(value=self.profile_name, placeholder="Как тебя назвать?",
                        on_change=self._on_profile_name_change, height=42, text_size=13),
            ft.Text("Описание", size=11, color=t["bone"]),
            self._input(value=self.profile_bio, placeholder="Коротко о твоём вкусе...",
                        on_change=self._on_profile_bio_change, height=42, text_size=13),
            ft.Text("Символ профиля", size=11, color=t["bone"]),
            self._flow(rune_picker, spacing=8),
        ], spacing=9), pad=14))

        theme_cards = []
        for key in ("gothic", "cathedral", "velvet", "emerald"):
            if key in themes.THEMES:
                theme_cards.append(self._theme_card(key))
        out.append(self._card(ft.Column([
            self._section("Пресеты стиля"),
            self._muted("Выбери пресет — стиль меняется во всём приложении.", size=12, max_lines=2),
        ] + theme_cards, spacing=9), pad=14))

        st_url = str(st.get("url") or "")
        now_title = st.get("title") if st.get("state") != "stopped" and st.get("title") else "Ничего не играет"
        now_artist = (st.get("artist") or "Открой «Поиск» и выбери трек") if st.get("state") != "stopped" else "Выбери трек во вкладке Поиск"
        now_children = [
            self._section("Сейчас"),
            ft.Text(now_title, size=14, weight=ft.FontWeight.W_600, color=t["bone"], max_lines=2),
            self._muted(now_artist, size=12, max_lines=2),
            self._muted(f"Источник: {source_name(st_url)}", size=11, max_lines=1),
            self._muted(f"Адрес: {source_domain(st_url)}", size=11, max_lines=1),
            self._muted(f"Ссылка: {st_url or '—'}", size=11, max_lines=3),
            ft.Row([
                self._btn("Открыть вкусы", lambda e: self.switch_tab("prefs"),
                          tone="gold", height=36, expand=True, text_size=11),
                self._btn("Копировать ссылку", self._on_copy_link,
                          tone="plain", height=36, expand=True, text_size=11),
            ], spacing=8),
        ]
        out.append(self._card(ft.Column(now_children, spacing=8), pad=14))

        fav_children = [
            self._section("Мои вкусы"),
            ft.Text(
                "Жанры: " + (", ".join(genres) if genres else "не выбраны"),
                size=12, color=t["bone"], max_lines=3),
            ft.Text(
                "Исполнители: " + (", ".join(artists) if artists else "не выбраны"),
                size=12, color=t["bone"], max_lines=3),
            self._muted(
                "Импорт из браузера: вставь ссылку на страницу с песнями во вкладке «Поиск» (например muzofond.fm/collections/...) и выбери трек в списке.",
                size=11, max_lines=4),
        ]
        out.append(self._card(ft.Column(fav_children, spacing=8), pad=14))

        # Офлайн-кэш (сохранено из мобильной версии)
        files = []
        try:
            cdir = paths.cache_dir()
            for n in os.listdir(cdir):
                p = os.path.join(cdir, n)
                if os.path.isfile(p) and not n.endswith(".part"):
                    files.append(p)
        except Exception:
            files = []
        try:
            size_mb = sum(os.path.getsize(p) for p in files) / 1048576.0
        except Exception:
            size_mb = 0.0
        out.append(self._card(ft.Column([
            self._section("Офлайн-кэш"),
            ft.Text(f"{len(files)} файлов · {size_mb:.1f} МБ", size=13, color=t["gold"]),
            self._muted("Треки сохраняются в offline_cache/ и играют без интернета.", size=11),
            self._btn("Очистить кэш", self._on_clear_cache, tone="danger",
                      height=36, expand=True, text_size=11),
        ], spacing=8), pad=14))
        out.append(self._muted("Nocturne 2.15 · общее ядро core/ с ПК", size=11))
        return out

    def _theme_card(self, key):
        t = self._colors()
        pal = themes.THEMES.get(key) or themes.THEMES["cathedral"]
        name, mark, desc = THEME_META.get(key, (pal.get("name", key), "✦", pal.get("desc", "")))
        active = key == self._theme_id
        badge = ft.Container(
            content=ft.Text("выбрано", size=9, color=t["gold"], no_wrap=True),
            padding=ft.Padding.symmetric(horizontal=7, vertical=3),
            border_radius=10,
            bgcolor=hexrgba(t["gold"], 0.14),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.25)),
        ) if active else ft.Container(width=0)
        swatches = []
        for col in (pal["ink"], pal["blood"], pal["gold"], pal["bone"]):
            swatches.append(ft.Container(
                width=18, height=10, border_radius=4, bgcolor=col,
                border=ft.Border.all(1, hexrgba(pal["gold"], 0.20)),
            ))
        preview = ft.Container(
            content=ft.Text(mark, size=22, color=pal["gold"], text_align=ft.TextAlign.CENTER),
            width=54, height=54,
            alignment=ft.Alignment(0, 0),
            border_radius=12,
            border=ft.Border.all(1, hexrgba(pal["gold"], 0.50)),
            gradient=ft.LinearGradient(
                begin=ft.Alignment(-1, -1), end=ft.Alignment(1, 1),
                colors=[pal["blood"], pal["panel"], pal["ink"]],
            ),
        )
        return ft.Container(
            content=ft.Row([
                preview,
                ft.Column([
                    ft.Row([
                        ft.Text(name, size=13, weight=ft.FontWeight.W_600,
                                color=t["gold"] if active else t["bone"], max_lines=1),
                        badge,
                    ], spacing=7, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    self._muted(desc, size=11, max_lines=2),
                    ft.Row(swatches, spacing=6),
                ], spacing=3, expand=True),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(10, 10, 10, 10),
            border_radius=14,
            border=ft.Border.all(1, hexrgba(t["gold"], 0.65) if active else hexrgba(t["ash"], 0.14)),
            bgcolor=hexrgba(t["blood"], 0.18) if active else hexrgba(t["panel2"], 0.55),
            on_click=lambda e, k=key: self._set_theme(k),
        )

    def _profile_playlists(self, st):
        t = self._colors()
        out = []
        out.append(self._card(ft.Column([
            self._section("Мои плейлисты"),
            self._muted(
                "Добавляй треки кнопкой «+» в поиске или истории. Плейлисты сохраняются и играются офлайн, если трек в кэше.",
                size=12, max_lines=3),
            ft.Row([
                self._input(
                    value=self.new_playlist_name,
                    placeholder="Название нового плейлиста",
                    on_change=self._on_new_playlist_change,
                    height=44, expand=True, text_size=13,
                ),
                self._btn("Создать", self._on_create_playlist, tone="primary",
                          width=90, height=44, text_size=12),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ], spacing=9), pad=14))

        pls = store.load_playlists()
        if not pls:
            out.append(self._empty("☾", "Плейлистов пока нет",
                                   "Введи название выше и нажми «Создать»."))
            return out

        active = self._active_playlist(pls)
        active_id = str(active.get("id") or "") if active else ""
        if active and self.selected_playlist != active_id:
            self.selected_playlist = active_id
            self._persist_ui_state(selectedPlaylist=active_id)
        out.append(self._section("Выбрать плейлист"))
        chips = []
        for p in pls:
            pid = str(p.get("id") or "")
            on = pid == active_id
            chips.append(ft.Container(
                content=ft.Text(f"{p.get('name') or 'Плейлист'} · {len(p.get('items') or [])}",
                                size=11, color=t["gold"] if on else t["bone"],
                                no_wrap=True, max_lines=1),
                padding=ft.Padding.symmetric(horizontal=11, vertical=8),
                border_radius=12,
                border=ft.Border.all(1, hexrgba(t["gold"], 0.55) if on else hexrgba(t["ash"], 0.20)),
                bgcolor=hexrgba(t["blood"], 0.28) if on else hexrgba(t["panel2"], 0.80),
                on_click=lambda e, key=pid: self._select_playlist(key),
            ))
        out.append(self._flow(chips))

        if active:
            items = list(active.get("items") or [])
            pid = active_id
            name = active.get("name") or "Плейлист"
            hero = self._card(ft.Column([
                ft.Row([
                    ft.Text("♱", size=20, color=t["gold"]),
                    ft.Text(name, size=15, weight=ft.FontWeight.W_700, color=t["bone"],
                            max_lines=1, expand=True),
                    ft.Text(f"{len(items)} трек.", size=11, color=t["ash"], no_wrap=True),
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([
                    self._btn("▶ Играть всё", lambda e, p=pid, its=items: self._on_play_playlist(p, its),
                              tone="primary", height=38, expand=True, text_size=12),
                    self._btn("✎", lambda e, p=pid: self._on_rename_playlist(p),
                              tone="plain", width=42, height=38, text_size=14, radius=10),
                    self._btn("✕", lambda e, p=pid: self._on_delete_playlist(p),
                              tone="danger", width=42, height=38, text_size=13, radius=10),
                ], spacing=8),
                self._input(
                    value=self.new_playlist_name,
                    placeholder="Новое название для переименования",
                    on_change=self._on_new_playlist_change,
                    height=40, text_size=13,
                ),
            ], spacing=10), pad=14, gradient=True, border_color=hexrgba(t["gold"], 0.24))
            out.append(hero)

            if not items:
                out.append(self._card(self._muted(
                    "В плейлисте пока пусто. Добавь треки кнопкой «+» во вкладке «Поиск».", size=12), pad=14))
            else:
                out.append(self._section("Треки плейлиста"))
                for i, item in enumerate(items):
                    out.append(self._track_row(
                        item, items, i, st, mode="playlist",
                        on_delete=lambda e, p=pid, ii=i: self._on_remove_playlist_track(p, ii),
                    ))
        return out

    def _profile_analysis(self):
        t = self._colors()
        an = store.analysis()
        out = [self._card(ft.Column([
            self._section("Анализ прослушивания"),
            self._muted("Статистика считается по истории треков, которые ты включал.", size=12, max_lines=2),
            ft.Row([
                self._metric("Треков", str(int(an.get("total") or 0))),
                self._metric("Минут", str(int(an.get("totalSeconds") or 0) // 60)),
                self._metric("Артистов", str(int(an.get("uniqueArtists") or 0))),
            ], spacing=8),
            ft.Row([
                self._metric("За сегодня", str(int(an.get("today") or 0)), value_size=15),
                self._metric("За неделю", str(int(an.get("week") or 0)), value_size=15),
                self._metric("Офлайн", str(int(an.get("cached") or 0)), value_size=15),
            ], spacing=8),
        ], spacing=12), pad=16, gradient=True, border_color=hexrgba(t["gold"], 0.22))]

        top_artists = list(an.get("topArtists") or [])
        artist_children = [self._section("Любимые артисты")]
        if not top_artists:
            artist_children.append(self._muted(
                "Прослушай несколько треков — здесь появится статистика по артистам.", size=12))
        else:
            max_count = max([float(a.get("count") or 0) for a in top_artists] + [1.0])
            for a in top_artists:
                count = int(a.get("count") or 0)
                secs = int(a.get("seconds") or 0)
                artist_children.append(ft.Column([
                    ft.Row([
                        ft.Text(str(a.get("name") or "Неизвестный"), size=12,
                                color=t["bone"], max_lines=1, expand=True),
                        ft.Text(f"{count} трек. · {secs // 60} мин", size=10,
                                color=t["ash"], no_wrap=True),
                    ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.ProgressBar(
                        value=max(0.0, min(1.0, count / max_count)),
                        color=t["gold"], bgcolor=hexrgba(t["ash"], 0.16),
                        bar_height=5, border_radius=3,
                    ),
                ], spacing=4))
        out.append(self._card(ft.Column(artist_children, spacing=9), pad=14))

        top_sources = list(an.get("topSources") or [])
        if top_sources:
            src_children = [self._section("Источники")]
            for s0 in top_sources:
                src_children.append(ft.Row([
                    ft.Text(str(s0.get("name") or "другое"), size=12,
                            color=t["ash"], max_lines=1, expand=True),
                    ft.Text(str(int(s0.get("count") or 0)), size=12,
                            color=t["gold"], no_wrap=True),
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            out.append(self._card(ft.Column(src_children, spacing=8), pad=14))

        out.append(self._card(ft.Column([
            self._section("Умные подборки"),
            self._muted(
                "На основе истории и твоих вкусов Nocturne соберёт плейлисты: микс по артистам и то, что ты ещё не слушал.",
                size=12, max_lines=3),
            ft.Row([
                self._btn("Микс по артистам", self._on_smart_mix, tone="primary",
                          height=42, expand=True, text_size=11),
                self._btn("Вам может понравиться", self._on_smart_suggest, tone="primary",
                          height=42, expand=True, text_size=11),
            ], spacing=8),
            self._btn("Обновить статистику", self._on_refresh_analysis, tone="plain",
                      height=34, expand=True, text_size=11),
        ], spacing=9), pad=14, border_color=hexrgba(t["gold"], 0.16)))
        return out

    def _my_library(self):
        seen = set()
        out = []
        for p in store.load_playlists():
            if str(p.get("id") or "") in ("smart_mix", "smart_suggest"):
                continue
            for item in p.get("items") or []:
                if not isinstance(item, dict) or not item.get("url"):
                    continue
                key = str(item.get("id") or "") or (
                    str(item.get("title") or "") + "|" + str(item.get("artist") or "")
                )
                if key in seen:
                    continue
                seen.add(key)
                out.append(item)
        return out

    def _profile_music(self, st):
        t = self._colors()
        library = self._my_library()
        out = [self._card(ft.Column([
            self._section("Моя музыка"),
            self._muted(
                "Только треки, которые ты сам добавил в плейлисты. Просто прослушанное и авто-подборки здесь не попадают.",
                size=12, max_lines=3),
            ft.Row([
                self._btn("Играть всё", lambda e: self._on_play_library(library),
                          tone="primary", height=36, expand=True, text_size=11),
                self._btn("Обновить", self._on_refresh_analysis, tone="plain",
                          height=36, expand=True, text_size=11),
            ], spacing=8),
            ft.Text(f"{len(library)} трек.", size=11, color=t["gold"], max_lines=1),
        ], spacing=9), pad=14, gradient=True, border_color=hexrgba(t["gold"], 0.20))]

        if not library:
            out.append(self._empty("♫", "Здесь пока пусто",
                                   "Добавь треки в любой плейлист через «+» — они появятся в «Моей музыке»."))
        else:
            for i, item in enumerate(library):
                out.append(self._track_row(item, library, i, st, mode="library"))
        return out

    # --- Этап 6/7/11: файловый пикер (Android-safe) и формы групп/музыки ---

    # Раньше ожидание результата pick_files обрывалось на 10-й секунде, пока
    # пользователь выбирает фото в системной галерее Android. Для императивного
    # вызова даём широкий лимит; основной путь на устройстве — клиентское
    # действие ft.PickFiles + on_result (результат приходит событием и не
    # зависит от времени жизни invoke-вызова).
    FILE_PICK_TIMEOUT_SEC = 300

    # with_data=True для картинок: на Android путь иногда приходит как
    # content:// и не читается через open(); байты позволяют сохранить фото
    # в NOCTURNE_HOME/picked. Аудио большие — для них достаточно пути из кэша.
    PICK_CHANNELS = {
        # Галерея истории: фото и видео (Задача 4). Тип определяем по файлу.
        "story_image": {"file_type": ft.FilePickerFileType.MEDIA,
                        "multiple": False, "with_data": True},
        "feed_image": {"file_type": ft.FilePickerFileType.IMAGE,
                       "multiple": False, "with_data": True},
        "post_image": {"file_type": ft.FilePickerFileType.IMAGE,
                       "multiple": False, "with_data": True},
        "qr_image": {"file_type": ft.FilePickerFileType.IMAGE,
                     "multiple": False, "with_data": True},
        "music": {"file_type": ft.FilePickerFileType.AUDIO,
                  "multiple": True, "with_data": False},
    }

    def _page_service_lists(self):
        """Все списки сервисов страницы: публичный page.services и внутренний
        реестр ServiceRegistry (туда сервисы Flet 1.2 могут авто-регистрироваться)."""
        lists = []
        try:
            public = getattr(self.page, "services", None)
            if isinstance(public, list):
                lists.append(public)
        except Exception:
            pass
        try:
            registry = getattr(self.page, "_services", None)
            inner = getattr(registry, "_services", None)
            if isinstance(inner, list):
                lists.append(inner)
            elif isinstance(registry, list):
                lists.append(registry)
        except Exception:
            pass
        return lists

    def _attach_page_service(self, svc):
        """Идемпотентно прикрепляет сервис Flet 1.x (FilePicker/Clipboard/Audio).

        Сервисы нельзя класть в page.overlay/controls — иначе Android-клиент
        показывает «Unknown control». Официальный путь — page.services;
        не дублируем один экземпляр, если он уже попал во внутренний реестр.
        """
        for lst in self._page_service_lists():
            if any(s is svc for s in lst):
                return svc
        try:
            if isinstance(self.page.services, list):
                self.page.services.append(svc)
                return svc
        except Exception:
            pass
        try:
            self.page.register_service(svc)
        except Exception:
            pass
        return svc

    def _clipboard_service(self):
        """Ленивый Clipboard-сервис, прикреплённый к странице (а не «сирота»)."""
        clip = getattr(self, "_clipboard", None)
        if clip is None:
            clip = ft.Clipboard()
            self._clipboard = clip
        return self._attach_page_service(clip)

    def _init_file_pickers(self):
        """Создаёт по FilePicker-сервису на канал до первой отрисовки."""
        self._file_pickers = {}
        for channel in self.PICK_CHANNELS:
            picker = ft.FilePicker(
                on_result=lambda e, ch=channel: self._on_pick_result(ch, e))
            self._file_pickers[channel] = picker
            self._attach_page_service(picker)

    def _file_picker_for(self, channel):
        """FilePicker-сервис канала (с ленивой инициализацией для тестов)."""
        channel = channel if channel in self.PICK_CHANNELS else "story_image"
        pickers = getattr(self, "_file_pickers", None)
        if not isinstance(pickers, dict):
            pickers = self._file_pickers = {}
        picker = pickers.get(channel)
        if picker is None:
            picker = ft.FilePicker(
                on_result=lambda e, ch=channel: self._on_pick_result(ch, e))
            pickers[channel] = picker
            self._attach_page_service(picker)
        return picker

    def _get_file_picker(self, channel="story_image"):
        """Обратная совместимость: вернуть FilePicker канала (НЕ overlay)."""
        return self._file_picker_for(channel)

    def _pick_action(self, channel):
        """Клиентское действие для кнопки: открывает нативный пикер внутри жеста."""
        cfg = self.PICK_CHANNELS.get(channel) or self.PICK_CHANNELS["story_image"]
        picker = self._file_picker_for(channel)
        return ft.PickFiles(
            picker,
            allow_multiple=bool(cfg["multiple"]),
            file_type=cfg["file_type"],
            with_data=bool(cfg.get("with_data", False)),
        )

    def _on_pick_result(self, channel, e):
        files = list(getattr(e, "files", None) or [])
        self._handle_picked_files(channel, files)

    def _materialize_picked_file(self, f):
        """Путь к выбранному файлу; на Android path может быть пуст (content://),
        поэтому при наличии bytes сохраняем их в NOCTURNE_HOME/picked."""
        path = getattr(f, "path", None)
        if path and os.path.isfile(path):
            return path
        data = getattr(f, "bytes", None)
        if data:
            try:
                picked_dir = os.path.join(paths.home_dir(), "picked")
                os.makedirs(picked_dir, exist_ok=True)
                raw_name = str(getattr(f, "name", "") or "picked.bin")
                name = os.path.basename(raw_name).replace("\x00", "") or "picked.bin"
                fp = os.path.join(picked_dir, f"{int(time.time() * 1000)}_{name}")
                with open(fp, "wb") as fh:
                    fh.write(bytes(data))
                return fp
            except Exception:
                return path or None
        return path or None

    def _handle_picked_files(self, channel, files):
        paths_ = []
        for f in (files or []):
            p = self._materialize_picked_file(f)
            if p:
                paths_.append(p)
        if channel == "music":
            if not paths_:
                return
            try:
                added = profile_cards.add_music_files(paths_)
            except Exception as exc:
                self.toast("Не удалось добавить: " + str(exc)[:80])
                return
            self.music_add_open = False
            self.toast(f"Добавлено треков: {len(added)}")
            self.request_redraw(force=True)
            return
        if not paths_:
            return
        img = str(paths_[0])
        if channel == "story_image":
            self.story_image = img
            is_video = feed.is_video_path(img)
            self.story_media_type = "video" if is_video else "image"
            self.toast("Видео истории выбрано" if is_video else "Фото истории выбрано")
            self._safe_redraw()
        elif channel == "feed_image":
            self.feed_image = img
            self.toast("Картинка для поста выбрана")
            self._safe_redraw()
        elif channel == "post_image":
            self._post_image = img
            self.toast("Картинка прикреплена")
            self.request_redraw(force=True)
        elif channel == "qr_image":
            code = self._decode_qr_from_file(img)
            self.friends_hub_open = True
            if not code:
                self.friend_searching = False
                self.friend_lookup_status = "QR-код на выбранном фото не найден"
                self.friend_lookup_result = {
                    "found": False,
                    "message": "На изображении не найден QR-код",
                    "detail": "Выберите чёткое фото QR целиком или введите код NCT-XXXX-XXXX вручную.",
                }
                self._refresh_friend_search_ui()
                self.toast("QR-код на изображении не найден")
                self.request_redraw(force=True)
                return
            self.friend_code_draft = code
            if self._friend_code_input is not None:
                try:
                    self._friend_code_input.value = code
                except Exception:
                    pass
            self.toast("QR-код распознан!")
            self._friend_send_request()
            self.request_redraw(force=True)

    async def _pick_with_timeout(self, channel, **overrides):
        """Императивный вызов с широким лимитом (десктоп/программный сценарий).

        На Android основной путь — действие PickFiles + on_result; этот метод
        остаётся для программного/десктопного вызова и не имеет 10-секундного
        ограничения: пользователь может спокойно выбирать файл до 300 c.
        """
        cfg = self.PICK_CHANNELS[channel]
        kwargs = {
            "allow_multiple": bool(cfg["multiple"]),
            "file_type": cfg["file_type"],
            "with_data": bool(cfg.get("with_data", False)),
        }
        kwargs.update(overrides)
        picker = self._file_picker_for(channel)
        return await asyncio.wait_for(
            picker.pick_files(**kwargs), timeout=self.FILE_PICK_TIMEOUT_SEC)

    async def _pick_music_files(self, e=None):
        try:
            files = await self._pick_with_timeout("music")
        except Exception as exc:
            self.toast("Выбор файлов недоступен: " + str(exc)[:80])
            return
        self._handle_picked_files("music", files)

    async def _pick_post_image(self, e=None):
        try:
            files = await self._pick_with_timeout("post_image")
        except Exception as exc:
            self.toast("Выбор картинки недоступен: " + str(exc)[:80])
            return
        self._handle_picked_files("post_image", files)

    async def _pick_story_image(self, e=None):
        try:
            files = await self._pick_with_timeout("story_image")
        except Exception as exc:
            self.toast("Выбор картинки недоступен: " + str(exc)[:80])
            return
        self._handle_picked_files("story_image", files)

    async def _pick_feed_image(self, e=None):
        try:
            files = await self._pick_with_timeout("feed_image")
        except Exception as exc:
            self.toast("Выбор картинки недоступен: " + str(exc)[:80])
            return
        self._handle_picked_files("feed_image", files)

    # --- автопрокрутка к только что открывшейся форме ----------------------

    def _scroll_to_form(self, scroll_key):
        """Просит тело вкладки прокрутиться к контролу с ключом scroll_key."""
        try:
            self.page.run_task(self._scroll_to_key, scroll_key)
        except Exception:
            pass

    async def _scroll_to_key(self, scroll_key):
        try:
            await asyncio.sleep(0.08)  # дождаться раскладки после redraw()
            await self.body.scroll_to(scroll_key=scroll_key, duration=280)
        except Exception:
            try:
                await self.body.scroll_to(offset=-1, duration=220)
            except Exception:
                pass

    def _open_music_add_form(self, e=None):
        """Открывает форму добавления аудио и прокручивает к ней (левая колонка
        на планшете / лента профиля на телефоне)."""
        self.music_add_open = True
        try:
            # На планшете карточка «Моя музыка» живёт в правой колонке, а её
            # полный раздел и форма — в левой: переключаем раздел.
            if getattr(self, "layout_mode", "mobile") == "tablet":
                self.profile_section = "music"
        except Exception:
            pass
        self.redraw()
        self._scroll_to_form("nocturne_music_add_form")

    def _close_music_add_form(self, e=None):
        self.music_add_open = False
        self.redraw()

    def _music_add_form(self):
        """Форма добавления аудиофайлов в «Мою музыку» (Этап 11)."""
        t = self._colors()
        return self._card(ft.Column([
            self._section("Добавить музыку"),
            self._muted(
                "Выбери один или несколько аудиофайлов с устройства "
                "(MP3, M4A, OGG, FLAC, WAV). Треки копируются в коллекцию "
                "Nocturne и появляются в «Моей музыке».", size=11),
            self._btn("Выбрать аудиофайлы", None,
                      action=self._pick_action("music"),
                      tone="primary", height=40, bold=True, text_size=12),
            self._btn("Отмена", self._close_music_add_form,
                      tone="plain", height=36, text_size=12),
        ], spacing=9), pad=13,
            border_color=hexrgba(t["gold"], 0.34),
            key=ft.ScrollKey("nocturne_music_add_form"))

    def _toggle_group_form(self, e=None):
        opening = not self.group_form_open
        self.group_form_open = opening
        if not opening:
            self.group_name_draft = ""
            self.group_desc_draft = ""
        self.redraw()
        if opening:
            # Форма создания группы рендерится в левой/основной колонке —
            # прокручиваем к ней, чтобы она сразу была видна на планшете.
            self._scroll_to_form("nocturne_group_form")

    def _on_group_name_change(self, e):
        self.group_name_draft = str(getattr(e.control, "value", "") or "")

    def _on_group_desc_change(self, e):
        self.group_desc_draft = str(getattr(e.control, "value", "") or "")

    def _on_group_create(self, e):
        name = (self.group_name_draft or "").strip()
        if not name:
            self.toast("Введи название группы")
            return
        try:
            gid = profile_cards.create_group(name, self.group_desc_draft)
        except Exception as exc:
            self.toast("Ошибка создания: " + str(exc)[:80])
            return
        self.group_form_open = False
        self.group_name_draft = ""
        self.group_desc_draft = ""
        self.group_view = str(gid)
        self.toast("Группа создана")
        self.redraw()

    def _open_group_view(self, gid):
        self.group_view = str(gid)
        self.group_form_open = False
        self.post_draft = ""
        self._post_image = None
        self._post_track = None
        self._editing_post = None
        self.track_picker_open = False
        self.redraw()

    def _close_group_view(self, e=None):
        self.group_view = None
        self.post_draft = ""
        self._post_image = None
        self._post_track = None
        self._editing_post = None
        self.track_picker_open = False
        self.redraw()

    def _group_form(self):
        """Форма создания локальной группы (Этап 6/7)."""
        t = self._colors()
        return self._card(ft.Column([
            self._section("Новая группа"),
            self._input(value=self.group_name_draft, placeholder="Название группы",
                        on_change=self._on_group_name_change,
                        height=42, text_size=13),
            self._input(value=self.group_desc_draft,
                        placeholder="Описание (необязательно)",
                        on_change=self._on_group_desc_change,
                        height=42, text_size=13),
            ft.Row([
                self._btn("Создать", self._on_group_create, tone="primary",
                          height=40, expand=True, text_size=12),
                self._btn("Отмена", self._toggle_group_form, tone="plain",
                          height=40, width=92, text_size=12),
            ], spacing=8),
        ], spacing=9), pad=13, border_color=hexrgba(t["gold"], 0.34),
            key=ft.ScrollKey("nocturne_group_form"))

    def _group_view_ui(self):
        """Блог группы: композер записи и список постов (Этап 6/7)."""
        t = self._colors()
        g = profile_cards.group(self.group_view)
        if not g:
            self.group_view = None
            return ft.Container(height=0)
        gid = str(g.get("id") or "")
        desc = str(g.get("desc") or "").strip() or "личный блог"
        children = [
            ft.Row([
                self._btn("←", self._close_group_view, tone="plain",
                          width=46, height=36, text_size=15),
                ft.Column([
                    ft.Text(str(g.get("name") or "Группа"), size=15,
                            weight=ft.FontWeight.W_700, color=t["bone"],
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    self._muted(desc, size=11, max_lines=2),
                ], spacing=2, expand=True),
                ft.Icon(ft.Icons.GROUP, size=18, color=t["gold"]),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self._section("Новая запись"),
            self._input(value=self.post_draft,
                        placeholder="Текст записи в блоге…",
                        on_change=self._on_post_text_change,
                        height=44, text_size=13),
        ]
        chips = []
        if self._post_image:
            chips.append(self._attach_chip("🖼 картинка",
                                          self._drop_post_image, t))
        if self._post_track:
            chips.append(self._attach_chip(
                "♫ " + str(self._post_track.get("title") or "трек"),
                self._drop_post_track, t))
        if chips:
            children.append(ft.Row(chips, spacing=6,
                                  vertical_alignment=ft.CrossAxisAlignment.CENTER))
        children.append(ft.Row([
            self._btn("🖼", action=self._pick_action("post_image"), tone="plain",
                      width=46, height=38, text_size=13),
            self._btn("♫ трек", self._toggle_track_picker, tone="gold",
                      width=94, height=38, text_size=11),
            self._btn("Опубликовать" if not self._editing_post else "Сохранить",
                      self._on_publish_post, tone="primary",
                      expand=True, height=38, text_size=12),
        ], spacing=8))
        if self.track_picker_open:
            children.append(self._track_picker(t))
        children.append(self._section("Записи"))

        posts = profile_cards.group_posts(gid)
        if not posts:
            children.append(self._muted(
                "Записей пока нет — опубликуй первую запись выше.",
                size=12, max_lines=2))
        for p in posts:
            children.append(self._post_card(gid, p, t))
        return self._card(ft.Column(children, spacing=10), pad=14,
                          border_color=hexrgba(t["gold"], 0.32))

    def _attach_chip(self, text, on_drop, t):
        return ft.Container(
            content=ft.Row([
                ft.Text(str(text)[:40], size=10, color=t["gold"], max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                ft.Icon(ft.Icons.CLOSE, size=12, color=t["ash"]),
            ], spacing=4, tight=True),
            padding=ft.Padding(8, 5, 8, 5),
            border_radius=10,
            bgcolor=hexrgba(t["gold"], 0.10),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.30)),
            on_click=on_drop,
        )

    def _drop_post_image(self, e):
        self._post_image = None
        self.redraw()

    def _drop_post_track(self, e):
        self._post_track = None
        self.redraw()

    def _toggle_track_picker(self, e):
        self.track_picker_open = not self.track_picker_open
        self.redraw()

    def _track_picker(self, t):
        tracks = profile_cards.music_tracks()
        if not tracks:
            return self._muted("В «Моей музыке» пусто — сначала добавь аудио.",
                               size=11, max_lines=2)
        rows = []
        for tr in tracks[:12]:
            title = str(tr.get("title") or "Без названия")
            artist = str(tr.get("artist") or "")
            rows.append(ft.TextButton(
                content=ft.Row([
                    ft.Icon(ft.Icons.MUSIC_NOTE, size=14, color=t["gold"]),
                    ft.Text(title, size=12, color=t["bone"], max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                    ft.Text(artist, size=10, color=t["ash"], max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS),
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                on_click=lambda e, item=tr: self._attach_post_track(item),
            ))
        return ft.Container(
            content=ft.Column(rows, spacing=2, scroll=ft.ScrollMode.AUTO),
            padding=ft.Padding(8, 6, 8, 6),
            border_radius=10,
            bgcolor=hexrgba(t["panel2"], 0.70),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.20)),
            height=190,
        )

    def _attach_post_track(self, item):
        self._post_track = dict(item)
        self.track_picker_open = False
        self.redraw()

    def _on_post_text_change(self, e):
        self.post_draft = str(getattr(e.control, "value", "") or "")

    def _on_publish_post(self, e):
        gid = str(self.group_view or "")
        if not gid:
            return
        text = (self.post_draft or "").strip()
        if not text and not self._post_image and not self._post_track:
            self.toast("Пустая запись — добавь текст, картинку или трек")
            return
        try:
            if self._editing_post:
                profile_cards.delete_post(gid, self._editing_post)
            post = profile_cards.publish_post(
                gid, text, image=self._post_image, track=self._post_track,
                author=profile_cards.display_name())
        except Exception as exc:
            self.toast("Ошибка публикации: " + str(exc)[:80])
            return
        if not post:
            self.toast("Не удалось опубликовать запись")
            return
        self.post_draft = ""
        self._post_image = None
        self._post_track = None
        self._editing_post = None
        self.toast("Запись опубликована")
        self.request_redraw(force=True)

    def _edit_post(self, gid, post):
        """✎: запись переносится в композер для правки (Этап 7)."""
        self.post_draft = str(post.get("text") or "")
        self._post_image = str(post.get("image") or "") or None
        tr = post.get("track")
        self._post_track = dict(tr) if isinstance(tr, dict) else None
        self._editing_post = str(post.get("id") or "")
        self.track_picker_open = False
        self.redraw()

    def _delete_post(self, gid, pid):
        try:
            ok = profile_cards.delete_post(gid, pid)
        except Exception as exc:
            self.toast("Ошибка удаления: " + str(exc)[:80])
            return
        if not ok:
            self.toast("Запись не найдена")
            return
        if self._editing_post == str(pid):
            self._editing_post = None
        self.toast("Запись удалена")
        self.request_redraw(force=True)

    def _post_card(self, gid, post, t):
        """Запись блога: автор, дата, текст, картинка, трек, ✎/✕."""
        text = str(post.get("text") or "").strip()
        image = str(post.get("image") or "").strip()
        track = post.get("track")
        children = [
            ft.Row([
                ft.Text(str(post.get("author") or profile_cards.display_name()),
                        size=12, weight=ft.FontWeight.W_600, color=t["bone"],
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        expand=True),
                ft.Text(profile_cards.fmt_date(post.get("ts")), size=10,
                        color=t["ash"], no_wrap=True),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ]
        if text:
            children.append(ft.Text(text, size=12.5, color=t["bone"],
                                   max_lines=10))
        if image:
            children.append(ft.Image(src=image, height=150,
                                     fit=ft.BoxFit.COVER, expand=True))
        if isinstance(track, dict):
            children.append(ft.Row([
                ft.Icon(ft.Icons.MUSIC_NOTE, size=14, color=t["gold"]),
                ft.Text(str(track.get("title") or "Трек"), size=12,
                        color=t["bone"], max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                ft.IconButton(ft.Icons.PLAY_ARROW, icon_size=17,
                              icon_color=t["gold"], tooltip="Слушать",
                              on_click=lambda e, tr=track:
                                  self._start_play([tr], 0, go_player=False)),
            ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))
        children.append(ft.Row([
            ft.Container(expand=True),
            self._btn("✎", lambda e, g=gid, p=post: self._edit_post(g, p),
                      tone="plain", width=44, height=32, text_size=13),
            self._btn("✕", lambda e, g=gid, p=post: self._delete_post(
                g, str(p.get("id") or "")),
                tone="danger", width=44, height=32, text_size=13),
        ], spacing=6))
        return self._card(ft.Column(children, spacing=8), pad=12,
                          border_color=hexrgba(t["gold"], 0.16))

    # --- вкладка Синхронизация ---

    # --- Этап 10: вкладка «Сервисы» (ВК / Telegram / YouTube, компактно) ---

    def _service_card_flet(self, svc):
        t = self._colors()
        glyph = ft.Container(
            content=ft.Text(svc["glyph"], size=17, weight=ft.FontWeight.W_800,
                            color="#FFFFFF", text_align=ft.TextAlign.CENTER),
            width=46, height=46, border_radius=14,
            alignment=ft.Alignment(0, 0),
            bgcolor=svc.get("color") or t["blood"],
        )
        texts = ft.Column([
            ft.Text(svc["name"], size=13, weight=ft.FontWeight.W_700,
                    color=t["bone"], max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS),
            ft.Text(svc["desc"], size=10, color=t["ash"], max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS),
        ], spacing=2, tight=True, expand=True)
        return ft.Container(
            url=svc["url"],
            ink=True,
            content=ft.Row([
                glyph, texts,
                ft.Icon(ft.Icons.OPEN_IN_NEW, size=17, color=t["gold"]),
            ], spacing=11, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(12, 11, 12, 11),
            border_radius=15,
            bgcolor=hexrgba(t["panel"], 0.92),
            border=ft.Border.all(1, hexrgba(t["gold"], 0.20)),
        )

    def _tab_services(self):
        t = self._colors()
        m = getattr(self, "_phone_metrics", None) or layout_mod.phone_metrics(390)
        out = [
            self._section("Сервисы круга"),
            self._muted(
                "ВКонтакте, Telegram и YouTube в компактном мобильном формате: "
                "карточки открывают мобильные веб-версии или приложения — без "
                "тяжёлого встроенного браузера и горизонтального скролла.",
                size=11, max_lines=3),
        ]
        cards = [self._service_card_flet(s) for s in MOBILE_SERVICES]
        if m.get("columns", 1) >= 2:
            out.append(ft.Row([
                ft.Column(cards[0::2], spacing=10, expand=True,
                          alignment=ft.MainAxisAlignment.START),
                ft.Column(cards[1::2], spacing=10, expand=True,
                          alignment=ft.MainAxisAlignment.START),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.START))
        else:
            out.append(ft.Column(cards, spacing=10))
        out.append(self._card(ft.Column([
            self._card_head(ft.Icons.PHONE_ANDROID, "Совет для Android"),
            self._muted(
                "Если установлены приложения VK, Telegram или YouTube, система "
                "предложит открыть ссылку в них. Музыку из ссылок можно добавить "
                "во вкладке «Поиск» через «Вставить ссылку».", size=11, max_lines=4),
        ], spacing=7), pad=12))
        return out

    def _tab_sync(self):
        t = self._colors()
        cfg = sync_mod.load_config()
        self.sync_cfg = cfg
        connected = bool(self._sync_client and getattr(self._sync_client, "running", False))
        cfg_url = str(cfg.get("server_url") or "")
        device_name = os.environ.get("NOCTURNE_DEVICE_NAME", "Телефон Nocturne")
        state_text = "Подключено к " + (cfg_url or "ПК") if connected else "Не подключено"
        children = [
            self._section("Синхронизация с ПК",
                          trailing=self._btn("← Настройки", lambda e: self.switch_tab("prefs"),
                                             tone="muted", height=32, text_size=11)),
            self._muted(
                "Подключи телефон к той же Wi-Fi сети, что и ПК. На ПК открой вкладку «Синхронизация» и введи 6-значный код здесь.",
                size=12, max_lines=4),
            ft.Container(height=1, bgcolor=hexrgba(t["gold"], 0.14)),
            ft.Row([
                ft.Text("●", size=12, color=t["gold"] if connected else t["ash"]),
                ft.Text(state_text, size=12, color=t["gold"] if connected else t["ash"],
                        max_lines=1, expand=True),
            ], spacing=6),
            ft.Text("Адрес ПК (например http://192.168.0.15:8750)", size=11, color=t["bone"]),
            self._input(
                value=self.sync_url_value,
                placeholder="http://192.168.0.15:8750",
                on_change=self._on_sync_url_change,
                height=44, text_size=13, keyboard_type=ft.KeyboardType.URL,
            ),
            ft.Text("Код сопряжения (6 цифр с ПК)", size=11, color=t["bone"]),
            self._input(
                value=self.sync_code_value,
                placeholder="123456",
                on_change=self._on_sync_code_change,
                height=44, text_size=13, keyboard_type=ft.KeyboardType.NUMBER,
                max_length=6,
            ),
            ft.Row([
                self._btn("Сопрячь", self._on_pair, tone="primary",
                          height=46, expand=True, text_size=12),
                self._btn("⟳ Синхр.", self._on_sync_now, tone="plain",
                          height=46, expand=True, text_size=12),
            ], spacing=8),
            self._btn("Найти ПК в сети", self._on_discover, tone="gold",
                      height=44, expand=True, text_size=12),
        ]
        for d in (self.discovered or [])[:6]:
            children.append(self._card(ft.Row([
                ft.Column([
                    ft.Text(str(d.get("device") or "ПК"), size=12, color=t["bone"], max_lines=1),
                    self._muted(str(d.get("url") or ""), size=11, max_lines=1),
                ], spacing=2, expand=True),
                self._btn("Выбрать", lambda e, u=str(d.get("url") or ""): self._pick_server(u),
                          tone="gold", height=34, text_size=11),
            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER), pad=10))
        if self.sync_msg:
            children.append(ft.Text(self.sync_msg, size=12, color=t["gold"], max_lines=3))
        children.append(self._muted(
            "История, плейлисты, источники и статистика сливаются автоматически каждые 12 с. Очередь остаётся на устройстве.",
            size=11, max_lines=4))
        out = [self._card(ft.Column(children, spacing=9), pad=14, gradient=True,
                          border_color=hexrgba(t["gold"], 0.24))]

        status_lines = [
            self._section("Состояние"),
            ft.Row([
                self._muted("Устройство", size=11),
                ft.Container(expand=True),
                ft.Text(device_name, size=11, color=t["bone"], max_lines=1),
            ], spacing=8),
            ft.Row([
                self._muted("Сервер ПК", size=11),
                ft.Container(expand=True),
                ft.Text(cfg_url or "не задан", size=11, color=t["bone"], max_lines=1),
            ], spacing=8),
            ft.Row([
                self._muted("Клиент", size=11),
                ft.Container(expand=True),
                ft.Text("работает" if connected else "выключен", size=11,
                        color=t["gold"] if connected else t["ash"], max_lines=1),
            ], spacing=8),
        ]
        last_error = getattr(self._sync_client, "last_error", "") if self._sync_client else ""
        if last_error:
            status_lines.append(self._muted("Ошибка: " + str(last_error)[:120], size=11, max_lines=2))
        out.append(self._card(ft.Column(status_lines, spacing=8), pad=14))
        return out

    # --- действия поиска ---

    def _on_query_change(self, e):
        self.query = str(getattr(e.control, "value", "") or "")

    def _handle_search_request(self, q):
        q = (q or "").strip()
        if not q:
            self.toast("Введи запрос или выбери жанр")
            return
        if q.startswith("http://") or q.startswith("https://"):
            self._import_url(q)
        else:
            self._search_text(q)

    def _on_search_submit(self, e):
        val = str(getattr(e.control, "value", "") or "").strip()
        if val:
            self.query = val
        q = (self.query or "").strip() or self._quick_query()
        self._handle_search_request(q)

    def _on_search_button(self, e):
        q = (self.query or "").strip() or self._quick_query()
        self._handle_search_request(q)

    def _search_text(self, text, play=False):
        q = (text or "").strip()
        if not q:
            return
        self.query = q
        self.last_query = q
        self._search_seq += 1
        seq = self._search_seq
        self.searching = True
        self.search_msg = ""
        self.tab = "search"
        self.redraw()

        def worker():
            err = ""
            try:
                got = search_mod.search(q)
            except Exception as exc:
                got = []
                err = str(exc)[:120]
            if seq != self._search_seq:
                return
            self.results = got or []
            self.shown_query = store.text_read(paths.QUERY, q) or q
            self.searching = False
            if err:
                self.search_msg = "Ошибка поиска: " + err
            else:
                self.search_msg = "" if self.results else "Ничего не найдено"
            if play and self.results:
                try:
                    payload = {"items": self.results, "index": 0}
                    player.playqueue(store.b64e(json.dumps(payload, ensure_ascii=False)))
                    self.tab = "profile"; self.profile_section = "music"
                except Exception:
                    pass
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _import_url(self, url):
        q = (url or "").strip()
        if not q:
            return
        self.query = q
        self._search_seq += 1
        seq = self._search_seq
        self.searching = True
        self.search_msg = ""
        self.tab = "search"
        self.redraw()

        def worker():
            n = 0
            err = ""
            try:
                n = player.importplay(store.b64e(q))
            except Exception as exc:
                err = str(exc)[:120]
            if seq != self._search_seq:
                return
            self.searching = False
            if n:
                self.tab = "profile"; self.profile_section = "music"
                self.shown_query = store.text_read(paths.QUERY, q) or q
                self.search_msg = ""
            else:
                self.search_msg = ("Не удалось открыть ссылку" + (": " + err if err else ""))
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    async def _on_paste_search(self, e):
        text = ""
        try:
            text = await self._clipboard_service().get() or ""
        except Exception:
            self.toast("Буфер обмена недоступен — вставь ссылку в поле вручную")
            return
        text = str(text).strip()
        if not text:
            self.toast("Буфер обмена пуст")
            return
        self.query = text
        self._handle_search_request(text)

    def _on_reset_search(self, e):
        self.query = ""
        self.selected_artist = ""
        self.selected_genres = []
        self.redraw()

    def _toggle_genre(self, genre_lower):
        genres = self._genres()
        existing = next((x for x in self.selected_genres if x.lower() == genre_lower), None)
        if existing is not None:
            self.selected_genres = [x for x in self.selected_genres if x.lower() != genre_lower]
        else:
            actual = next((g for g in genres if g.lower() == genre_lower), genre_lower)
            self.selected_genres = list(self.selected_genres) + [actual]
        q = self._quick_query()
        if q:
            self.query = q
            self._search_text(q)
        else:
            self.redraw()

    def _toggle_artist(self, artist):
        if (self.selected_artist or "").lower() == str(artist).lower():
            self.selected_artist = ""
        else:
            self.selected_artist = str(artist)
        q = self._quick_query()
        if q:
            self.query = q
            self._search_text(q)
        else:
            self.redraw()

    def _clear_selection(self):
        self.selected_artist = ""
        self.selected_genres = []
        self.redraw()

    def _on_clear_results(self, e):
        self.results = []
        self.shown_query = ""
        self.search_msg = ""
        try:
            search_mod.save_results([], "")
        except Exception:
            pass
        self.redraw()

    def _load_demo_tracks(self, e):
        self.results = list(DEMO_TRACKS)
        self.shown_query = "Тестовые треки"
        self.last_query = "Тестовые треки"
        self.search_msg = ""
        try:
            store.text_write(paths.QUERY, "Тестовые треки")
            search_mod.save_results(self.results, "Тестовые треки")
        except Exception:
            pass
        self.redraw()

    def _on_smart_mix(self, e):
        self._toast_bg("Собираю микс по артистам…")

        def worker():
            try:
                n = player.smart_mix()
            except Exception as exc:
                self._toast_bg("Ошибка подборки: " + str(exc)[:80])
                return
            if n:
                self.selected_playlist = "smart_mix"
                self.tab = "profile"
                self.profile_section = "playlists"
                self._persist_ui_state(selectedPlaylist="smart_mix", profileSection="playlists")
                self._toast_bg(f"Микс готов: {n} трек.")
            else:
                self._toast_bg("Пока мало истории для микса")
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _on_smart_suggest(self, e):
        self._toast_bg("Подбираю музыку по вкусам…")

        def worker():
            try:
                n = player.smart_suggest(self.fav_genres)
            except Exception as exc:
                self._toast_bg("Ошибка подборки: " + str(exc)[:80])
                return
            if n:
                self.selected_playlist = "smart_suggest"
                self.tab = "profile"
                self.profile_section = "playlists"
                self._persist_ui_state(selectedPlaylist="smart_suggest", profileSection="playlists")
                self._toast_bg(f"Подборка готова: {n} трек.")
            else:
                self._toast_bg("Новых треков не найдено")
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    # --- действия плеера ---

    def _on_seek_start(self, e):
        self._seeking = True

    def _slider_value(self, e):
        try:
            return float(getattr(e.control, "value", 0) or 0)
        except Exception:
            return 0.0

    def _on_slider_drag(self, e):
        val = self._slider_value(e)
        if self._live_pos is not None:
            try:
                self._live_pos.value = fmt_time(val)
                self._live_pos.update()
            except Exception:
                pass

    def _on_seek_end(self, e):
        self._seeking = False
        val = self._slider_value(e)
        try:
            player.seek_abs(val)
        except Exception:
            pass
        self.redraw()

    def _seek_rel(self, sec):
        try:
            player.seek_rel(sec)
        except Exception:
            pass
        self.redraw()

    def _seek_abs(self, sec):
        try:
            player.seek_abs(sec)
        except Exception:
            pass
        self.redraw()

    def _on_toggle(self, e):
        if not player.is_running():
            q = player.load_queue()
            items = q.get("items") or []
            if items:
                self._start_play(items, max(0, int(q.get("index", 0))))
            else:
                self.toast("Очередь пуста — выбери трек в поиске")
            return
        try:
            player.toggle()
        except Exception as exc:
            self.toast("Ошибка плеера: " + str(exc)[:80])
        self.redraw()

    def _on_prev(self, e):
        try:
            player.prev_track()
        except Exception:
            pass
        self.redraw()

    def _on_next(self, e):
        try:
            player.next_track()
        except Exception:
            pass
        self.redraw()

    def _on_cycle_repeat(self, e=None):
        """Кнопка повтора: off → all → one → off."""
        try:
            mode = player.cycle_repeat()
            tip = {
                player.REPEAT_OFF: "Повтор выключен",
                player.REPEAT_ALL: "Повтор всего списка",
                player.REPEAT_ONE: "Повтор одного трека",
            }.get(mode, "Повтор")
            self.toast(tip)
        except Exception as exc:
            self.toast("Не удалось переключить повтор: " + str(exc)[:60])
        self.redraw()

    def _on_stop(self, e):
        try:
            player.stop()
        except Exception:
            pass
        self.redraw()

    def _on_play_queue(self, e):
        q = player.load_queue()
        items = q.get("items") or []
        if items:
            self._start_play(items, 0)
        else:
            self.toast("Очередь пуста")

    def _on_add_current(self, e):
        st = player.status()
        state = st.get("state")
        has_track = state in ("playing", "paused") or bool(st.get("url"))
        if not has_track:
            self.toast("Сейчас нет активного трека")
            return
        cur = {
            "id": str(st.get("id") or ""),
            "title": str(st.get("title") or "Без названия"),
            "artist": str(st.get("artist") or ""),
            "url": str(st.get("url") or ""),
            "dur": int(st.get("dur") or 0),
            "thumb": str(st.get("thumb") or ""),
        }
        if not cur["url"] and not cur["title"]:
            self.toast("У трека нет ссылки")
            return
        self._add_to_active_playlist(cur)

    def _on_volume(self, e):
        try:
            self._volume = max(0, min(100, int(self._slider_value(e))))
        except Exception:
            self._volume = 50
        try:
            player.set_volume(self._volume)
        except Exception:
            pass
        try:
            self.backend.set_volume(self._volume)
        except Exception:
            pass
        self._persist_ui_state(volume=self._volume)

    # --- действия сохранённых ссылок ---

    def _on_source_label_change(self, e):
        self.source_label = str(getattr(e.control, "value", "") or "")

    def _on_source_url_change(self, e):
        self.source_url = str(getattr(e.control, "value", "") or "")

    def _on_source_add(self, e):
        sources = store.load_sources()
        if len(sources) >= paths.MAX_SOURCES:
            self.src_msg = "Можно сохранить не больше 15 ссылок"
            self.redraw()
            return
        url = (self.source_url or "").strip()
        label = (self.source_label or "").strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            self.src_msg = "Нужна ссылка http:// или https://"
            self.redraw()
            return
        self.src_msg = "Добавляю ссылку…"
        self.redraw()

        def worker():
            try:
                payload = {"url": url, "label": label}
                res = player.src_add(store.b64e(json.dumps(payload, ensure_ascii=False)))
            except Exception as exc:
                res = {"ok": False, "error": str(exc)[:120]}
            if res.get("ok"):
                self.source_url = ""
                self.source_label = ""
                self.src_msg = (
                    "Сохранено: " + str(res.get("label") or "ссылка")
                    + " — " + str(int(res.get("count") or 0)) + " трек."
                )
            else:
                self.src_msg = str(res.get("error") or "Не удалось добавить ссылку")
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _toggle_preview(self, sid):
        self.preview_id = "" if self.preview_id == sid else str(sid)
        self.redraw()

    def _on_source_load(self, sid, autoplay):
        sid = str(sid)
        self.src_msg = "Загружаю ссылку…"
        self.redraw()

        def worker():
            n = 0
            err = ""
            try:
                n = player.src_load(sid)
                if n and autoplay:
                    player.set_pause(False)
            except Exception as exc:
                err = str(exc)[:120]
            if n:
                self.preview_id = ""
                self.src_msg = ""
                self.tab = "profile"; self.profile_section = "music"
            else:
                self.src_msg = "Не удалось прочитать треки по ссылке" + (": " + err if err else "")
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _on_source_refresh(self, sid):
        sid = str(sid)
        self.src_msg = "Обновляю ссылку…"
        self.redraw()

        def worker():
            try:
                res = player.src_refresh(sid)
            except Exception as exc:
                res = {"ok": False, "error": str(exc)[:120]}
            if res.get("ok"):
                self.src_msg = store.text_read(paths.SRC_MSG, "") or (
                    "Обновлено: " + str(int(res.get("count") or 0)) + " трек."
                )
            else:
                self.src_msg = str(res.get("error") or "Не удалось обновить ссылку")
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _on_source_delete(self, sid):
        sid = str(sid)
        try:
            player.src_del(sid)
        except Exception as exc:
            self.toast("Ошибка удаления: " + str(exc)[:80])
            return
        if self.preview_id == sid:
            self.preview_id = ""
        self.src_msg = "Ссылка удалена."
        self.request_redraw(force=True)

    # --- действия истории, вкусов, профиля и кэша ---

    def _on_clear_history(self, e):
        try:
            store.clear_history()
            player.notify_change()
        except Exception as exc:
            self.toast("Ошибка: " + str(exc)[:80])
            return
        self.toast("История очищена")
        self.request_redraw(force=True)

    def _on_fav_genres_change(self, e):
        self.fav_genres = str(getattr(e.control, "value", "") or "")
        self._persist_ui_state(favGenres=self.fav_genres)

    def _on_fav_artists_change(self, e):
        self.fav_artists = str(getattr(e.control, "value", "") or "")
        self._persist_ui_state(favArtists=self.fav_artists)

    def _on_save_prefs(self, e):
        self._persist_ui_state(favGenres=self.fav_genres, favArtists=self.fav_artists)
        self.toast("Вкусы сохранены")
        self.redraw()

    def _on_profile_name_change(self, e):
        self.profile_name = str(getattr(e.control, "value", "") or "")
        self._persist_ui_state(profileName=self.profile_name)
        self.header_sub_text.value = f"{self._profile_display_name()} • тема: {self._theme_name()}"
        try:
            self.header_sub_text.update()
        except Exception:
            pass

    def _on_profile_bio_change(self, e):
        self.profile_bio = str(getattr(e.control, "value", "") or "")
        self._persist_ui_state(profileBio=self.profile_bio)

    def _on_rune_change(self, rune):
        self.profile_rune = str(rune)
        self._persist_ui_state(rune=self.profile_rune)
        self.redraw()

    # --- Имя / Фамилия (Этап 6/7) ---

    def _on_first_name_change(self, e):
        self.first_name = str(getattr(e.control, "value", "") or "")

    def _on_last_name_change(self, e):
        self.last_name = str(getattr(e.control, "value", "") or "")

    def _on_save_name(self, e):
        try:
            first, last = profile_cards.save_name(self.first_name, self.last_name)
        except Exception as exc:
            self.toast("Не удалось сохранить имя: " + str(exc)[:80])
            return
        self.first_name, self.last_name = first, last
        full = profile_cards.display_name()
        self.toast("Имя сохранено: " + full)
        self.request_redraw(force=True)

    def _select_profile_section(self, section):
        self.profile_section = str(section)
        self._persist_ui_state(profileSection=self.profile_section)
        self.redraw()

    async def _on_copy_link(self, e):
        url = str((self._st or {}).get("url") or "").strip()
        if not url:
            self.toast("Сейчас ничего не играет")
            return
        try:
            await self._clipboard_service().set(url)
            self.toast("Ссылка скопирована")
        except Exception:
            self.toast("Не удалось скопировать ссылку")

    def _on_clear_cache(self, e):
        try:
            cdir = paths.cache_dir()
            for n in os.listdir(cdir):
                p = os.path.join(cdir, n)
                if os.path.isfile(p):
                    os.unlink(p)
            store.save_json(paths.CACHE_MAP, {})
        except Exception as exc:
            self.toast("Ошибка очистки: " + str(exc)[:80])
            return
        self.toast("Кэш очищен")
        self.request_redraw(force=True)

    def _set_theme(self, key):
        if key not in themes.THEMES:
            return
        self._theme_id = key
        self._palette = themes.theme(key)
        self._persist_ui_state(theme=key)
        self.redraw()

    # --- действия плейлистов и анализа ---

    def _on_new_playlist_change(self, e):
        self.new_playlist_name = str(getattr(e.control, "value", "") or "")

    def _on_create_playlist(self, e):
        name = (self.new_playlist_name or "").strip()
        if not name:
            self.toast("Введи название плейлиста")
            return
        try:
            pid = store.pl_create(name)
        except Exception as exc:
            self.toast("Ошибка создания: " + str(exc)[:80])
            return
        self.selected_playlist = str(pid)
        self._persist_ui_state(selectedPlaylist=self.selected_playlist)
        self.new_playlist_name = ""
        self.tab = "profile"
        self.profile_section = "playlists"
        self.toast("Плейлист создан")
        self.redraw()

    def _select_playlist(self, pid):
        self.selected_playlist = str(pid)
        self._persist_ui_state(selectedPlaylist=self.selected_playlist)
        self.tab = "profile"
        self.profile_section = "playlists"
        self.redraw()

    def _on_play_playlist(self, pid, items):
        if not items:
            self.toast("Плейлист пуст")
            return
        self._start_play(list(items), 0)

    def _on_rename_playlist(self, pid):
        name = (self.new_playlist_name or "").strip()
        if not name:
            self.toast("Введи новое название")
            return
        try:
            store.pl_rename(pid, name)
        except Exception as exc:
            self.toast("Ошибка переименования: " + str(exc)[:80])
            return
        self.new_playlist_name = ""
        self.toast("Плейлист переименован")
        self.redraw()

    def _on_delete_playlist(self, pid):
        try:
            store.pl_delete(pid)
        except Exception as exc:
            self.toast("Ошибка удаления: " + str(exc)[:80])
            return
        if self.selected_playlist == str(pid):
            self.selected_playlist = ""
            self._persist_ui_state(selectedPlaylist="")
        self.toast("Плейлист удалён")
        self.redraw()

    def _on_remove_playlist_track(self, pid, index):
        try:
            store.pl_remove(pid, index=index)
        except Exception as exc:
            self.toast("Ошибка: " + str(exc)[:80])
            return
        self.request_redraw(force=True)

    def _on_refresh_analysis(self, e):
        try:
            store.compute_analysis()
        except Exception as exc:
            self.toast("Ошибка анализа: " + str(exc)[:80])
            return
        self.toast("Статистика обновлена")
        self.request_redraw(force=True)

    def _on_play_library(self, library):
        if not library:
            self.toast("В «Моей музыке» пока пусто")
            return
        self._start_play(list(library), 0)

    # --- синхронизация ---

    async def _async_toast(self, text):
        try:
            self.toast(text)
        except Exception:
            pass

    def _toast_bg(self, text):
        try:
            self.page.run_task(self._async_toast, str(text))
        except Exception:
            try:
                self.toast(text)
            except Exception:
                pass

    def _ui_call(self, fn, *args):
        """Выполнить синхронный UI-код в контексте страницы Flet.

        Планируем корутину через page.run_task; если page.run_task в окружении
        является заглушкой и не выполнила корутину, выполняем fn сразу.
        Исключения логируются в stderr/logcat (не пропадают молча).
        """
        done = threading.Event()

        async def _runner():
            try:
                fn(*args)
            except Exception as exc:
                log.error("UI callback failed: %r", exc)
                traceback.print_exc()
            finally:
                done.set()

        fut = None
        try:
            fut = self.page.run_task(_runner)
        except Exception:
            fut = None
        if fut is not None and hasattr(fut, "add_done_callback"):
            return fut
        if not done.is_set():
            try:
                fn(*args)
            except Exception as exc:
                log.error("UI callback failed: %r", exc)
                traceback.print_exc()
        return None

    def _schedule_coro(self, coro_fn, *args):
        """Запускает корутину на цикле страницы через page.run_task(coro_fn, *args).

        В реальном приложении page.run_task возвращает Future и выполняет задачу
        в event loop страницы (не блокируя UI). Если run_task — заглушка теста,
        выполняет корутину синхронно (при отсутствии активного цикла в потоке) или
        в фоновом потоке. Все исключения логируются и печатаются в stderr.
        """
        done = threading.Event()

        async def _wrapped():
            try:
                await coro_fn(*args)
            except Exception as exc:
                log.error("async task %s failed: %r", getattr(coro_fn, "__name__", coro_fn), exc)
                traceback.print_exc()
            finally:
                done.set()

        fut = None
        try:
            fut = self.page.run_task(_wrapped)
        except Exception:
            fut = None
        if fut is not None and hasattr(fut, "add_done_callback"):
            return fut
        if done.is_set():
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            return loop.create_task(_wrapped())
        asyncio.run(_wrapped())
        return None

    def _start_sync_client(self):
        cfg = sync_mod.load_config()
        self.sync_cfg = cfg
        if not (cfg.get("client_enabled") and cfg.get("server_url") and cfg.get("token")):
            return
        if self._sync_client and getattr(self._sync_client, "running", False):
            return
        try:
            client = sync_mod.SyncClient(
                cfg["server_url"], cfg["token"], on_update=self._data_changed)
            client.on_update = self._data_changed
            if client.start():
                self._sync_client = client
        except Exception:
            pass

    def _on_sync_url_change(self, e):
        self.sync_url_value = str(getattr(e.control, "value", "") or "")

    def _on_sync_code_change(self, e):
        self.sync_code_value = str(getattr(e.control, "value", "") or "")[:6]

    def _on_discover(self, e):
        self.sync_msg = "Ищу ПК в сети…"
        self.redraw()

        def worker():
            try:
                found = sync_mod.discover(timeout=2.0)
            except Exception as exc:
                found = []
                self.sync_msg = "Ошибка поиска: " + str(exc)[:100]
            else:
                self.sync_msg = (
                    f"Найдено ПК: {len(found)}" if found
                    else "ПК не найден — введи адрес вручную"
                )
            self.discovered = found or []
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _pick_server(self, url):
        self.sync_url_value = str(url or "")
        self.sync_msg = "Выбран " + self.sync_url_value
        self.redraw()

    def _on_pair(self, e):
        url = (self.sync_url_value or "").strip().rstrip("/")
        code = (self.sync_code_value or "").strip()
        if not url or not code:
            self.toast("Введи адрес ПК и код")
            return
        self.sync_msg = "Сопрягаю с ПК…"
        self.redraw()

        def worker():
            try:
                if self._sync_client:
                    try:
                        self._sync_client.stop()
                    except Exception:
                        pass
                client = sync_mod.SyncClient(url)
                res = client.pair(
                    code,
                    device_name=os.environ.get("NOCTURNE_DEVICE_NAME", "Телефон Nocturne"),
                )
                client.on_update = self._data_changed
                client.start()
                self._sync_client = client
                self.sync_cfg = sync_mod.load_config()
                self.sync_code_value = ""
                self.sync_msg = "Сопряжено с " + str(res.get("device") or url) + " ✓"
            except Exception as exc:
                self.sync_msg = "Не удалось сопрячь: " + str(exc)[:100]
            self.request_redraw(force=True)

        self.page.run_thread(worker)

    def _on_sync_now(self, e):
        self.sync_msg = "Синхронизирую…"
        self.redraw()

        def worker():
            if not self._sync_client:
                self._start_sync_client()
            if not self._sync_client:
                self.sync_msg = "Сначала сопряги телефон с ПК"
            else:
                try:
                    self._sync_client.sync_once()
                    self.sync_msg = "Синхронизировано ✓"
                except Exception as exc:
                    self.sync_msg = "Ошибка синхронизации: " + str(exc)[:100]
            self.request_redraw(force=True)

        self.page.run_thread(worker)
