# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec для десктопного Nocturne (Windows x64 / Linux x86_64).

Сборка (из корня репозитория):
    pyinstaller packaging/nocturne.spec --noconfirm

Результат:
    dist/Nocturne/Nocturne(.exe) + каталог _internal со всеми ресурсами.
Все ассеты (иконки, стикеры, паки, UI-SVG) кладутся в assets/ внутри бандла;
core/assets_registry.repo_root() умеет находить их в _internal / рядом с exe.
"""
import os

from PyInstaller.utils.hooks import collect_submodules

SPEC_DIR = os.path.abspath(SPECPATH)  # noqa: F821 (внедряется PyInstaller)
ROOT = os.path.abspath(os.path.join(SPEC_DIR, ".."))

# Ресурсы приложения: иконка, стикеры, паки, SVG.
datas = [
    (os.path.join(ROOT, "assets"), "assets"),
]

hiddenimports = []
for pkg in ("core", "desktop"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass
# Ленивые импорты внутри функций PyInstaller обычно находит сам, но фиксируем
# критичные, чтобы сборка была предсказуемой.
hiddenimports += [
    "PIL", "PIL.Image",
    "qrcode",
    "PySide6.QtSvg",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
]

# Мобильный клиент и Flet в десктопный установщик не входят.
excludes = ["flet", "flet_audio", "flet_video", "flet_camera", "phone"]

a = Analysis(
    [os.path.join(SPEC_DIR, "desktop_entry.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Nocturne",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,                 # оконное приложение без консоли
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "assets", "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Nocturne",               # dist/Nocturne/
)
