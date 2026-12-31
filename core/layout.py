"""Общие брейкпоинты адаптивной раскладки Nocturne (Этап 7).

Единые пороги для десктопного окна (desktop/) и мобильного интерфейса
на Flet (phone/): значения проверяются автотестом tools/test_stage7.py,
по ним перестраиваются колонки на любой диагонали — от узкого окна
половины экрана до 4K.
"""

# --- ПК: MainWindow / ProfilePage ---
DESKTOP_WIDE = 1320        # ≥ 1320: три колонки (сайдбар | центр | колонка)
DESKTOP_COMPACT = 1000     # 1000–1319: компактная правая колонка
# < 1000: правая колонка перетекает в ленту ProfilePage

WIDE_COL_WIDTH = 260       # правая колонка «Друзья · Музыка · Группы» (250–280)
COMPACT_COL_WIDTH = 230    # компактная ширина (220–240)

# --- Flet: телефон / планшет ---
FLET_MOBILE = 700          # < 700: нижняя навигация, карточки в ленту профиля
# ≥ 700: двухколоночная сетка (контент слева, колонка справа)


def desktop_mode(width):
    """Режим раскладки ПК по ширине окна: wide | compact | narrow."""
    w = int(width or 0)
    if w >= DESKTOP_WIDE:
        return "wide"
    if w >= DESKTOP_COMPACT:
        return "compact"
    return "narrow"


def desktop_column_width(mode):
    """Ширина правой колонки (px); 0 — колонка внутри ленты профиля."""
    if mode == "wide":
        return WIDE_COL_WIDTH
    if mode == "compact":
        return COMPACT_COL_WIDTH
    return 0


def flet_mode(width):
    """Режим Flet-раскладки: mobile (< 700 px) | tablet (≥ 700 px)."""
    return "mobile" if int(width or 0) < FLET_MOBILE else "tablet"


# --- Этап 10: тонкая адаптация под диагонали Android ---
PHONE_COMPACT_MAX = 380     # 360 dp и уже: узкие экраны
PHONE_STANDARD_MAX = 699    # 390–412 dp: стандартные смартфоны
# ≥ 700 dp: планшеты / альбомный режим (flet_mode == tablet)


def phone_width_class(width):
    """Класс ширины мобильного экрана: compact | standard | tablet.

    compact  — узкие Android 360 dp (и меньше);
    standard — большинство смартфонов 390–412 dp;
    tablet   — ≥ 700 dp, планшет или альбомная ориентация.
    """
    w = int(width or 0)
    if w >= FLET_MOBILE:
        return "tablet"
    if w <= PHONE_COMPACT_MAX:
        return "compact"
    return "standard"


def phone_metrics(width):
    """Компактные метрики отступов/размеров под конкретную ширину.

    Используются Flet-разметкой, чтобы на 360 dp не было горизонтального
    переполнения, а на 412 dp и планшете карточки не выглядели слишком
    узкими. Значения в логических dp (Flet).
    """
    cls = phone_width_class(width)
    if cls == "compact":
        return {
            "class": cls, "gutter": 8, "card_pad": 10, "section_gap": 8,
            "title_size": 16, "text_size": 12, "nav_height": 60,
            "story_ring": 50, "story_strip_h": 86, "composer_btn_h": 34,
            "columns": 1, "feed_columns": 1,
        }
    if cls == "standard":
        return {
            "class": cls, "gutter": 12, "card_pad": 13, "section_gap": 10,
            "title_size": 18, "text_size": 13, "nav_height": 64,
            "story_ring": 56, "story_strip_h": 94, "composer_btn_h": 38,
            "columns": 1, "feed_columns": 1,
        }
    return {
        "class": cls, "gutter": 16, "card_pad": 16, "section_gap": 12,
        "title_size": 20, "text_size": 14, "nav_height": 68,
        "story_ring": 64, "story_strip_h": 104, "composer_btn_h": 40,
        "columns": 2, "feed_columns": 2,
    }
