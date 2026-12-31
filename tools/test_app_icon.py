#!/usr/bin/env python3
"""Проверка единой иконки Nocturne для десктопа и Android.

Задача 2: ярлык APK должен быть тем же артом Hollow Smile, что и десктопная
иконка, а не дефолтным/посторонним плейсхолдером. Проверяем:

* десктопный исходник assets/icon.png (и icon_source.png) на месте;
* phone/assets/icon.png — квадратная RGBA-иконка высокого разрешения и
  визуально совпадает с десктопной (тот же арт);
* в phone/pyproject.toml задан тёмный adaptive_icon_background под цвет краёв
  арта (системная маска не оставит белых полей);
* реальный генератор иконок Flet (flet_platform_assets) собирает из этого
  исходника все 5 mipmap и 5 adaptive-foreground для Android без предупреждений
  о выходе за безопасную зону.

Запуск:
  NOCTURNE_HOME=/tmp/opencode/nocturne_home_icons \\
    python -u tools/test_app_icon.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image  # noqa: E402

fails = []
notes = []


def check(cond, text):
    print(f"[{'ok' if cond else 'FAIL'}] {text}")
    if not cond:
        fails.append(text)


def mean_abs_diff(a, b):
    a = a.convert("RGBA").resize((96, 96), Image.LANCZOS)
    b = b.convert("RGBA").resize((96, 96), Image.LANCZOS)
    pa, pb = list(a.getdata()), list(b.getdata())
    total = 0
    for x, y in zip(pa, pb):
        total += sum(abs(u - v) for u, v in zip(x, y))
    return total / (len(pa) * 4)


def main():
    desktop_icon = os.path.join(ROOT, "assets", "icon.png")
    desktop_source = os.path.join(ROOT, "assets", "icon_source.png")
    phone_icon = os.path.join(ROOT, "phone", "assets", "icon.png")
    pyproject = os.path.join(ROOT, "phone", "pyproject.toml")

    print("\n=== 1. Исходники и файлы иконки ===")
    check(os.path.isfile(desktop_icon), "десктопная assets/icon.png существует")
    check(os.path.isfile(desktop_source), "полноразмерный assets/icon_source.png существует")
    check(os.path.isfile(phone_icon), "мобильная phone/assets/icon.png существует")

    with Image.open(desktop_icon) as im:
        check(im.size[0] == im.size[1] and im.size[0] >= 256,
              f"десктопная иконка квадратная ≥256 ({im.size})")
        check(im.mode == "RGBA", "десктопная иконка с альфа-каналом (RGBA)")
        desktop = im.copy()
    with Image.open(desktop_source) as im:
        check(im.size == (1024, 1024), f"icon_source — 1024×1024 ({im.size})")
    with Image.open(phone_icon) as im:
        check(im.size[0] == im.size[1], f"phone-иконка квадратная ({im.size})")
        check(im.size[0] >= 512, f"phone-иконка высокого разрешения ({im.size})")
        check(im.mode == "RGBA", "phone-иконка RGBA (прозрачные углы)")
        phone = im.copy()

    diff = mean_abs_diff(desktop, phone)
    check(diff < 12.0,
          f"phone-иконка — тот же арт, что и десктопная (mean diff {diff:.2f}/255)")

    # Арт тёмный с красным акцентом: средняя яркость не должна быть высокой
    # (это защищает от случайной подмены на светлый/дефолтный логотип).
    small = phone.convert("RGB").resize((64, 64))
    px = list(small.getdata())
    mean_lum = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in px) / len(px)
    check(mean_lum < 110, f"иконка остаётся тёмной готической ({mean_lum:.0f}/255)")

    print("\n=== 2. Конфигурация мобильной сборки ===")
    txt = open(pyproject, encoding="utf-8").read()
    try:
        import tomllib
        cfg = tomllib.loads(txt)
        bg = (cfg.get("tool", {}).get("flet", {}).get("android", {})
              .get("adaptive_icon_background"))
        deps = " ".join(cfg.get("project", {}).get("dependencies", []))
    except Exception:
        bg = None
        deps = txt
    check(isinstance(bg, str) and bg.lower() == "#090705",
          f"tool.flet.android.adaptive_icon_background = #090705 ({bg!r})")
    check("flet" in deps.lower(), "pyproject по-прежнему зависит от flet")

    print("\n=== 3. Генерация Android mipmap/adaptive через Flet ===")
    try:
        from flet_platform_assets._source import load_source
        from flet_platform_assets._icons import render_icons
        from flet_platform_assets._models import IconOptions
    except Exception as exc:  # pragma: no cover
        print(f"[SKIP] генератор flet_platform_assets недоступен: {exc!r}")
        print("DONE FAILS:", len(fails))
        sys.exit(1 if fails else 0)

    source, pre = load_source(phone_icon)
    result = render_icons(
        source, IconOptions(background=(9, 7, 5)), None,
        platform="android", pre_rendered=pre, derived=True)
    paths = [a.relative_path.replace("\\", "/") for a in result.assets]
    mip = [p for p in paths if "/mipmap-" in p and p.endswith("ic_launcher.png")]
    fg = [p for p in paths if "/drawable-" in p and p.endswith("ic_launcher_foreground.png")]
    check(len(mip) == 5, f"сгенерировано 5 legacy mipmap ({len(mip)})")
    check(len(fg) == 5, f"сгенерировано 5 adaptive-foreground ({len(fg)})")
    for d in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
        check(any(f"mipmap-{d}/ic_launcher.png" in p for p in mip), f"mipmap-{d}")
        check(any(f"drawable-{d}/ic_launcher_foreground.png" in p for p in fg),
              f"foreground drawable-{d}")
    check(not result.warnings, f"генератор не предупреждает о safe-zone/размере: {result.warnings}")

    # Крупнейший legacy и foreground — не пустые и сохраняют тёмную палитру арта.
    biggest = max(result.assets, key=lambda a: a.image.width)
    check(biggest.image.width >= 192, f"крупнейший ресурс ≥192px ({biggest.image.width})")
    rgb = biggest.image.convert("RGB").resize((32, 32))
    lum = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in rgb.getdata()) / 1024
    check(lum < 120, f"сгенерированная иконка тёмная ({lum:.0f}/255)")

    print("\n" + "=" * 70)
    if fails:
        print(f"ПРОВАЛЕНО ПРОВЕРОК: {len(fails)}")
        for f in fails:
            print("  -", f)
    else:
        print("ВСЕ ПРОВЕРКИ ИКОНКИ ПРОЙДЕНЫ")
    print("DONE FAILS:", len(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
