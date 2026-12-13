# immich-frame

Your **Immich** photos on **Samsung The Frame**, with a caption that tells the story: **when** it was taken ("14 July 2023 · 3 years ago"), **where** (town, country and a small globe pointing at the spot) and **which album** it belongs to. Like Chromecast's Ambient Mode does with Google Photos.

It's a small, set-and-forget service: one Docker container, one `.env` file, no web UI, no database. Each round it:

1. Picks a random photo from Immich. You can limit it to albums (weighted by size, so every photo gets a fair chance), people or favourites.
2. Turns it into a 4K picture in one of seven themes:
   - `glass` (default): the photo fills the screen; date and album sit in a liquid-glass pill at the bottom left; town, country and a small globe sit in a matching pill in the top corner (or at the bottom right when the QR code is off)
   - `classic`: plain caption lines on a soft fade
   - `gallery`, `editorial`, `cinema`, `polaroid`, `colormat`: the photo is framed by a layout, such as a museum mat, a magazine page or prints on paper

   Two portrait photos go side by side, each with its own caption.
3. Uploads it to the Frame's *My Photos* and shows it.
4. Deletes the pictures it uploaded earlier, so the TV's storage doesn't fill up.

If someone is watching normal TV, it waits and doesn't change anything.

## What you need

- A Samsung The Frame on your home network. Give it a fixed IP address in your router.
- Immich running somewhere on the same network.
- A machine that is always on and runs Docker, such as the Immich server, a NAS or a Raspberry Pi.

## Setup

1. **Create an Immich API key.** In Immich, go to *Account Settings → API Keys → New API Key*. It needs these permissions: `asset.read`, `asset.view`, `asset.download` and `album.read`.
2. **Copy this folder** to the Docker machine and create your config:
   ```sh
   cp .env.example .env
   nano .env        # fill in IMMICH_URL, IMMICH_API_KEY, TV_HOST
   ```
3. **Turn the TV on**, either in Art Mode or normal TV mode, then start the service:
   ```sh
   docker compose up -d --build
   docker compose logs -f
   ```
4. **Allow the connection on the TV.** The first time, the Frame shows a pop-up asking to allow "ImmichFrame". Accept it with the remote. The pairing token is saved in `./data/tv-token.txt`, so you only do this once.

   If you missed the pop-up, go to *Settings → General → External Device Manager → Device Connection Manager*. Set *Access Notification* to "First time only" and remove any "Denied" entry.

## Choosing photos

| Setting | Example | Meaning |
|---|---|---|
| `IMMICH_ALBUMS` | `Summer 2025, Family` | Only these albums, by name as shown in Immich (upper/lower case doesn't matter). Each round picks one of them at random. Misspelled names are reported in the log. |
| `ALBUM_WEIGHTING` | `photos` | `photos`: albums are picked in proportion to their size, so every photo has about the same chance. `equal`: every album equally often. |
| `IMMICH_ALBUM_IDS` | `3f2a…,9bc1…` | Only these albums. Copy an album's ID from its URL in Immich (`/albums/<id>`). Each round picks one album at random. |
| `IMMICH_PERSON_IDS` | `a1b2…` | Only photos with these people (`/people/<id>`). |
| `IMMICH_FAVORITES_ONLY` | `true` | Only favourites. |

## Captions

| Setting | Default | |
|---|---|---|
| `SHOW_CAPTION` | `true` | Set to `false` for clean pictures. |
| `CAPTION_FIELDS` | `date,location,album` | Any of `date`, `location`, `album`, `people`, `description`. The order you list them is the order of the lines. |
| `CAPTION_LANG` | `en` | `de` writes German month names, country names and "vor 5 Jahren", for example "14. Juli 2023". |
| `CAPTION_SIZE` | `56` | Text size in pixels on the 4K picture (the glass card scales with it). |
| `THEME` | `glass` | `glass`: small globe, the date (and "years ago") as title, then the place, then the album. `classic`: plain lines on a soft fade (shows all `CAPTION_FIELDS`, including `people` and `description`). The full-picture themes lay out photo and caption together: `gallery` (white mat, museum label), `editorial` (photo beside a panel in the photo's colour, big date, small globe), `cinema` (whole photo on a blurred copy of itself), `polaroid` (prints on paper, handwritten caption), `colormat` (mat tinted in the photo's colour). They use `CAPTION_FIELDS` date, location and album; `CARD`, `TEXT_SCALE` and `GLOBE_POSITION` only apply to glass. |
| `GLOBE` | `always` | Glass theme: `always`, `abroad` (only for photos outside `HOME_COUNTRY`) or `off`. Needs GPS data in the photo. |
| `GLOBE_STYLE` | `pastel` | `pastel`: a flat, illustrated globe in soft sea blue and sand with a red map pin. `realistic`: a shaded Earth with green and desert land and ice caps. `dots`: the original white dotted globe. |
| `GLOBE_BADGE` | `capsule` | With `GLOBE_POSITION=top`: `capsule` puts the town (with the country beneath it) and the globe side by side in a liquid-glass pill, so all location info sits there. It is at the top right, or at the bottom right when `QR_CODE=off`. Long names end in "…". `stack` puts the globe above the country name, without a background. |
| `GLOBE_POSITION` | `top` | Glass theme: `top` puts a small globe with the country name beneath it in the top-right corner of each photo (the caption then shows just the town). `corner` puts it in the bottom-right corner instead, next to the caption. `text` puts the globe left of the caption. |
| `CARD` | `liquid` | Glass theme background. `liquid`: date and album sit in a smoked liquid-glass pill (the photo behind it shows through, blurred and slightly bent at the edges). The pill has a fixed width, longer text ends in "…", and the QR code beside it is exactly as tall as the pill. `on`: a flat frosted card. `off`: just a soft dark fade and a text shadow. |
| `TEXT_SCALE` | `0.68` | Glass theme: size of the caption text (the globe shrinks half as much). |
| `QR_CODE` | `off` | `on` adds a small QR code to every photo. Scan it with your phone to open that photo in the Immich app, for example to share or download it. Each photo of a portrait pair gets its own code. |
| `QR_LINK` | `app` | Where the QR code leads. `app`: `https://my.immich.app/photos/<id>`, which opens the photo in the Immich app on Android and iOS (the phone must be signed in to your server in the app). `web`: your own server in the browser, `<IMMICH_PUBLIC_URL>/photos/<id>`. `scheme`: `immich://asset?id=<id>`, the app's own link type; some camera apps won't open it. |
| `IMMICH_PUBLIC_URL` | (`IMMICH_URL`) | With `QR_LINK=web`: address used in the QR link, if your phone reaches Immich at a different address than the service does, for example `https://photos.example.com` instead of `http://192.168.1.10:2283`. |
| `HOME_COUNTRY` | `Germany` | Country name as Immich gives it. At home the caption shows just the town; abroad it adds the country, for example "Costa Calma, Spain". |

The place comes from the photo's GPS data, which Immich turns into city, region and country. Photos without GPS data simply have no place line.

## Other settings

`INTERVAL_MINUTES`, `PORTRAIT_MODE` (`pair`/`blur`/`crop`), `LANDSCAPE_MODE` (`crop`/`blur`), `MATTE` (`none`, or a Samsung matte such as `modern_polar`), `ONLY_IN_ART_MODE` and `KEEP_UPLOADED`. All of them are described in `.env.example`.

## Try it without the TV

This builds one picture and saves it to a file, without touching the TV:

```sh
pip install -r requirements.txt
IMMICH_URL=http://… IMMICH_API_KEY=… python immich_frame.py --preview test.jpg
```

## Good to know

- **Nothing is uploaded while the TV is off.** Before each round it asks the TV for its power state (`http://<TV_HOST>:8001/api/v2/`). In standby the Frame often stays on the network, so this check is what keeps it from uploading to a dark screen. It starts again on its own once the TV is on. If the Art Mode motion sensor has only turned the screen dark, the TV still counts as on.
- **Art Mode on 2024 and newer Frames.** Samsung changed the Art Mode API in recent firmware. If uploads fail, change the `samsungtvws` line in `requirements.txt` to the fork mentioned there, then rebuild.
- **Let the TV handle brightness.** The Frame's own Art Mode settings, such as the brightness sensor and the motion sensor that turns the screen off, keep working as normal.

## License

MIT, see [LICENSE](LICENSE).
