"""Caption theme "glass": frosted card with a small globe, place as headline, date and album below.

draw_glass(img, info, box, scale) draws one card in the bottom-left corner of `box`.
`info` is a dict with: head, sub, line2, album (strings, may be empty) and lat, lon (or None).
Sizes are for the 3840x2160 canvas at scale 1.0.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ACCENT = (255, 176, 92)  # warm amber for the pin
LAND_FILE = Path(__file__).with_name("assets") / "world_land.txt"


# --------------------------------------------------------------------------- fonts
_FONT_DIRS = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path("C:/Windows/Fonts"),
              Path("/System/Library/Fonts"), Path("/Library/Fonts")]
# Preferred static files per weight: Inter (Docker image, fonts-inter), Segoe UI (Windows), DejaVu (fallback)
_STATIC = {
    "light": ["inter-light.otf", "inter-light.ttf", "segoeuil.ttf", "dejavusans-extralight.ttf", "dejavusans.ttf"],
    "regular": ["inter-regular.otf", "inter-regular.ttf", "segoeui.ttf", "dejavusans.ttf"],
    "semibold": ["inter-semibold.otf", "inter-semibold.ttf", "seguisb.ttf", "dejavusans-bold.ttf"],
}
_VARIABLE = ["intervariable.ttf", "inter[opsz,wght].ttf", "inter-variable.ttf"]
_WEIGHT = {"light": 300, "regular": 400, "semibold": 600}


@lru_cache(maxsize=1)
def _font_files() -> dict[str, str]:
    found: dict[str, str] = {}
    for d in _FONT_DIRS:
        if d.is_dir():
            for p in d.rglob("*"):
                if p.suffix.lower() in (".ttf", ".otf"):
                    found.setdefault(p.name.lower(), str(p))
    return found


@lru_cache(maxsize=32)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    files = _font_files()
    # Inter as a static file first, then Inter variable, then the other fallbacks.
    names = _STATIC[weight]
    for name in names[:2]:
        if name in files:
            return ImageFont.truetype(files[name], size)
    for name in _VARIABLE:
        if name in files:
            try:
                f = ImageFont.truetype(files[name], size)
                axes = f.get_variation_axes()
                f.set_variation_by_axes([_WEIGHT[weight] if "eight" in str(a.get("name", "")) else a["default"]
                                         for a in axes])
                return f
            except (OSError, ValueError, KeyError):
                pass
    for name in names[2:]:
        if name in files:
            return ImageFont.truetype(files[name], size)
    return ImageFont.load_default(size=size)


def font_name() -> str:
    f = font("regular", 20)
    return " ".join(f.getname()) if hasattr(f, "getname") else "default"


# --------------------------------------------------------------------------- globe
@lru_cache(maxsize=1)
def _land() -> list[tuple[float, float]]:
    pts = []
    rows = [l.strip() for l in LAND_FILE.read_text().splitlines() if l.strip() and not l.startswith("#")]
    for i, row in enumerate(rows):
        for j, c in enumerate(row):
            if c == "1":
                pts.append((89.5 - i, -179.5 + j))
    return pts


GLOBE_STYLE = "realistic"  # realistic | dots; immich_frame sets it from GLOBE_STYLE


@lru_cache(maxsize=1)
def _land_maps():
    """Land mask (180x360, row 0 = 89.5N) plus two blurred copies: near-coast and continental interior."""
    import numpy as np
    rows = [l.strip() for l in LAND_FILE.read_text().splitlines() if l.strip() and not l.startswith("#")]
    mask = np.array([[c == "1" for c in row] for row in rows], dtype=np.float32)
    img = Image.fromarray((mask * 255).astype("uint8"), "L")
    coast = np.asarray(img.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32) / 255
    inland = np.asarray(img.filter(ImageFilter.GaussianBlur(7)), dtype=np.float32) / 255
    return mask, coast, inland


def _sample(grid, la, lo):
    """Bilinear sample of a 1-degree grid at latitude/longitude arrays (degrees)."""
    import numpy as np
    fi = np.clip(89.5 - la, 0, 179)
    fj = (lo + 179.5) % 360
    i0, j0 = np.floor(fi).astype(int), np.floor(fj).astype(int)
    i1, j1 = np.minimum(i0 + 1, 179), (j0 + 1) % 360
    di, dj = fi - i0, fj - j0
    return ((grid[i0, j0] * (1 - dj) + grid[i0, j1] * dj) * (1 - di)
            + (grid[i1, j0] * (1 - dj) + grid[i1, j1] * dj) * di)


def _globe_realistic(lat: float, lon: float, size: int) -> Image.Image:
    """Coloured globe: ocean, land tinted by climate zone, soft daylight and a thin atmosphere. RGBA."""
    import numpy as np
    ss = 3
    S = size * ss
    R = S / 2 / 1.08  # leave room for the atmosphere
    c = S / 2
    lat0 = math.radians(max(-40, min(50, lat)) * 0.85)
    lon0 = math.radians(lon)
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    x, y = (xx + 0.5 - c) / R, -(yy + 0.5 - c) / R  # y up
    r2 = x * x + y * y
    inside = r2 <= 1
    z = np.sqrt(np.clip(1 - r2, 0, 1))
    # Inverse orthographic projection
    rho = np.sqrt(r2) + 1e-9
    cc = np.arcsin(np.clip(rho, 0, 1))
    sin_c, cos_c = np.sin(cc), np.cos(cc)
    la = np.degrees(np.arcsin(np.clip(cos_c * math.sin(lat0) + y * sin_c * math.cos(lat0) / rho, -1, 1)))
    lo = np.degrees(lon0 + np.arctan2(x * sin_c, rho * cos_c * math.cos(lat0) - y * sin_c * math.sin(lat0)))
    lo = (lo + 180) % 360 - 180

    mask, coast, inland = _land_maps()
    m = _sample(mask, la, lo)
    land = np.clip((m - 0.35) / 0.3, 0, 1)[..., None]
    near = _sample(coast, la, lo)[..., None]
    cont = _sample(inland, la, lo)
    alat = np.abs(la)

    # Land: green, drier and browner deep inside continents in the subtropics and Central Asia,
    # deep green in the tropics, ice near the poles. All factors are smooth, so there are no stripes.
    def smooth(v, lo_, hi_):
        t_ = np.clip((v - lo_) / (hi_ - lo_), 0, 1)
        return t_ * t_ * (3 - 2 * t_)
    green = np.array([66, 110, 52], np.float32)
    jungle = np.array([38, 92, 44], np.float32)
    dry = np.array([184, 160, 110], np.float32)
    ice = np.array([232, 236, 240], np.float32)
    tropic = (1 - smooth(alat, 6, 16))[..., None]
    base = green * (1 - tropic) + jungle * tropic
    subtropics = np.exp(-((alat - 25) / 10) ** 2)
    asia = np.exp(-((la - 44) / 7) ** 2) * np.exp(-((lo - 85) / 28) ** 2)
    dryness = (np.maximum(subtropics, asia) * smooth(cont, 0.55, 0.9))[..., None]
    base = base * (1 - dryness) + dry * dryness
    polar = smooth(alat, 64, 76)[..., None]
    base = base * (1 - polar) + ice * polar

    ocean = np.array([16, 50, 98], np.float32) * (1 - near * 0.6) + np.array([38, 104, 150], np.float32) * near * 0.6
    col = ocean * (1 - land) + base * land

    # Daylight from the upper left, a little specular shine on the water
    L = np.array([-0.5, 0.55, 0.67]); L = L / np.linalg.norm(L)
    diff = np.clip(x * L[0] + y * L[1] + z * L[2], 0, 1)
    light = (0.40 + 0.75 * diff)[..., None]
    spec = (np.clip(diff, 0, 1) ** 40 * 0.45 * (1 - land[..., 0]))[..., None]
    col = col * light + 255 * spec
    # Darken towards the edge a touch (limb), then a blue rim of air
    col = col * (0.82 + 0.18 * z[..., None])
    rim = np.clip((np.sqrt(r2) - 0.86) / 0.14, 0, 1)[..., None] * inside[..., None]
    col = col * (1 - rim * 0.35) + np.array([120, 175, 235], np.float32) * rim * 0.35

    rgba = np.zeros((S, S, 4), np.float32)
    rgba[..., :3] = col
    rgba[..., 3] = inside * 255
    # Atmosphere glow just outside the disc
    out = np.sqrt(r2)
    glow = np.clip(1 - (out - 1) / 0.08, 0, 1) ** 2 * (out > 1)
    rgba[..., :3] = np.where(inside[..., None], rgba[..., :3], np.array([120, 175, 235], np.float32))
    rgba[..., 3] = np.where(inside, 255, glow * 110)
    img = Image.fromarray(np.clip(rgba, 0, 255).astype("uint8"), "RGBA")

    # Amber pin, like the dotted globe
    d = ImageDraw.Draw(img)
    p, q = math.radians(lat), math.radians(lon) - lon0
    px = c + R * math.cos(p) * math.sin(q)
    py = c - R * (math.cos(lat0) * math.sin(p) - math.sin(lat0) * math.cos(p) * math.cos(q))
    # Bright pin that reads on blue and green: soft light halo, white ring, amber centre
    rr = R * 0.17
    d.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(255, 236, 200, 90))
    rr = R * 0.085
    d.ellipse((px - rr, py - rr, px + rr, py + rr), fill=ACCENT + (255,), outline=(255, 255, 255, 255), width=3 * ss)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def globe(lat: float, lon: float, size: int) -> Image.Image:
    """Globe turned towards (lat, lon) with an amber pin. RGBA. GLOBE_STYLE picks realistic or dots."""
    if GLOBE_STYLE == "realistic":
        try:
            return _globe_realistic(lat, lon, size)
        except ImportError:
            pass  # numpy missing: fall back to the dotted globe
    return _globe_dots(lat, lon, size)


def _globe_dots(lat: float, lon: float, size: int) -> Image.Image:
    """Dotted globe turned towards (lat, lon) with an amber pin. RGBA."""
    ss = 3
    S = size * ss
    R = S / 2 - 6 * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = S / 2
    d.ellipse((c - R, c - R, c + R, c + R), fill=(20, 30, 45, 120))
    d.ellipse((c - R, c - R, c + R, c + R), outline=(255, 255, 255, 90), width=2 * ss)
    lat0 = math.radians(max(-40, min(50, lat)) * 0.85)
    lon0 = math.radians(lon)
    sl0, cl0 = math.sin(lat0), math.cos(lat0)
    dot = max(1.4, R / 68)

    def project(la: float, lo: float) -> tuple[float, float, float]:
        p, q = math.radians(la), math.radians(lo) - lon0
        cosc = sl0 * math.sin(p) + cl0 * math.cos(p) * math.cos(q)
        x = c + R * math.cos(p) * math.sin(q)
        y = c - R * (cl0 * math.sin(p) - sl0 * math.cos(p) * math.cos(q))
        return x, y, cosc

    for la, lo in _land():
        if abs(la) > 85:
            continue
        x, y, cosc = project(la, lo)
        if cosc <= 0.02:
            continue
        r = dot * (0.55 + 0.45 * cosc)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, int(90 + 160 * cosc)))
    x, y, _ = project(lat, lon)
    for rr, al in ((R * 0.16, 60), (R * 0.10, 110)):
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=ACCENT + (al,))
    rr = R * 0.055
    d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=ACCENT + (255,), outline=(255, 255, 255, 255), width=2 * ss)
    return img.resize((size, size), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------------- QR code
@lru_cache(maxsize=16)
def qr_tile(url: str, size: int) -> Image.Image:
    """QR code for `url` as an RGBA tile of `size` px: dark modules on a soft white rounded square.
    Dark-on-light, because many phone scanners can't read inverted codes."""
    import segno  # imported here, so the service still starts if the package is missing and QR is off
    m = segno.make(url, error="l", micro=False).matrix
    quiet = 2
    n = len(m) + 2 * quiet
    ss = 4
    S = size * ss
    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.08), fill=(250, 248, 244, 225))
    cell = S / n
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                x, y = (c + quiet) * cell, (r + quiet) * cell
                d.rectangle((x, y, x + cell, y + cell), fill=(28, 28, 30, 255))
    return tile.resize((size, size), Image.Resampling.LANCZOS)


def stamp_qr(canvas: Image.Image, url: str, right: int, bottom: int, size: int) -> None:
    """QR tile with its bottom-right corner at (right, bottom)."""
    if url:
        t = qr_tile(url, size)
        canvas.paste(t, (int(right - size), int(bottom - size)), t)


# --------------------------------------------------------------------------- card
def frosted(canvas: Image.Image, rect, radius: int, darken: float = 0.50) -> None:
    x0, y0, x1, y1 = [int(v) for v in rect]
    region = canvas.crop((x0, y0, x1, y1)).filter(ImageFilter.GaussianBlur(38))
    region = Image.eval(region, lambda v: int(v * darken))
    mask = Image.new("L", region.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, region.width - 1, region.height - 1), radius, fill=255)
    canvas.paste(region, (x0, y0), mask)
    ImageDraw.Draw(canvas, "RGBA").rounded_rectangle((x0, y0, x1, y1), radius, outline=(255, 255, 255, 46), width=2)


def _fit(d: ImageDraw.ImageDraw, text: str, fnt, max_w: float, spacing: float = 0) -> str:
    def width(t: str) -> float:
        return d.textlength(t, font=fnt) + spacing * len(t)
    if width(text) <= max_w:
        return text
    while text and width(text + "…") > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def fade(canvas: Image.Image, box: tuple[int, int, int, int], height: int, strength: int = 200) -> None:
    """Dark fade at the bottom of `box`, so text stays readable without a card."""
    x0, _, x1, y1 = box
    g = Image.new("L", (1, height))
    for yy in range(height):
        g.putpixel((0, yy), int(strength * ((yy / height) ** 1.8)))
    canvas.paste((0, 0, 0), (x0, y1 - height), g.resize((x1 - x0, height)))


def draw_glass(canvas: Image.Image, info: dict, box: tuple[int, int, int, int], scale: float = 1.0,
               text_scale: float = 0.8, card: bool = True, globe_pos: str = "top",
               qr_url: str = "", qr_size: int = 0) -> None:
    """Caption in the bottom-left of `box`. card=False: no frosted card, a soft fade and text shadow instead.
    globe_pos: "top" = small globe with the country name beneath it in the top-right corner;
    "corner" = the same in the bottom-right corner; "text" = globe left of the text.
    qr_url/qr_size: QR code in the bottom-right corner, level with the bottom of the text."""
    x0, by0, x1, y1 = box
    t = scale * text_scale          # text sizes
    s = scale * (1 + text_scale) / 2  # globe, padding: shrink half as much as the text
    if not card:
        fade(canvas, box, int(900 * scale), 200)
    d = ImageDraw.Draw(canvas)
    f_head, f_sub = font("semibold", int(74 * t)), font("light", int(74 * t))
    f_date, f_alb = font("regular", int(54 * t)), font("semibold", int(36 * t))
    track = 5 * t
    gsize, pad, gap, margin = int(230 * s), int(54 * s), int(56 * s), int(120 * s)
    has_gps = info.get("lat") is not None and info.get("lon") is not None
    badge = globe_pos in ("top", "corner") and (has_gps or info.get("country"))
    corner = globe_pos == "corner"
    has_globe = has_gps and globe_pos == "text"
    gw = gsize + gap if has_globe else 0
    badge_w = int(300 * s) if corner and badge else 0  # bottom badge takes room from the text line
    qr_px = int(qr_size * s) if qr_url and qr_size else 0
    qr_gap = int(50 * s) if qr_px else 0
    max_tw = (x1 - x0) - 2 * margin - 2 * pad - gw - badge_w - qr_px - qr_gap

    head, sub = info.get("head", ""), info.get("sub", "")
    head = _fit(d, head, f_head, max_tw)
    sub_gap = 22 * t
    head_w = d.textlength(head, font=f_head)
    if sub:
        sub = _fit(d, sub, f_sub, max_tw - head_w - sub_gap) if max_tw - head_w - sub_gap > 80 * t else ""
    line2 = _fit(d, info.get("line2", ""), f_date, max_tw)
    album = _fit(d, info.get("album", "").upper(), f_alb, max_tw, track)

    tw = max(head_w + ((sub_gap + d.textlength(sub, font=f_sub)) if sub else 0),
             d.textlength(line2, font=f_date) if line2 else 0,
             (d.textlength(album, font=f_alb) + track * len(album)) if album else 0)
    lines_h = [int(96 * t), int(74 * t) if line2 else 0, int(50 * t) if album else 0]
    ch = max(gsize if has_globe else 0, sum(lines_h)) + 2 * pad
    cw = pad + gw + tw + pad
    cx0, cy1 = x0 + margin, y1 - margin
    if card:
        frosted(canvas, (cx0, cy1 - ch, cx0 + cw, cy1), radius=int(34 * s))
    if has_globe:
        g = globe(info["lat"], info["lon"], gsize)
        canvas.paste(g, (cx0 + pad, cy1 - pad - gsize - (ch - 2 * pad - gsize) // 2), g)

    tx = cx0 + pad + gw
    y = cy1 - pad - sum(lines_h) - (ch - 2 * pad - sum(lines_h)) // 2 + int(6 * t)

    # Text goes on its own layer; without the card it gets a soft shadow underneath.
    lx0, ly0 = int(tx - 40 * s), int(y - 40 * s)
    layer = Image.new("RGBA", (int(tw + 80 * s), int(sum(lines_h) + 80 * s)), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ox, oy = tx - lx0, y - ly0
    ld.text((ox, oy), head, font=f_head, fill=(255, 255, 255))
    if sub:
        ld.text((ox + head_w + sub_gap, oy), sub, font=f_sub, fill=(222, 222, 222))
    oy += lines_h[0]
    if line2:
        ld.text((ox, oy), line2, font=f_date, fill=(235, 235, 235))
        oy += lines_h[1]
    if album:
        x = ox
        for ch_ in album:
            ld.text((x, oy + 4 * t), ch_, font=f_alb, fill=(210, 205, 198))
            x += ld.textlength(ch_, font=f_alb) + track
    _paste_with_shadow(canvas, layer, (lx0, ly0), s, shadow=not card)

    text_bottom = y + sum(lines_h) - int(4 * t)
    if qr_px:
        stamp_qr(canvas, qr_url, x1 - margin, text_bottom, qr_px)
    if badge and globe_pos == "top":
        _corner_badge(canvas, info, right=x1 - margin, top=by0 + margin, s=s, t=t, card=card, has_gps=has_gps)
    elif badge_w:
        _corner_badge(canvas, info, right=x1 - margin - (pad if card else 0) - qr_px - qr_gap,
                      bottom=text_bottom, s=s, t=t, card=card, has_gps=has_gps)


def _paste_with_shadow(canvas: Image.Image, layer: Image.Image, pos: tuple[int, int], s: float, shadow: bool) -> None:
    if shadow:
        sh = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        sh.putalpha(layer.getchannel("A").point(lambda a: a * 150 // 255))
        sh = sh.filter(ImageFilter.GaussianBlur(10 * s))
        canvas.paste(sh, (pos[0], pos[1] + int(3 * s)), sh)
    canvas.paste(layer, pos, layer)


def _corner_badge(canvas: Image.Image, info: dict, right: int, s: float, t: float, card: bool, has_gps: bool,
                  bottom: int | None = None, top: int | None = None) -> None:
    """Small globe with the country name centred beneath it, placed by its top or its bottom edge."""
    gsize = int(200 * s)
    country = (info.get("country") or "").upper()
    f_c = font("semibold", int(34 * t))
    track = 5 * t
    d = ImageDraw.Draw(canvas)
    cw = d.textlength(country, font=f_c) + track * max(0, len(country) - 1) if country else 0
    label_h = int(50 * t) if country else 0
    w = int(max(gsize, cw))
    h = (gsize + int(18 * s) if has_gps else 0) + label_h
    pad = int(40 * s)
    layer = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    cx = pad + w / 2
    y = pad
    if has_gps:
        g = globe(info["lat"], info["lon"], gsize)
        layer.paste(g, (int(cx - gsize / 2), y), g)
        y += gsize + int(18 * s)
    if country:
        ld = ImageDraw.Draw(layer)
        x = cx - cw / 2
        for ch in country:
            ld.text((x, y), ch, font=f_c, fill=(225, 220, 212))
            x += ld.textlength(ch, font=f_c) + track
    if bottom is None:
        bottom = (top or 0) + h
    x0, y0 = right - w - pad, bottom - h - pad
    if card:
        frosted(canvas, (x0 + pad - int(30 * s), y0 + pad - int(30 * s), right + int(30 * s), bottom + int(30 * s)),
                radius=int(28 * s))
    else:
        # Soft dark glow behind globe and label, so the country stays readable on a bright sky.
        rx, ry = w * 0.62 + 40 * s, h * 0.55 + 30 * s   # ellipse radii around globe + label
        blur = min(rx, ry) * 0.45
        m = int(blur * 3)                                  # room for the blur to fade out fully
        glow = Image.new("L", (int(2 * rx) + 2 * m, int(2 * ry) + 2 * m), 0)
        ImageDraw.Draw(glow).ellipse((m, m, m + 2 * rx, m + 2 * ry), fill=125)
        glow = glow.filter(ImageFilter.GaussianBlur(blur))
        mx, my = x0 + pad + w / 2, y0 + pad + h * 0.55
        canvas.paste((0, 0, 0), (int(mx - rx - m), int(my - ry - m)), glow)
    _paste_with_shadow(canvas, layer, (int(x0), int(y0)), s, shadow=not card)
