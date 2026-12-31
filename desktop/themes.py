"""Палитры Nocturne и генератор QSS для нативного десктопного окна.

Этап 9: два полноценных режима оформления — фирменная тёмная тема
Nocturne (dark) и мягкая светлая «пергамент/алебастр» (light) с тёмным
текстом и бордово-золотыми акцентами. Выбранный режим хранится в
prefs.json (ключ ``theme_mode``) и применяется мгновенно ко всему окну.
"""
from core.themes import THEMES, RUNES, theme

DARK_MODE = "dark"
LIGHT_MODE = "light"
DEFAULT_MODE = DARK_MODE

# Тёплая пергаментно-алебастровая светлая палитра (нейтральные тона).
# Текст — тёмный эспрессо; никакого резкого чисто-белого фона.
LIGHT_NEUTRAL = {
    "ink": "#ECE2CE",      # фон окна — состаренный пергамент
    "panel": "#F8F1E1",    # карточки — алебастр / тёплые сливки
    "panel2": "#F0E6D2",   # приподнятые поля, кнопки
    "bone": "#2C211B",     # основной текст — тёмный эспрессо
    "ash": "#6E6055",      # приглушённый текст — тёплый тауп
}

# Акценты светлой темы для каждой из четырёх цветовых схем.
# Фирменная «gothic» — бордо и античное золото; остальные — приглушённые
# варианты собственных акцентов, чтобы светлая тема оставалась мягкой.
LIGHT_ACCENTS = {
    "gothic":    {"gold": "#8A6420", "blood": "#7E2434", "glow": "#E2D0BA",
                  "on_accent": "#FBF3E0"},
    "cathedral": {"gold": "#44586F", "blood": "#33506B", "glow": "#D5DEE7",
                  "on_accent": "#F4F8FC"},
    "velvet":    {"gold": "#774C9E", "blood": "#6C2D84", "glow": "#E1D3EB",
                  "on_accent": "#FAF3FF"},
    "emerald":   {"gold": "#4B6E37", "blood": "#2E5B43", "glow": "#D5E3D1",
                  "on_accent": "#F3FAF0"},
}

# Текст на тёмных/насыщенных акцентных кнопках (в тёмной теме совпадает
# с основным светлым текстом).
_DARK_ON_ACCENT = "#F2E7DB"

_MODE_CACHE = None


def active_mode():
    """Текущий режим оформления ('dark' | 'light'), с кэшем после первого чтения."""
    global _MODE_CACHE
    if _MODE_CACHE in (DARK_MODE, LIGHT_MODE):
        return _MODE_CACHE
    m = DEFAULT_MODE
    try:
        from core import store
        m = str(store.load_prefs().get("theme_mode") or DEFAULT_MODE).strip().lower()
    except Exception:
        pass
    _MODE_CACHE = m if m in (DARK_MODE, LIGHT_MODE) else DEFAULT_MODE
    return _MODE_CACHE


def set_mode(mode, persist=True):
    """Переключает режим и (по умолчанию) сохраняет его в prefs.json."""
    global _MODE_CACHE
    m = LIGHT_MODE if str(mode or "").strip().lower() == LIGHT_MODE else DARK_MODE
    _MODE_CACHE = m
    if persist:
        try:
            from core import store
            store.save_prefs({"theme_mode": m})
        except Exception:
            pass
    return m


def active_palette(theme_id=None):
    """Полная палитра для QSS и кастомной отрисовки (с учётом dark/light)."""
    tid = theme_id
    if tid is None:
        try:
            from core import store
            tid = store.load_prefs().get("theme", "gothic")
        except Exception:
            tid = "gothic"
    if active_mode() == LIGHT_MODE:
        pal = dict(LIGHT_NEUTRAL)
        pal.update(dict(LIGHT_ACCENTS.get(tid) or LIGHT_ACCENTS["gothic"]))
        pal["name"] = "Светлая"
        pal["desc"] = "Пергамент, бордо и античное золото"
        return pal
    pal = dict(theme(tid))
    pal.setdefault("on_accent", _DARK_ON_ACCENT)
    return pal


def qss(theme_id=None, mode=None):
    if mode is not None and str(mode).lower() != active_mode():
        set_mode(mode, persist=False)
    t = active_palette(theme_id)
    return f"""
QWidget {{
    background: {t['ink']};
    color: {t['bone']};
    font-family: 'JetBrains Mono', 'Fira Code', 'Segoe UI', 'Twemoji',
                 'Noto Color Emoji', 'Segoe UI Emoji', 'Apple Color Emoji',
                 sans-serif;
    font-size: 13px;
    selection-background-color: {t['blood']};
    selection-color: {t['bone']};
}}
QFrame#sidebar, QFrame#header, QFrame#playerbar {{
    background: {t['panel']};
    border: none;
}}
QFrame#sidebar {{ border-right: 1px solid {t['glow']}; }}
QFrame#header {{ border-bottom: 1px solid {t['glow']}; }}
QFrame#playerbar {{ border-top: 1px solid {t['glow']}; }}
QFrame#card {{
    background: {t['panel']};
    border: 1px solid {t['glow']};
    border-radius: 10px;
}}
QFrame#cardHi {{
    background: {t['panel2']};
    border: 1px solid {t['gold']};
    border-radius: 10px;
}}
QLabel#brand {{ color: {t['gold']}; font-size: 20px; font-weight: 700; letter-spacing: 3px; }}
QLabel#brandSub {{ color: {t['ash']}; font-size: 9px; letter-spacing: 0px; }}
QLabel#serviceOnline {{ color: {t['gold']}; font-size: 10px; }}
QLabel#serviceOffline {{ color: {t['ash']}; font-size: 10px; }}
QToolButton#serviceIcon {{
    background: transparent; border: 1px solid transparent; border-radius: 10px;
    padding: 2px;
}}
QToolButton#serviceIcon:hover {{
    background: {t['panel2']}; border-color: {t['gold']};
}}
QToolButton#serviceAdd {{
    background: {t['panel2']}; color: {t['gold']}; border: 1px solid {t['glow']};
    border-radius: 6px; font-size: 16px; font-weight: 700; padding: 0px;
}}
QToolButton#serviceAdd:hover {{ border-color: {t['gold']}; background: {t['glow']}; }}
QToolButton#serviceAdblock {{
    background: {t['panel2']}; color: {t['ash']}; border: 1px solid {t['glow']};
    border-radius: 6px; font-size: 13px; padding: 0px;
    font-family: 'Twemoji', 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', sans-serif;
}}
QToolButton#serviceAdblock:checked {{ border-color: {t['gold']}; background: {t['glow']}; color: {t['gold']}; }}
QFrame#servicesPanel {{
    background: {t['panel']}; border-top: 1px solid {t['glow']};
}}
QFrame#serviceBrowserPanel {{
    background: {t['panel']}; color: {t['bone']};
    border-left: 1px solid {t['glow']};
}}
QSplitter#mainSplitter::handle {{
    background: {t['glow']}; width: 2px;
}}
QSplitter#mainSplitter::handle:hover {{
    background: {t['gold']}; width: 3px;
}}
QLabel#section {{ color: {t['gold']}; font-size: 18px; font-weight: 700; letter-spacing: 1px; }}
QLabel#muted {{ color: {t['ash']}; font-size: 12px; }}
QLabel#gold {{ color: {t['gold']}; }}
QLabel#title {{ color: {t['bone']}; font-size: 14px; font-weight: 600; }}
QLabel#big {{ color: {t['gold']}; font-size: 26px; font-weight: 700; }}
QPushButton {{
    background: {t['panel2']};
    color: {t['bone']};
    border: 1px solid {t['glow']};
    border-radius: 8px;
    padding: 8px 14px;
    min-height: 20px;
}}
QPushButton:hover {{ border-color: {t['gold']}; background: {t['glow']}; }}
QPushButton:pressed {{ background: {t['blood']}; color: {t['on_accent']}; }}
QPushButton:disabled {{ color: {t['ash']}; border-color: {t['panel2']}; }}
QPushButton#nav {{
    background: transparent; border: 1px solid transparent;
    text-align: left; padding: 10px 14px; font-size: 13px;
}}
QPushButton#nav:hover {{ background: {t['panel2']}; border-color: {t['glow']}; }}
QPushButton#navActive {{
    background: {t['glow']}; border: 1px solid {t['gold']};
    color: {t['gold']}; text-align: left; padding: 10px 14px; font-size: 13px; font-weight: 600;
}}
QPushButton#primary {{
    background: {t['blood']}; border: 1px solid {t['gold']}; color: {t['on_accent']}; font-weight: 600;
}}
QPushButton#primary:hover {{ background: {t['gold']}; color: {t['ink']}; }}
QPushButton#play {{ background: {t['blood']}; border: 1px solid {t['gold']}; color: {t['on_accent']}; font-size: 16px; }}
QPushButton#icon {{
    background: transparent; border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 6px 10px; min-width: 32px;
}}
QPushButton#adblockBtn {{
    background: transparent; border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 2px; font-size: 15px; color: {t['ash']};
    font-family: 'Twemoji', 'Segoe UI Emoji', 'Apple Color Emoji', 'Noto Color Emoji', sans-serif;
}}
QPushButton#adblockBtn:checked {{
    background: {t['glow']}; border-color: {t['gold']}; color: {t['gold']};
}}
QPushButton#playerIcon {{
    background: transparent; border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 6px 7px; min-width: 28px; max-width: 34px;
}}
QLineEdit {{
    background: {t['panel2']}; color: {t['bone']};
    border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 8px 12px; selection-background-color: {t['blood']};
}}
QLineEdit:focus {{ border-color: {t['gold']}; }}
QTableWidget, QListWidget, QTreeWidget {{
    background: {t['panel']}; color: {t['bone']};
    border: 1px solid {t['glow']}; border-radius: 10px;
    gridline-color: {t['glow']}; outline: 0;
}}
QTableWidget::item, QListWidget::item {{ padding: 6px 8px; border-bottom: 1px solid {t['glow']}; }}
QTableWidget::item:selected, QListWidget::item:selected {{ background: {t['glow']}; color: {t['bone']}; }}
QHeaderView::section {{
    background: {t['panel2']}; color: {t['gold']};
    border: none; border-bottom: 1px solid {t['glow']};
    padding: 8px; font-weight: 600;
}}
QScrollBar:vertical {{ background: {t['ink']}; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['glow']}; border-radius: 5px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {t['gold']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: {t['ink']}; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {t['glow']}; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QSlider::groove:horizontal {{
    background: {t['panel2']}; height: 5px; border-radius: 3px;
}}
QSlider::sub-page:horizontal {{ background: {t['gold']}; border-radius: 3px; }}
QSlider::add-page:horizontal {{ background: {t['panel2']}; border-radius: 3px; }}
QSlider::handle:horizontal {{
    background: {t['gold']}; border: 1px solid {t['ink']};
    width: 13px; height: 13px; margin: -4px 0; border-radius: 7px;
}}
QProgressBar {{
    background: {t['panel2']}; border: 1px solid {t['glow']};
    border-radius: 5px; height: 8px; text-align: center;
}}
QProgressBar::chunk {{ background: {t['blood']}; border-radius: 5px; }}
QToolTip {{ background: {t['panel2']}; color: {t['bone']}; border: 1px solid {t['gold']}; padding: 4px; }}
QPushButton:checked {{ background: {t['glow']}; border-color: {t['gold']}; color: {t['gold']}; }}
QLineEdit#nickEdit {{
    background: transparent; border: none; padding: 0;
    font-size: 22px; font-weight: 700; color: {t['bone']};
}}
QLineEdit#nickEdit:focus {{ border-bottom: 1px solid {t['gold']}; padding-bottom: 2px; }}
QLabel#profileName {{
    background: transparent; border: none; padding: 0;
    font-size: 22px; font-weight: 700; color: {t['bone']};
}}
QLineEdit#nickEditSmall {{
    background: transparent; border: none;
    border-bottom: 1px solid {t['glow']};
    padding: 2px 0; font-size: 12px; color: {t['ash']};
}}
QLineEdit#nickEditSmall:focus {{ color: {t['bone']}; border-bottom-color: {t['gold']}; }}
QLineEdit#aboutEdit {{ background: transparent; border: none; padding: 0; color: {t['ash']}; font-size: 12px; }}
QLineEdit#aboutEdit:focus {{ color: {t['bone']}; }}
QComboBox {{
    background: {t['panel2']}; color: {t['bone']};
    border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 5px 12px; min-height: 20px;
}}
QComboBox:hover {{ border-color: {t['gold']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: none; border-left: 5px solid transparent; border-right: 5px solid transparent; border-top: 6px solid {t['gold']}; margin-right: 8px; }}
QComboBox QAbstractItemView {{
    background: {t['panel']}; color: {t['bone']};
    border: 1px solid {t['glow']}; selection-background-color: {t['glow']};
    selection-color: {t['bone']}; outline: 0;
}}
QTextEdit {{
    background: {t['panel']}; color: {t['bone']};
    border: 1px solid {t['glow']}; border-radius: 10px;
    padding: 8px 10px; selection-background-color: {t['blood']};
}}
QTextEdit:focus {{ border-color: {t['gold']}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QFrame#postCard {{
    background: {t['panel']}; border: 1px solid {t['glow']}; border-radius: 10px;
}}
QLabel#msgMine {{ background: {t['glow']}; color: {t['bone']}; border-radius: 10px; padding: 8px 12px; }}
QLabel#msgTheirs {{ background: {t['panel2']}; color: {t['bone']}; border-radius: 10px; padding: 8px 12px; }}
QPushButton#chip {{
    background: {t['panel2']}; border: 1px solid {t['glow']}; border-radius: 12px;
    padding: 3px 9px; font-size: 12px;
}}
QPushButton#chip:hover {{ border-color: {t['gold']}; }}
QPushButton#friendBtn {{
    background: transparent; border: 1px solid transparent;
    border-radius: 8px; text-align: left; padding: 7px 10px;
}}
QPushButton#friendBtn:hover {{ background: {t['panel2']}; border-color: {t['glow']}; }}
QLabel#wallHint {{ color: {t['ash']}; font-size: 11px; }}
QWidget#inputBar {{ background: transparent; border: none; }}
QLineEdit#chatInput {{
    background: transparent; color: {t['bone']};
    border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 8px 12px; selection-background-color: {t['blood']};
}}
QLineEdit#chatInput:focus {{ border-color: {t['gold']}; }}
QPushButton#stickerIcon {{
    background: transparent; border: none; border-radius: 10px;
    padding: 0; min-width: 36px; max-width: 36px;
    min-height: 36px; max-height: 36px;
}}
QFrame#stickerPopover {{
    background: {t['panel2']}; border: 1px solid {t['gold']};
    border-radius: 12px;
}}
QPushButton#packTab {{
    background: transparent; border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 5px 14px; font-size: 12px;
}}
QPushButton#packTab:hover {{ border-color: {t['gold']}; }}
QPushButton#packTab:checked {{
    background: {t['glow']}; border: 1px solid {t['gold']};
    color: {t['gold']}; font-weight: 600;
}}
QPushButton#delPost {{ padding: 6px 14px; min-width: 100px; }}
QFrame#hubBar {{ background: transparent; border: none; }}
QPushButton#hubGear {{
    background: transparent; border: 1px solid {t['glow']}; border-radius: 8px;
    padding: 0; min-width: 26px; max-width: 26px;
    min-height: 26px; max-height: 26px; font-size: 13px;
}}
QPushButton#hubGear:hover {{ border-color: {t['gold']}; background: {t['glow']}; }}
QFrame#suggestStrip {{
    background: {t['panel2']}; border: 1px solid {t['glow']};
    border-radius: 10px;
}}
QPushButton#suggestChip {{
    background: transparent; border: 1px solid {t['glow']}; border-radius: 10px;
    padding: 0; min-width: 46px; max-width: 46px;
    min-height: 46px; max-height: 46px;
}}
QPushButton#suggestChip:hover {{ border-color: {t['gold']}; background: {t['glow']}; }}
QFrame#friendRow {{
    background: transparent; border: 1px solid transparent; border-radius: 8px;
}}
QFrame#friendRow:hover {{ background: {t['panel2']}; border: 1px solid {t['glow']}; }}
QLabel#friendName {{ color: {t['bone']}; font-size: 12px; font-weight: 600; }}
QFrame#colRow {{
    background: {t['panel']}; border: 1px solid {t['glow']}; border-radius: 8px;
}}
QFrame#colRow:hover {{ background: {t['panel2']}; border-color: {t['gold']}; }}
QWidget#rightCol {{ background: transparent; border: none; }}
QMenu {{
    background: {t['panel']}; color: {t['bone']};
    border: 1px solid {t['glow']}; border-radius: 8px; padding: 4px;
}}
QMenu::item {{ padding: 6px 20px 6px 14px; border-radius: 6px; color: {t['bone']}; }}
QMenu::item:selected {{ background: {t['glow']}; color: {t['gold']}; }}
QMenu::separator {{ height: 1px; background: {t['glow']}; margin: 4px 8px; }}
QCheckBox {{ color: {t['bone']}; spacing: 7px; background: transparent; }}
QRadioButton {{ color: {t['bone']}; spacing: 7px; background: transparent; }}
"""
