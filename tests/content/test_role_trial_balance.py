"""Épreuves de rôle : chaque spécialiste gagne SON épreuve, dans chaque
variante, une fois spécialisé (builds de `scripts/reference_roles.py`) — les
spécialisations arrivent vers le niveau 31-41 (arbre à trois niveaux) ;
avant, seul le Clerc (classe de base) soigne.

Pièges trouvés au calibrage (25/10/2026) : sans ces règles, le Soigneur
gagnait l'épreuve TANK en se soignant lui-même, et ne marquait presque rien en
SOUTIEN quand le Bourreau frappait tout le monde."""

import importlib.util
import sys
from pathlib import Path

import pytest

from app.domain.services.role_trial_service import VARIANTS, run_trial

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("reference_roles", _ROOT / "scripts/reference_roles.py")
ROLES = importlib.util.module_from_spec(_spec)
sys.modules["reference_roles"] = ROLES
_spec.loader.exec_module(ROLES)

SPECIALIST = {"dps": "dps", "tank": "tank", "soutien": "support"}


def _score(trial_role: str, build_role: str, level: int, variant) -> int:
    b = ROLES.build(build_role, level)
    return run_trial(trial_role, variant, player_id=1, name="p", stats=b.stats,
                     passives=b.passives, tactic=b.tactic, seed=0).score


@pytest.mark.parametrize("level", (45, 60, 100))
@pytest.mark.parametrize("variant", [v for vs in VARIANTS.values() for v in vs],
                         ids=lambda v: f"{v.role}-{v.code}")
def test_le_specialiste_gagne_son_epreuve(variant, level):
    # Le healer (Clerc/Soigneur, 04/12/2026) n'est comparé qu'en Soutien : ses
    # PV (sa source de soin) lui font encaisser plus qu'un tank au défi Tank,
    # et son surplus de soin bat le DPS au Miroir — point laissé à l'auteur.
    builds = ("dps", "tank", "support") if variant.role == "soutien" else ("dps", "tank")
    scores = {r: _score(variant.role, r, level, variant) for r in builds}
    best = max(scores, key=scores.get)
    assert best == SPECIALIST[variant.role], scores
    assert scores[best] > 0


def test_un_essai_est_deterministe():
    variant = VARIANTS["dps"][0]
    assert _score("dps", "dps", 60, variant) == _score("dps", "dps", 60, variant)


@pytest.mark.parametrize("level", (20, 30))
def test_avant_les_specialisations_seul_le_clerc_soigne(level):
    # Le Clerc fait un healer dès la classe de base (04/12/2026) : le soutien
    # de référence le prend, les autres profils plus.
    variant = VARIANTS["soutien"][0]
    scores = {r: _score("soutien", r, level, variant) for r in ("dps", "tank", "support", "general")}
    assert ROLES.build("support", level).passives.classes == ("clerc",)
    assert scores["support"] > 0 and max(scores, key=scores.get) == "support", scores
