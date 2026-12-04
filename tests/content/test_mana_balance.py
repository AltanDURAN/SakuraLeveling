"""Coût en mana des compétences actives (calibré le 25/10/2026,
`scripts/measure_mana.py`) : le mana limite les combats difficiles sans
changer leur issue, et le farm ne le vide jamais."""

import importlib.util
import json
import random
import statistics
import sys
from pathlib import Path

import pytest

from app.domain.services.mob_ability_service import GROUP_ELITES, get_mob_abilities
from app.domain.services.party_combat_service import PartyCombatService

_ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    # Chargé par son chemin : le dossier tests/scripts masque le paquet `scripts`.
    spec = importlib.util.spec_from_file_location(name, _ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module   # requis par les dataclasses du module
    spec.loader.exec_module(module)
    return module


ROLES = sys.modules.get("reference_roles") or _load("reference_roles")
RESTAT = sys.modules.get("restat_mobs") or _load("restat_mobs")
MOBS = {m["code"]: m for m in json.loads(
    (_ROOT / "app/infrastructure/content/mobs.json").read_text(encoding="utf-8"))}


def _fights(compo: str, level: int, mob, abilities: dict, n: int):
    results = []
    for seed in range(n):
        random.seed(seed)
        members, passives, tactics = ROLES.party(compo, level)
        results.append(PartyCombatService().fight_party_vs_mob(
            members, mob, mob_abilities=abilities, passives_by_player=passives,
            tactics_by_player=tactics))
    return results


def _elite(code: str):
    m = MOBS[code]
    return RESTAT.as_mob(code, {k: m.get(k, d) for k, d in (
        ("max_hp", 0), ("attack", 0), ("defense", 0), ("speed", 5),
        ("crit_chance", 0), ("crit_damage", 100), ("dodge", 0))})


def test_une_elite_vide_la_reserve_du_soigneur_sans_changer_l_issue():
    spent = []
    # Élites encore calibrées par le script (les zones F → C sont réglées à la
    # main depuis le 04/12/2026, difficulté voulue par l'auteur).
    for code in GROUP_ELITES - RESTAT.HAND_TUNED:
        level = RESTAT.ASSIGN[code][0]
        results = _fights("DTS", level, _elite(code), get_mob_abilities(code), n=10)
        assert sum(r.victory for r in results) / len(results) >= 0.9, code
        support = [next(c for c in r.contributions if c.player_id == 3) for r in results]
        spent.append(statistics.mean(c.mana_spent / c.mana_max for c in support))
    # Le mana compte : un combat d'élite consomme une bonne part de la réserve.
    # 0,51 au calibrage ; 0,40 depuis l'arbre à paliers (03/12/2026, cases de
    # stats ×1,5 au total) : les builds de référence prennent leurs cases
    # dans un autre ordre (Clerc plus tôt) — puissance typique +4 % au plus.
    # 0,33 depuis le 04/12/2026 : seules les 3 élites des zones B → S restent
    # calibrées (F → C réglées à la main), et Mains guérisseuses / Anti-soin
    # renforcés écourtent leurs combats.
    assert statistics.median(spent) >= 0.30, spent


@pytest.mark.parametrize("level", (30, 60, 100))
@pytest.mark.parametrize("compo", ("D", "T", "S", "G", "DTS", "GGG"))
def test_le_farm_ne_vide_pas_la_reserve(compo, level):
    mob = RESTAT.as_mob("standard", RESTAT.restat(level, "standard"))
    results = _fights(compo, level, mob, {}, n=8)
    for pid, letter in enumerate(compo, 1):
        build = ROLES.build(ROLES.ROLE_OF[letter], level)
        if build.passives.healer:
            # Le healer (04/12/2026, décision de l'auteur) soigne à CHAQUE tour,
            # 20 mana le soin : sa réserve se vide par construction — le mana
            # max et la régénération sont SA ressource.
            continue
        regen = build.stats.mana_regeneration
        # Ce qui manque en fin de combat (le mana remonte aussi EN combat
        # depuis le 04/12/2026) se rattrape entre deux combats de farm.
        missing = statistics.mean(
            (c := next(c for c in r.contributions if c.player_id == pid)).mana_max - c.final_mana
            for r in results)
        assert missing <= 3 * regen, (letter, missing)   # 3 min par combat de farm
