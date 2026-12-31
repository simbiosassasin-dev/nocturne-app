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
