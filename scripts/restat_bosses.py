"""Recalibre les world bosses sur la courbe de puissance RÉELLE des joueurs.

Constat mesuré (simulation avec le vrai moteur de combat, roster de prod) :
4 boss sur 5 étaient mathématiquement increvables — leur DÉFENSE dépassait
l'ATTAQUE des joueurs, donc chaque coup tombait au plancher de 1 dégât
(1 000 000 d'assauts pour le Dragon). C'est exactement l'invariant du projet :
« la DEF d'un monstre ne doit JAMAIS approcher l'ATK du joueur ».

Règles de calibrage (un boss = un palier de progression) :
  • DEF du boss = 35 % de l'ATK du joueur de référence → les coups portent ;
  • ATK du boss = 2 × (DEF + 6 % des PV) du joueur de référence → il menace
    vraiment : sans tank ni soigneur, l'équipe tombe vite (25/10/2026 —
    mesuré : à ×1, trois DPS + un support faisaient mieux que l'équipe de
    rôles contre certains boss) ;
  • PV du boss = dégâts d'un assaut × 6 → tombe vers le 6ᵉ jour du raid,
    mesurés avec l'équipe de RÔLES (DPS, Tank, Support, DPS —
    `scripts/reference_roles.py`) : quatre joueurs de référence (sans
    classes) ne font que 5 à 25 % de ses dégâts, un boss calibré sur eux
    fondait en un assaut chez des joueurs qui ont investi leur arbre.

Usage : .venv/bin/python -m scripts.restat_bosses [--write]
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

CONTENT = Path(__file__).resolve().parents[1] / "app/infrastructure/content/boss_definitions.json"

# boss → niveau de joueur visé (palier de progression)
TARGET_LEVEL = {
    "slime_titan": 20,
    "gobelin_warlord": 40,
    "stone_colossus": 60,
    "shadow_wraith": 80,
    "ancient_dragon": 100,
}

from app.application.use_cases.world_boss import BOSS_FIGHT_MAX_TURNS

#: Capacités de chaque boss, exprimées en PROPORTIONS des joueurs de son
#: niveau (l'intention de design), converties en valeurs par `compute`.
#: Avant, c'étaient des valeurs fixes héritées de l'ancien modèle de stats
#: (V2, chiffres bien plus gros) : soin et immunité annulaient tout le raid.
#:   heal_share     : le boss regagne cette part des dégâts que le raid lui
#:                    inflige par tour (le raid doit donc taper plus fort) ;
#:   immunity_share : il ignore les coups inférieurs à cette part d'un coup
#:                    typique d'un joueur de son niveau (punit le sous-niveau) ;
#:   adds_share     : ses invocations frappent à cette part de son attaque.
MODIFIER_DESIGN: dict[str, dict[str, float]] = {
    "slime_titan": {"heal_share": 0.25, "immunity_share": 0.25},
    "gobelin_warlord": {"adds_share": 0.70},
    "stone_colossus": {"immunity_share": 0.50},
    "shadow_wraith": {},
    "ancient_dragon": {"heal_share": 0.20, "immunity_share": 0.50, "adds_share": 0.60},
}

#: Boss réglés À LA MAIN par l'auteur : le script ne les recalcule jamais
#: (07/12/2026 : Titan à 200 000 PV, 100 ATK, 20 DEF, gardes 6 000 PV — à
#: 5 000 PV, les 5 joueurs actifs, niveaux 18 à 52, le tuaient en un assaut).
HAND_TUNED = {"slime_titan"}

CALIBRATION_TEAM = "DTSD"     # DPS, Tank, Support, DPS (cf. reference_roles)
#: Gardes (27/10/2026) : chacun « coûte » cette part des dégâts d'un assaut
#: sans gardes ; son attaque est une part de celle du boss.
GUARD_HP_SHARE = 0.12
GUARD_ATK_SHARE = 0.35
GUARD_DEF_SHARE = 0.6
#: Le raid traverse les quatre phases (PV du boss conservés) : on mesure un
#: assaut à ces parts de PV et on en fait la moyenne.
PHASE_RATIOS = (0.88, 0.62, 0.38, 0.12)
PARTY_SIZE = len(CALIBRATION_TEAM)
ASSAULTS_TO_KILL = 6          # le raid doit durer ~6 jours
BOSS_ATK_MULT = 2.0           # × (DEF + 6 % des PV) du joueur de référence


def _calibration_party(level: int) -> tuple[list[dict], dict, dict]:
    """(équipe, passifs, tactiques) de l'équipe de rôles au niveau visé, avec
    le bonus d'équipe RÉEL du raid (+5 % par participant en plus)."""
    import importlib.util
    import sys as _sys

    from app.domain.services.world_boss_scaling_service import WorldBossScalingService

    roles = _sys.modules.get("reference_roles")
    if roles is None:   # chargé par son chemin (le dossier tests/scripts masque `scripts`)
        path = Path(__file__).resolve().parent / "reference_roles.py"
        spec = importlib.util.spec_from_file_location("reference_roles", path)
        roles = importlib.util.module_from_spec(spec)
        _sys.modules["reference_roles"] = roles
        spec.loader.exec_module(roles)
    bonus = WorldBossScalingService().apply_team_bonus
    return roles.party(CALIBRATION_TEAM, level, stats_hook=bonus)


def _measure_damage_per_assault(level: int, attack: int, defense: int, boss: dict) -> int:
    """Rejoue des assauts RÉELS (moteur de combat, `boss_assault` : gardes,
    phases, ultime, escalade comprise) et mesure les dégâts NETS portés au
    boss : soins déduits, immunité, renvoi et invocations appliqués —
    exactement comme `LaunchPartyFightWorldBossUseCase`. Moyenne sur les
    quatre phases du raid (`PHASE_RATIOS`).

    Avant l'audit d'octobre 2026, la mesure se faisait contre un boss SANS
    ses capacités : le Titan et le Dragon devenaient ingagnables."""
    from datetime import datetime, UTC

    from app.domain.entities.mob_definition import MobDefinition
    from app.domain.services.boss_assault import assault_enemies
    from app.domain.services.party_combat_service import PartyCombatService

    now = datetime.now(UTC)
    # Une réserve énorme : le boss ne meurt jamais pendant la mesure, et ses
    # soins ne sont pas plafonnés par ses PV max.
    reserve = 10 ** 9
    mods = boss.get("modifiers") or {}
    totals, actions = [], []
    for ratio in PHASE_RATIOS:
        current = int(2 * reserve * ratio)
        for seed in range(3):
            random.seed(seed)
            mob = MobDefinition(
                id=1, code="calib", name="calib", description="", image_name="", family="",
                max_hp=2 * reserve, current_hp=current, attack=attack, defense=defense,
                speed=int(boss.get("speed", 8)), crit_chance=int(boss.get("crit_chance", 0)),
                crit_damage=int(boss.get("crit_damage", 150)), dodge=int(boss.get("dodge", 0)),
                hp_regeneration=0, xp_reward=0, gold_reward=0, spawn_weight=1, loot_table=[],
                created_at=now, updated_at=now, element="",
            )
            enemies, index = assault_enemies(
                mob, phases=boss.get("phases"), ultimate=boss.get("ultimate") or None,
                guards=boss.get("guards"), immunity=int(mods.get("damage_immunity_threshold", 0)),
                heal_per_turn=int(mods.get("auto_heal_per_turn", 0)),
                reflect_pct=int(mods.get("reflect_pct", 0)), adds=mods.get("adds"))
            members, passives, tactics = _calibration_party(level)
            result = PartyCombatService().fight_party_vs_mobs(
                members, enemies, max_turns=BOSS_FIGHT_MAX_TURNS,
                passives_by_player=passives, tactics_by_player=tactics,
            )
            totals.append(max(0, current - result.enemies[index]["remaining_hp"]))
            actions.append(result.turns)
    _LAST_ACTIONS[0] = sum(actions) / len(actions)
    return int(sum(totals) / len(totals))


def _guards(boss: dict, level: int, attack: int, defense: int, modifiers: dict) -> list[dict]:
    """Stats des gardes : selon les dégâts d'un assaut SANS eux."""
    if not boss.get("guards"):
        return []
    raw = _measure_damage_per_assault(level, attack, defense,
                                      {**boss, "modifiers": modifiers, "guards": []})
    hp = max(50, round(raw * GUARD_HP_SHARE))
    return [{**g, "max_hp": hp, "attack": max(1, round(attack * GUARD_ATK_SHARE)),
             "defense": round(defense * GUARD_DEF_SHARE), "speed": int(boss.get("speed", 8)),
             "crit_chance": 0, "crit_damage": 150, "dodge": 0}
            for g in boss["guards"]]


#: Nombre moyen d'actions du dernier assaut mesuré (sert au soin par tour).
_LAST_ACTIONS = [1.0]


def _scaled_modifiers(boss: dict, level: int, attack: int, defense: int) -> dict:
    """Recalcule les capacités du boss à partir de `MODIFIER_DESIGN`."""
    from app.domain.services.reference_player import reference_stats
    from app.domain.services.world_boss_scaling_service import WorldBossScalingService

    from app.domain.services.damage_formula import resolve_hit

    mods = dict(boss.get("modifiers") or {})
    design = MODIFIER_DESIGN.get(boss.get("code", ""), {})
    # Coup typique d'un joueur de RÉFÉRENCE (pas d'un build de rôle) : le seuil
    # d'immunité punit le sous-niveau, pas le joueur équilibré.
    player = WorldBossScalingService().apply_team_bonus(reference_stats(level), PARTY_SIZE)
    typical_hit = resolve_hit(player.attack, defense)[0]
    if "immunity_share" in design:
        mods["damage_immunity_threshold"] = max(1, round(typical_hit * design["immunity_share"]))
    if "adds_share" in design and isinstance(mods.get("adds"), dict):
        mods["adds"] = {**mods["adds"], "attack": max(1, round(attack * design["adds_share"]))}
    if "heal_share" in design:
        # Dégâts BRUTS du raid par tour du boss (sans soin), puis la part soignée.
        raw = _measure_damage_per_assault(
            level, attack, defense, {**boss, "modifiers": {**mods, "auto_heal_per_turn": 0}, "guards": []},
        )
        boss_speed = int(boss.get("speed", 8))
        party_speed = sum(m["stats"].speed for m in _calibration_party(level)[0])
        boss_turns = max(1.0, _LAST_ACTIONS[0] * boss_speed / (boss_speed + party_speed))
        mods["auto_heal_per_turn"] = max(1, round(design["heal_share"] * raw / boss_turns))
    return mods


def compute(level: int, boss: dict | None = None) -> dict:
    from app.domain.services.reference_player import reference_stats

    ref = reference_stats(level)
    ref_atk = ref.attack
    # DEF du boss : laisse passer ~65 % de l'attaque du joueur. Au-delà, les
    # coups tombent au plancher de 1 dégât et le raid devient increvable.
    defense = max(5, round(ref_atk * 0.35))
    # ATK du boss : doit DÉPASSER la défense du joueur, sinon c'est l'impasse
    # symétrique — le boss ne tue personne et le combat tourne jusqu'au tour
    # maximum. ⚠️ En saison 1 un build équilibré a ATK ≈ DEF (même coût par
    # point) : une attaque exprimée en fraction de l'ATK du joueur passerait
    # donc SOUS sa défense. On la calcule sur la défense et les PV.
    attack = max(10, round((ref.defense + 0.06 * ref.max_hp) * BOSS_ATK_MULT))
    boss = boss or {}
    modifiers = _scaled_modifiers(boss, level, attack, defense) if boss else {}
    guards = _guards(boss, level, attack, defense, modifiers)
    measured = _measure_damage_per_assault(level, attack, defense,
                                           {**boss, "modifiers": modifiers, "guards": guards})
    max_hp = max(1000, int(round(measured * ASSAULTS_TO_KILL / 1000.0) * 1000))
    return {"max_hp": max_hp, "attack": attack, "defense": defense,
            "ref_atk": ref_atk, "measured": measured, "modifiers": modifiers, "guards": guards}


def main() -> None:
    write = "--write" in sys.argv
    data = json.loads(CONTENT.read_text(encoding="utf-8"))
    bosses = data if isinstance(data, list) else data.get("bosses", [])
    print(f"{'boss':<26}{'PV':>12}{'ATK':>7}{'DEF':>7}   (ATK joueur réf.)")
    for b in bosses:
        level = TARGET_LEVEL.get(b["code"])
        if level is None:
            continue
        if b["code"] in HAND_TUNED:
            print(f"{b['name']:<26}réglé à la main — inchangé")
            continue
        c = compute(level, b)
        if c["measured"] <= 0:
            print(f"⚠️  {b['name']} : AUCUN dégât net mesuré — ses capacités "
                  f"(soin, immunité…) annulent l'équipe de référence. À revoir.")
        print(f"{b['name']:<26}{c['max_hp']:>12,}{c['attack']:>7}{c['defense']:>7}"
              f"   niv {level} · {c['measured']:,} dégâts/assaut mesurés"
              .replace(",", " "))
        b["level"] = level
        b["max_hp"], b["attack"], b["defense"] = c["max_hp"], c["attack"], c["defense"]
        if c["guards"]:
            print(f"{'':26}gardes : {len(c['guards'])} × {c['guards'][0]['max_hp']} PV, "
                  f"{c['guards'][0]['attack']} ATK · {c['measured'] and _LAST_ACTIONS[0]:.0f} actions/assaut")
            b["guards"] = c["guards"]
        if c["modifiers"] != (b.get("modifiers") or {}):
            print(f"{'':26}capacités : {b.get('modifiers')} → {c['modifiers']}")
            b["modifiers"] = c["modifiers"]
    if write:
        CONTENT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
        print("\n✅ boss_definitions.json mis à jour")
    else:
        print("\n(dry-run — relancer avec --write pour appliquer)")


if __name__ == "__main__":
    main()
