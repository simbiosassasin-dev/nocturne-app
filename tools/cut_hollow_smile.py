#!/usr/bin/env python3
"""Временная нарезка листов Hollow Smile в стикер-паки (только Pillow).

Лист режется по сетке 4x5 / 4x3; границы ячеек — середины зазоров между
стикерами (листы AI-разметки, идеально ровной сетки нет). В каждой ячейке:
floodfill от 4 углов цветом (0,0,0,0) thresh=30 (удаляет внешний белый фон),
затем восстановление белой обводки (серые 243..252 рядом с тёмным art —
при thresh=30 фон и обводка имеют почти одинаковый тон и обводка иначе
съедается), обрезка по alpha-bbox и вписывание по центру в 256x256 PNG.
"""
import json
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter

SRC = "/run/media/simbios/a9b3afbf-0223-47d1-800a-ffc608351e05/job's/стикеры"
OUT = "/var/home/simbios/nocturne/assets/packs"

SOLO = [
    ("01_privet", "Привет!"), ("02_poka", "Пока!"), ("03_dobroye_utro", "Доброе утро"),
    ("04_spokoynoy_nochi", "Спокойной ночи"), ("05_spasibo", "Спасибо!"), ("06_oy", "Ой…"),
    ("07_nu_ladno", "Ну ладно"), ("08_ya_tut", "Я тут"), ("09_tss", "Тсс!"),
    ("10_obnimashki", "Обнимашки"), ("11_hi_hi", "Хи-хи"), ("12_ne_segodnya", "Не сегодня"),
    ("13_gde_vykhod", "Где выход?"), ("14_kofe_spasyot", "Кофе спасёт"), ("15_syurpriz", "Сюрприз!"),
    ("16_ulybnis", "Улыбнись!"), ("17_zhut", "Жуть!"), ("18_igraem", "Играем?"),
    ("19_hollow_smile", "Hollow Smile"), ("20_eto_ya", "Это я?"),
]
DUO = [
    ("01_nu_privet", "Ну привет"), ("02_idi_syuda", "Иди сюда"), ("03_my_spravimsya", "Мы справимся"),
    ("04_ty_opyat", "Ты опять?!"), ("05_derzhis_ryadom", "Держись рядом"), ("06_ne_strashno", "Не страшно"),
    ("07_aga_konechno", "Ага, конечно"), ("08_poshli_domoy", "Пошли домой"), ("09_tiho_tiho", "Тихо-тихо…"),
    ("10_ya_zhe_govoril", "Я же говорил"), ("11_ne_otpushchu", "Не отпущу"),
    ("12_spokoynoy_nochi", "Спокойной ночи"),
]

SHEETS = [
    ("Hollow Smile.png", "hollow_smile_solo", "Hollow Smile · Соло", 4, 5, SOLO),
    ("Hollow Smile 2.png", "hollow_smile_duo", "Hollow Smile · Дуо", 4, 3, DUO),
]


def dark_counts(img_gray, axis):
    px = img_gray.load()
    w, h = img_gray.size
    if axis == "row":
        return [sum(1 for x in range(w) if px[x, y] < 210) for y in range(h)]
    return [sum(1 for y in range(h) if px[x, y] < 210) for x in range(w)]


def internal_gap_midpoints(counts, edge=6, thr=10, merge=12):
    runs, st = [], None
    for i, c in enumerate(counts):
        if c < thr and st is None:
            st = i
        elif c >= thr and st is not None:
            runs.append([st, i - 1])
            st = None
    if st is not None:
        runs.append([st, len(counts) - 1])
    merged = []
    for r in runs:
        if merged and r[0] - merged[-1][1] <= merge:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    internal = [b for b in merged if b[0] > edge and b[1] < len(counts) - 1 - edge]
    return [(b[0] + b[1]) // 2 for b in internal]


def restore_outline(cut, orig, steps=8):
    """Возвращает съеденную thresh=30 белую обводку.

    Растёт связностью от тёмного art (<210) только по серым 243..252,
    которые попали под заливку: обводка вокруг art восстанавливается,
    а отдельно стоящие фоновые полоски листа (тоже 243..252, но отделённые
    от art светлым фоном 253+) — нет.
    """
    alpha = cut.getchannel("A")
    gray = orig.convert("L")
    art = gray.point(lambda v: 255 if v < 210 else 0)
    kept_art = ImageChops.multiply(art, alpha)
    band = gray.point(lambda v: 255 if 243 <= v <= 252 else 0)
    filled = alpha.point(lambda v: 255 if v == 0 else 0)
    growable = ImageChops.multiply(band, filled)
    front = kept_art
    to_restore = Image.new("L", gray.size, 0)
    for _ in range(steps):
        nxt = front.filter(ImageFilter.MaxFilter(3))
        nxt = ImageChops.multiply(nxt, growable)
        nxt = ImageChops.subtract(nxt, to_restore)
        if nxt.getbbox() is None:
            break
        to_restore = ImageChops.lighter(to_restore, nxt)
        front = nxt
    return Image.composite(orig, cut, to_restore)


def cut_cell(cell_rgb):
    orig = cell_rgb.convert("RGBA")          # версия ДО заливки (для восстановления)
    cut = orig.copy()
    w, h = cut.size
    for pt in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(cut, pt, (0, 0, 0, 0), thresh=30)
    return restore_outline(cut, orig)


def fit256(img):
    alpha = img.getchannel("A")
    bbox = alpha.getbbox()
    if not bbox:
        return None, None
    content = img.crop(bbox)
    w, h = content.size
    scale = min(256 / w, 256 / h)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    resized = content.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    canvas.paste(resized, ((256 - nw) // 2, (256 - nh) // 2))
    return canvas, bbox


def process():
    report = []
    for sheet_name, pack_id, pack_name, ncol, nrow, names in SHEETS:
        im = Image.open(os.path.join(SRC, sheet_name)).convert("RGB")
        gray = im.convert("L")
        w, h = im.size
        col_cuts = internal_gap_midpoints(dark_counts(gray, "col"))
        row_cuts = internal_gap_midpoints(dark_counts(gray, "row"))
        assert len(col_cuts) == ncol - 1, (sheet_name, "cols", col_cuts)
        assert len(row_cuts) == nrow - 1, (sheet_name, "rows", row_cuts)
        xs = [0] + col_cuts + [w]
        ys = [0] + row_cuts + [h]
        pack_dir = os.path.join(OUT, pack_id)
        os.makedirs(pack_dir, exist_ok=True)
        stickers = []
        for r in range(nrow):
            for c in range(ncol):
                idx = r * ncol + c
                sid, title = names[idx]
                cell = im.crop((xs[c], ys[r], xs[c + 1], ys[r + 1]))
                cut = cut_cell(cell)
                out, bbox = fit256(cut)
                if out is None:
                    raise RuntimeError(f"{pack_id}/{sid}: пустая ячейка")
                # контроль: art не должен касаться краёв ячейки (значит срез задел)
                edge_touch = bbox[0] <= 1 or bbox[1] <= 1 or bbox[2] >= cell.width - 1 or bbox[3] >= cell.height - 1
                path = os.path.join(pack_dir, sid + ".png")
                out.save(path)
                stickers.append({"id": sid, "file": sid + ".png", "title": title})
                report.append((pack_id, sid, bbox, cell.size, edge_touch))
        meta = {
            "id": pack_id, "name": pack_name, "sheet": sheet_name,
            "grid": {"cols": ncol, "rows": nrow}, "size": 256,
            "count": len(stickers), "stickers": stickers,
        }
        with open(os.path.join(pack_dir, "pack.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    return report


def contact_sheet(pack_id, names, out_path, cols=5):
    cell, pad = 256, 12
    rows = (len(names) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (cell + pad) + pad, rows * (cell + pad) + pad), (29, 20, 24))
    for i, (sid, _t) in enumerate(names):
        p = os.path.join(OUT, pack_id, sid + ".png")
        sticker = Image.open(p).convert("RGBA")
        x = pad + (i % cols) * (cell + pad)
        y = pad + (i // cols) * (cell + pad)
        sheet.paste(sticker, (x, y), sticker)
    sheet.save(out_path)
    return out_path


if __name__ == "__main__":
    rep = process()
    bad = [r for r in rep if r[4]]
    print(f"нарезано: {len(rep)} стикеров, касаний краёв ячейки: {len(bad)}")
    for r in bad:
        print("  EDGE:", r)
    for pack_id, names in (("hollow_smile_solo", SOLO), ("hollow_smile_duo", DUO)):
        print(contact_sheet(pack_id, names, f"/tmp/opencode/preview_{pack_id}.png"))
