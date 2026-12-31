"""Этап 11: автоматическое сезонное оформление Nocturne.

Сезон определяется по системной дате устройства, но пользователь может
выбрать режим в prefs.json (ключ ``season_mode``):

* ``auto``      — определять по дате (по умолчанию);
* ``none``      — отключить сезонное оформление;
* ``new_year``  — ручной предпросмотр Нового года (20 дек – 14 янв);
* ``halloween`` — ручной предпросмотр Хэллоуина (24 окт – 3 ноя).

Модуль чистый (без Qt/Flet): возвращает метаданные сезона и помогает
десктопу/телефону рисовать бейдж и эффект (снег / искры).
"""
import time

SEASON_MODE_KEY = "season_mode"
MODE_AUTO = "auto"
MODE_NONE = "none"
MODE_NEW_YEAR = "new_year"
MODE_HALLOWEEN = "halloween"
VALID_MODES = (MODE_AUTO, MODE_NONE, MODE_NEW_YEAR, MODE_HALLOWEEN)

# Даты-включения (месяц, день) и окончания (включительно).
NEW_YEAR_START = (12, 20)
NEW_YEAR_END = (1, 14)
HALLOWEEN_START = (10, 24)
HALLOWEEN_END = (11, 3)

SEASONS = {
    "new_year": {
        "id": "new_year",
        "name": "Новый год",
        "badge": "❄ Новый год",
        "badge_short": "❄",
        "effect": "snow",
        # холодное зимнее золото/снег поверх готической базы
        "accent": "#DCEBFF",
        "accent2": "#D4B06A",
        "particle": "#F2F7FF",
        "particle2": "#BFD6F2",
        "hint": "Зимний снегопад и новогодний бейдж",
    },
    "halloween": {
        "id": "halloween",
        "name": "Хэллоуин",
        "badge": "🎃 Хэллоуин",
        "badge_short": "🎃",
        "effect": "sparks",
        # тыквенный оранж + мистический фиолетовый
        "accent": "#E8843C",
        "accent2": "#8E5BB8",
        "particle": "#F0913F",
        "particle2": "#9A63C9",
        "hint": "Парящие искры и тени под стиль Hollow Smile",
    },
}


def season_for_date(month, day):
    """Возвращает id сезона для (месяц, день) или None.

    Новый год пересекает границу года: 20–31 декабря и 1–14 января.
    """
    try:
        m = int(month)
        d = int(day)
    except (TypeError, ValueError):
        return None
    if (m == 12 and d >= NEW_YEAR_START[1]) or (m == 1 and d <= NEW_YEAR_END[1]):
        return "new_year"
    if (m == 10 and d >= HALLOWEEN_START[1]) or (m == 11 and d <= HALLOWEEN_END[1]):
        return "halloween"
    return None


def _date_parts(now=None):
    """(month, day) из epoch-секунд; now=None → системные часы."""
    if now is None:
        lt = time.localtime()
    else:
        lt = time.localtime(float(now))
    return lt.tm_mon, lt.tm_mday


def get_mode(prefs=None):
    """Читает выбранный режим (auto/none/new_year/halloween), валидируя."""
    mode = MODE_AUTO
    if isinstance(prefs, dict):
        mode = str(prefs.get(SEASON_MODE_KEY) or MODE_AUTO)
    else:
        try:
            from . import store
            mode = str(store.load_prefs().get(SEASON_MODE_KEY) or MODE_AUTO)
        except Exception:
            mode = MODE_AUTO
    return mode if mode in VALID_MODES else MODE_AUTO


def save_mode(mode):
    """Сохраняет режим в prefs.json (неизвестное значение → auto)."""
    mode = str(mode or MODE_AUTO)
    if mode not in VALID_MODES:
        mode = MODE_AUTO
    try:
        from . import store
        store.save_prefs({SEASON_MODE_KEY: mode})
    except Exception:
        pass
    return mode


def active_season(now=None, mode=None, prefs=None):
    """Метаданные активного сезона или None (эффект выключен).

    Приоритет: явный ``mode`` → ``prefs`` → prefs.json → auto по дате.
    Ручные ``new_year``/``halloween`` работают как предпросмотр в любую дату.
    """
    if mode is None:
        mode = get_mode(prefs)
    mode = str(mode or MODE_AUTO)
    if mode not in VALID_MODES:
        mode = MODE_AUTO
    if mode == MODE_NONE:
        return None
    if mode in SEASONS:
        return dict(SEASONS[mode])
    # auto
    m, d = _date_parts(now)
    sid = season_for_date(m, d)
    return dict(SEASONS[sid]) if sid else None


def is_season_active(season_id, now=None, mode=None, prefs=None):
    s = active_season(now=now, mode=mode, prefs=prefs)
    return bool(s and s.get("id") == season_id)
