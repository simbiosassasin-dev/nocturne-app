"""Общие палитры Nocturne (для ПК и мобильного приложения)."""

THEMES = {
    "gothic": {
        "name": "Готика", "desc": "Тёмный бордовый с золотом",
        "ink": "#120D10", "panel": "#1D1418", "panel2": "#27181D",
        "gold": "#D4B06A", "blood": "#A63A4A", "bone": "#EADFD8",
        "ash": "#A79A9D", "glow": "#5A2430",
    },
    "cathedral": {
        "name": "Собор", "desc": "Холодный стальной собор",
        "ink": "#0D1118", "panel": "#151B24", "panel2": "#1C2532",
        "gold": "#C9D6E5", "blood": "#3E5C7A", "bone": "#E8EEF5",
        "ash": "#9AA8B8", "glow": "#24344A",
    },
    "velvet": {
        "name": "Бархат", "desc": "Фиолетовый бархат",
        "ink": "#140D18", "panel": "#1E1526", "panel2": "#2A1C35",
        "gold": "#D7B8FF", "blood": "#7A3E8E", "bone": "#F1EAF8",
        "ash": "#B4A3C2", "glow": "#432456",
    },
    "emerald": {
        "name": "Изумруд", "desc": "Глубокий изумруд",
        "ink": "#0D1411", "panel": "#15201A", "panel2": "#1D2B23",
        "gold": "#BFD8A0", "blood": "#3F7A5A", "bone": "#EAF2E6",
        "ash": "#9FB3A5", "glow": "#234235",
    },
}

RUNES = ["✦", "✧", "☽", "☾", "♜", "⚜", "✠", "❖", "⛧", "ᛟ"]

# --- Этап 9/10: режимы оформления dark / light (общие для ПК и Flet) ---
DARK_MODE = "dark"
LIGHT_MODE = "light"
DEFAULT_MODE = DARK_MODE

# Тёплая пергаментно-алебастровая светлая палитра (эталон — desktop/themes.py).
# Держим канон в core, чтобы Flet/APK использовал те же цвета без desktop/.
LIGHT_NEUTRAL = {
    "ink": "#C5BFD2",      # фон окна — приглушённое утреннее небо (дымчато-лавандовый рассвет)
    "panel": "#D5CEE0",    # карточки и панели — мягкий утренний туман (не слепит)
    "panel2": "#BCB4CA",   # приподнятые поля, кнопки, шапки таблиц
    "bone": "#191522",     # основной текст — глубокий сумеречный индиго
    "ash": "#494158",      # приглушённый текст — дымчато-фиолетовый
}

# Акценты светлой темы «Утреннее небо / Восход» для каждой из четырёх цветовых схем.
LIGHT_ACCENTS = {
    "gothic":    {"gold": "#8A4616", "blood": "#962B3C", "glow": "#A59CB6",
                  "on_accent": "#F7F2F5"},
    "cathedral": {"gold": "#2C4D7A", "blood": "#7E3A4B", "glow": "#9FA6BC",
                  "on_accent": "#F4F6FA"},
    "velvet":    {"gold": "#6E3278", "blood": "#8C2F5B", "glow": "#A99AB8",
                  "on_accent": "#F8F2F9"},
    "emerald":   {"gold": "#3B5E47", "blood": "#853B38", "glow": "#9FA8AE",
                  "on_accent": "#F3F8F5"},
}

# Текст на насыщенных акцентных кнопках в тёмной теме.
DARK_ON_ACCENT = "#F2E7DB"

_MODE_CACHE = None


def active_mode():
    """Текущий режим ('dark'|'light') из prefs.json (с кэшем после чтения)."""
    global _MODE_CACHE
    if _MODE_CACHE in (DARK_MODE, LIGHT_MODE):
        return _MODE_CACHE
    m = DEFAULT_MODE
    try:
        from . import store
        m = str(store.load_prefs().get("theme_mode") or DEFAULT_MODE).strip().lower()
    except Exception:
        pass
    _MODE_CACHE = m if m in (DARK_MODE, LIGHT_MODE) else DEFAULT_MODE
    return _MODE_CACHE


def set_mode(mode, persist=True):
    """Переключает режим оформления и (по умолчанию) сохраняет в prefs.json."""
    global _MODE_CACHE
    m = LIGHT_MODE if str(mode or "").strip().lower() == LIGHT_MODE else DARK_MODE
    _MODE_CACHE = m
    if persist:
        try:
            from . import store
            store.save_prefs({"theme_mode": m})
        except Exception:
            pass
    return m


def active_palette(theme_id=None):
    """Полная палитра активного режима и цветовой схемы (для QSS и Flet)."""
    tid = theme_id
    if tid is None:
        try:
            from . import store
            tid = store.load_prefs().get("theme", "gothic")
        except Exception:
            tid = "gothic"
    if active_mode() == LIGHT_MODE:
        pal = dict(LIGHT_NEUTRAL)
        pal.update(dict(LIGHT_ACCENTS.get(tid) or LIGHT_ACCENTS["gothic"]))
        pal["name"] = "Светлая"
        pal["desc"] = "Утреннее небо, рассветная дымка и янтарь"
        return pal
    pal = dict(theme(tid))
    pal.setdefault("on_accent", DARK_ON_ACCENT)
    return pal


def hex_to_int(color, alpha=255):
    c = (color or "#000000").lstrip("#")
    if len(c) != 6:
        c = "000000"
    return int(c[0:2], 16) << 24 | int(c[2:4], 16) << 16 | int(c[4:6], 16) << 8 | (alpha & 0xFF)


def theme(theme_id):
    return THEMES.get(theme_id) or THEMES["gothic"]
