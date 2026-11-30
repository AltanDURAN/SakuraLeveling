"""Cosmétiques dessinés d'après l'image de l'objet (cosmetic_art)."""

import json

import pytest
from PIL import Image

from app.bot.rendering import cosmetic_art
from app.bot.rendering.profile_banner import compose_cosmetic_preview
from app.bot.rendering.profile_banner_parts import _framed_avatar

ITEMS = [i for i in json.load(open("app/infrastructure/content/items.json", encoding="utf-8"))
         if i.get("category") == "cosmetic"]


@pytest.mark.parametrize("item", ITEMS, ids=[i["code"] for i in ITEMS])
def test_chaque_cosmetique_se_dessine(item, tmp_path):
    look = {**item["stat_bonuses"], "code": item["code"], "rarity": item["rarity"]}
    out = tmp_path / "p.png"
    path = compose_cosmetic_preview(str(out), display_name="X", avatar_url=None, title="Titre",
                             cosmetics={look["cosmetic"]: look})
    assert Image.open(path).size == (1024, 300)


@pytest.mark.parametrize("code", [i["code"] for i in ITEMS if i["stat_bonuses"]["cosmetic"] == "cadre"])
def test_un_cadre_pose_son_image_sans_deborder(code):
    avatar = Image.new("RGBA", (210, 210), (200, 50, 50, 255))
    look = {"cosmetic": "cadre", "color": [255, 255, 255], "code": code}
    framed = cosmetic_art.framed_with_art(avatar, look)
    assert framed is not None, "l'image du cadre doit être un anneau"
    img, margin = framed
    # Centré sur l'avatar, et pas plus large que l'avatar + le débord prévu (+ halo).
    assert img.width == 210 + 2 * margin
    assert margin <= cosmetic_art.OUTER_MARGIN + 16 + 2
    # Le centre est l'avatar, pas l'anneau.
    assert img.getpixel((img.width // 2, img.height // 2))[:3] == (200, 50, 50)


def test_sans_image_le_cadre_reste_un_anneau_de_couleur():
    avatar = Image.new("RGBA", (100, 100), (0, 0, 0, 255))
    img, margin = _framed_avatar(avatar, (1, 2, 3), {"cosmetic": "cadre", "color": [10, 200, 10],
                                                     "code": "inexistant"})
    assert margin == 7 and img.getpixel((2, 50))[:3] == (10, 200, 10)


def _look(code):
    item = next(i for i in ITEMS if i["code"] == code)
    return {**item["stat_bonuses"], "code": code, "rarity": item["rarity"]}


def test_les_legendaires_animes_donnent_un_gif_et_les_autres_un_png(tmp_path):
    for code, ext in (("fond_nuit_de_noel", ".gif"), ("fond_aurore_boreale", ".gif"),
                      ("fond_crepuscule_dore", ".png"), ("fond_aube_rosee", ".png")):
        path = compose_cosmetic_preview(str(tmp_path / f"{code}.png"), display_name="X", avatar_url=None,
                                        title="T", cosmetics={"fond": _look(code)})
        assert path.endswith(ext), code
        if ext == ".gif":
            assert Image.open(path).n_frames == cosmetic_art.FRAMES


def test_l_animation_est_exacte(tmp_path):
    """Chaque image du GIF = la bannière dessinée directement sur ce fond."""
    look = _look("fond_aurore_boreale")
    kwargs = dict(display_name="X", avatar_url=None, title="T", rank_label="", cosmetics={"fond": look})
    size = (1024, 300)
    base = Image.new("RGBA", size, (30, 40, 60, 255))
    backdrops = cosmetic_art.animated_backdrops(look, size, 1, base)[:2]
    render = lambda b: compose_cosmetic_preview(str(tmp_path / "x.png"), _backdrop=b, **kwargs)
    path = cosmetic_art.compose_animated(render, backdrops, str(tmp_path / "a.png"))
    direct = render(backdrops[1]).convert("RGB")
    # Écart dû seulement à la palette du GIF : on compare avant quantification.
    black = render(Image.new("RGBA", size, (0, 0, 0, 255))).convert("RGB")
    white = render(Image.new("RGBA", size, (255, 255, 255, 255))).convert("RGB")
    from PIL import ImageChops
    rebuilt = ImageChops.add(black, ImageChops.multiply(ImageChops.subtract(white, black),
                                                         backdrops[1].convert("RGB")))
    diff = ImageChops.difference(rebuilt, direct)
    assert max(hi for _, hi in diff.getextrema()) <= 3
    assert path.endswith(".gif")


def test_paliers_de_rarete():
    assert cosmetic_art.is_animated(_look("fond_nuit_de_noel"))
    assert not cosmetic_art.is_animated({**_look("fond_nuit_de_noel"), "rarity": "epic"})
    layer = lambda code: cosmetic_art._flower_layer(_look(code), (1024, 300), 1, [(255, 200, 200, 120)])
    filled = lambda img: img.getchannel("A").point(lambda a: 255 if a else 0).histogram()[255]
    # Plus rare = plus de décor (branches).
    assert filled(layer("fond_crepuscule_dore")) > filled(layer("fond_ocean_profond"))


def test_ensembles():
    noel = {s: _look(c) for s, c in (("fond", "fond_nuit_de_noel"), ("cadre", "cadre_houx"), ("titre", "titre_givre"))}
    assert cosmetic_art.full_set(noel) == "noel"
    assert cosmetic_art.full_set({**noel, "titre": _look("titre_azur")}) is None
    assert cosmetic_art.full_set({"fond": noel["fond"], "cadre": noel["cadre"]}) is None
    # Chaque ensemble a ses trois pièces dans le contenu.
    for name in cosmetic_art.SETS:
        slots = {i["stat_bonuses"]["cosmetic"] for i in ITEMS if i["stat_bonuses"].get("ensemble") == name}
        assert slots == {"fond", "cadre", "titre"}, name
