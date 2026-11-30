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
    look = {**item["stat_bonuses"], "code": item["code"]}
    out = tmp_path / "p.png"
    compose_cosmetic_preview(str(out), display_name="X", avatar_url=None, title="Titre",
                             cosmetics={look["cosmetic"]: look})
    assert Image.open(out).size == (1024, 300)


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
