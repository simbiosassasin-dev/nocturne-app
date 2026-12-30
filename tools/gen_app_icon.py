#!/usr/bin/env python3
"""Генерация иконок приложения Nocturne из assets/icon_source.png.

Что делает:
1. Копия исходника уже лежит в assets/icon_source.png (внешний диск не нужен).
2. Очистка фона: flood-fill светлых углов (скруглённый квадрат на светлом
   фоне) → маска RGBA; край маски сглаживается (GaussianBlur) и сдвигается
   эрозией на 1 px внутрь иконки — полупрозрачное кольцо попадает только на
   тёмный контур, белой каймы не остаётся.
3. Прозрачные PNG: assets/icon.png (512×512) и assets/icon_256.png (256×256).
4. Многослойный assets/icon.ico: 16, 32, 48, 64, 128, 256 px; для 16/32
   контраст и яркость слегка подняты (читаемость на панели задач/в трее).

Запуск: python3 tools/gen_app_icon.py   (системный python3 + Pillow)
"""
import io
import os
import struct
import sys

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SRC = os.path.join(ROOT, "assets", "icon_source.png")
OUT_PNG = os.path.join(ROOT, "assets", "icon.png")
OUT_256 = os.path.join(ROOT, "assets", "icon_256.png")
OUT_ICO = os.path.join(ROOT, "assets", "icon.ico")

MARK = (255, 0, 255)            # метка фона для flood-fill
ICO_SIZES = (16, 32, 48, 64, 128, 256)
SMALL_ENHANCE = {16, 32}        # малые размеры: контраст + яркость


def clean_background(src):
    """Светлый фон за контуром → прозрачный, край — антиалиас + эрозия 1 px."""
    rgb = src.convert("RGB")
    work = rgb.copy()
    w, h = work.size
    # фон — четыре светлых угла (квадрат касается краёв по центрам сторон)
    seeds = [(1, 1), (w - 2, 1), (1, h - 2), (w - 2, h - 2),
             (8, 8), (w - 9, 8), (8, h - 9), (w - 9, h - 9)]
    for xy in seeds:
        try:
            ImageDraw.floodfill(work, xy, MARK, thresh=60)
        except Exception:
            pass

    # маска: 255 — иконка, 0 — фон
    px = work.load()
    mask = Image.new("L", (w, h), 0)
    mp = mask.load()
    for y in range(h):
        for x in range(w):
            if px[x, y] != MARK:
                mp[x, y] = 255

    # антиалиасинг границы: размытие не должно выходить за исходный контур
    # (иначе светлый фон получает полупрозрачность → белая кайма), затем
    # эрозия на 1 px внутрь иконки — полупрозрачное кольцо только на контуре
    from PIL import ImageChops
    blurred = mask.filter(ImageFilter.GaussianBlur(radius=1.0))
    mask = ImageChops.darker(blurred, mask)
    mask = mask.filter(ImageFilter.MinFilter(3))

    out = rgb.convert("RGBA")
    out.putalpha(mask)
    return out


def ico_bmp_frame(img):
    """Кадр ICO в формате BMP (BGRA + AND-маса), для размеров < 256."""
    w, h = img.size
    b, g, r, a = img.split()
    bgra = Image.merge("RGBA", (b, g, r, a)).tobytes()
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                         w * h * 4, 0, 0, 0, 0)
    # AND-маса: 1 = прозрачный пиксель (углы), строки выровнены по 32 бит
    row_bytes = ((w + 31) // 32) * 4
    and_mask = bytearray(row_bytes * h)
    ap = a.load()
    for y in range(h):
        for x in range(w):
            if ap[x, y] < 128:
                and_mask[y * row_bytes + x // 8] |= 0x80 >> (x % 8)
    return header + bgra + bytes(and_mask)


def write_ico(path, frames):
    """frames: [(size, RGBA-изображение)] — BMP для <256, PNG для 256."""
    entries, blob = [], b""
    offset = 6 + 16 * len(frames)
    for size, img in frames:
        if size >= 256:
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data = buf.getvalue()
        else:
            data = ico_bmp_frame(img)
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32,
                                   len(data), offset))
        offset += len(data)
        blob += data
    header = struct.pack("<HHH", 0, 1, len(frames))
    with open(path, "wb") as f:
        f.write(header + b"".join(entries) + blob)


def verify(base, ico_frames):
    """Автопроверка: прозрачные углы, сглаженный край, белой бахромы нет."""
    ok = True
    w, h = base.size
    px = base.load()
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    c_ok = all(c[3] == 0 for c in corners)
    print(f"[{'ok' if c_ok else 'FAIL'}] углы прозрачные: "
          f"{[c[3] for c in corners]}")
    ok &= c_ok

    # край маски должен быть сглаженным (есть полупрозрачные пиксели)
    soft = 0
    fringe = 0
    for y in range(0, h, 3):
        for x in range(0, w, 3):
            r, g, b, a = px[x, y]
            if 5 < a < 250:
                soft += 1
                if min(r, g, b) > 205:      # светлый пиксель на краю = кайма
                    fringe += 1
    s_ok = soft > 150          # на 512px выборка 1/9 пикселей: ~250 у края
    f_ok = fringe == 0
    print(f"[{'ok' if s_ok else 'FAIL'}] край сглажен (полупрозрачных: {soft})")
    print(f"[{'ok' if f_ok else 'FAIL'}] белая кайма отсутствует "
          f"(светлых на краю: {fringe})")
    ok &= s_ok and f_ok

    for name, path in (("icon.png", OUT_PNG), ("icon_256.png", OUT_256)):
        im = Image.open(path)
        a = im.getchannel("A")
        c = [a.getpixel(p) for p in ((0, 0), (im.width - 1, 0),
                                     (0, im.height - 1))]
        v_ok = im.mode == "RGBA" and all(v == 0 for v in c)
        print(f"[{'ok' if v_ok else 'FAIL'}] {name}: {im.size} {im.mode}, "
              f"углы alpha={c}")
        ok &= v_ok

    with open(OUT_ICO, "rb") as f:
        head = f.read(6)
    _, typ, count = struct.unpack("<HHH", head)
    ico_ok = typ == 1 and count == len(ICO_SIZES)
    print(f"[{'ok' if ico_ok else 'FAIL'}] icon.ico: кадров {count}, "
          f"размеры {sorted(s for s, _ in ico_frames)}")
    ok &= ico_ok
    return ok


def main():
    if not os.path.isfile(SRC):
        print("Нет исходника:", SRC, file=sys.stderr)
        return 1
    src = Image.open(SRC).convert("RGB")
    base = clean_background(src)

    base.resize((512, 512), Image.LANCZOS).save(OUT_PNG, optimize=True)
    base.resize((256, 256), Image.LANCZOS).save(OUT_256, optimize=True)

    frames = []
    for size in ICO_SIZES:
        frame = base.resize((size, size), Image.LANCZOS)
        if size in SMALL_ENHANCE:
            # малые размеры: контраст и яркость лица/красного круга вверх
            frame = ImageEnhance.Contrast(frame).enhance(1.18)
            frame = ImageEnhance.Brightness(frame).enhance(1.10)
            frame = ImageEnhance.Color(frame).enhance(1.06)
        frames.append((size, frame))
    write_ico(OUT_ICO, frames)

    ok = verify(base, frames)
    for p in (OUT_PNG, OUT_256, OUT_ICO):
        print(f"  {os.path.relpath(p, ROOT)}: {os.path.getsize(p)} байт")
    print("ГОТОВО" if ok else "ЕСТЬ ПРОБЛЕМЫ")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
