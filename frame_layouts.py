"""Full-picture themes: they lay out the photo(s) and the caption together.

THEME=gallery    white mat, photo with a thin frame, museum label below
THEME=editorial  photo plus a coloured side panel with a big date and a small globe
THEME=cinema     whole photo on a blurred copy of itself, caption centred below
THEME=polaroid   prints lying on paper, handwritten caption
THEME=colormat   mat in a calm tint of the photo's own colour, caption below

render(theme, photos) takes one photo (landscape or single portrait) or two (a portrait pair).
Each photo is a dict: img, date, day, month, year, place, city, country (only abroad), album, lat, lon,
and optionally url + qr_size for a QR code that opens the photo.
"""
from __future__ import annotations

import colorsys
import random
from functools import lru_cache

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

import frame_theme

W, H = 3840, 2160
LAYOUTS = ("gallery", "editorial", "cinema", "polaroid", "colormat")

# Free fonts in the Docker image (fonts-ebgaramond, fonts-dancingscript, fonts-inter);
# Windows fonts when rendering previews locally; DejaVu as the last resort.
_FACES = {
    "serif": ["ebgaramond12-regular.otf", "georgia.ttf", "dejavuserif.ttf"],
    "serif_italic": ["ebgaramond12-italic.otf", "georgiai.ttf", "dejavuserif-italic.ttf", "dejavuserif.ttf"],
    "script": ["dancingscript-regular.ttf", "dancingscript-regular.otf", "dancingscript.ttf", "inkfree.ttf",
               "dejavuserif-italic.ttf"],
}


@lru_cache(maxsize=64)
def face(kind: str, size: int):
    if kind in ("light", "regular", "semibold"):
        return frame_theme.font(kind, size)
    files = frame_theme._font_files()
    for name in _FACES[kind]:
        if name in files:
            return ImageFont.truetype(files[name], size)
    # Variable or differently named script fonts: match on the family name.
    if kind == "script":
        for name, path in files.items():
            if name.startswith("dancingscript"):
                return ImageFont.truetype(path, size)
    return frame_theme.font("regular", size)


# --------------------------------------------------------------------------- helpers
def fit(img, w, h):
    return ImageOps.fit(img, (w, h), Image.Resampling.LANCZOS, centering=(0.5, 0.45))


def contain(img, w, h):
    return ImageOps.contain(img, (w, h), Image.Resampling.LANCZOS)


def shadow(canvas, box, radius=40, offset=(0, 18), opacity=110):
    x0, y0, x1, y1 = box
    pad = radius * 3
    sh = Image.new("L", (x1 - x0 + pad * 2, y1 - y0 + pad * 2), 0)
    ImageDraw.Draw(sh).rectangle((pad, pad, pad + x1 - x0, pad + y1 - y0), fill=opacity)
    sh = sh.filter(ImageFilter.GaussianBlur(radius))
    canvas.paste((0, 0, 0), (x0 - pad + offset[0], y0 - pad + offset[1]), sh)


def tracked(draw, xy, text, fnt, fill, spacing, anchor="l"):
    """Text with letter spacing. anchor l (left) or m (centred)."""
    widths = [draw.textlength(c, font=fnt) for c in text]
    total = sum(widths) + spacing * max(0, len(text) - 1)
    x, y = xy
    if anchor == "m":
        x -= total / 2
    for c, w in zip(text, widths):
        draw.text((x, y), c, font=fnt, fill=fill)
        x += w + spacing
    return total


def clip(draw, text, fnt, max_w):
    return frame_theme._fit(draw, text, fnt, max_w)


def muted_color(img, value=0.32, max_sat=0.38):
    """A calm, darker tint of the photo's overall colour."""
    px = list(img.resize((48, 48)).convert("RGB").getdata())
    tot, wsum = [0.0, 0.0, 0.0], 0.0
    for r, g, b in px:
        _, sat, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        w = 0.2 + sat * v  # colourful pixels count more, so the tint isn't just grey
        tot[0] += r * w; tot[1] += g * w; tot[2] += b * w; wsum += w
    r, g, b = (t / wsum / 255 for t in tot)
    h, sat, _ = colorsys.rgb_to_hsv(r, g, b)
    r, g, b = colorsys.hsv_to_rgb(h, min(max(sat * 1.3, 0.12), max_sat), value)
    return int(r * 255), int(g * 255), int(b * 255)


def join(*parts, sep="  ·  "):
    return sep.join(p for p in parts if p)


QR_INSET = 48


def qr(canvas, p, right, bottom):
    """The photo's QR code (if any) with its bottom-right corner QR_INSET px inside (right, bottom)."""
    if p.get("url") and p.get("qr_size"):
        frame_theme.stamp_qr(canvas, p["url"], right - QR_INSET, bottom - QR_INSET, p["qr_size"])


def has_gps(p):
    return p.get("lat") is not None and p.get("lon") is not None


# --------------------------------------------------------------------------- gallery
def gallery(photos):
    c = Image.new("RGB", (W, H), (244, 240, 233))
    d = ImageDraw.Draw(c)
    top, label_h = 170, 330
    area_h = H - top - label_h
    if len(photos) == 1:
        pics = [contain(photos[0]["img"], W - 700, area_h)]
        xs = [(W - pics[0].width) // 2]
    else:
        g = 150
        pics = [contain(p["img"], (W - 700 - g) // 2, area_h) for p in photos]
        x0 = (W - pics[0].width - pics[1].width - g) // 2
        xs = [x0, x0 + pics[0].width + g]
    f_place, f_line = face("serif", 50), face("serif_italic", 42)
    for x, pic, p in zip(xs, pics, photos):
        y = top + (area_h - pic.height) // 2
        shadow(c, (x, y, x + pic.width, y + pic.height), radius=30, offset=(0, 14), opacity=70)
        c.paste(pic, (x, y))
        d.rectangle((x - 1, y - 1, x + pic.width, y + pic.height), outline=(200, 195, 186), width=2)
        qr(c, p, x + pic.width, y + pic.height)
        cx, ly = x + pic.width // 2, y + pic.height + 80
        title = clip(d, (p["city"] or p["place"] or p["date"]).upper(), f_place, pic.width / 1.3)
        tracked(d, (cx, ly), title, f_place, (60, 55, 50), 9, "m")
        line = join(p["date"] if title != p["date"].upper() else "", p["country"] if p["city"] else "", p["album"])
        d.text((cx, ly + 84), clip(d, line, f_line, pic.width + 200), font=f_line, fill=(120, 113, 105), anchor="mt")
    return c


# --------------------------------------------------------------------------- editorial
def editorial(photos):
    light, soft = (245, 240, 230), (200, 192, 180)
    c = Image.new("RGB", (W, H), muted_color(photos[0]["img"], value=0.26))
    d = ImageDraw.Draw(c)
    if len(photos) == 1:
        p = photos[0]
        src = p["img"]
        pw = int(W * 0.70) if src.width >= src.height else min(int(W * 0.55), int(H * src.width / src.height))
        c.paste(fit(src, pw, H), (0, 0))
        qr(c, p, pw, H)
        tx, max_w = pw + 150, W - pw - 300
        y = 470
        if p["day"]:
            d.text((tx, y), f'{p["day"]:02d}', font=face("serif", 420), fill=light)
            y += 470
            tracked(d, (tx, y), f'{p["month"].upper()}  {p["year"]}', face("serif", 60), soft, 10)
            y += 150
        d.line((tx, y, tx + 260, y), fill=soft, width=3)
        y += 60
        f_place, f_alb = face("serif_italic", 64), face("serif", 48)
        if p["place"]:
            d.text((tx, y), clip(d, p["place"], f_place, max_w), font=f_place, fill=light)
            y += 90
        if p["album"]:
            d.text((tx, y), clip(d, p["album"], f_alb, max_w), font=f_alb, fill=soft)
            y += 80
        if has_gps(p):
            g = frame_theme.globe(p["lat"], p["lon"], 220)
            c.paste(g, (tx, max(y + 60, H - 220 - 170)), g)
        return c
    pw = int(W * 0.36)
    c.paste(fit(photos[0]["img"], pw, H), (0, 0))
    c.paste(fit(photos[1]["img"], pw, H), (W - pw, 0))
    qr(c, photos[0], pw, H)
    qr(c, photos[1], W, H)
    cx, max_w = W // 2, W - 2 * pw - 160
    f_date, f_place, f_alb = face("serif", 78), face("serif_italic", 58), face("serif", 44)
    # One block per photo; empty lines (no GPS, no album) are left out so nothing leaves a gap.
    blocks = []
    for q in photos:
        lines = [(q["date"] or q["place"], f_date, light, 110),
                 (q["place"] if q["date"] else "", f_place, soft, 82),
                 (q["album"], f_alb, soft, 60)]
        blocks.append([ln for ln in lines if ln[0]])
    rule_gap = 100
    total = sum(h for b in blocks for *_, h in b) + 2 * rule_gap
    y = (H - total) // 2
    for i, block in enumerate(blocks):
        for text, fnt, fill, h in block:
            d.text((cx, y), clip(d, text, fnt, max_w), font=fnt, fill=fill, anchor="mt")
            y += h
        if i == 0:
            y += rule_gap - 30
            d.line((cx - 120, y, cx + 120, y), fill=soft, width=3)
            y += rule_gap + 30
    return c


# --------------------------------------------------------------------------- cinema
def cinema(photos):
    src = photos[0]["img"]
    bg = fit(src, W // 10, H // 10).filter(ImageFilter.GaussianBlur(3)).resize((W, H), Image.Resampling.BICUBIC)
    c = ImageEnhance.Brightness(ImageEnhance.Color(bg).enhance(0.8)).enhance(0.45)
    d = ImageDraw.Draw(c)
    if len(photos) == 1:
        pics = [contain(src, W - 520, H - 520)]
        xs = [(W - pics[0].width) // 2]
    else:
        g = 120
        pics = [contain(p["img"], (W - 520 - g) // 2, H - 520) for p in photos]
        x0 = (W - pics[0].width - pics[1].width - g) // 2
        xs = [x0, x0 + pics[0].width + g]
    f_place, f_line = face("light", 54), face("light", 42)
    for x, pic, p in zip(xs, pics, photos):
        y = 170
        shadow(c, (x, y, x + pic.width, y + pic.height), radius=60, offset=(0, 30), opacity=150)
        c.paste(pic, (x, y))
        qr(c, p, x + pic.width, y + pic.height)
        cx, ty = x + pic.width // 2, y + pic.height + 95
        title = clip(d, (p["place"] or p["date"]).upper(), f_place, pic.width)
        tracked(d, (cx, ty), title, f_place, (235, 235, 235), 12, "m")
        line = join(p["date"] if p["place"] else "", p["album"], sep="   —   ")
        d.text((cx, ty + 90), clip(d, line, f_line, pic.width), font=f_line, fill=(190, 190, 190), anchor="mt")
    return c


# --------------------------------------------------------------------------- polaroid
def paper(w, h, base=(226, 219, 206)):
    noise = Image.effect_noise((w // 4, h // 4), 18).resize((w, h), Image.Resampling.BICUBIC)
    tex = Image.new("RGB", (w, h), base)
    return Image.composite(ImageEnhance.Brightness(tex).enhance(0.93), tex, noise)


def polaroid(photos):
    c = paper(W, H)
    hand, small = face("script", 92), face("script", 68)
    rnd = random.Random()
    if len(photos) == 1:
        portrait = photos[0]["img"].height > photos[0]["img"].width
        specs = [(photos[0], (W // 2, H // 2 + 10), rnd.uniform(-2.8, 2.8), 1250 if portrait else 1900, portrait)]
    else:
        specs = [(photos[0], (W // 2 - 760, H // 2), rnd.uniform(-5, -2.5), 1250, True),
                 (photos[1], (W // 2 + 760, H // 2 + 30), rnd.uniform(2, 4.5), 1250, True)]
    for p, (cx, cy), angle, size, portrait in specs:
        # Portrait prints are scaled so the whole card fits the screen height.
        ph = int(size * (1.18 if portrait else 0.62))
        if portrait and ph + 360 > H - 80:
            ph = H - 440
            size = int(ph / 1.18)
        pic = fit(p["img"], size, ph)
        border, bottom = 60, 300
        card = Image.new("RGB", (pic.width + border * 2, pic.height + border + bottom), (252, 251, 247))
        card.paste(pic, (border, border))
        cd = ImageDraw.Draw(card)
        qs = min(p.get("qr_size") or 0, bottom - 80) if p.get("url") else 0
        max_w = pic.width - 20 - (qs + 40 if qs else 0)
        if qs:
            frame_theme.stamp_qr(card, p["url"], border + pic.width, pic.height + border + 40 + qs, qs)
        line1 = join(p["city"] or p["place"], p["date"], sep=", ")
        cd.text((border + 10, pic.height + border + 50), clip(cd, line1, hand, max_w), font=hand, fill=(55, 60, 90))
        cd.text((border + 10, pic.height + border + 170), clip(cd, p["album"], small, max_w), font=small,
                fill=(90, 95, 120))
        mask = Image.new("L", card.size, 255).rotate(angle, expand=True)
        card = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
        x, y = cx - card.width // 2, cy - card.height // 2
        sh = mask.filter(ImageFilter.GaussianBlur(35)).point(lambda v: int(v * 0.45))
        c.paste((40, 30, 20), (x + 10, y + 30), sh)
        c.paste(card, (x, y), mask)
    return c


# --------------------------------------------------------------------------- colormat
def colormat(photos):
    base = muted_color(photos[0]["img"], value=0.40)
    c = Image.new("RGB", (W, H), base)
    d = ImageDraw.Draw(c)
    dark = sum(base) / 3 < 140
    ink, sub = ((245, 242, 236), (215, 208, 198)) if dark else ((40, 38, 35), (90, 85, 80))
    if len(photos) == 1:
        pics = [contain(photos[0]["img"], W - 900, H - 640)]
        xs = [(W - pics[0].width) // 2]
    else:
        g = 100
        pics = [contain(p["img"], (W - 900 - g) // 2, H - 640) for p in photos]
        x0 = (W - pics[0].width - pics[1].width - g) // 2
        xs = [x0, x0 + pics[0].width + g]
    f_date, f_line = face("semibold", 50), face("regular", 44)
    for x, pic, p in zip(xs, pics, photos):
        y = (H - pic.height) // 2 - 60
        c.paste(pic, (x, y))
        qr(c, p, x + pic.width, y + pic.height)
        ty = y + pic.height + 70
        d.text((x, ty), clip(d, p["date"] or p["place"], f_date, pic.width), font=f_date, fill=ink)
        line = join(p["place"] if p["date"] else "", p["album"])
        d.text((x, ty + 80), clip(d, line, f_line, pic.width), font=f_line, fill=sub)
    return c


_RENDER = {"gallery": gallery, "editorial": editorial, "cinema": cinema, "polaroid": polaroid, "colormat": colormat}


def render(theme: str, photos: list[dict]) -> Image.Image:
    return _RENDER[theme](photos).convert("RGB")
