"""Dessin des cosmétiques de Sorn, fidèle aux images des objets (30/11/2026,
demande de l'auteur : « que ça corresponde plus aux images des items »).

- **Cadre** : l'image de l'objet (`assets/items/<code>.png`, un anneau sur fond
  transparent) est posée autour de l'avatar ; son trou est mesuré pour que
  l'avatar s'y loge. Sans image, le cadre reste un anneau de couleur.
- **Fond** : le dégradé de la bannière de l'objet, et son motif (`motif`) —
  branche fleurie, feuilles, braises, aurore, nuit d'hiver.
- **Titre** : la plume et l'encrier de l'objet à droite du titre ; un
  `gradient` peint le texte en dégradé, `sparkles` / `frost` ajoutent des
  éclats ou du givre.

L'apparence vient de `stat_bonuses` de l'objet, plus `code` (posé par
`cosmetic_resolver.look_of`)."""

from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from app.shared.paths import ITEMS_ASSETS_DIR


def _rgba(color, alpha: int = 255) -> tuple[int, int, int, int]:
    color = list(color or (255, 255, 255))
    return (int(color[0]), int(color[1]), int(color[2]), int(color[3]) if len(color) > 3 else alpha)


@lru_cache(maxsize=64)
def _item_art(code: str | None) -> Image.Image | None:
    if not code:
        return None
    for ext in ("png", "webp", "jpg"):
        path = ITEMS_ASSETS_DIR / f"{code}.{ext}"
        if path.exists():
            try:
                img = Image.open(path).convert("RGBA")
            except Exception:
                return None
            box = img.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
            return img.crop(box) if box else None
    return None


# ------------------------------------------------------------------ cadre --
#: Débord de l'image du cadre autour de l'avatar (px) — l'ancien anneau en prenait 7 à 11.
OUTER_MARGIN = 16

@lru_cache(maxsize=64)
def _ring_hole(code: str) -> tuple[float, float, float] | None:
    """(centre x, centre y, rayon du trou) de l'anneau, mesurés sur l'image :
    médiane, sur 72 directions, de la distance au premier pixel opaque."""
    art = _item_art(code)
    if art is None:
        return None
    alpha = art.getchannel("A")
    w, h = art.size
    cx, cy = w / 2, h / 2
    if alpha.getpixel((int(cx), int(cy))) > 100:
        return None  # pas un anneau : plein au centre
    hits = []
    for k in range(72):
        a = math.radians(k * 5)
        r = 0.0
        while r < max(w, h) / 2:
            x, y = int(cx + r * math.cos(a)), int(cy + r * math.sin(a))
            if not (0 <= x < w and 0 <= y < h):
                break
            if alpha.getpixel((x, y)) > 110:
                hits.append(r)
                break
            r += 1.0
    if len(hits) < 36:
        return None
    hits.sort()
    return cx, cy, hits[len(hits) // 2]


def framed_with_art(avatar_circle: Image.Image, look: dict) -> tuple[Image.Image, int] | None:
    """Avatar dans l'image du cadre, ou None si l'objet n'a pas d'image d'anneau."""
    code = look.get("code")
    hole = _ring_hole(code) if code else None
    if hole is None:
        return None
    art = _item_art(code)
    cx, cy, r_in = hole
    radius = avatar_circle.width / 2
    # Même encombrement que l'ancien anneau : l'image tient dans le rayon de
    # l'avatar + OUTER_MARGIN, et l'avatar rétrécit pour remplir le trou (le bord
    # de l'anneau le recouvre un peu : jamais de jour entre les deux).
    outer = max(cx, art.width - cx, cy, art.height - cy)
    scale = (radius + OUTER_MARGIN) / outer
    frame = art.resize((max(1, round(art.width * scale)), max(1, round(art.height * scale))),
                       Image.Resampling.LANCZOS)
    inner = max(8, round(r_in * scale + 3))
    avatar = avatar_circle.resize((2 * inner, 2 * inner), Image.Resampling.LANCZOS)
    fcx, fcy = cx * scale, cy * scale
    half = math.ceil(max(fcx, frame.width - fcx, fcy, frame.height - fcy, radius))
    pad = 16 if look.get("glow") else 0
    size = 2 * (half + pad)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    centre = size / 2
    if look.get("glow"):
        halo = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        g = radius + 18
        ImageDraw.Draw(halo).ellipse([(centre - g, centre - g), (centre + g, centre + g)],
                                     fill=_rgba(look.get("color"), 150))
        out.alpha_composite(halo.filter(ImageFilter.GaussianBlur(12)))
    out.alpha_composite(avatar, (round(centre - inner), round(centre - inner)))
    out.alpha_composite(frame, (round(centre - fcx), round(centre - fcy)))
    return out, round(centre - radius)


# ------------------------------------------------------------------- fond --
def _flower(size: int, color, centre_color, rot: float) -> Image.Image:
    """Fleur de cerisier : 5 pétales échancrés, cœur clair."""
    pad = int(size * 1.3)
    img = Image.new("RGBA", (pad, pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = pad / 2
    for i in range(5):
        a = math.radians(rot + i * 72)
        px, py = c + size * 0.27 * math.cos(a), c + size * 0.27 * math.sin(a)
        pr = size * 0.24
        d.ellipse([(px - pr, py - pr), (px + pr, py + pr)], fill=color)
        nx, ny = c + size * 0.52 * math.cos(a), c + size * 0.52 * math.sin(a)
        nr = size * 0.06
        d.ellipse([(nx - nr, ny - nr), (nx + nr, ny + nr)], fill=(0, 0, 0, 0))
    cr = size * 0.09
    d.ellipse([(c - cr, c - cr), (c + cr, c + cr)], fill=centre_color)
    return img


def _leaf(length: int, color, rot: float) -> Image.Image:
    """Feuille en amande avec sa nervure."""
    w = length * 0.42
    img = Image.new("RGBA", (length + 4, int(w) + 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    top, bottom = [], []
    for k in range(21):
        t = k / 20
        x = 2 + t * length
        half = math.sin(math.pi * t) ** 0.9 * w / 2
        top.append((x, 2 + w / 2 - half))
        bottom.append((x, 2 + w / 2 + half))
    d.polygon(top + bottom[::-1], fill=color)
    vein = tuple(min(255, int(v * 1.35)) for v in color[:3]) + (min(255, color[3] + 30),)
    d.line([(4, 2 + w / 2), (length - 2, 2 + w / 2)], fill=vein, width=1)
    return img.rotate(rot, expand=True, resample=Image.Resampling.BICUBIC)


def _paste_centered(layer: Image.Image, img: Image.Image, x: float, y: float) -> None:
    layer.alpha_composite(img, (int(x - img.width / 2), int(y - img.height / 2)))


def _branch(draw: ImageDraw.ImageDraw, rng: random.Random, x: float, y: float, angle: float,
            length: float, width: float, depth: int, tips: list, color) -> None:
    """Branche qui se divise ; les bouts (`tips`) recevront fleurs et feuilles."""
    steps = 6
    for _ in range(steps):
        angle += rng.uniform(-0.22, 0.22)
        nx, ny = x + math.cos(angle) * length / steps, y + math.sin(angle) * length / steps
        draw.line([(x, y), (nx, ny)], fill=color, width=max(1, int(width)))
        r = width / 2
        draw.ellipse([(nx - r, ny - r), (nx + r, ny + r)], fill=color)
        if depth > 0 and rng.random() < 0.38:
            _branch(draw, rng, nx, ny, angle + rng.choice((-1, 1)) * rng.uniform(0.5, 0.9),
                    length * 0.45, width * 0.55, depth - 1, tips, color)
        tips.append((nx, ny, width))
        x, y = nx, ny
        width = max(1.5, width * 0.86)


def _blossoms(layer: Image.Image, rng: random.Random, points, palette, look, scale: float) -> None:
    centre = _rgba(look.get("centre") or (255, 240, 200), 230)
    kind = look.get("bloom", "flower")
    for x, y, w in points:
        if w > 9 and rng.random() < 0.6:
            continue
        for _ in range(rng.randint(1, 2)):
            col = rng.choice(palette)
            col = (*col[:3], min(255, col[3] + 55))
            ox, oy = rng.uniform(-14, 14) * scale, rng.uniform(-14, 14) * scale
            if kind == "leaf" or (kind == "mixed" and rng.random() < 0.5):
                _paste_centered(layer, _leaf(int(rng.randint(26, 40) * scale), col, rng.uniform(0, 360)),
                                x + ox, y + oy)
            else:
                _paste_centered(layer, _flower(int(rng.randint(26, 40) * scale), col, centre,
                                               rng.uniform(0, 72)), x + ox, y + oy)


def _falling(layer: Image.Image, rng: random.Random, palette, look, count: int) -> None:
    w, h = layer.size
    kind = look.get("bloom", "flower")
    centre = _rgba(look.get("centre") or (255, 240, 200), 160)
    for _ in range(count):
        col = rng.choice(palette)
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        if kind == "leaf" or (kind == "mixed" and rng.random() < 0.5):
            _paste_centered(layer, _leaf(rng.randint(18, 34), col, rng.uniform(0, 360)), x, y)
        else:
            _paste_centered(layer, _flower(rng.randint(18, 38), col, (*centre[:3], col[3]),
                                           rng.uniform(0, 72)), x, y)


def _embers(base: Image.Image, rng: random.Random, count: int) -> None:
    w, h = base.size
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(count):
        x, y = rng.uniform(0, w), rng.uniform(h * 0.15, h)
        r = rng.uniform(1.5, 4.5)
        col = rng.choice(((255, 170, 60), (255, 120, 40), (255, 220, 120)))
        d.ellipse([(x - r, y - r), (x + r, y + r)], fill=(*col, 255))
    base.alpha_composite(layer.filter(ImageFilter.GaussianBlur(5)))
    base.alpha_composite(layer.filter(ImageFilter.GaussianBlur(5)))
    base.alpha_composite(layer)


def _dust(base: Image.Image, rng: random.Random, count: int, color) -> None:
    """Paillettes : petits éclats à quatre branches."""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w, h = base.size
    for _ in range(count):
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        s = rng.uniform(3, 9)
        a = rng.randint(120, 230)
        d.line([(x - s, y), (x + s, y)], fill=(*color[:3], a), width=1)
        d.line([(x, y - s), (x, y + s)], fill=(*color[:3], a), width=1)
        d.ellipse([(x - 1.5, y - 1.5), (x + 1.5, y + 1.5)], fill=(255, 255, 255, a))
    base.alpha_composite(layer.filter(ImageFilter.GaussianBlur(2)))
    base.alpha_composite(layer)


def _aurora(base: Image.Image, rng: random.Random) -> None:
    """Rideaux d'aurore : des voiles verticaux qui ondulent sur toute la largeur."""
    w, h = base.size
    band = min(h, 420)
    for color, y0, phase, amp in (((80, 255, 190), 0.45, 0.0, 0.16), ((170, 110, 255), 0.62, 2.1, 0.12),
                                  ((90, 210, 255), 0.30, 4.0, 0.10)):
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        for x in range(0, w, 3):
            yb = band * (y0 + amp * math.sin(x / 140 + phase) + 0.04 * math.sin(x / 37 + phase * 2))
            tall = band * (0.30 + 0.12 * math.sin(x / 61 + phase))
            for k in range(6):
                a = int(110 * (1 - k / 6) ** 1.6)
                d.line([(x, yb - tall * k / 6), (x, yb - tall * (k + 1) / 6)], fill=(*color, a), width=3)
        base.alpha_composite(layer.filter(ImageFilter.GaussianBlur(7)))
        core = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(core).line(
            [(x, band * (y0 + amp * math.sin(x / 140 + phase) + 0.04 * math.sin(x / 37 + phase * 2)))
             for x in range(0, w + 6, 6)], fill=(*[min(255, c + 60) for c in color], 170), width=4)
        base.alpha_composite(core.filter(ImageFilter.GaussianBlur(4)))


def _snowflake(d: ImageDraw.ImageDraw, x: float, y: float, s: float, a: int) -> None:
    for k in range(6):
        ang = math.radians(k * 60)
        ex, ey = x + s * math.cos(ang), y + s * math.sin(ang)
        d.line([(x, y), (ex, ey)], fill=(235, 245, 255, a), width=2 if s > 9 else 1)
        for f in (0.55,):
            bx, by = x + s * f * math.cos(ang), y + s * f * math.sin(ang)
            for side in (-1, 1):
                ba = ang + side * math.radians(40)
                d.line([(bx, by), (bx + s * 0.3 * math.cos(ba), by + s * 0.3 * math.sin(ba))],
                       fill=(235, 245, 255, a), width=1)


def _winter_night(base: Image.Image, rng: random.Random) -> None:
    """Nuit de Noël : étoiles, la grande étoile, flocons, sapins enneigés."""
    w, h = base.size
    sky = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(sky)
    for _ in range(int(w * h / 2600)):
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.choice((0.8, 1.0, 1.2, 1.6))
        d.ellipse([(x - r, y - r), (x + r, y + r)], fill=(255, 255, 255, rng.randint(90, 220)))
    base.alpha_composite(sky)
    # La grande étoile : en haut à droite sur un bandeau (aperçu), en bas à
    # gauche sur la bannière /profil (le badge de rang occupe le haut droit).
    tall = h > 400
    sx, sy = (w * 0.10, h - 95) if tall else (w * 0.82, min(h * 0.22, 70))
    star = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(star)
    for length, width, a in ((70, 3, 230), (34, 2, 200)):
        for ang in ((0, 90) if length == 70 else (45, 135)):
            dx, dy = math.cos(math.radians(ang)) * length, math.sin(math.radians(ang)) * length
            sd.line([(sx - dx, sy - dy), (sx + dx, sy + dy)], fill=(230, 240, 255, a), width=width)
    sd.ellipse([(sx - 6, sy - 6), (sx + 6, sy + 6)], fill=(255, 255, 255, 255))
    glow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([(sx - 30, sy - 30), (sx + 30, sy + 30)], fill=(180, 210, 255, 150))
    base.alpha_composite(glow.filter(ImageFilter.GaussianBlur(14)))
    base.alpha_composite(star.filter(ImageFilter.GaussianBlur(1)))
    # Flocons.
    flakes = Image.new("RGBA", base.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(flakes)
    for _ in range(int(w * h / (14000 if not tall else 22000))):
        _snowflake(fd, rng.uniform(0, w), rng.uniform(0, h), rng.uniform(5, 13), rng.randint(70, 150))
    base.alpha_composite(flakes)
    # Sapins enneigés sur la droite, posés sur une bande de neige, en bas de l'image.
    ground = h
    trees = Image.new("RGBA", base.size, (0, 0, 0, 0))
    td = ImageDraw.Draw(trees)
    for k in range(9):
        tx = w * 0.62 + k * w * 0.05 + rng.uniform(-14, 14)
        th = rng.uniform(70, 130)
        base_y = ground - 8 + rng.uniform(-4, 6)
        tiers = 4
        for t in range(tiers):
            top = base_y - th + t * th / tiers * 0.85
            bot = top + th / tiers * 1.35
            half = th * 0.16 * (1 + t * 0.55)
            td.polygon([(tx, top), (tx - half, bot), (tx + half, bot)], fill=(10, 24, 58, 235))
            td.polygon([(tx, top), (tx - half * 0.55, top + (bot - top) * 0.45),
                        (tx + half * 0.5, top + (bot - top) * 0.40)], fill=(225, 238, 255, 210))
    td.ellipse([(w * 0.42, ground - 22), (w * 1.15, ground + 60)], fill=(205, 225, 250, 120))
    base.alpha_composite(trees)


def draw_motif(bg: Image.Image, look: dict, seed: int) -> bool:
    """Dessine le motif du fond porté ; False s'il n'en a pas (pétales seuls)."""
    motif = look.get("motif")
    if not motif:
        return False
    rng = random.Random(seed)
    w, h = bg.size
    palette = [_rgba(c) for c in look.get("petals") or []] or [(255, 200, 215, 80)]
    if motif == "aurora":
        _aurora(bg, rng)
    if motif == "winter":
        _winter_night(bg, rng)
        return True
    layer = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    if look.get("branch", True):
        branch_col = _rgba(look.get("branch_color") or (34, 16, 20), 225)
        tips: list = []
        d = ImageDraw.Draw(layer)
        # Une branche qui entre par le coin haut droit, une autre par le bas gauche.
        _branch(d, rng, w + 10, -10, math.radians(rng.uniform(155, 168)), w * 0.30, 12, 2, tips, branch_col)
        _branch(d, rng, -10, h + 10, math.radians(rng.uniform(-30, -15)), w * 0.30, 11, 2, tips, branch_col)
        _blossoms(layer, rng, tips, palette, look, 1.0)
    _falling(layer, rng, palette, look, count=max(14, int(w * h / 26000)))
    bg.alpha_composite(layer)
    if motif == "embers":
        _embers(bg, rng, count=max(30, int(w * h / 9000)))
    if look.get("dust"):
        _dust(bg, rng, max(20, int(w * h / 14000)), _rgba(look.get("dust")))
    return True


# ------------------------------------------------------------------ titre --
def draw_title(bg: Image.Image, xy: tuple[int, int], text: str, font, look: dict, draw_text) -> None:
    """Titre porté : couleur ou dégradé, éclats / givre, et l'image de l'objet
    (plume et encrier) juste à droite. `draw_text` = `draw_text_with_emojis`."""
    color = _rgba(look.get("color"))
    layer = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    width = draw_text(layer, xy, text, font, fill=(255, 255, 255, 255), shadow=None)
    size = getattr(font, "size", 30)
    if look.get("glow"):
        tinted = Image.new("RGBA", bg.size, (*color[:3], 0))
        tinted.putalpha(layer.getchannel("A"))
        glow = tinted.filter(ImageFilter.GaussianBlur(7))
        bg.alpha_composite(glow)
        bg.alpha_composite(glow)
    # Ombre, puis le texte peint (couleur unie ou dégradé du haut vers le bas).
    shadow = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    shadow.putalpha(layer.getchannel("A").point(lambda v: v * 200 // 255))
    bg.alpha_composite(shadow, (2, 2))
    stops = look.get("gradient")
    if stops:
        top, bottom = _rgba(stops[0]), _rgba(stops[-1])
        paint = Image.new("RGBA", bg.size, (0, 0, 0, 0))
        pd = ImageDraw.Draw(paint)
        y0, y1 = xy[1], xy[1] + int(size * 1.25)
        for y in range(y0, y1 + 1):
            t = (y - y0) / max(1, y1 - y0)
            pd.line([(xy[0], y), (xy[0] + width + 4, y)],
                    fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    else:
        paint = Image.new("RGBA", bg.size, color[:3] + (255,))
    paint.putalpha(layer.getchannel("A"))
    bg.alpha_composite(paint)
    rng = random.Random(len(text))
    if look.get("sparkles") or look.get("frost"):
        fx = Image.new("RGBA", bg.size, (0, 0, 0, 0))
        fd = ImageDraw.Draw(fx)
        for _ in range(max(4, width // 45)):
            x = xy[0] + rng.uniform(0, width)
            y = xy[1] + (rng.uniform(-12, -2) if rng.random() < 0.5 else rng.uniform(size * 1.15, size * 1.35))
            if look.get("frost"):
                _snowflake(fd, x, y, rng.uniform(4, 8), 230)
            else:
                s = rng.uniform(4, 9)
                fd.line([(x - s, y), (x + s, y)], fill=(255, 250, 220, 240), width=2)
                fd.line([(x, y - s), (x, y + s)], fill=(255, 250, 220, 240), width=2)
                fd.ellipse([(x - 2, y - 2), (x + 2, y + 2)], fill=(255, 255, 255, 255))
        bg.alpha_composite(fx.filter(ImageFilter.GaussianBlur(1.5)))
        bg.alpha_composite(fx)
    art = _item_art(look.get("code"))
    if art is not None:
        icon = art.copy()
        icon.thumbnail((int(size * 1.9), int(size * 1.9)), Image.Resampling.LANCZOS)
        bg.alpha_composite(icon, (xy[0] + width + 10, xy[1] + int(size * 0.6) - icon.height // 2))
