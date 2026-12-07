"""07/12/2026, demandes de l'auteur : `/equipement_liste` regroupe les copies
identiques (« ×3 ») ; le forgeron fait choisir le type, puis la pièce, triée
par nom puis rareté, sans la rareté écrite (la pastille de couleur la dit)."""

import asyncio
from types import SimpleNamespace

from app.application.use_cases.fuse_gear import FusionCandidate
from app.bot.views.equipment_list_view import group_copies
from app.bot.views.fusion_view import FusionView, _CategorySelect, _PieceSelect, piece_order


def _gear(def_id, rarity="common", forge=0, equipped=False):
    return SimpleNamespace(item_definition=SimpleNamespace(id=def_id), rarity=rarity,
                           forge_level=forge, equipped=equipped)


def test_les_copies_identiques_sont_regroupees():
    items = [_gear(1), _gear(1), _gear(1), _gear(1, "rare"), _gear(1, equipped=True), _gear(2)]
    groups = group_copies(items)
    assert [n for _, n in groups] == [3, 1, 1, 1]
    assert groups[0][0] is items[0]


def test_pieces_par_nom_puis_rarete():
    lots = [FusionCandidate("b", "Bâton", "arme", "rare", 2), FusionCandidate("a", "arc", "arme", "epic", 1),
            FusionCandidate("b", "Bâton", "arme", "common", 3)]
    assert [(c.item_name, c.rarity) for c in piece_order(lots)] == [
        ("arc", "epic"), ("Bâton", "common"), ("Bâton", "rare")]


def test_le_forgeron_fait_choisir_le_type_puis_la_piece():
    view = FusionView.__new__(FusionView)
    asyncio.run(_init(view))
    view._candidates = [FusionCandidate("surin", "Surin", "arme", "common", 1),
                        FusionCandidate("casque", "Casque", "tete", "rare", 2)]
    view.selected = None
    view.category = "tete"
    types = _CategorySelect(view)
    assert [o.value for o in types.options] == ["arme", "tete"]
    pieces = _PieceSelect(view)
    assert [o.label for o in pieces.options] == ["Casque ×2"]


async def _init(view):
    FusionView.__init__(view, definition=None, player_id=1, session_factory=None, artisan_service=None)
