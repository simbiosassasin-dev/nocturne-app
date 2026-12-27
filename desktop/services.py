"""Кастомные сервисы/соцсети для десктопного Nocturne.

Хранит список сервисов, нормализует пользовательские иконки к единому
стилю (36x36 логических px, скруглённые края), рисует три визуальных
состояния (нет сети / не вошёл / вошёл) и помогает определять сессию.
"""
import os
import re
import time
import uuid

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer

from core import paths, store

ICON_PX = 72          # 2x от 36x36 для чёткого отображения на HiDPI
ICON_LOGICAL = 36
ICON_RADIUS = 12      # 6px логических
ACTIVE_COLOR = "#6ee7a8"

# Аккуратные встроенные SVG-иконки пресетов (полноцветные в состоянии «вошёл»)
PRESET_SVGS = {
    "telegram": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
      <rect width="64" height="64" rx="14" fill="#229ED9"/>
      <path d="M14 31.2 L49.5 17.4 C51 16.8 52.3 17.8 51.8 19.4 L46 49.2 C45.6 50.5 44.8 51.1 43.5 50.8 L33.1 47.4 L27.6 52.9 C26.7 53.8 25.1 53.3 25.1 52 L24.4 43.5 L42.6 26.9 C43.4 26.2 43.2 25 42.2 24.6 C40.8 24.2 24.5 34.8 19 38.5 L10.8 35.9 C9.4 35.4 9.4 33.4 10.8 32.8 Z"
        fill="#ffffff"/>
    </svg>""",
    "vk": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
      <rect width="64" height="64" rx="14" fill="#0077FF"/>
      <text x="32" y="43" text-anchor="middle" font-family="Arial, sans-serif"
        font-size="27" font-weight="700" fill="#ffffff">VK</text>
    </svg>""",
    "youtube": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
      <rect width="64" height="64" rx="14" fill="#FF0000"/>
      <path d="M25 20 L46 32 L25 44 Z" fill="#ffffff"/>
    </svg>""",
    "discord": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
      <rect width="64" height="64" rx="14" fill="#5865F2"/>
      <path d="M20 22 C25 19 39 19 44 22 L47 44 C42 48 36 49 32 49 C28 49 22 48 17 44 Z"
        fill="#ffffff"/>
      <circle cx="26" cy="34" r="3" fill="#5865F2"/>
      <circle cx="38" cy="34" r="3" fill="#5865F2"/>
    </svg>""",
    "github": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
      <rect width="64" height="64" rx="14" fill="#24292F"/>
      <circle cx="32" cy="32" r="16" fill="#ffffff"/>
      <circle cx="27" cy="29" r="2.2" fill="#24292F"/>
      <circle cx="37" cy="29" r="2.2" fill="#24292F"/>
      <path d="M26 38 Q32 43 38 38" stroke="#24292F" stroke-width="2.5" fill="none" stroke-linecap="round"/>
    </svg>""",
}

DEFAULT_SERVICES = [
    {"name": "Telegram Web", "url": "https://web.telegram.org", "icon": "preset:telegram"},
    {"name": "ВКонтакте", "url": "https://vk.com", "icon": "preset:vk"},
    {"name": "YouTube", "url": "https://youtube.com", "icon": "preset:youtube"},
]

QUICK_PRESETS = [
    ("Telegram", "https://web.telegram.org", "preset:telegram"),
    ("ВК", "https://vk.com", "preset:vk"),
    ("YouTube", "https://youtube.com", "preset:youtube"),
    ("Discord", "https://discord.com/app", "preset:discord"),
    ("GitHub", "https://github.com", "preset:github"),
]

AUTH_COOKIE_HINTS = (
    "auth", "sid", "session", "token", "login", "remember",
    "uid", "user", "phpsessid", "jsessionid", "remixsid", "remixnsid",
    "vkid_", "stel_", "login_info", "hsid", "ssid", "apisid",
)
# Связанные домены авторизации: QR/OAuth часто выставляет куки не на основной домен
RELATED_DOMAINS = {
    "vk.com": ("vk.com", "vk.ru", "id.vk.ru", "login.vk.com", "oauth.vk.com"),
    "telegram.org": ("telegram.org", "t.me"),
    "youtube.com": ("youtube.com", "google.com", "google.ru"),
    "discord.com": ("discord.com", "discordapp.com"),
}
LOGIN_URL_HINTS = ("login", "signin", "sign-in", "auth", "passport", "oauth")
AUTH_URL_HINTS = (
    "id.vk.ru", "login.vk.com", "oauth.vk.com", "vk.ru/auth",
    "accounts.google.com", "login.telegram.org", "passport.", "/oauth",
)
STATE_LABELS = {
    "offline": "нет интернета",
    "idle": "есть интернет · вход не выполнен",
    "active": "вход выполнен",
}

_BASE_CACHE = {}
_PIXMAP_CACHE = {}


def ensure_dirs():
    os.makedirs(paths.SERVICE_ICONS, exist_ok=True)


def load_services():
    """При первом запуске заполняется 3 пресетами."""
    ensure_dirs()
    d = store.load_json(paths.SERVICES, None)
    if isinstance(d, dict) and isinstance(d.get("items"), list):
        return d["items"]
    if isinstance(d, list):
        return d
    items = []
    for i, preset in enumerate(DEFAULT_SERVICES):
        items.append({
            "id": preset["icon"].split(":")[-1],
            "name": preset["name"],
            "url": preset["url"],
            "icon": preset["icon"],
            "login": "auto",
            "added": int(time.time()) + i,
        })
    save_services(items)
    return items


def save_services(items):
    ensure_dirs()
    store.save_json(paths.SERVICES, {"items": list(items or [])})


def normalize_url(url):
    s = str(url or "").strip()
    if not s:
        return ""
    if not re.match(r"^https?://", s, re.I):
        host = s.split("/", 1)[0].split(":")[0].lower()
        scheme = "http" if host in ("localhost", "127.0.0.1", "::1") else "https"
        s = scheme + "://" + s
    from PySide6.QtCore import QUrl
    q = QUrl(s)
    if not q.isValid() or not q.host():
        return ""
    return s


def base_domain(url):
    from PySide6.QtCore import QUrl
    host = QUrl(str(url or "")).host().lower().strip(".")
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    # Простые публичные суффиксы, чтобы web.telegram.org -> telegram.org
    if ".".join(parts[-2:]) in ("co.uk", "com.au", "org.uk", "co.jp"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _rounded_base(img):
    """Привести QImage к квадрату ICON_PX с центрированием и скруглением."""
    if img.isNull():
        return QImage()
    # Вписываем с сохранением пропорций по центру на прозрачном квадрате
    src = img.convertToFormat(QImage.Format_ARGB32)
    scale = min(ICON_PX / max(1, src.width()), ICON_PX / max(1, src.height()))
    w = max(1, int(round(src.width() * scale)))
    h = max(1, int(round(src.height() * scale)))
    scaled = src.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out = QImage(ICON_PX, ICON_PX, QImage.Format_ARGB32)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.drawImage((ICON_PX - w) // 2, (ICON_PX - h) // 2, scaled)
    p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    mask = QImage(ICON_PX, ICON_PX, QImage.Format_ARGB32)
    mask.fill(Qt.transparent)
    mp = QPainter(mask)
    mp.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(0, 0, ICON_PX, ICON_PX, ICON_RADIUS, ICON_RADIUS)
    mp.fillPath(path, QColor(255, 255, 255))
    mp.end()
    p.drawImage(0, 0, mask)
    p.end()
    return out


def normalize_icon_file(path):
    """Сохранить выбранную пользователем картинку в едином стиле; вернуть имя файла."""
    ensure_dirs()
    src = str(path or "")
    if not os.path.isfile(src):
        raise ValueError("Файл иконки не найден")
    if src.lower().endswith(".svg"):
        r = QSvgRenderer(src)
        if not r.isValid():
            raise ValueError("Некорректный SVG")
        img = QImage(ICON_PX * 4, ICON_PX * 4, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        r.render(p)
        p.end()
    else:
        img = QImage(src)
        if img.isNull():
            raise ValueError("Не удалось прочитать изображение")
    out = _rounded_base(img)
    name = uuid.uuid4().hex[:16] + ".png"
    dest = os.path.join(paths.SERVICE_ICONS, name)
    if not out.save(dest, "PNG"):
        raise ValueError("Не удалось сохранить иконку")
    _BASE_CACHE.pop("file:" + name, None)
    for k in list(_PIXMAP_CACHE):
        if k[1] == "file:" + name:
            _PIXMAP_CACHE.pop(k, None)
    return name


def _base_image(icon_key):
    if icon_key in _BASE_CACHE:
        return _BASE_CACHE[icon_key]
    img = QImage()
    if icon_key.startswith("preset:"):
        svg = PRESET_SVGS.get(icon_key.split(":", 1)[1])
        if svg:
            r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            img = QImage(ICON_PX * 4, ICON_PX * 4, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            r.render(p)
            p.end()
    elif icon_key.startswith("file:"):
        fp = os.path.join(paths.SERVICE_ICONS, icon_key[5:])
        if os.path.isfile(fp):
            img = QImage(fp)
    if img.isNull():
        # Заглушка с первой буквой
        img = QImage(ICON_PX * 4, ICON_PX * 4, QImage.Format_ARGB32)
        img.fill(QColor("#3a2c2c"))
        p = QPainter(img)
        p.setPen(QColor("#d9a856"))
        p.setFont(p.font())
        p.drawText(img.rect(), Qt.AlignCenter, "✦")
        p.end()
    out = _rounded_base(img)
    _BASE_CACHE[icon_key] = out
    return out


def icon_pixmap(icon_key, state="idle"):
    """Вернуть QPixmap 72x72 (DPR 2) для одного из трёх состояний."""
    key = (icon_key or "preset:telegram", state)
    if key in _PIXMAP_CACHE:
        return _PIXMAP_CACHE[key]
    img = _base_image(key[0]).copy()
    if state == "offline":
        gray, alpha = 1.0, 0.32
    elif state == "idle":
        gray, alpha = 0.72, 0.82
    else:
        gray, alpha = 0.0, 1.0
    if gray > 0 or alpha < 1:
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                a = int(c.alpha() * alpha)
                if a == 0 or c.alpha() == 0:
                    img.setPixelColor(x, y, QColor(0, 0, 0, 0))
                    continue
                lum = int(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
                r = int(c.red() * (1 - gray) + lum * gray)
                g = int(c.green() * (1 - gray) + lum * gray)
                b = int(c.blue() * (1 - gray) + lum * gray)
                img.setPixelColor(x, y, QColor(r, g, b, a))
    if state == "active":
        from PySide6.QtGui import QPen
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        # Индикатор активной сессии в правом верхнем углу
        p.setPen(QPen(QColor("#1a1414"), 2.0))
        p.setBrush(QColor(ACTIVE_COLOR))
        p.drawEllipse(ICON_PX - 19, 1, 17, 17)
        p.end()
    pix = QPixmap.fromImage(img)
    pix.setDevicePixelRatio(2.0)
    _PIXMAP_CACHE[key] = pix
    return pix


def icon_qicon(icon_key, state="idle"):
    return QIcon(icon_pixmap(icon_key, state))


def clear_icon_cache():
    _BASE_CACHE.clear()
    _PIXMAP_CACHE.clear()


def auth_domains(service_url):
    """Основной и связанные домены, на которых сервис может выставить сессию."""
    base = base_domain(service_url)
    if not base:
        return ()
    roots = (base,) + RELATED_DOMAINS.get(base, ())
    return tuple(dict.fromkeys(r.lower().strip(".") for r in roots if r))


def is_auth_cookie_fields(domain, name, value, service_url):
    """Эвристика: является ли cookie авторизационным для сервиса (включая .vk.ru / id.vk.ru)."""
    domain = str(domain or "").lower().strip(".")
    allowed = auth_domains(service_url)
    if not domain or not any(domain == root or domain.endswith("." + root) for root in allowed):
        return False
    name = str(name or "").lower()
    if not name or not value:
        return False
    return any(h in name for h in AUTH_COOKIE_HINTS)


def has_auth_cookie(service_url, cookie_fields):
    for domain, name, value in cookie_fields:
        if is_auth_cookie_fields(domain, name, value, service_url):
            return True
    return False


def is_auth_cookie(cookie, service_url):
    return is_auth_cookie_fields(
        cookie.domain(), bytes(cookie.name() or b"").decode("utf-8", "ignore"),
        bytes(cookie.value() or b""), service_url)


def is_auth_page_url(url, service_url):
    """Страница OAuth/QR-входа или смежный домен авторизации сервиса."""
    low = str(url or "").lower()
    if not low:
        return False
    if any(h in low for h in AUTH_URL_HINTS):
        return True
    from PySide6.QtCore import QUrl
    host = QUrl(low).host().lower().strip(".")
    base = base_domain(low)
    others = [d for d in auth_domains(service_url) if d != base_domain(service_url)]
    if others and (host in others or any(host.endswith("." + o) for o in others)):
        return True
    return False
