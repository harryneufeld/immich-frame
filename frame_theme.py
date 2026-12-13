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
    # Inter Display: the leaner cut for large text (title date and "years ago")
    "display": ["interdisplay-medium.otf", "inter-medium.otf", "seguisb.ttf", "dejavusans-bold.ttf"],
    "display-thin": ["interdisplay-extralight.otf", "inter-extralight.otf", "segoeuil.ttf", "dejavusans-extralight.ttf",
                     "dejavusans.ttf"],
}
_VARIABLE = ["intervariable.ttf", "inter[opsz,wght].ttf", "inter-variable.ttf"]
_WEIGHT = {"light": 300, "regular": 400, "semibold": 600, "display": 500, "display-thin": 200}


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


GLOBE_STYLE = "pastel"  # pastel | realistic | dots; immich_frame sets it from GLOBE_STYLE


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


def _globe_pastel(lat: float, lon: float, size: int) -> Image.Image:
    """Flat, illustrated globe: soft sea blue and sand, white outline, small red map pin. RGBA."""
    import numpy as np
    ss = 3
    S = size * ss
    R = S / 2 / 1.03
    c = S / 2
    lat0 = math.radians(max(-40, min(50, lat)) * 0.85)
    lon0 = math.radians(lon)
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    x, y = (xx + 0.5 - c) / R, -(yy + 0.5 - c) / R
    r2 = x * x + y * y
    z = np.sqrt(np.clip(1 - r2, 0, 1))
    rho = np.sqrt(r2) + 1e-9
    cc = np.arcsin(np.clip(rho, 0, 1))
    sin_c, cos_c = np.sin(cc), np.cos(cc)
    la = np.degrees(np.arcsin(np.clip(cos_c * math.sin(lat0) + y * sin_c * math.cos(lat0) / rho, -1, 1)))
    lo = np.degrees(lon0 + np.arctan2(x * sin_c, rho * cos_c * math.cos(lat0) - y * sin_c * math.sin(lat0)))
    lo = (lo + 180) % 360 - 180
    mask, coast, _ = _land_maps()
    land = np.clip((_sample(mask, la, lo) - 0.35) / 0.3, 0, 1)[..., None]
    near = _sample(coast, la, lo)[..., None]
    sea = np.array([124, 170, 186], np.float32) * (1 - near * 0.35) + np.array([160, 198, 206], np.float32) * near * 0.35
    col = sea * (1 - land) + np.array([236, 224, 196], np.float32) * land
    col = col * (0.93 + 0.07 * z[..., None])
    rgba = np.zeros((S, S, 4), np.uint8)
    rgba[..., :3] = np.clip(col, 0, 255)
    rgba[..., 3] = (r2 <= 1) * 255
    img = Image.fromarray(rgba, "RGBA")
    d = ImageDraw.Draw(img)
    w = max(2, round(size / 45)) * ss
    d.ellipse((c - R - w / 2, c - R - w / 2, c + R + w / 2, c + R + w / 2), outline=(255, 255, 255, 230), width=w)
    # map pin with its tip on the spot
    p, q = math.radians(lat), math.radians(lon) - lon0
    px = c + R * math.cos(p) * math.sin(q)
    py = c - R * (math.cos(lat0) * math.sin(p) - math.sin(lat0) * math.cos(p) * math.cos(q))
    h, rr, red = R * 0.30, R * 0.10, (235, 72, 60, 255)
    d.polygon([(px, py), (px - rr * 0.95, py - h + rr * 0.3), (px + rr * 0.95, py - h + rr * 0.3)], fill=red)
    d.ellipse((px - rr, py - h - rr * 0.4, px + rr, py - h + rr * 1.6), fill=red)
    d.ellipse((px - rr * 0.38, py - h + rr * 0.22, px + rr * 0.38, py - h + rr * 0.98), fill=(255, 255, 255, 255))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def globe(lat: float, lon: float, size: int) -> Image.Image:
    """Globe turned towards (lat, lon) with a pin. RGBA. GLOBE_STYLE picks pastel, realistic or dots."""
    try:
        if GLOBE_STYLE == "pastel":
            return _globe_pastel(lat, lon, size)
        if GLOBE_STYLE == "realistic":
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


def liquid_glass(canvas: Image.Image, rect, radius: int, s: float = 1.0, smoke: float = 0.0) -> float:
    """Liquid-glass shape: the photo behind it blurred, a little brighter and more saturated, bent towards the
    edges like a lens, with a bright rim top-left fading out bottom-right and a soft shadow underneath.
    Returns the glass's mean brightness (0-255), so the caller can pick the text colour."""
    import numpy as np
    from PIL import ImageEnhance
    x0, y0, x1, y1 = [int(v) for v in rect]
    w, h = x1 - x0, y1 - y0
    blur, bend = 16 * s, 18 * s
    m = int(bend + 2 * blur)
    sh = Image.new("L", (w + 4 * m, h + 4 * m), 0)
    ImageDraw.Draw(sh).rounded_rectangle((2 * m, 2 * m, 2 * m + w, 2 * m + h), radius, fill=70)
    sh = sh.filter(ImageFilter.GaussianBlur(22 * s))
    canvas.paste((0, 0, 0), (x0 - 2 * m, y0 - 2 * m + int(12 * s)), sh)
    src = canvas.crop((x0 - m, y0 - m, x1 + m, y1 + m)).filter(ImageFilter.GaussianBlur(blur))
    a = np.asarray(ImageEnhance.Color(src).enhance(1.25), np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = (w - 1) / 2, (h - 1) / 2
    qx, qy = np.abs(xx - cx) - (w / 2 - radius), np.abs(yy - cy) - (h / 2 - radius)
    d = -(np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2) + np.minimum(np.maximum(qx, qy), 0) - radius)
    k = np.clip(1 - d / bend, 0, 1) ** 2  # lens: near the rim, sample from further out
    # outward direction = towards the nearest edge (the distance field's gradient), so long bars don't smear
    gy_, gx_ = np.gradient(-d)
    nl = np.sqrt(gx_ * gx_ + gy_ * gy_) + 1e-6
    nx, ny = gx_, gy_
    sx = np.clip(xx + m + nx / nl * k * bend, 0, a.shape[1] - 1).astype(int)
    sy = np.clip(yy + m + ny / nl * k * bend, 0, a.shape[0] - 1).astype(int)
    col = a[sy, sx] * 0.86 + 255 * 0.14
    if smoke:  # darker, smoked glass keeps white text readable on bright photos
        col = col * (1 - smoke) + np.array([22, 26, 34], np.float32) * smoke
    v = yy / max(h - 1, 1)
    col = col * (1 - 0.10 * v[..., None]) + 255 * (0.08 * (1 - v) ** 3)[..., None]
    aa = np.clip(d + 0.5, 0, 1)
    canvas.paste(Image.fromarray(np.clip(col, 0, 255).astype("uint8"), "RGB"), (x0, y0),
                 Image.fromarray((aa * 255).astype("uint8"), "L"))
    rim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rw = max(2, round(3 * s))
    rd.rounded_rectangle((0, 0, w - 1, h - 1), radius, outline=(255, 255, 255, 255), width=rw)
    rd.rounded_rectangle((rw + 1, rw + 1, w - rw - 2, h - rw - 2), radius - rw - 1, outline=(255, 255, 255, 90), width=1)
    grad = np.clip(1.15 - (xx / w * 0.55 + yy / h * 0.75), 0.18, 1)
    rim.putalpha(Image.fromarray((np.asarray(rim.getchannel("A"), np.float32) * grad).astype("uint8"), "L"))
    rim = rim.filter(ImageFilter.GaussianBlur(0.6))
    canvas.paste(rim, (x0, y0), rim)
    inside = d > 0
    return float(col[inside].mean()) if inside.any() else 128.0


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


CAPTION_TEXT_W = 720   # fixed text width of the caption panel (4K px at s = 1)
BADGE_TEXT_W = 300     # fixed text width of the location capsule


def draw_glass(canvas: Image.Image, info: dict, box: tuple[int, int, int, int], scale: float = 1.0,
               text_scale: float = 0.8, card: bool | str = "liquid", globe_pos: str = "top",
               qr_url: str = "", qr_size: int = 0, badge_style: str = "capsule",
               qr_enabled: bool | None = None) -> None:
    """Caption in the bottom-left of `box`.
    card: "liquid" = caption on a smoked liquid-glass panel and the QR code on a glass tile;
    True/"frosted" = frosted card; False/"off" = no card, a soft fade and text shadow instead.
    globe_pos: "top" = small globe with the country name beneath it in the top-right corner;
    "corner" = the same in the bottom-right corner; "text" = globe left of the text.
    qr_url/qr_size: QR code in the bottom-right corner, level with the bottom of the text. With card="liquid"
    the code is exactly as tall as the caption pill and qr_size is not used.
    qr_enabled: whether the QR feature is switched on (default: a QR url was given). Only when it is off
    does the capsule move from the top-right corner to the bottom right, where the QR code would sit.
    badge_style (top position): "capsule" = country and globe side by side in a liquid-glass capsule;
    "stack" = globe with the country beneath it, no background."""
    x0, by0, x1, y1 = box
    t = scale * text_scale          # text sizes
    s = scale * (1 + text_scale) / 2  # globe, padding: shrink half as much as the text
    liquid = card == "liquid"
    card = bool(card) and card != "off" and not liquid   # card from here on = frosted card
    if not card and not liquid:
        fade(canvas, box, int(900 * scale), 200)
    d = ImageDraw.Draw(canvas)
    f_head, f_sub = font("display", int(55 * t)), font("display-thin", int(55 * t))
    f_date, f_alb = font("regular", int(54 * t)), font("semibold", int(36 * t))
    track = 5 * t
    gsize, pad, gap, margin = int(230 * s), int(54 * s), int(56 * s), int(120 * s)
    has_gps = info.get("lat") is not None and info.get("lon") is not None
    badge = globe_pos in ("top", "corner") and (has_gps or info.get("country") or info.get("place"))
    corner = globe_pos == "corner"
    has_globe = has_gps and globe_pos == "text"
    gw = gsize + gap if has_globe else 0
    badge_w = int(300 * s) if corner and badge else 0  # bottom badge takes room from the text line
    cap_h = int(143 * s) + 2 * int(17 * s)        # height of the location capsule = height of every pill
    # liquid: the QR code is exactly as tall as the pills; otherwise it uses qr_size
    qr_px = (cap_h if liquid else int(qr_size * s)) if qr_url and (qr_size or liquid) else 0
    qr_gap = int(50 * s) if qr_px else 0
    max_tw = (x1 - x0) - 2 * margin - 2 * pad - gw - badge_w - qr_px - qr_gap

    # Fixed text width: every panel has the same size; longer text ends in "…".
    tw = min(max_tw, int(CAPTION_TEXT_W * s))
    head, sub = info.get("head", ""), info.get("sub", "")
    head = _fit(d, head, f_head, tw)
    sub_gap = 15 * t
    head_w = d.textlength(head, font=f_head)
    if sub:
        sub = _fit(d, sub, f_sub, tw - head_w - sub_gap) if tw - head_w - sub_gap > 80 * t else ""
    line2 = _fit(d, info.get("line2", ""), f_date, tw)
    album = _fit(d, info.get("album", "").upper(), f_alb, tw, track)
    lines_h = [int(70 * t), int(74 * t) if line2 else 0, int(50 * t) if album else 0]
    ch = max(gsize if has_globe else 0, sum(lines_h)) + 2 * pad
    px_extra = 0
    if liquid:
        # All pills: caption, QR code and location capsule share one height; the caption is a capsule too.
        ch = max(cap_h, sum(lines_h) + 2 * int(22 * s))
        px_extra = int(ch * 0.16)
        qr_px = ch if qr_px else 0
    cw = pad + px_extra + gw + tw + pad + px_extra
    cx0, cy1 = x0 + margin, y1 - margin
    ink = ((255, 255, 255), (222, 222, 222), (235, 235, 235), (210, 205, 198))
    if card:
        frosted(canvas, (cx0, cy1 - ch, cx0 + cw, cy1), radius=int(34 * s))
    elif liquid:
        bright = liquid_glass(canvas, (cx0, cy1 - ch, cx0 + cw, cy1), ch // 2, s, smoke=0.22)
        if bright > 165:  # very bright glass: dark text instead
            ink = ((30, 33, 38), (70, 74, 80), (50, 54, 60), (90, 94, 100))
    if has_globe:
        g = globe(info["lat"], info["lon"], gsize)
        canvas.paste(g, (cx0 + pad, cy1 - pad - gsize - (ch - 2 * pad - gsize) // 2), g)

    tx = cx0 + pad + px_extra + gw
    y = cy1 - pad - sum(lines_h) - (ch - 2 * pad - sum(lines_h)) // 2 + int(6 * t)

    # Text goes on its own layer; without the card it gets a soft shadow underneath.
    lx0, ly0 = int(tx - 40 * s), int(y - 40 * s)
    layer = Image.new("RGBA", (int(tw + 80 * s), int(sum(lines_h) + 80 * s)), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ox, oy = tx - lx0, y - ly0
    ld.text((ox, oy), head, font=f_head, fill=ink[0])
    if sub:
        ld.text((ox + head_w + sub_gap, oy), sub, font=f_sub, fill=ink[1])
    oy += lines_h[0]
    if line2:
        ld.text((ox, oy), line2, font=f_date, fill=ink[2])
        oy += lines_h[1]
    if album:
        x = ox
        for ch_ in album:
            ld.text((x, oy + 4 * t), ch_, font=f_alb, fill=ink[3])
            x += ld.textlength(ch_, font=f_alb) + track
    _paste_with_shadow(canvas, layer, (lx0, ly0), s, shadow=not card and not liquid)

    text_bottom = y + sum(lines_h) - int(4 * t)
    if qr_px and liquid:  # no glass behind the code, just the code itself, level with the caption pill
        stamp_qr(canvas, qr_url, x1 - margin, cy1, qr_px)
    elif qr_px:
        stamp_qr(canvas, qr_url, x1 - margin, text_bottom, qr_px)
    if badge and globe_pos == "top" and badge_style == "capsule":
        # QR feature switched off: the capsule takes its place, bottom right, level with the caption panel.
        if qr_enabled is None:
            qr_enabled = bool(qr_url)
        cap_top = by0 + margin if qr_enabled else cy1 - cap_h
        _capsule_badge(canvas, info, right=x1 - margin, top=cap_top, s=s, t=t, has_gps=has_gps)
    elif badge and globe_pos == "top":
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


def _capsule_badge(canvas: Image.Image, info: dict, right: int, top: int, s: float, t: float, has_gps: bool) -> None:
    """Liquid-glass capsule in the top-right corner: the place (town over country) on the left, globe on the right."""
    place = info.get("place") or ""
    country = (info.get("country") or "").upper()
    gsize = int(143 * s)
    inset = int(17 * s)
    h = gsize + 2 * inset
    f_p = font("regular", int(50 * t))
    f_c = font("semibold", int(34 * t))
    track = 6 * t
    d = ImageDraw.Draw(canvas)
    left_pad = int(46 * s)
    # Fixed size: the text area is always BADGE_TEXT_W wide; longer names end in "…".
    tw = int(BADGE_TEXT_W * s) if (place or country) else 0
    place = _fit(d, place, f_p, tw) if place else ""
    country = _fit(d, country, f_c, tw, track) if country else ""
    if has_gps and tw:
        w = int(left_pad + tw + int(40 * s) + gsize + inset)
    elif has_gps:
        w = h
    else:
        w = int(2 * left_pad + tw)
    x0 = right - w
    bright = liquid_glass(canvas, (x0, top, right, top + h), h // 2, s)
    if has_gps:
        g = globe(info["lat"], info["lon"], gsize)
        sh = Image.new("RGBA", (gsize + 40, gsize + 40), (0, 0, 0, 0))
        sh.paste(g, (20, 20), g)
        shadow = Image.new("RGBA", sh.size, (0, 0, 0, 0))
        shadow.putalpha(sh.getchannel("A").point(lambda a: a * 60 // 255))
        shadow = shadow.filter(ImageFilter.GaussianBlur(6 * s))
        gx, gy = right - inset - gsize, top + inset
        canvas.paste(shadow, (gx - 20, gy - 20 + int(3 * s)), shadow)
        canvas.paste(g, (gx, gy), g)
    if not tw:
        return
    dark = bright > 165
    ink, ink2 = ((34, 38, 44), (80, 84, 92)) if dark else ((252, 250, 246), (222, 218, 210))
    x = x0 + left_pad
    # vertical layout: town and country as one block centred in the capsule
    hp = int(f_p.size * 1.15) if place else 0
    hc = int(f_c.size * 1.1) if country else 0
    gap = int(10 * t) if place and country else 0
    y = top + (h - (hp + gap + hc)) / 2
    if place:
        d.text((x, y - f_p.size * 0.12), place, font=f_p, fill=ink)
        y += hp + gap
    if country:
        cx = x
        for ch in country:
            d.text((cx, y - f_c.size * 0.1), ch, font=f_c, fill=ink2 if place else ink)
            cx += d.textlength(ch, font=f_c) + track
