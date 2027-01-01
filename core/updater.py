"""Проверка обновлений и выбор/откат прошлых версий через GitHub Releases."""
import json
import os
import platform
import re
import subprocess
import sys
import urllib.request

from . import paths

REPO = "simbiosassasin-dev/nocturne-app"
API_RELEASES = f"https://github.com{REPO}/releases?per_page=20"


def current_platform_asset():
    """Возвращает имя файла установщика для текущей ОС."""
    if hasattr(sys, "getandroidapilevel") or "ANDROID_ROOT" in os.environ:
        return "Nocturne.apk"
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "Nocturne-Setup-x64.exe"
    if sys_name == "linux":
        return "nocturne_amd64.deb"
    return "Nocturne-Setup-x64.exe"


def installed_build_info():
    """Читает метаданные текущей установленной сборки (если записаны при сборке)."""
    candidates = [
        os.path.join(os.path.dirname(os.path.realpath(__file__)), "build_info.json"),
        os.path.join(paths.home_dir(), "build_info.json"),
    ]
    for p in candidates:
        try:
            if os.path.isfile(p):
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
    return {"sha": "", "tag": "local", "date": ""}


def fetch_releases(timeout=10):
    """Загружает список сборок (актуальную + прошлые версии) для текущей ОС."""
    asset_name = current_platform_asset()
    req = urllib.request.Request(
        API_RELEASES,
        headers={"User-Agent": "Nocturne-Updater/1.0", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8", "ignore"))
    out = []
    for rel in raw or []:
        if rel.get("draft"):
            continue
        target_asset = None
        for a in rel.get("assets") or []:
            if a.get("name") == asset_name:
                target_asset = a
                break
        if not target_asset:
            continue
        body = str(rel.get("body") or "")
        m = re.search(r"`([0-9a-f]{7,40})`", body)
        sha = m.group(1) if m else ""
        out.append({
            "tag": str(rel.get("tag_name") or ""),
            "name": str(rel.get("name") or rel.get("tag_name") or "Сборка"),
            "published_at": str(rel.get("published_at") or "")[:10],
            "sha": sha,
            "body": body,
            "asset_name": asset_name,
            "download_url": str(target_asset.get("browser_download_url") or ""),
            "size": int(target_asset.get("size") or 0),
            "is_latest": str(rel.get("tag_name") or "") == "latest-apk",
        })
    return out


def download_release_asset(release_item, on_progress=None, timeout=60):
    """Скачивает выбранный установщик (обновление или откат) в папку загрузок Nocturne."""
    url = str((release_item or {}).get("download_url") or "")
    if not url:
        raise ValueError("Нет ссылки на файл для текущей платформы")
    dl_dir = os.path.join(paths.home_dir(), "updates")
    os.makedirs(dl_dir, exist_ok=True)
    tag = re.sub(r"[^a-zA-Z0-9._-]", "_", str(release_item.get("tag") or "build"))
    base_name = str(release_item.get("asset_name") or current_platform_asset())
    dest = os.path.join(dl_dir, f"{tag}_{base_name}")
    tmp = dest + ".part"

    req = urllib.request.Request(url, headers={"User-Agent": "Nocturne-Updater/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or release_item.get("size") or 0)
        done = 0
        with open(tmp, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if callable(on_progress):
                    on_progress(done, total)
    os.replace(tmp, dest)
    return dest


def launch_installer(file_path):
    """Запускает скачанный установщик на Windows / Linux / Android."""
    p = os.path.abspath(str(file_path))
    if not os.path.isfile(p):
        raise FileNotFoundError(p)
    sys_name = platform.system().lower()
    if sys_name == "windows":
        os.startfile(p)
        return True
    if sys_name == "linux":
        if p.endswith(".deb"):
            subprocess.Popen(["xdg-open", p], start_new_session=True)
            return True
    return False
