"""
immich-frame: show random Immich photos in Samsung The Frame's Art Mode.

Every INTERVAL_MINUTES it picks a random photo from Immich, turns it into a
3840x2160 JPEG (portrait photos are paired side by side or put on a blurred
background, with a caption showing date, place and album),
uploads it to the TV's "My Photos" collection, shows it, and
deletes older uploads so the TV's storage doesn't fill up.

All settings come from environment variables (see .env.example).
"""

from __future__ import annotations

import io
import json
import logging
import os
import random
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)  # the TV uses a self-signed cert
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

try:  # HEIC/HEIF support (iPhone photos)
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

import frame_theme  # noqa: E402  (caption themes, next to this file)
import frame_layouts  # noqa: E402  (full-picture themes)

log = logging.getLogger("immich-frame")

TV_W, TV_H = 3840, 2160


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def _env_list(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    immich_url: str = os.getenv("IMMICH_URL", "").rstrip("/")
    immich_api_key: str = os.getenv("IMMICH_API_KEY", "")
    album_ids: list[str] = field(default_factory=lambda: _env_list("IMMICH_ALBUM_IDS"))
    album_names: list[str] = field(default_factory=lambda: _env_list("IMMICH_ALBUMS"))
    # photos = big albums come up more often (every photo about equally likely); equal = every album equally often
    album_weighting: str = os.getenv("ALBUM_WEIGHTING", "photos").lower()
    person_ids: list[str] = field(default_factory=lambda: _env_list("IMMICH_PERSON_IDS"))
    favorites_only: bool = _env_bool("IMMICH_FAVORITES_ONLY")

    tv_host: str = os.getenv("TV_HOST", "")
    tv_port: int = int(os.getenv("TV_PORT", "8002"))
    tv_name: str = os.getenv("TV_CLIENT_NAME", "ImmichFrame")

    interval_minutes: float = float(os.getenv("INTERVAL_MINUTES", "15"))
    keep_uploaded: int = int(os.getenv("KEEP_UPLOADED", "3"))
    portrait_mode: str = os.getenv("PORTRAIT_MODE", "pair").lower()  # pair | blur | crop
    landscape_mode: str = os.getenv("LANDSCAPE_MODE", "crop").lower()  # crop | blur
    matte: str = os.getenv("MATTE", "none")
    only_in_art_mode: bool = _env_bool("ONLY_IN_ART_MODE", True)
    jpeg_quality: int = int(os.getenv("JPEG_QUALITY", "90"))

    # Caption with photo info, drawn in the bottom-left corner
    show_caption: bool = _env_bool("SHOW_CAPTION", True)
    caption_fields: list[str] = field(
        default_factory=lambda: _env_list("CAPTION_FIELDS") or ["date", "location", "album"])
    caption_lang: str = os.getenv("CAPTION_LANG", "en").lower()  # en | de
    caption_size: int = int(os.getenv("CAPTION_SIZE", "56"))  # px on the 4K canvas
    caption_font: str = os.getenv("CAPTION_FONT", "")  # path to a .ttf, optional (classic theme)
    # glass = caption over the full-screen photo (default); classic = plain lines on a fade;
    # gallery | editorial | cinema | polaroid | colormat = full-picture layouts (see frame_layouts.py)
    theme: str = os.getenv("THEME", "glass").lower()
    globe: str = os.getenv("GLOBE", "always").lower()  # always | abroad | off
    globe_style: str = os.getenv("GLOBE_STYLE", "pastel").lower()  # pastel | realistic | dots
    globe_badge: str = os.getenv("GLOBE_BADGE", "capsule").lower()  # capsule | stack (GLOBE_POSITION=top)
    # Glass theme background: liquid (glass panel + QR glass tile) | on (frosted card) | off (fade only)
    card: str = {"on": "frosted", "true": "frosted", "yes": "frosted", "1": "frosted", "frosted": "frosted",
                 "off": "off", "false": "off", "no": "off", "0": "off"}.get(
        os.getenv("CARD", "liquid").strip().lower(), os.getenv("CARD", "liquid").strip().lower())
    globe_position: str = os.getenv("GLOBE_POSITION", "top").lower()  # top | corner | text (glass theme)
    text_scale: float = float(os.getenv("TEXT_SCALE", "0.68"))  # glass theme: text size (1.0 = first version)
    home_country: str = os.getenv("HOME_COUNTRY", "Germany")  # country name as Immich gives it (English)
    # Small QR code on each photo that opens it in Immich. The link uses IMMICH_PUBLIC_URL
    # (the address your phone reaches Immich at), falling back to IMMICH_URL.
    qr_code: bool = _env_bool("QR_CODE", False)
    qr_size: int = 170  # px on the 4K canvas (classic and layout themes; the glass pills set their own size)
    # app    = https://my.immich.app/photos/<id>: opens the photo in the Immich app (universal/app link)
    # web    = <IMMICH_PUBLIC_URL>/photos/<id>: your own server in the browser
    # scheme = immich://asset?id=<id>: the app's own scheme (some camera apps won't open it)
    qr_link: str = os.getenv("QR_LINK", "app").lower()
    immich_public_url: str = os.getenv("IMMICH_PUBLIC_URL", "").rstrip("/")

    data_dir: Path = Path(os.getenv("DATA_DIR", "./data"))

    @property
    def token_file(self) -> Path:
        return self.data_dir / "tv-token.txt"

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"

    def validate(self) -> None:
        missing = [n for n, v in (("IMMICH_URL", self.immich_url),
                                  ("IMMICH_API_KEY", self.immich_api_key),
                                  ("TV_HOST", self.tv_host)) if not v]
        if missing:
            sys.exit(f"Missing required settings: {', '.join(missing)}")
        if self.portrait_mode not in ("pair", "blur", "crop"):
            sys.exit("PORTRAIT_MODE must be pair, blur or crop")
        if self.album_weighting not in ("photos", "equal"):
            sys.exit("ALBUM_WEIGHTING must be photos or equal")
        if self.theme not in ("glass", "classic") + frame_layouts.LAYOUTS:
            sys.exit("THEME must be one of: glass, classic, " + ", ".join(frame_layouts.LAYOUTS))
        if self.globe_position not in ("top", "corner", "text"):
            sys.exit("GLOBE_POSITION must be top, corner or text")
        if self.card not in ("liquid", "frosted", "off"):
            sys.exit("CARD must be liquid, on or off")
        if self.globe_style not in ("pastel", "realistic", "dots"):
            sys.exit("GLOBE_STYLE must be pastel, realistic or dots")
        if self.globe_badge not in ("capsule", "stack"):
            sys.exit("GLOBE_BADGE must be capsule or stack")
        if self.qr_link not in ("app", "web", "scheme"):
            sys.exit("QR_LINK must be app, web or scheme")
        if self.globe not in ("always", "abroad", "off"):
            sys.exit("GLOBE must be always, abroad or off")
        if self.landscape_mode not in ("crop", "blur"):
            sys.exit("LANDSCAPE_MODE must be crop or blur")


# --------------------------------------------------------------------------- #
# Immich
# --------------------------------------------------------------------------- #
class Immich:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.s = requests.Session()
        self.s.headers.update({"x-api-key": cfg.immich_api_key, "Accept": "application/json"})

    _album_cache: tuple[float, list[tuple[str, int]]] | None = None

    def rotation_albums(self) -> list[tuple[str, int]]:
        """(album id, photo count) for every album in the rotation.

        Built from IMMICH_ALBUM_IDS plus IMMICH_ALBUMS (resolved by name), refreshed
        every 10 minutes so new photos and renamed albums are picked up.
        """
        if not self.cfg.album_ids and not self.cfg.album_names:
            return []
        now = time.monotonic()
        if self._album_cache and now - self._album_cache[0] < 600:
            return self._album_cache[1]

        r = self.s.get(f"{self.cfg.immich_url}/api/albums", timeout=30)
        r.raise_for_status()
        shared = self.s.get(f"{self.cfg.immich_url}/api/albums", params={"shared": "true"}, timeout=30)
        albums = r.json() + (shared.json() if shared.ok else [])
        by_id = {a["id"]: a for a in albums}
        by_name: dict[str, dict] = {}
        for a in albums:
            by_name.setdefault(a.get("albumName", "").strip().lower(), a)

        chosen: dict[str, int] = {}
        missing: list[str] = []
        for aid in self.cfg.album_ids:
            a = by_id.get(aid)
            if a:
                chosen[aid] = int(a.get("assetCount") or 0)
            else:
                missing.append(aid)
        for name in self.cfg.album_names:
            a = by_name.get(name.strip().lower())
            if a:
                chosen[a["id"]] = int(a.get("assetCount") or 0)
            else:
                missing.append(name)
        if missing:
            log.warning("Albums not found in Immich (deleted or misspelled): %s", ", ".join(missing))
        if not chosen or not any(chosen.values()):
            raise RuntimeError("None of the configured albums exist in Immich or they are empty")

        result = list(chosen.items())
        if self._album_cache is None:
            log.info("Rotating through %d albums with %d photos (album choice: %s)",
                     len(result), sum(c for _, c in result), self.cfg.album_weighting)
        self._album_cache = (now, result)
        return result

    def rotation_album_ids(self) -> list[str]:
        return [aid for aid, _ in self.rotation_albums()]

    def random_assets(self, count: int) -> list[dict]:
        body: dict = {"size": count, "type": "IMAGE", "withExif": True, "withPeople": True}
        if self.cfg.favorites_only:
            body["isFavorite"] = True
        if self.cfg.person_ids:
            body["personIds"] = self.cfg.person_ids

        albums = self.rotation_albums()
        if albums:
            ids = [aid for aid, _ in albums]
            if self.cfg.album_weighting == "equal":
                # Every album equally often, however big it is.
                body["albumIds"] = [random.choice(ids)]
            else:
                # Big albums proportionally more often, so every photo has about the same chance.
                body["albumIds"] = random.choices(ids, weights=[c for _, c in albums], k=1)

        r = self.s.post(f"{self.cfg.immich_url}/api/search/random", json=body, timeout=30)
        r.raise_for_status()
        assets = r.json()
        # Skip trashed / archived items if the server returns them.
        return [a for a in assets if not a.get("isTrashed") and a.get("visibility", "timeline") != "hidden"]

    def album_names(self, asset_id: str) -> list[str]:
        try:
            r = self.s.get(f"{self.cfg.immich_url}/api/albums", params={"assetId": asset_id}, timeout=30)
            r.raise_for_status()
            albums = [a for a in r.json() if a.get("albumName")]
            # Prefer the albums from the rotation, e.g. "Sverje Erlös" over "Camera".
            rotation = {aid for aid, _ in self._album_cache[1]} if self._album_cache else set(self.cfg.album_ids)
            albums.sort(key=lambda a: a["id"] not in rotation)
            if rotation and any(a["id"] in rotation for a in albums):
                albums = [a for a in albums if a["id"] in rotation]
            return [a["albumName"] for a in albums]
        except Exception as e:  # noqa: BLE001 - captions are optional
            log.debug("album lookup failed for %s: %s", asset_id, e)
            return []

    def load_image(self, asset: dict) -> Image.Image:
        """Download the best available version of an asset as a PIL image."""
        aid = asset["id"]
        attempts = [
            f"/api/assets/{aid}/original",
            f"/api/assets/{aid}/thumbnail?size=fullsize",  # Immich >= 1.127, JPEG for RAW/HEIC
            f"/api/assets/{aid}/thumbnail?size=preview",   # ~1440px JPEG, always there
        ]
        last_err: Exception | None = None
        for path in attempts:
            try:
                r = self.s.get(f"{self.cfg.immich_url}{path}", timeout=120,
                               headers={"Accept": "*/*"})
                r.raise_for_status()
                img = Image.open(io.BytesIO(r.content))
                img.load()
                img = ImageOps.exif_transpose(img)
                return img.convert("RGB")
            except Exception as e:  # noqa: BLE001 - try the next variant
                last_err = e
                log.debug("Could not load %s via %s: %s", aid, path, e)
        raise RuntimeError(f"could not load asset {aid}: {last_err}")


# --------------------------------------------------------------------------- #
# Image composition
# --------------------------------------------------------------------------- #
def is_portrait(img: Image.Image) -> bool:
    return img.height > img.width


def crop_fill(img: Image.Image, w: int, h: int) -> Image.Image:
    return ImageOps.fit(img, (w, h), Image.Resampling.LANCZOS, centering=(0.5, 0.4))


def blur_fill(img: Image.Image, w: int, h: int) -> Image.Image:
    bg = crop_fill(img, w // 8, h // 8).filter(ImageFilter.GaussianBlur(6))
    bg = bg.resize((w, h), Image.Resampling.BILINEAR)
    bg = ImageEnhance.Brightness(bg).enhance(0.6)
    fg = ImageOps.contain(img, (w, h), Image.Resampling.LANCZOS)
    bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
    return bg


def pair(left: Image.Image, right: Image.Image, w: int, h: int, gap: int = 24) -> Image.Image:
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    half = (w - gap) // 2
    canvas.paste(crop_fill(left, half, h), (0, 0))
    canvas.paste(crop_fill(right, half, h), (half + gap, 0))
    return canvas


# --------------------------------------------------------------------------- #
# Captions (date · place · album)
# --------------------------------------------------------------------------- #
MONTHS = {
    "en": ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"],
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
           "August", "September", "Oktober", "November", "Dezember"],
}


_EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]+")


def clean_text(text: str) -> str:
    """Drop emoji (the caption font can't draw them) and tidy what's left."""
    text = _EMOJI.sub("", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    while (t := re.sub(r"\s*[-–·,&+]\s*$", "", text).strip()) != text:
        text = t
    return text


COUNTRY_DE = {
    "Germany": "Deutschland", "Spain": "Spanien", "Sweden": "Schweden", "Netherlands": "Niederlande",
    "Denmark": "Dänemark", "Norway": "Norwegen", "Morocco": "Marokko", "France": "Frankreich",
    "Italy": "Italien", "Austria": "Österreich", "Belgium": "Belgien", "Switzerland": "Schweiz",
    "United Kingdom": "Großbritannien", "United States of America": "USA", "Greece": "Griechenland",
    "Croatia": "Kroatien", "Poland": "Polen", "Czechia": "Tschechien", "Czech Republic": "Tschechien",
    "Finland": "Finnland", "Ireland": "Irland", "Iceland": "Island", "Hungary": "Ungarn",
    "Turkey": "Türkei", "Türkiye": "Türkei", "Egypt": "Ägypten", "Luxembourg": "Luxemburg",
    "Slovenia": "Slowenien", "Slovakia": "Slowakei", "Estonia": "Estland", "Latvia": "Lettland",
    "Lithuania": "Litauen", "Romania": "Rumänien", "Bulgaria": "Bulgarien", "Cyprus": "Zypern",
    "Canada": "Kanada", "Mexico": "Mexiko", "Japan": "Japan", "China": "China", "Thailand": "Thailand",
    "Australia": "Australien", "New Zealand": "Neuseeland", "South Africa": "Südafrika",
    "Tunisia": "Tunesien", "Brazil": "Brasilien", "Argentina": "Argentinien", "India": "Indien",
}


def _photo_date(asset: dict) -> tuple[int, int, int] | None:
    exif = asset.get("exifInfo") or {}
    raw = asset.get("localDateTime") or exif.get("dateTimeOriginal") or asset.get("fileCreatedAt")
    try:
        return int(raw[0:4]), int(raw[5:7]), int(raw[8:10])
    except (TypeError, ValueError, IndexError):
        return None


def _format_date(ymd: tuple[int, int, int], lang: str) -> str:
    y, m, d = ymd
    months = MONTHS.get(lang, MONTHS["en"])
    return f"{d}. {months[m - 1]} {y}" if lang == "de" else f"{d} {months[m - 1]} {y}"


def _years_ago(ymd: tuple[int, int, int], lang: str) -> str:
    y, m, d = ymd
    today = time.localtime()
    years = today.tm_year - y - ((today.tm_mon, today.tm_mday) < (m, d))
    if lang == "de":
        return "dieses Jahr" if years <= 0 else ("vor 1 Jahr" if years == 1 else f"vor {years} Jahren")
    return "this year" if years <= 0 else ("1 year ago" if years == 1 else f"{years} years ago")


def photo_url(asset: dict, cfg: Config) -> str:
    """Link that opens the photo: in the Immich app (QR_LINK=app/scheme) or on your server (web)."""
    if not cfg.qr_code:
        return ""
    if cfg.qr_link == "app":
        return f"https://my.immich.app/photos/{asset['id']}"
    if cfg.qr_link == "scheme":
        return f"immich://asset?id={asset['id']}"
    base = cfg.immich_public_url or cfg.immich_url.rstrip("/")
    return f"{base}/photos/{asset['id']}"


def caption_info(asset: dict, immich: Immich, cfg: Config) -> dict:
    """Data for the glass theme: headline (place), country, date line, album, GPS."""
    exif = asset.get("exifInfo") or {}
    fields = [f.lower() for f in cfg.caption_fields]
    country_en = exif.get("country") or ""
    country = COUNTRY_DE.get(country_en, country_en) if cfg.caption_lang == "de" else country_en
    abroad = bool(country_en) and country_en.lower() != cfg.home_country.lower()
    city = clean_text(exif.get("city") or "")

    ymd = _photo_date(asset) if "date" in fields else None
    date_txt = _format_date(ymd, cfg.caption_lang) if ymd else ""
    ago = _years_ago(ymd, cfg.caption_lang) if ymd else ""

    # Title: the date, with "5 years ago" in light weight next to it. Below it the place.
    # With the globe badge (top or corner) the country sits under the globe, so the text line shows just the town.
    corner = cfg.globe_position in ("top", "corner") and cfg.globe != "off"
    place = ""
    if "location" in fields:
        if corner and country:
            place = city
        else:
            place = ", ".join(x for x in (city, country if (abroad or not city) else "") if x)
    lat, lon = exif.get("latitude"), exif.get("longitude")
    show = cfg.globe == "always" or (cfg.globe == "abroad" and abroad)
    # Glass capsule on top: all location info (town and country) goes up there, beside the globe.
    capsule = (cfg.theme == "glass" and cfg.globe_position == "top" and cfg.globe_badge == "capsule"
               and cfg.globe != "off" and "location" in fields and show and (city or country or lat is not None))
    badge_place = ""
    if capsule:
        badge_place, place = city, ""
    head, sub, line2 = date_txt, (f"·  {ago}" if ago else ""), place
    if not head:
        head, sub, line2 = place, "", ""

    album = ""
    if "album" in fields:
        names = [n for n in (clean_text(x) for x in immich.album_names(asset["id"])) if n]
        album = names[0] if names else ""

    return {"place": badge_place, "head": head, "sub": sub, "line2": line2, "album": album,
            "country": country if corner and "location" in fields and show else "",
            "lat": lat if show else None, "lon": lon if show else None}


def layout_info(asset: dict, img: Image.Image, immich: Immich, cfg: Config) -> dict:
    """Data for the full-picture themes (frame_layouts)."""
    exif = asset.get("exifInfo") or {}
    fields = [f.lower() for f in cfg.caption_fields] if cfg.show_caption else []
    ymd = _photo_date(asset) if "date" in fields else None
    months = MONTHS.get(cfg.caption_lang, MONTHS["en"])
    country_en = exif.get("country") or ""
    country = COUNTRY_DE.get(country_en, country_en) if cfg.caption_lang == "de" else country_en
    abroad = bool(country_en) and country_en.lower() != cfg.home_country.lower()
    city = clean_text(exif.get("city") or "") if "location" in fields else ""
    country = country if "location" in fields else ""
    place = ", ".join(x for x in (city, country if (abroad or not city) else "") if x)
    album = ""
    if "album" in fields:
        names = [n for n in (clean_text(x) for x in immich.album_names(asset["id"])) if n]
        album = names[0] if names else ""
    show_globe = "location" in fields and (cfg.globe == "always" or (cfg.globe == "abroad" and abroad))
    return {"img": img, "date": _format_date(ymd, cfg.caption_lang) if ymd else "",
            "day": ymd[2] if ymd else 0, "month": months[ymd[1] - 1] if ymd else "", "year": ymd[0] if ymd else 0,
            "place": place, "city": city, "country": country if abroad else "", "album": album,
            "lat": exif.get("latitude") if show_globe else None, "lon": exif.get("longitude") if show_globe else None,
            "url": photo_url(asset, cfg), "qr_size": cfg.qr_size}


def caption_lines(asset: dict, immich: Immich, cfg: Config) -> list[str]:
    exif = asset.get("exifInfo") or {}
    lines: list[str] = []
    for f in cfg.caption_fields:
        f = f.lower()
        if f == "date":
            raw = asset.get("localDateTime") or exif.get("dateTimeOriginal") or asset.get("fileCreatedAt")
            if raw and len(raw) >= 10:
                try:
                    y, m, d = int(raw[0:4]), int(raw[5:7]), int(raw[8:10])
                    months = MONTHS.get(cfg.caption_lang, MONTHS["en"])
                    lines.append(f"{d}. {months[m - 1]} {y}" if cfg.caption_lang == "de"
                                 else f"{d} {months[m - 1]} {y}")
                except (ValueError, IndexError):
                    pass
        elif f == "location":
            parts = [exif.get("city"), exif.get("state"), exif.get("country")]
            seen: list[str] = []
            for p in parts:
                if p and p not in seen:
                    seen.append(p)
            if seen:
                lines.append(", ".join(seen))
        elif f == "album":
            names = [n for n in (clean_text(x) for x in immich.album_names(asset["id"])) if n]
            if names:
                lines.append(" · ".join(names[:2]))
        elif f == "description":
            if exif.get("description"):
                lines.append(exif["description"].strip()[:120])
        elif f == "people":
            people = [p.get("name") for p in asset.get("people") or [] if p.get("name")]
            if people:
                lines.append(", ".join(people[:4]))
    return lines


_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",  # Docker image (fonts-dejavu-core)
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def _font(cfg: Config, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in ([cfg.caption_font] if cfg.caption_font else []) + _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def draw_caption(img: Image.Image, lines: list[str], cfg: Config, box: tuple[int, int, int, int]) -> None:
    """Draw caption lines in the bottom-left of `box` (x0, y0, x1, y1) of the image."""
    if not lines:
        return
    x0, _, x1, y1 = box
    margin = int(cfg.caption_size * 1.6)
    big, small = _font(cfg, cfg.caption_size), _font(cfg, int(cfg.caption_size * 0.75))
    fonts = [big] + [small] * (len(lines) - 1)

    # Soft dark gradient behind the text so it stays readable on bright photos.
    line_h = [int((cfg.caption_size if i == 0 else cfg.caption_size * 0.75) * 1.35) for i in range(len(lines))]
    block_h = sum(line_h) + margin * 2
    grad = Image.new("L", (1, block_h))
    for y in range(block_h):
        grad.putpixel((0, y), int(150 * (y / block_h) ** 1.5))
    grad = grad.resize((x1 - x0, block_h))
    shade = Image.new("RGB", grad.size, (0, 0, 0))
    img.paste(shade, (x0, y1 - block_h), grad)

    d = ImageDraw.Draw(img)
    y = y1 - margin - sum(line_h)
    for text, font, h in zip(lines, fonts, line_h):
        d.text((x0 + margin + 2, y + 2), text, font=font, fill=(0, 0, 0))  # subtle shadow
        d.text((x0 + margin, y), text, font=font, fill=(240, 240, 240))
        y += h


def to_jpeg(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=True, progressive=False)
    return buf.getvalue()


def build_picture(immich: Immich, cfg: Config) -> tuple[bytes, list[str]]:
    """Return (jpeg bytes, list of asset ids used)."""
    assets = immich.random_assets(12)
    if not assets:
        raise RuntimeError("Immich returned no photos – check album/person filters")

    first = assets[0]
    img = immich.load_image(first)
    used = [first["id"]]

    def caption(out: Image.Image, asset: dict, box: tuple[int, int, int, int]) -> None:
        if not cfg.show_caption:
            if cfg.qr_code:
                frame_theme.stamp_qr(out, photo_url(asset, cfg), box[2] - 90, box[3] - 90, cfg.qr_size)
            return
        url = photo_url(asset, cfg)
        if cfg.theme == "glass":
            info = caption_info(asset, immich, cfg)
            if info["head"]:
                frame_theme.draw_glass(out, info, box, scale=cfg.caption_size / 56,
                                       text_scale=cfg.text_scale, card=cfg.card,
                                       globe_pos=cfg.globe_position, qr_url=url, qr_size=cfg.qr_size,
                                       badge_style=cfg.globe_badge, qr_enabled=cfg.qr_code)
                return
        else:
            draw_caption(out, caption_lines(asset, immich, cfg), cfg, box)
        if url:  # classic theme, or glass without caption text
            margin = int(cfg.caption_size * 1.6)
            frame_theme.stamp_qr(out, url, box[2] - margin, box[3] - margin, cfg.qr_size)

    full = (0, 0, TV_W, TV_H)

    if cfg.theme in frame_layouts.LAYOUTS:
        photos = [layout_info(first, img, immich, cfg)]
        if is_portrait(img) and cfg.portrait_mode == "pair":
            for cand in assets[1:6]:
                try:
                    other = immich.load_image(cand)
                except Exception as e:  # noqa: BLE001
                    log.debug("skip candidate %s: %s", cand["id"], e)
                    continue
                if is_portrait(other):
                    used.append(cand["id"])
                    photos.append(layout_info(cand, other, immich, cfg))
                    break
        return to_jpeg(frame_layouts.render(cfg.theme, photos), cfg.jpeg_quality), used

    if not is_portrait(img):
        out = blur_fill(img, TV_W, TV_H) if cfg.landscape_mode == "blur" else crop_fill(img, TV_W, TV_H)
        caption(out, first, full)
        return to_jpeg(out, cfg.jpeg_quality), used

    if cfg.portrait_mode == "pair":
        # Look for a second portrait photo among the other candidates.
        for cand in assets[1:6]:
            try:
                other = immich.load_image(cand)
            except Exception as e:  # noqa: BLE001
                log.debug("skip candidate %s: %s", cand["id"], e)
                continue
            if is_portrait(other):
                used.append(cand["id"])
                gap = 24
                half = (TV_W - gap) // 2
                out = pair(img, other, TV_W, TV_H, gap)
                caption(out, first, (0, 0, half, TV_H))
                caption(out, cand, (half + gap, 0, TV_W, TV_H))
                return to_jpeg(out, cfg.jpeg_quality), used
        log.info("No second portrait found, falling back to blurred background")

    out = crop_fill(img, TV_W, TV_H) if cfg.portrait_mode == "crop" else blur_fill(img, TV_W, TV_H)
    caption(out, first, full)
    return to_jpeg(out, cfg.jpeg_quality), used


# --------------------------------------------------------------------------- #
# State (which pictures we uploaded, so we can clean them up)
# --------------------------------------------------------------------------- #
def load_state(cfg: Config) -> dict:
    try:
        return json.loads(cfg.state_file.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {"uploaded": []}


def save_state(cfg: Config, state: dict) -> None:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    tmp = cfg.state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(cfg.state_file)


# --------------------------------------------------------------------------- #
# TV
# --------------------------------------------------------------------------- #
def connect_tv(cfg: Config):
    from samsungtvws import SamsungTVWS  # imported late so --preview works without it

    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    tv = SamsungTVWS(host=cfg.tv_host, port=cfg.tv_port, token_file=str(cfg.token_file),
                     name=cfg.tv_name, timeout=30)
    return tv.art()


def upload_matches(art, content_id: str, jpeg: bytes) -> bool:
    """Compare the TV's thumbnail for content_id with the picture we sent."""
    try:
        thumb = Image.open(io.BytesIO(art.get_thumbnail(content_id))).convert("L")
    except Exception as e:  # noqa: BLE001 - can't check, assume it's fine
        log.debug("thumbnail check skipped for %s: %s", content_id, e)
        return True
    ours = Image.open(io.BytesIO(jpeg)).convert("L")
    size = (32, 18)
    a = thumb.resize(size, Image.Resampling.BILINEAR).tobytes()
    b = ours.resize(size, Image.Resampling.BILINEAR).tobytes()
    diff = sum(abs(x - y) for x, y in zip(a, b)) / (size[0] * size[1])
    log.debug("thumbnail difference for %s: %.1f", content_id, diff)
    return diff < 30


def push_to_tv(cfg: Config, art, in_art_mode: bool, jpeg: bytes, state: dict) -> None:

    # Retry deleting failed uploads from earlier rounds.
    if state.get("failed"):
        try:
            art.delete_list(state["failed"])
            log.info("Deleted %d failed upload(s) from earlier rounds", len(state["failed"]))
            state["failed"] = []
            save_state(cfg, state)
        except Exception as e:  # noqa: BLE001
            log.warning("Could not delete failed uploads (%s), will retry", e)

    content_id = None
    for attempt in range(1, 4):
        log.info("Uploading %.1f MB to the TV...", len(jpeg) / 1e6)
        cid = art.upload(jpeg, file_type="JPEG", matte=cfg.matte, portrait_matte=cfg.matte)
        if not cid:
            raise RuntimeError("Upload returned no content id")
        if upload_matches(art, cid, jpeg):
            content_id = cid
            break
        # The TV filed a different picture under this new id. It's an entry our upload
        # created, so remove it again instead of letting strays pile up in My Photos.
        log.warning("TV stored something else under %s (attempt %d) - deleting it", cid, attempt)
        try:
            art.delete_list([cid])
        except Exception as e:  # noqa: BLE001
            log.warning("Could not delete %s now (%s), will retry", cid, e)
            state.setdefault("failed", []).append(cid)
            save_state(cfg, state)
    if content_id is None:
        raise RuntimeError("Upload could not be verified, will try again next round")

    log.info("Uploaded and verified as %s, selecting it", content_id)
    art.select_image(content_id, category="MY-C0002", show=in_art_mode)

    state["uploaded"].append(content_id)
    save_state(cfg, state)

    # Remove our older uploads, keep the newest KEEP_UPLOADED.
    old = state["uploaded"][:-cfg.keep_uploaded] if cfg.keep_uploaded > 0 else state["uploaded"][:-1]
    if old:
        try:
            art.delete_list(old)
            log.info("Deleted %d old picture(s) from the TV", len(old))
            state["uploaded"] = [c for c in state["uploaded"] if c not in old]
            save_state(cfg, state)
        except Exception as e:  # noqa: BLE001
            log.warning("Could not delete old pictures (%s), will retry next time", e)


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
class TVUnreachable(Exception):
    pass


class Status:
    """Log TV state changes once instead of every round."""
    last: str | None = None

    @classmethod
    def report(cls, state: str, message: str, level: int = logging.INFO) -> None:
        if state != cls.last:
            log.log(level, message)
            cls.last = state


def tv_power_state(cfg: Config) -> str | None:
    """The TV's own power state from its REST API: "on", "standby", or None if it doesn't say.
    In standby the Frame often stays on the network and its Art Mode channel may still answer,
    so this is the reliable way to tell whether the screen is actually on."""
    try:
        r = requests.get(f"http://{cfg.tv_host}:8001/api/v2/", timeout=4)
        r.raise_for_status()
        state = (r.json().get("device") or {}).get("PowerState")
        return str(state).lower() if state else None
    except requests.RequestException as e:
        raise TVUnreachable(str(e).splitlines()[0][:150]) from None
    except ValueError:
        return None


def run_once(cfg: Config, immich: Immich) -> None:
    # Is the TV switched on at all? Standby counts as off.
    power = tv_power_state(cfg)
    if power is not None and power != "on":
        Status.report("standby", f"TV is switched off ({power}) - waiting until it's on")
        return
    # Ask the TV first, so we don't download and build pictures nobody will see.
    try:
        art = connect_tv(cfg)
        if not art.supported():
            raise RuntimeError("This TV does not report Art Mode support")
        in_art_mode = str(art.get_artmode()).lower() == "on"
    except RuntimeError:
        raise
    except Exception as e:  # noqa: BLE001 - samsungtvws raises many kinds
        raise TVUnreachable(str(e).splitlines()[0][:150]) from None
    if cfg.only_in_art_mode and not in_art_mode:
        Status.report("tv-mode", "TV is not in Art Mode (someone is watching) - waiting")
        return
    Status.report("art-mode", "TV is in Art Mode - showing photos")

    jpeg, used = build_picture(immich, cfg)
    log.info("Built picture from asset(s) %s", ", ".join(used))
    push_to_tv(cfg, art, in_art_mode, jpeg, load_state(cfg))


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config()
    frame_theme.GLOBE_STYLE = cfg.globe_style

    # `python immich_frame.py --preview out.jpg` builds one picture without touching the TV.
    if len(sys.argv) >= 2 and sys.argv[1] == "--preview":
        if not cfg.immich_url or not cfg.immich_api_key:
            sys.exit("IMMICH_URL and IMMICH_API_KEY are required")
        jpeg, used = build_picture(Immich(cfg), cfg)
        out = Path(sys.argv[2] if len(sys.argv) > 2 else "preview.jpg")
        out.write_bytes(jpeg)
        print(f"Wrote {out} from {used}")
        return

    cfg.validate()
    immich = Immich(cfg)
    once = "--once" in sys.argv

    stop = False

    def _stop(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    log.info("Showing random Immich photos on %s every %g min", cfg.tv_host, cfg.interval_minutes)
    if cfg.qr_code:
        log.info("QR code on: %s link (%s)", cfg.qr_link, photo_url({"id": "<id>"}, cfg))
    if cfg.show_caption and cfg.theme == "glass":
        log.info("Caption theme: glass, card %s, text %g, globe %s (%s), font %s", cfg.card,
                 cfg.text_scale, cfg.globe, cfg.globe_position, frame_theme.font_name())
    elif cfg.theme in frame_layouts.LAYOUTS:
        log.info("Theme: %s, fonts %s / %s / %s", cfg.theme, frame_theme.font_name(),
                 " ".join(frame_layouts.face("serif", 20).getname()), " ".join(frame_layouts.face("script", 20).getname()))
    while not stop:
        started = time.monotonic()
        try:
            run_once(cfg, immich)
        except TVUnreachable as e:
            Status.report("offline", f"TV not reachable - probably fully switched off. Will keep trying. ({e})",
                          logging.WARNING)
        except requests.RequestException as e:
            log.error("Immich error: %s", str(e)[:200])
        except Exception as e:  # noqa: BLE001
            log.error("Round failed: %s", str(e)[:200])
            log.debug("details", exc_info=True)
        if once:
            break
        # Interval counts from the start of the round, so pictures change on time.
        deadline = started + cfg.interval_minutes * 60
        while not stop and time.monotonic() < deadline:
            time.sleep(0.5)


if __name__ == "__main__":
    main()
