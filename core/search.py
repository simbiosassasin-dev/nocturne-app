"""Поиск треков: Deezer, yt-dlp, прямые ссылки и страницы (общий для ПК и телефона)."""
import html as htmlmod
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

from . import paths, store


def http_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def fetch_text(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def parse_duration_iso(s):
    if not isinstance(s, str):
        return 0
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", s.strip())
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def parse_duration_text(s):
    if not isinstance(s, str):
        return 0
    m = re.match(r"^(\d+):(\d{1,2})(?::(\d{1,2}))?$", s.strip())
    if not m:
        return 0
    if m.group(3) is None:
        return int(m.group(1)) * 60 + int(m.group(2))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def search_deezer(q):
    url = "https://api.deezer.com/search?q=" + urllib.parse.quote(q) + "&limit=12"
    try:
        d = http_json(url, timeout=12)
    except Exception:
        return []
    items = []
    for t in d.get("data", []) or []:
        title = t.get("title") or "Без названия"
        artist = ((t.get("artist") or {}).get("name")) or ""
        dur = int(t.get("duration") or 0)
        preview = t.get("preview") or ""
        tid = str(t.get("id") or "")
        cover = ((t.get("album") or {}).get("cover_medium")) or ((t.get("album") or {}).get("cover")) or ""
        full_query = (artist + " - " + title).strip(" -")
        items.append({
            "id": "dz:" + tid,
            "title": title,
            "artist": artist,
            "dur": dur,
            "url": preview or full_query,
            "thumb": cover,
            "source": "deezer",
            "q": full_query,
            "preview": preview,
            "page": t.get("link") or "",
        })
    return items[:10]


def _run_ytdlp_search(expr, source_name, limit=25, extra_args=None):
    cmd = ["yt-dlp", "--flat-playlist", "-j", "--no-warnings", "--skip-download"]
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(expr)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=28)
    except Exception:
        return []
    items = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        vid = str(d.get("id") or "")
        title = str(d.get("title") or "Без названия").strip()
        artist = str(d.get("uploader") or d.get("channel") or d.get("artist") or "").strip()
        dur_raw = d.get("duration")
        dur = int(dur_raw) if isinstance(dur_raw, (int, float)) else 0
        # Отсекаем короткие огрызки/тизеры (< 35 сек), если длительность известна
        if 0 < dur < 35:
            continue
        url = str(d.get("url") or d.get("webpage_url") or "")
        if not url and vid and source_name == "youtube":
            url = f"https://www.youtube.com/watch?v={vid}"
        if url and not url.startswith("http") and source_name == "youtube":
            url = "https://www.youtube.com/watch?v=" + url
        if not url:
            continue
        items.append({
            "id": f"{source_name[:2]}:{vid or url}",
            "title": title,
            "artist": artist,
            "dur": dur,
            "url": url,
            "thumb": str(d.get("thumbnail") or ""),
            "source": source_name,
            "q": (artist + " - " + title).strip(" -"),
            "preview": "",
            "page": url,
        })
    return items[:limit]


def search_ytdlp(q):
    extra = ["--match-filter", "duration < 900"]
    cookie_path = os.path.join(os.path.dirname(paths.CACHE_MAP), "yt_cookies.txt")
    if os.path.exists(cookie_path) and os.path.getsize(cookie_path) > 0:
        extra.extend(["--cookies", cookie_path])
    return _run_ytdlp_search(
        f"ytsearch25:{q}",
        "youtube",
        limit=25,
        extra_args=extra,
    )


def search_soundcloud(q):
    return _run_ytdlp_search(f"scsearch20:{q}", "soundcloud", limit=20)


def _extract_muzofond_playlists(html_text):
    """Извлекает альбомы и подборки со страницы артиста/поиска muzofond.fm."""
    playlists = []
    seen = set()
    m_sec = re.search(r'Рекомендуемые альбомы[\s\S]{0,40000}?(?=<div class="module-|<footer|$)', html_text, re.I)
    zone = m_sec.group(0) if m_sec else html_text
    for m in re.finditer(
        r'<a[^>]+href=["\']((?:https?://muzofond\.fm)?/(?:collections/)?(?:albums|collections|playlists|radio)/[^"\']+)["\'][^>]*>([\s\S]*?)</a>',
        zone,
        re.I,
    ):
        raw_href = htmlmod.unescape(m.group(1)).strip()
        if raw_href.startswith("http"):
            href = urllib.parse.urlsplit(raw_href).path
        else:
            href = raw_href
        if not href or href in seen or href.rstrip("/") in ("/collections/albums", "/collections/radio", "/albums"):
            continue
        inner = m.group(2)
        m_img = re.search(r'<img[^>]+(?:data-src|src)=["\']([^"\']+)["\']', inner, re.I)
        thumb = m_img.group(1).strip() if m_img else ""
        if thumb.startswith("/"):
            thumb = "https://muzofond.fm" + thumb
        title = htmlmod.unescape(re.sub(r"<[^>]+>", " ", inner)).strip()
        if not title:
            m_alt = re.search(r'alt=["\']([^"\']+)["\']', inner, re.I)
            title = htmlmod.unescape(m_alt.group(1)).strip() if m_alt else ""
        title = re.sub(r"\s+", " ", title)
        if not title or len(title) < 2 or title.lower() == "ещё":
            continue
        seen.add(href)
        playlists.append({
            "title": title,
            "url": "https://muzofond.fm" + urllib.parse.quote(href, safe="/:%"),
            "thumb": thumb,
        })
    return playlists[:40]

def parse_muzofond_collection(page_url, html_text):
    items = []
    seen = set()
    # Разбиваем строго по открывающим тегам карточек треков <li class="item"
    chunks = re.split(r'(?=<li[^>]+class=["\'][^"\']*\bitem\b[^"\']*["\'])', html_text, flags=re.I)
    for chunk in chunks[1:]:
        head_tag = chunk.split(">", 1)[0] + ">"
        m_url = re.search(r'\bdata-url=["\']([^"\']+)["\']', chunk, re.I)
        if not m_url:
            continue
        stream = htmlmod.unescape(m_url.group(1)).strip()
        if not stream or stream in seen or "/collections/" in stream:
            continue
        if stream.startswith("/"):
            stream = "https://muzofond.fm" + stream
        seen.add(stream)

        md = re.search(r'\bdata-duration=["\'](\d+)["\']', head_tag, re.I)
        dur = int(md.group(1)) if md else 0

        m_img = re.search(r'\bdata-img=["\']([^"\']+)["\']', head_tag, re.I)
        thumb = m_img.group(1).strip() if m_img else ""
        if thumb.startswith("/"):
            thumb = "https://muzofond.fm" + thumb

        artist = ""
        title = ""
        m_tt = re.search(r'<div[^>]+class=["\'][^"\']*trackTitle[^"\']*["\'][^>]*>([\s\S]*?)</div>', chunk, re.I)
        if m_tt:
            tt_html = m_tt.group(1)
            spans = [re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
                     for s in re.findall(r'<(?:span|a)[^>]*>([\s\S]*?)</(?:span|a)>', tt_html, re.I)]
            spans = [s for s in spans if s and s not in ("—", "-")]
            if len(spans) >= 2:
                artist, title = spans[0], spans[1]
            elif len(spans) == 1:
                raw = spans[0]
                if " — " in raw:
                    artist, title = [x.strip() for x in raw.split(" — ", 1)]
                elif " - " in raw:
                    artist, title = [x.strip() for x in raw.split(" - ", 1)]
                else:
                    title = raw

        if not title:
            title = "Трек"
        artist = re.sub(r"\s+", " ", artist)
        title = re.sub(r"\s+", " ", title)
        full_q = (artist + " - " + title).strip(" -")

        items.append({
            "id": "muzofond:" + str(abs(hash(stream))),
            "title": title,
            "artist": artist or "Muzofond",
            "dur": dur,
            "url": stream,
            "direct_url": stream,
            "thumb": thumb,
            "source": "muzofond",
            "q": full_q,
            "preview": stream,
            "page": page_url,
        })
    return items

def _suggest_artist_name(q_clean):
    """Исправляет опечатки (Playintheangel -> Playingtheangel) и переводит псевдонимы."""
    # 1. Каталог iTunes
    try:
        u = "https://" + "itunes." + "apple." + f"com/search?term={urllib.parse.quote(q_clean)}&media=music&entity=musicArtist&limit=3&country=ru"
        d = http_json(u, timeout=4) or {}
        res = d.get("results") or []
        if res and res[0].get("artistName"):
            return str(res[0]["artistName"]).strip()
    except Exception:
        pass
    # 2. Автоисправление опечаток через YouTube Suggest
    try:
        u2 = f"https://google.com{urllib.parse.quote(q_clean)}"
        arr = http_json(u2, timeout=4) or []
        if isinstance(arr, list) and len(arr) > 1 and isinstance(arr[1], list) and arr[1]:
            cand = str(arr[1][0]).strip()
            if cand and cand.lower() != q_clean.lower():
                return cand
    except Exception:
        pass
    return ""

def search_muzofond(q, _retry=True):
    q_clean = (q or "").strip()
    if not q_clean:
        return []
    if q_clean.startswith("http") and "muzofond.fm/collections/" in q_clean:
        target_urls = [q_clean]
    else:
        slug_low = urllib.parse.quote(q_clean.lower())
        slug_raw = urllib.parse.quote(q_clean)
        target_urls = [
            "https://muzofond.fm" + "/collections/artists/" + slug_low,
            "https://muzofond.fm" + "/collections/artists/" + slug_raw,
            "https://muzofond.fm" + "/search/" + slug_raw,
        ]

    items = []
    playlists = []
    seen_urls = set()
    for url in target_urls:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        try:
            html_text = fetch_text(url, timeout=12)
        except Exception:
            html_text = ""
        if not html_text:
            continue
        if "/search/" in url:
            m_art = re.search(r'href=["\'](/collections/artists/[^"\']+)["\']', html_text, re.I)
            if m_art:
                art_url = "https://muzofond.fm" + urllib.parse.quote(htmlmod.unescape(m_art.group(1)), safe="/:%")
                try:
                    art_html = fetch_text(art_url, timeout=12)
                    if art_html:
                        html_text = art_html
                        url = art_url
                except Exception:
                    pass
        parsed = parse_muzofond_collection(url, html_text)
        pls = _extract_muzofond_playlists(html_text)
        if parsed:
            items = parsed
            playlists = pls
            # Проверяем, есть ли 2-я страница у артиста (/collections/artists/.../2 или ?page=2)
            m_p2 = re.search(r'href=["\'](/collections/artists/[^"\']+(?:/2|\?page=2))["\']', html_text, re.I)
            if m_p2:
                p2_url = "https://muzofond.fm" + urllib.parse.quote(htmlmod.unescape(m_p2.group(1)), safe="/:?=%")
                try:
                    html_p2 = fetch_text(p2_url, timeout=10)
                    if html_p2:
                        seen_streams = {x["url"] for x in items}
                        for extra_it in parse_muzofond_collection(p2_url, html_p2):
                            if extra_it["url"] not in seen_streams:
                                items.append(extra_it)
                                seen_streams.add(extra_it["url"])
                except Exception:
                    pass
            break

    if not items and _retry and not q_clean.startswith("http"):
        fixed = _suggest_artist_name(q_clean)
        if fixed and fixed.lower() != q_clean.lower():
            return search_muzofond(fixed, _retry=False)

    try:
        store.save_json(paths.r("muzofond-playlists.json"), playlists)
    except Exception:
        pass

    out = []
    for it in items:
        dur = int(it.get("dur") or 0)
        if 0 < dur < 35:
            continue
        d = dict(it)
        d["source"] = "muzofond"
        out.append(d)
    return out[:200]

def parse_generic_audio_page(page_url, html_text):
    items = []
    urls = re.findall(r'https?://[^\s"\'<>]+?\.(?:mp3|m4a|ogg|wav)(?:\?[^\s"\'<>]*)?', html_text, re.I)
    seen = set()
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        name = urllib.parse.unquote(u.rsplit("/", 1)[-1].split("?")[0]) or "Аудио"
        items.append({
            "id": "url:" + str(abs(hash(u)) % 10**8),
            "title": name, "artist": "Со страницы", "dur": 0,
            "url": u, "thumb": "", "source": "page",
            "q": name, "preview": u, "page": page_url,
        })
        if len(items) >= 30:
            break
    if not items:
        for u in re.findall(r'<audio[^>]+src=["\']([^"\']+)["\']', html_text, re.I):
            if u.startswith("/"):
                p = urllib.parse.urlsplit(page_url)
                u = f"{p.scheme}://{p.netloc}{u}"
            if u in seen:
                continue
            seen.add(u)
            name = urllib.parse.unquote(u.rsplit("/", 1)[-1].split("?")[0]) or "Аудио"
            items.append({"id": "url:" + str(abs(hash(u)) % 10**8), "title": name,
                          "artist": "Со страницы", "dur": 0, "url": u, "thumb": "",
                          "source": "page", "q": name, "preview": u, "page": page_url})
    return items


def resolve_muzofond_track(page_url, html_text=None):
    try:
        if html_text is None:
            html_text = fetch_text(page_url, timeout=15)
        m = re.search(r'data-url="([^"]+)"', html_text)
        stream = m.group(1) if m else ""
        title = artist = ""
        mt = re.search(r'data-title="([^"]*)"', html_text)
        ma = re.search(r'data-artist="([^"]*)"', html_text)
        if mt:
            title = htmlmod.unescape(mt.group(1))
        if ma:
            artist = htmlmod.unescape(ma.group(1))
        if not title:
            m2 = re.search(r"<h1[^>]*>(.*?)</h1>", html_text, re.S)
            if m2:
                title = htmlmod.unescape(re.sub("<[^>]+>", "", m2.group(1))).strip()
        dur = 0
        md = re.search(r'"duration"\s*:\s*"([^"]+)"', html_text)
        if md:
            dur = parse_duration_iso(md.group(1))
        if not stream:
            return None
        return {
            "id": "muzofond:" + page_url.rstrip("/").split("/")[-1],
            "title": title or "Трек", "artist": artist or "Muzofond", "dur": dur,
            "url": stream, "thumb": "", "source": "muzofond",
            "q": (artist + " - " + title).strip(" -"), "preview": stream, "page": page_url,
        }
    except Exception:
        return None


def resolve_url_mode(q):
    if "muzofond.fm/collections/" in q:
        try:
            html_text = fetch_text(q, timeout=12)
            pls = _extract_muzofond_playlists(html_text)
            if pls:
                store.save_json(paths.r("muzofond-playlists.json"), pls)
            items = parse_muzofond_collection(q, html_text)
            if items:
                return items
        except Exception:
            pass
    try:
        html_text = fetch_text(q, timeout=20)
    except Exception:
        html_text = ""
    if "muzofond.fm" in q and html_text:
        if "/collections/" in q or '"MusicGroup"' in html_text:
            items = parse_muzofond_collection(q, html_text)
            if items:
                store.text_write(paths.QUERY, "Страница: " + (items[0].get("artist") or q))
                return items
        if "/track/" in q:
            item = resolve_muzofond_track(q, html_text)
            if item:
                store.text_write(paths.QUERY, item.get("title") or q)
                return [item]
    if html_text:
        items = parse_generic_audio_page(q, html_text)
        if items:
            store.text_write(paths.QUERY, "Страница: " + urllib.parse.urlsplit(q).netloc)
            return items
    item = {"id": "url", "title": q, "artist": "Прямая ссылка", "dur": 0,
            "url": q, "thumb": "", "source": "url", "q": q, "preview": q, "page": q}
    try:
        r = subprocess.run(["yt-dlp", "-j", "--no-warnings", "--skip-download", q],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip():
            d = json.loads(r.stdout.splitlines()[0])
            item["title"] = d.get("title") or q
            item["artist"] = d.get("uploader") or d.get("channel") or d.get("artist") or "Ссылка"
            item["id"] = d.get("id") or "url"
            dur = d.get("duration")
            item["dur"] = int(dur) if isinstance(dur, (int, float)) else 0
    except Exception:
        pass
    store.text_write(paths.QUERY, item.get("title") or q)
    return [item]


def search_apple_music(q):
    d = {}
    for cc in ("ru", "us"):
        url = "https://" + "itunes." + "apple." + f"com/search?term={urllib.parse.quote(q)}&media=music&entity=song&limit=25&country={cc}"
        try:
            d = http_json(url, timeout=12) or {}
            if d.get("results"):
                break
        except Exception:
            continue
    out = []
    for t in (d.get("results") or []):
        title = str(t.get("trackName") or "").strip()
        artist = str(t.get("artistName") or "").strip()
        if not title:
            continue
        dur = int((t.get("trackTimeMillis") or 0) // 1000)
        if 0 < dur < 35:
            continue
        tid = str(t.get("trackId") or "")
        full_q = (artist + " - " + title).strip(" -")
        out.append({
            "id": "am:" + tid,
            "title": title,
            "artist": artist,
            "dur": dur,
            "url": "resolve://apple/" + urllib.parse.quote(full_q),
            "thumb": str(t.get("artworkUrl100") or ""),
            "source": "apple music",
            "q": full_q,
            "preview": "",
            "page": str(t.get("trackViewUrl") or ""),
        })
    return out[:20]


def search_yandex_music(q):
    url = "https://" + "music.yandex.ru" + "/handlers/music-search.jsx?text=" + urllib.parse.quote(q) + "&type=tracks&lang=ru"
    try:
        d = http_json(url, timeout=12)
    except Exception:
        return []
    tracks = (((d.get("tracks") or {}).get("items")) or [])
    out = []
    for t in tracks:
        title = str(t.get("title") or "").strip()
        arts = [str(a.get("name") or "").strip() for a in (t.get("artists") or []) if a.get("name")]
        artist = ", ".join(arts)
        if not title:
            continue
        dur = int((t.get("durationMs") or 0) // 1000)
        if 0 < dur < 35:
            continue
        tid = str(t.get("id") or "")
        full_q = (artist + " - " + title).strip(" -")
        out.append({
            "id": "ym:" + tid,
            "title": title,
            "artist": artist,
            "dur": dur,
            "url": "resolve://yandex/" + urllib.parse.quote(full_q),
            "thumb": "",
            "source": "яндекс музыка",
            "q": full_q,
            "preview": "",
            "page": f"https://yandex.ru{tid}" if tid else "",
        })
    return out[:20]


def search_vk_music(q):
    # Ищем по открытым индексам через рабочее зеркало mp3party.net
    url = urllib.parse.urljoin("https://mp3party.net", "/search?q=") + urllib.parse.quote(q)
    try:
        html_text = fetch_text(url, timeout=12)
    except Exception:
        html_text = ""
    if not html_text:
        return []
    blocks = re.findall(r'<div[^>]+class=["\'][^"\']*track__user-panel[^"\']*["\'][^>]*>', html_text, re.I)
    out = []
    seen = set()
    for tag in blocks:
        m_title = re.search(r'data-js-song-title=["\']([^"\']+)["\']', tag, re.I)
        m_artist = re.search(r'data-js-artist-name=["\']([^"\']+)["\']', tag, re.I)
        m_url = re.search(r'data-js-url=["\']([^"\']+)["\']', tag, re.I)
        if not m_title:
            continue
        title = htmlmod.unescape(m_title.group(1)).strip()
        artist = htmlmod.unescape(m_artist.group(1)).strip() if m_artist else q
        direct_url = htmlmod.unescape(m_url.group(1)).strip() if m_url else ""
        if not title or len(title) < 2:
            continue
        key = f"{artist.lower()}:{title.lower()}"
        if key in seen:
            continue
        seen.add(key)
        full_q = (artist + " - " + title).strip(" -")
        out.append({
            "id": "vk:" + str(abs(hash(key))),
            "title": title,
            "artist": artist,
            "dur": 0,
            "url": "resolve://vk/" + urllib.parse.quote(full_q),
            "direct_url": direct_url,
            "thumb": "",
            "source": "вк музыка",
            "q": full_q,
            "preview": "",
            "page": "",
        })
    return out[:15]

def save_results(items, query=""):
    store.save_json(paths.RESULTS, items)
    # совместимость со старым интерфейсом OWL
    try:
        store.save_json(os.path.join(paths.LEGACY_TMP, "omusic-results.json"), items)
        if query is not None:
            store.text_write(os.path.join(paths.LEGACY_TMP, "omusic-query.txt"), query)
    except Exception:
        pass


def search(q):
    q = (q or "").strip()
    if not q:
        store.text_write(paths.QUERY, "")
        save_results([], "")
        return []
    if q.startswith("http://") or q.startswith("https://"):
        items = resolve_url_mode(q)
        save_results(items, store.text_read(paths.QUERY, q) or q)
        return items
    q = q[:120]
    store.text_write(paths.QUERY, q)

    items = search_muzofond(q) or []
    save_results(items, q)
    return items
