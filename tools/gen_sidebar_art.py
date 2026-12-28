#!/usr/bin/env python3
"""Подложка боковой панели: арт «Hollow Smile» без подписи (только Pillow).

Берёт ячейку стикера 19_hollow_smile с листа, отсекает нижнюю подпись
по провалу тёмных пикселей, удаляет фон floodfill от углов (thresh=30)
и сохраняет прозрачный PNG в assets/ui/sidebar_hollow_smile.png.
"""
import os

from PIL import Image, ImageDraw

SRC = ("/run/media/simbios/a9b3afbf-0223-47d1-800a-ffc608351e05/"
       "job's/стикеры/Hollow Smile.png")
OUT = "/var/home/simbios/nocturne/assets/ui/sidebar_hollow_smile.png"

# ячейка 19_hollow_smile: колонка 3 (x1096..1535), ряд 3 (y621..814)
CELL = (1096, 621, 1535, 814)


def main():
    im = Image.open(SRC).convert("RGB").crop(CELL)
    w, h = im.size
    gray = im.convert("L")
    px = gray.load()
    counts = [sum(1 for x in range(w) if px[x, y] < 210) for y in range(h)]
    # подпись — нижний блок после провала: ищем последний длинный провал (<5 тёмных)
    art_end = h
    run_start = None
    for y, c in enumerate(counts):
        if c < 5 and run_start is None:
            run_start = y
        elif c >= 5 and run_start is not None:
            if y - run_start >= 6 and run_start > h * 0.4:
                art_end = run_start
            run_start = None
    art = im.crop((0, 0, w, art_end))
    rgba = art.convert("RGBA")
    pw, ph = rgba.size
    for pt in ((0, 0), (pw - 1, 0), (0, ph - 1), (pw - 1, ph - 1)):
        ImageDraw.floodfill(rgba, pt, (0, 0, 0, 0), thresh=30)
    # восстановление белой обводки (243..252), съеденной заливкой: рост от тёмного арта
    from PIL import ImageChops, ImageFilter
    alpha = rgba.getchannel("A")
    gray_art = art.convert("L")
    dark = gray_art.point(lambda v: 255 if v < 210 else 0)
    kept = ImageChops.multiply(dark, alpha)
    band = gray_art.point(lambda v: 255 if 243 <= v <= 252 else 0)
    filled = alpha.point(lambda v: 255 if v == 0 else 0)
    growable = ImageChops.multiply(band, filled)
    front, restore, to_restore = kept, None, Image.new("L", gray_art.size, 0)
    for _ in range(8):
        nxt = ImageChops.multiply(front.filter(ImageFilter.MaxFilter(3)), growable)
        nxt = ImageChops.subtract(nxt, to_restore)
        if nxt.getbbox() is None:
            break
        to_restore = ImageChops.lighter(to_restore, nxt)
        front = nxt
    rgba = Image.composite(art.convert("RGBA"), rgba, to_restore)
    bbox = rgba.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    rgba.save(OUT)
    print(f"saved {OUT} {rgba.size} (art rows 0..{art_end})")


if __name__ == "__main__":
    main()
