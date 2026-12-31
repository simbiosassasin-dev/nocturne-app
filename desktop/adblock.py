"""Встроенный блокировщик рекламы (AdBlock) мини-браузера сервисов.

Два уровня защиты:
1. Сетевой — QWebEngineUrlRequestInterceptor режет запросы к рекламным
   и трекерным доменам (an.yandex.ru, adfox.ru, doubleclick.net,
   googlesyndication.com, mc.yandex.ru, top-fwz1.mail.ru и др.).
2. Косметический — QWebEngineScript скрывает рекламные блоки на странице
   (#ads_left, .ads_ads_box, [data-ad-view], блоки с пометкой «РЕКЛАМА»
   на vk.ru и других сервисах), включая подгружаемые динамически.

Чистые функции и константы не требуют запущенного QtWebEngine; классы
QtWebEngine создаются лениво (как в service_ui).
"""
from urllib.parse import urlsplit

ADBLOCK_SCRIPT_NAME = "nocturne-adblock-cosmetic"

# Домены рекламы/аналитики: блокируются сам хост и все его поддомены.
# Авторизация (id.vk.ru, passport.yandex.ru и т.п.) сюда не входит.
ADBLOCK_DOMAINS = (
    "an.yandex.ru",
    "adfox.ru",
    "doubleclick.net",
    "googlesyndication.com",
    "mc.yandex.ru",
    "top-fwz1.mail.ru",
    "yandexadexchange.net",
    "googleadservices.com",
    "googletagservices.com",
    "adnxs.com",
    "adsrvr.org",
    "criteo.com",
    "criteo.net",
    "taboola.com",
    "outbrain.com",
    "mradx.net",
    "ads.mail.ru",
    "ad.mail.ru",
)

# Характерные пути рекламных выдач на сторонних CDN.
ADBLOCK_PATH_PARTS = (
    "/pagead/",
    "adsbygoogle",
    "/adfox/",
)

# CSS-селекторы рекламных блоков (в т.ч. VK: #ads_left, .ads_ads_box,
# [data-ad-view] и рекламные посты).
ADBLOCK_SELECTORS = (
    "#ads_left",
    ".ads_ads_box",
    "[data-ad-view]",
    "#ads_right",
    ".ads_right",
    ".adsbygoogle",
    "ins.adsbygoogle",
    "[data-ad-slot]",
    ".adfox_container",
    "iframe[src*='adfox.ru']",
    "iframe[src*='googlesyndication.com']",
    "iframe[src*='doubleclick.net']",
    "iframe[src*='an.yandex.ru']",
)

STYLE_ID = "nocturne-adblock-style"


def is_ad_url(url):
    """True, если URL принадлежит рекламному домену или рекламной выдаче."""
    if url is None:
        return False
    if hasattr(url, "toString"):           # QUrl
        url = url.toString()
    s = str(url).strip().lower()
    if not s or s.startswith(("about:", "data:", "blob:", "chrome:")):
        return False
    try:
        parts = urlsplit(s)
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    for domain in ADBLOCK_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return True
    path = parts.path or ""
    return any(part in path for part in ADBLOCK_PATH_PARTS)


def adblock_css():
    """CSS правило скрытия рекламных селекторов."""
    return ",\n".join(ADBLOCK_SELECTORS) + " { display: none !important; }"


def adblock_js():
    """Косметический JS: стиль + скрытие блоков с пометкой «РЕКЛАМА» + observer."""
    return r"""(function() {
    try {
        var STYLE_ID = %r;
        var oldStyle = document.getElementById(STYLE_ID);
        if (oldStyle && oldStyle.parentNode) oldStyle.parentNode.removeChild(oldStyle);
        if (window.__nocturneAdBlockObserver) {
            try { window.__nocturneAdBlockObserver.disconnect(); } catch (e) {}
            window.__nocturneAdBlockObserver = null;
        }

        function injectStyle() {
            var st = document.getElementById(STYLE_ID);
            if (!st) {
                st = document.createElement('style');
                st.id = STYLE_ID;
                st.type = 'text/css';
                (document.head || document.documentElement).appendChild(st);
            }
            st.textContent = %r;
        }

        function isAdLabel(el) {
            if (!el || el.nodeType !== 1) return false;
            if (el.getAttribute('data-nocturne-adblock') === '1') return false;
            var aria = (el.getAttribute('aria-label') || '').toUpperCase();
            if (aria === 'РЕКЛАМА' || aria.indexOf('РЕКЛАМН') === 0) return true;
            if (el.children && el.children.length > 2) return false;
            var t = (el.textContent || '').replace(/\s+/g, ' ').trim();
            if (!t || t.length > 24) return false;
            var u = t.toUpperCase();
            return u === 'РЕКЛАМА' || u.indexOf('РЕКЛАМА ·') === 0 ||
                   u.indexOf('РЕКЛАМА·') === 0 || u.indexOf('РЕКЛАМА ') === 0;
        }

        function hideLabelAds() {
            if (!document.documentElement) return;
            var nodes = document.querySelectorAll('span, div, a, small, b');
            for (var i = 0; i < nodes.length; i++) {
                var el = nodes[i];
                if (!isAdLabel(el)) continue;
                var box = null;
                if (el.closest) {
                    box = el.closest('.post, .wall_item, .feed_item, article, [data-post-id], .ads_ads_box, .Post, [class*="ad_item"], [class*="AdItem"], [data-ad-view]');
                }
                var target = (box && box !== document.body && box !== document.documentElement) ? box : el;
                if (target.getAttribute('data-nocturne-adblock') !== '1') {
                    target.setAttribute('data-nocturne-adblock', '1');
                    target.style.setProperty('display', 'none', 'important');
                }
            }
        }

        function run() {
            injectStyle();
            hideLabelAds();
        }

        run();
        var timer = null;
        var obs = new MutationObserver(function() {
            if (timer) clearTimeout(timer);
            timer = setTimeout(run, 450);
        });
        if (document.documentElement) {
            obs.observe(document.documentElement, {childList: true, subtree: true});
        }
        window.__nocturneAdBlockObserver = obs;
        return true;
    } catch (e) {
        return false;
    }
})();""" % (STYLE_ID, adblock_css())


def adblock_cleanup_js():
    """JS снятия косметической блокировки (при выключении AdBlock)."""
    return r"""(function() {
    try {
        if (window.__nocturneAdBlockObserver) {
            try { window.__nocturneAdBlockObserver.disconnect(); } catch (e) {}
            window.__nocturneAdBlockObserver = null;
        }
        var st = document.getElementById(%r);
        if (st && st.parentNode) st.parentNode.removeChild(st);
        var marked = document.querySelectorAll('[data-nocturne-adblock="1"]');
        for (var i = 0; i < marked.length; i++) {
            marked[i].style.removeProperty('display');
            marked[i].removeAttribute('data-nocturne-adblock');
        }
        return true;
    } catch (e) {
        return false;
    }
})();""" % STYLE_ID


# Предсобранные строки для тестов и быстрого доступа
ADBLOCK_JS = adblock_js()
ADBLOCK_CLEANUP_JS = adblock_cleanup_js()

_InterceptorCls = None


def adblock_interceptor_class():
    """Ленивый класс QWebEngineUrlRequestInterceptor."""
    global _InterceptorCls
    if _InterceptorCls is None:
        from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

        class AdBlockInterceptor(QWebEngineUrlRequestInterceptor):
            """Перехватчик сетевых запросов: блокирует рекламу и трекеры."""

            def interceptRequest(self, info):
                try:
                    if is_ad_url(info.requestUrl()):
                        info.block(True)
                except Exception:
                    pass

        AdBlockInterceptor.__name__ = "AdBlockInterceptor"
        _InterceptorCls = AdBlockInterceptor
    return _InterceptorCls


def build_adblock_script():
    """Настроенный QWebEngineScript для профиля браузера сервисов."""
    from PySide6.QtWebEngineCore import QWebEngineScript

    script = QWebEngineScript()
    script.setName(ADBLOCK_SCRIPT_NAME)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
    script.setRunsOnSubFrames(False)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setSourceCode(ADBLOCK_JS)
    return script
