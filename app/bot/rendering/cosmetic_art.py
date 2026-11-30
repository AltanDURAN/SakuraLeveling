"""Dessin des cosmétiques de Sorn, fidèle aux images des objets (30/11/2026,
demande de l'auteur : « que ça corresponde plus aux images des items »).

- **Cadre** : l'image de l'objet (`assets/items/<code>.png`, un anneau sur fond
  transparent) est posée autour de l'avatar ; son trou est mesuré pour que
  l'avatar s'y loge. Sans image, le cadre reste un anneau de couleur.
- **Fond** : le dégradé de la bannière de l'objet, et son motif (`motif`) —
  branche fleurie, feuilles, braises, aurore, nuit d'hiver — selon un PALIER
  DE RARETÉ (`RARITY_TIER`) ; un fond légendaire au motif animé devient un GIF
  (`is_animated`, `compose_animated`).
- **Titre** : une bande d'encre derrière le texte, la plume et l'encrier de
  l'objet à droite ; `gradient` / `sparkles` / `frost` pour les plus rares.
- **Ensembles** (`SETS`, clé `ensemble`) : fond + cadre + titre du même thème
  ⇒ liseré autour de la bannière et particules devant le cadre.

L'apparence vient de `stat_bonuses` de l'objet, plus `code` et `rarity`
(posés par `worn_cosmetics` et l'aperçu de Sorn)."""

from __future__ import annotations

import math
import random
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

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
#: Paliers de rareté des fonds : chaque rareté dessine plus que la précédente.
#: Commun : pétales qui tombent · Rare : une branche · Épique : deux branches,
#: halo et paillettes · Légendaire : le motif complet (aurore, nuit d'hiver), animé.
RARITY_TIER = {"common": 0, "uncommon": 0, "rare": 1, "epic": 2, "legendary": 3, "mythic": 3}
#: Motifs animés (GIF) quand le fond est légendaire.
ANIMATED_MOTIFS = ("aurora", "winter")
FRAMES = 12
FRAME_MS = 110
_SS = 3  # suréchantillonnage des fleurs et feuilles (contours nets)


def _tier(look: dict) -> int:
    return RARITY_TIER.get(look.get("rarity") or "legendary", 3)


def _mix(c, other, t: float) -> tuple[int, int, int]:
    return tuple(int(c[i] + (other[i] - c[i]) * t) for i in range(3))


def _petal_outline(length: float, width: float) -> list[tuple[float, float]]:
    """Pétale de cerisier le long de +x : s'élargit, bout arrondi, échancré."""
    left = []
    for k in range(15):
        t = k / 14
        left.append((length * t, width * (t ** 0.55) * (1 - 0.5 * t ** 5)))
    right = [(x, -y) for x, y in reversed(left)]
    return [(0, 0)] + left + [(length * 0.86, 0)] + right


def _rot(points, ang: float, cx: float, cy: float):
    ca, sa = math.cos(ang), math.sin(ang)
    return [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in points]


def _flower(size: int, color, centre_color, rot: float) -> Image.Image:
    """Fleur de cerisier peinte : 5 pétales échancrés en deux tons, contour fin,
    étamines. Dessinée opaque (3× plus grande puis réduite), puis rendue
    transparente d'un bloc selon l'alpha de `color`."""
    s = size * _SS
    pad = int(s * 1.25)
    img = Image.new("RGBA", (pad, pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = pad / 2
    base = color[:3]
    edge = _mix(base, (40, 10, 30), 0.45)
    light = _mix(base, (255, 255, 255), 0.45)
    for i in range(5):
        ang = math.radians(rot + i * 72)
        outer = _rot(_petal_outline(s * 0.5, s * 0.3), ang, c, c)
        d.polygon(outer, fill=(*base, 255), outline=(*edge, 255), width=max(2, _SS))
        inner = _rot(_petal_outline(s * 0.3, s * 0.15), ang, c, c)
        d.polygon(inner, fill=(*light, 255))
    for i in range(8):  # étamines
        ang = math.radians(rot + 22 + i * 45)
        ex, ey = c + s * 0.17 * math.cos(ang), c + s * 0.17 * math.sin(ang)
        d.line([(c, c), (ex, ey)], fill=(*_mix(centre_color, (120, 40, 60), 0.4), 255), width=_SS)
        r = _SS * 1.4
        d.ellipse([(ex - r, ey - r), (ex + r, ey + r)], fill=(*centre_color[:3], 255))
    r = s * 0.06
    d.ellipse([(c - r, c - r), (c + r, c + r)], fill=(*_mix(base, (120, 30, 60), 0.5), 255))
    img = img.resize((max(1, pad // _SS), max(1, pad // _SS)), Image.Resampling.LANCZOS)
    img.putalpha(img.getchannel("A").point(lambda v: v * color[3] // 255))
    return img


def _leaf(length: int, color, rot: float) -> Image.Image:
    """Feuille en amande, deux tons (moitié claire / moitié sombre), contour, nervures."""
    L, w = length * _SS, length * _SS * 0.42
    img = Image.new("RGBA", (int(L) + 8, int(w) + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    mid = 4 + w / 2
    top, bottom = [], []
    for k in range(25):
        t = k / 24
        half = math.sin(math.pi * t) ** 0.85 * w / 2
        top.append((4 + t * L, mid - half))
        bottom.append((4 + t * L, mid + half))
    base = color[:3]
    d.polygon(top + bottom[::-1], fill=(*_mix(base, (255, 255, 255), 0.25), 255),
              outline=(*_mix(base, (20, 10, 10), 0.5), 255), width=_SS)
    d.polygon([(4, mid)] + bottom[1:-1] + [(4 + L, mid)], fill=(*_mix(base, (20, 10, 10), 0.2), 255))
    vein = (*_mix(base, (255, 255, 230), 0.55), 255)
    d.line([(4, mid), (4 + L - 2, mid)], fill=vein, width=_SS)
    for k in range(1, 4):
        x = 4 + L * k / 4.5
        d.line([(x, mid), (x + L * 0.12, mid - w * 0.3)], fill=vein, width=max(1, _SS - 1))
    img = img.resize((max(1, img.width // _SS), max(1, img.height // _SS)), Image.Resampling.LANCZOS)
    img.putalpha(img.getchannel("A").point(lambda v: v * color[3] // 255))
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


def _is_leaf(kind: str, rng: random.Random) -> bool:
    return kind == "leaf" or (kind == "mixed" and rng.random() < 0.45)


def _blossoms(layer: Image.Image, rng: random.Random, points, palette, look) -> None:
    """Fleurs et feuilles le long d'une branche : aérées, une par bout de rameau."""
    centre = _rgba(look.get("centre") or (255, 240, 200))
    kind = look.get("bloom", "flower")
    for x, y, w in points:
        if w > 8 or rng.random() < 0.35:
            continue
        col = rng.choice(palette)
        col = (*col[:3], min(255, col[3] + 95))
        ox, oy = rng.uniform(-10, 10), rng.uniform(-10, 10)
        if _is_leaf(kind, rng):
            _paste_centered(layer, _leaf(rng.randint(28, 42), col, rng.uniform(0, 360)), x + ox, y + oy)
        else:
            _paste_centered(layer, _flower(rng.randint(30, 44), col, centre, rng.uniform(0, 72)), x + ox, y + oy)


def _falling(layer: Image.Image, rng: random.Random, palette, look, count: int, big: bool = False) -> None:
    """Fleurs / feuilles qui tombent ; `big` (fond commun, sans branche) : plus
    grandes et plus marquées, c'est tout son décor."""
    w, h = layer.size
    kind = look.get("bloom", "flower")
    centre = _rgba(look.get("centre") or (255, 240, 200))
    for _ in range(count):
        col = rng.choice(palette)
        lo, hi = (28, 50) if big else (22, 38)
        if big:
            col = (*col[:3], min(255, col[3] + 50))
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        if _is_leaf(kind, rng):
            _paste_centered(layer, _leaf(rng.randint(lo, hi), col, rng.uniform(0, 360)), x, y)
        else:
            _paste_centered(layer, _flower(rng.randint(lo, hi), col, centre, rng.uniform(0, 72)), x, y)


def _embers(base: Image.Image, rng: random.Random, count: int) -> None:
    w, h = base.size
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for _ in range(count):
        x, y = rng.uniform(0, w), rng.uniform(h * 0.15, h)
        r = rng.uniform(1.5, 4.5)
        col = rng.choice(((255, 170, 60), (255, 120, 40), (255, 220, 120)))
        d.ellipse([(x - r, y - r), (x + r, y + r)], fill=(*col, 255))
    glow = layer.filter(ImageFilter.GaussianBlur(5))
    base.alpha_composite(glow)
    base.alpha_composite(glow)
    base.alpha_composite(layer)


def _sparkle(d: ImageDraw.ImageDraw, x: float, y: float, s: float, color, a: int, width: int = 1) -> None:
    d.line([(x - s, y), (x + s, y)], fill=(*color[:3], a), width=width)
    d.line([(x, y - s), (x, y + s)], fill=(*color[:3], a), width=width)
    d.ellipse([(x - 1.5, y - 1.5), (x + 1.5, y + 1.5)], fill=(255, 255, 255, a))


def _dust(base: Image.Image, rng: random.Random, count: int, color) -> None:
    """Paillettes : petits éclats à quatre branches."""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w, h = base.size
    for _ in range(count):
        _sparkle(d, rng.uniform(0, w), rng.uniform(0, h), rng.uniform(3, 9), color, rng.randint(120, 230))
    base.alpha_composite(layer.filter(ImageFilter.GaussianBlur(2)))
    base.alpha_composite(layer)


def _aurora(base: Image.Image, t: float = 0.0) -> None:
    """Rideaux d'aurore qui ondulent sur toute la largeur. `t` (0..1) fait
    tourner l'ondulation : t=0 et t=1 donnent la même image (boucle du GIF).
    Dessinée à mi-résolution, seulement sur le bandeau du haut (rapide)."""
    w, h = base.size
    band = min(h, 420)
    sw, sh = w // 2, band // 2
    turn = 2 * math.pi * t
    acc = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    for color, y0, phase, amp in (((80, 255, 190), 0.45, 0.0, 0.16), ((170, 110, 255), 0.62, 2.1, 0.12),
                                  ((90, 210, 255), 0.30, 4.0, 0.10)):
        layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)

        def yb(x: float) -> float:
            return sh * (y0 + amp * math.sin(x / 70 + phase + turn) + 0.04 * math.sin(x / 18 + phase * 2 - turn))

        for x in range(0, sw, 2):
            tall = sh * (0.30 + 0.12 * math.sin(x / 30 + phase + turn))
            # Le voile respire : plus ou moins lumineux le long de la bande.
            glow = 0.75 + 0.25 * math.sin(x / 45 - turn * 2 + phase)
            for k in range(6):
                a = int(115 * glow * (1 - k / 6) ** 1.6)
                d.line([(x, yb(x) - tall * k / 6), (x, yb(x) - tall * (k + 1) / 6)], fill=(*color, a), width=2)
        acc.alpha_composite(layer.filter(ImageFilter.GaussianBlur(3.5)))
        core = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ImageDraw.Draw(core).line([(x, yb(x)) for x in range(0, sw + 3, 3)],
                                  fill=(*[min(255, c + 60) for c in color], 170), width=2)
        acc.alpha_composite(core.filter(ImageFilter.GaussianBlur(2)))
    base.alpha_composite(acc.resize((w, band), Image.Resampling.BILINEAR), (0, 0))


def _snowflake(d: ImageDraw.ImageDraw, x: float, y: float, s: float, a: int) -> None:
    for k in range(6):
        ang = math.radians(k * 60)
        ex, ey = x + s * math.cos(ang), y + s * math.sin(ang)
        d.line([(x, y), (ex, ey)], fill=(235, 245, 255, a), width=2 if s > 9 else 1)
        bx, by = x + s * 0.55 * math.cos(ang), y + s * 0.55 * math.sin(ang)
        for side in (-1, 1):
            ba = ang + side * math.radians(40)
            d.line([(bx, by), (bx + s * 0.3 * math.cos(ba), by + s * 0.3 * math.sin(ba))],
                   fill=(235, 245, 255, a), width=1)


def _winter_night(base: Image.Image, seed: int, t: float = 0.0) -> None:
    """Nuit de Noël : étoiles qui scintillent, la grande étoile, flocons qui
    tombent, sapins enneigés. `t` (0..1) : instant de l'animation (boucle)."""
    rng = random.Random(seed)
    w, h = base.size
    turn = 2 * math.pi * t
    sky = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(sky)
    for _ in range(int(w * h / 2600)):
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.choice((0.8, 1.0, 1.2, 1.6))
        a, ph = rng.randint(90, 220), rng.uniform(0, 2 * math.pi)
        a = int(a * (0.55 + 0.45 * math.sin(turn * rng.choice((1, 2)) + ph)))
        d.ellipse([(x - r, y - r), (x + r, y + r)], fill=(255, 255, 255, max(0, a)))
    base.alpha_composite(sky)
    # Bandeau (aperçu, 300 px) : étoile en haut à droite, sapins en bas.
    # Bannière /profil (haute) : le seul coin libre est sous le badge de rang, à
    # droite des barres (x > 80 %, y 250..415) — étoile et sapins y vont.
    tall = h > 400
    sx, sy = (w * 0.90, 262) if tall else (w * 0.82, min(h * 0.22, 70))
    ground, x0, step, n_trees, size = (415, w * 0.80, w * 0.045, 5, 0.75) if tall else (h, w * 0.62, w * 0.05, 9, 1.0)
    pulse = 1 + 0.18 * math.sin(turn)
    box = 160
    star = Image.new("RGBA", (2 * box, 2 * box), (0, 0, 0, 0))
    sd = ImageDraw.Draw(star)
    sd.ellipse([(box - 30 * pulse, box - 30 * pulse), (box + 30 * pulse, box + 30 * pulse)], fill=(180, 210, 255, 150))
    star = star.filter(ImageFilter.GaussianBlur(14))
    sd = ImageDraw.Draw(star)
    for length, width, a, angles in ((70 * pulse, 3, 230, (0, 90)), (34 / pulse, 2, 200, (45, 135))):
        for ang in angles:
            dx, dy = math.cos(math.radians(ang)) * length, math.sin(math.radians(ang)) * length
            sd.line([(box - dx, box - dy), (box + dx, box + dy)], fill=(230, 240, 255, a), width=width)
    sd.ellipse([(box - 6, box - 6), (box + 6, box + 6)], fill=(255, 255, 255, 255))
    base.alpha_composite(star, (int(sx - box), int(sy - box)))
    # Sapins enneigés sur la droite, posés sur une bande de neige, en bas de l'image.
    trees = Image.new("RGBA", base.size, (0, 0, 0, 0))
    td = ImageDraw.Draw(trees)
    for k in range(9):  # 9 tirages toujours : la suite des flocons ne change pas
        tx = x0 + k * step + rng.uniform(-14, 14)
        th = rng.uniform(70, 130) * size
        base_y = ground - 8 + rng.uniform(-4, 6)
        if k >= n_trees:
            continue
        for tier in range(4):
            top = base_y - th + tier * th / 4 * 0.85
            bot = top + th / 4 * 1.35
            half = th * 0.16 * (1 + tier * 0.55)
            td.polygon([(tx, top), (tx - half, bot), (tx + half, bot)], fill=(10, 24, 58, 235))
            td.polygon([(tx, top), (tx - half * 0.55, top + (bot - top) * 0.45),
                        (tx + half * 0.5, top + (bot - top) * 0.40)], fill=(225, 238, 255, 210))
    if tall:
        td.ellipse([(w * 0.76, ground - 14), (w * 1.05, ground + 18)], fill=(205, 225, 250, 120))
    else:
        td.ellipse([(w * 0.42, h - 22), (w * 1.15, h + 60)], fill=(205, 225, 250, 120))
    base.alpha_composite(trees)
    # Flocons qui tombent : chacun descend d'une ou deux hauteurs par boucle.
    flakes = Image.new("RGBA", base.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(flakes)
    for _ in range(int(w * h / (14000 if not tall else 22000))):
        x0, y0 = rng.uniform(0, w), rng.uniform(0, h)
        s, a = rng.uniform(5, 13), rng.randint(70, 150)
        laps, sway = rng.choice((1, 1, 2)), rng.uniform(0, 2 * math.pi)
        y = (y0 + t * laps * (h + 30)) % (h + 30) - 15
        x = x0 + 10 * math.sin(turn + sway)
        _snowflake(fd, x, y, s, a)
    base.alpha_composite(flakes)


def is_animated(look: dict | None) -> bool:
    """Le fond porté s'anime (GIF) : motif animé ET rareté légendaire."""
    return bool(look) and look.get("motif") in ANIMATED_MOTIFS and _tier(look) >= 3


def _flower_layer(look: dict, size: tuple[int, int], seed: int, palette) -> Image.Image:
    """Tout ce qui est fleurs, feuilles, branches (selon le palier de rareté)."""
    rng = random.Random(seed)
    w, h = size
    tier = _tier(look)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    branches = 0 if look.get("motif") == "aurora" or not look.get("branch", True) else min(tier, 2)
    if branches:
        branch_col = _rgba(look.get("branch_color") or (34, 16, 20), 225)
        tips: list = []
        bl = Image.new("RGBA", size, (0, 0, 0, 0))
        d = ImageDraw.Draw(bl)
        # Rare : une branche par le coin haut droit ; épique : une autre par le bas gauche.
        _branch(d, rng, w + 10, -10, math.radians(rng.uniform(155, 168)), w * 0.30, 12, 2, tips, branch_col)
        if branches >= 2:
            _branch(d, rng, -10, h + 10, math.radians(rng.uniform(-30, -15)), w * 0.30, 11, 2, tips, branch_col)
        _blossoms(bl, rng, tips, palette, look)
        if tier >= 2:  # épique : les fleurs de la branche rayonnent
            glow = Image.new("RGBA", size, (*palette[0][:3], 0))
            glow.putalpha(bl.getchannel("A").point(lambda v: min(255, v)))
            layer.alpha_composite(glow.filter(ImageFilter.GaussianBlur(12)))
        layer.alpha_composite(bl)
    count = max(10, int(w * h / (26000 if tier else 20000)))
    _falling(layer, rng, palette, look, count=count, big=not branches)
    return layer


def draw_motif(bg: Image.Image, look: dict, seed: int, t: float = 0.0,
               _flowers: Image.Image | None = None) -> bool:
    """Dessine le motif du fond porté sur `bg` (dégradé déjà posé) ; False s'il
    n'en a pas (pétales par défaut). `t` : instant de l'animation."""
    motif = look.get("motif")
    if not motif:
        return False
    palette = [_rgba(c) for c in look.get("petals") or []] or [(255, 200, 215, 80)]
    if motif == "winter":
        _winter_night(bg, seed, t)
        return True
    if motif == "aurora":
        _aurora(bg, t)
    bg.alpha_composite(_flowers if _flowers is not None else _flower_layer(look, bg.size, seed, palette))
    rng = random.Random(seed + 1)
    if motif == "embers":
        _embers(bg, rng, count=max(30, int(bg.width * bg.height / 9000)))
    if look.get("dust") and _tier(look) >= 2:
        _dust(bg, rng, max(20, int(bg.width * bg.height / 14000)), _rgba(look.get("dust")))
    return True


def animated_backdrops(look: dict, size: tuple[int, int], seed: int, base: Image.Image) -> list[Image.Image]:
    """Les FRAMES images du fond animé (`base` = le dégradé seul)."""
    palette = [_rgba(c) for c in look.get("petals") or []] or [(255, 200, 215, 80)]
    flowers = _flower_layer(look, size, seed, palette) if look.get("motif") != "winter" else None
    frames = []
    for k in range(FRAMES):
        frame = base.copy()
        draw_motif(frame, look, seed, t=k / FRAMES, _flowers=flowers)
        frames.append(frame)
    return frames


def compose_animated(render, backdrops: list[Image.Image], output_path: str) -> str:
    """Bannière animée sans la redessiner à chaque image : `render(fond)` est
    appelé deux fois, sur un fond NOIR puis BLANC ; leur différence donne, pixel
    par pixel, la part de fond qui reste visible (`matte`). Chaque image =
    rendu sur noir + matte × fond animé. Exact tant que le rendu ne fait que
    poser des couches par-dessus le fond (c'est le cas)."""
    size = backdrops[0].size
    black = render(Image.new("RGBA", size, (0, 0, 0, 255))).convert("RGB")
    white = render(Image.new("RGBA", size, (255, 255, 255, 255))).convert("RGB")
    matte = ImageChops.subtract(white, black)
    frames = [ImageChops.add(black, ImageChops.multiply(matte, b.convert("RGB"))) for b in backdrops]
    palette = frames[0].quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    quantized = [f.quantize(palette=palette, dither=Image.Dither.FLOYDSTEINBERG) for f in frames]
    path = str(Path(output_path).with_suffix(".gif"))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    quantized[0].save(path, save_all=True, append_images=quantized[1:], duration=FRAME_MS,
                      loop=0, optimize=True, disposal=1)
    return path


# -------------------------------------------------------------- ensembles --
#: Ensembles : les trois pièces d'un même thème portées ensemble ajoutent un
#: liseré autour de la bannière et des particules devant le cadre. Une pièce
#: appartient à un ensemble par la clé `ensemble` de son apparence.
SETS: dict[str, dict] = {
    "noel": {"label": "Noël", "line": (214, 40, 56), "line2": (46, 150, 80), "particles": "snow"},
    "emeraude": {"label": "Émeraude", "line": (80, 200, 140), "line2": (200, 255, 220), "particles": "leaves",
                 "palette": [(140, 230, 170, 200), (100, 200, 140, 190)]},
    "or": {"label": "Or", "line": (240, 196, 92), "line2": (255, 240, 190), "particles": "sparkles"},
    "sakura": {"label": "Sakura", "line": (255, 160, 200), "line2": (255, 230, 240), "particles": "petals",
               "palette": [(255, 170, 200, 210), (255, 205, 220, 200)]},
}


def full_set(cosmetics: dict | None) -> str | None:
    """Nom de l'ensemble si fond, cadre et titre portés en appartiennent tous."""
    if not cosmetics:
        return None
    names = {(cosmetics.get(slot) or {}).get("ensemble") for slot in ("fond", "cadre", "titre")}
    if len(names) == 1:
        name = names.pop()
        return name if name in SETS else None
    return None


def draw_set_border(bg: Image.Image, name: str) -> None:
    """Liseré double autour de la bannière, losanges aux coins, léger halo."""
    spec = SETS[name]
    w, h = bg.size
    layer = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    m = 9
    d.rounded_rectangle([(m, m), (w - 1 - m, h - 1 - m)], radius=14, outline=(*spec["line"], 255), width=4)
    d.rounded_rectangle([(m + 7, m + 7), (w - 1 - m - 7, h - 1 - m - 7)], radius=10,
                        outline=(*spec["line2"], 200), width=2)
    for cx, cy in ((m + 3, m + 3), (w - m - 4, m + 3), (m + 3, h - m - 4), (w - m - 4, h - m - 4)):
        r = 11
        d.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=(*spec["line2"], 255),
                  outline=(*spec["line"], 255), width=2)
    glow = Image.new("RGBA", bg.size, (*spec["line"], 0))
    glow.putalpha(layer.getchannel("A"))
    bg.alpha_composite(glow.filter(ImageFilter.GaussianBlur(6)))
    bg.alpha_composite(layer)


def draw_set_particles(bg: Image.Image, name: str, centre: tuple[float, float], radius: float) -> None:
    """Particules de l'ensemble DEVANT le cadre (posées après l'avatar)."""
    spec = SETS[name]
    rng = random.Random(len(name) * 7919)
    layer = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy = centre
    for _ in range(14):
        ang = rng.uniform(0, 2 * math.pi)
        dist = radius * rng.uniform(0.8, 1.25)
        x, y = cx + dist * math.cos(ang), cy + dist * math.sin(ang)
        kind = spec["particles"]
        if kind == "snow":
            _snowflake(d, x, y, rng.uniform(5, 10), 235)
        elif kind == "sparkles":
            _sparkle(d, x, y, rng.uniform(5, 10), (255, 235, 160), 240, width=2)
        elif kind == "leaves":
            _paste_centered(layer, _leaf(rng.randint(16, 24), rng.choice(spec["palette"]), rng.uniform(0, 360)), x, y)
        else:
            _paste_centered(layer, _flower(rng.randint(16, 24), rng.choice(spec["palette"]), (255, 240, 200),
                                           rng.uniform(0, 72)), x, y)
    bg.alpha_composite(layer.filter(ImageFilter.GaussianBlur(1.2)))
    bg.alpha_composite(layer)


# ------------------------------------------------------------------ titre --
def _ink_band(bg: Image.Image, x: int, y: int, width: int, height: int, color, seed: int) -> None:
    """Coup de pinceau d'encre derrière le titre : bords irréguliers, extrémités
    effilées, quelques gouttes."""
    rng = random.Random(seed)
    layer = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    top, bottom = [], []
    n = max(12, width // 10)
    for k in range(n + 1):
        t = k / n
        taper = min(1.0, t / 0.08, (1 - t) / 0.12) ** 0.7
        px = x + t * width
        top.append((px, y + height / 2 - taper * height / 2 + rng.uniform(-1.5, 1.5)))
        bottom.append((px, y + height / 2 + taper * height / 2 + rng.uniform(-1.5, 1.5)))
    d.polygon(top + bottom[::-1], fill=(*color[:3], 205))
    for _ in range(3):
        gx, gy = x + width + rng.uniform(4, 16), y + rng.uniform(0, height)
        r = rng.uniform(1.5, 3.5)
        d.ellipse([(gx - r, gy - r), (gx + r, gy + r)], fill=(*color[:3], 170))
    bg.alpha_composite(layer.filter(ImageFilter.GaussianBlur(0.8)))


def draw_title(bg: Image.Image, xy: tuple[int, int], text: str, font, look: dict, draw_text) -> None:
    """Titre porté : bande d'encre, couleur ou dégradé, éclats / givre, et la
    plume et l'encrier de l'objet à droite. `draw_text` = `draw_text_with_emojis`."""
    color = _rgba(look.get("color"))
    layer = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    width = draw_text(layer, xy, text, font, fill=(255, 255, 255, 255), shadow=None)
    size = getattr(font, "size", 30)
    # Encre : la couleur du titre, très assombrie (le texte clair ressort dessus).
    ink = _rgba(look.get("ink")) if look.get("ink") else _mix(color, (6, 4, 10), 0.86)
    _ink_band(bg, xy[0] - 12, xy[1] + int(size * 0.05), width + 30, int(size * 1.15), ink, seed=len(text))
    if look.get("glow"):
        tinted = Image.new("RGBA", bg.size, (*color[:3], 0))
        tinted.putalpha(layer.getchannel("A"))
        glow = tinted.filter(ImageFilter.GaussianBlur(7))
        bg.alpha_composite(glow)
        bg.alpha_composite(glow)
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
                _sparkle(fd, x, y, rng.uniform(4, 9), (255, 250, 220), 240, width=2)
        bg.alpha_composite(fx.filter(ImageFilter.GaussianBlur(1.5)))
        bg.alpha_composite(fx)
    art = _item_art(look.get("code"))
    if art is not None:
        icon = art.copy()
        icon.thumbnail((int(size * 1.9), int(size * 1.9)), Image.Resampling.LANCZOS)
        ix, iy = xy[0] + width + 22, xy[1] + int(size * 0.6) - icon.height // 2
        # Halo clair derrière l'encrier : une plume noire reste visible sur fond sombre.
        halo = Image.new("RGBA", (icon.width + 30, icon.height + 30), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse([(8, 8), (halo.width - 8, halo.height - 8)], fill=(255, 245, 230, 95))
        bg.alpha_composite(halo.filter(ImageFilter.GaussianBlur(8)), (ix - 15, iy - 15))
        bg.alpha_composite(icon, (ix, iy))
