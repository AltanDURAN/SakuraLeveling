"""Équilibrage des passifs d'équipement : chaque passif mesuré dans chaque
contexte de combat (08/12/2026, demande de l'auteur, après le Surin dentelé).

Le but : repérer une pièce « cassée selon l'usage » AVANT que les joueurs ne
la farment. Le Surin (super-critique au premier coup) valait énormément en
zone, où un combat dure quelques actions, et rien au raid ; personne ne l'a
vu avant que Ruinflex en fusionne trente-cinq.

Méthode : un joueur de référence du bon rôle (`reference_roles` : attaque et
effets sur l'ennemi → DPS, défense → Tank, soutien → Soutien) joue les MÊMES
combats, avec les MÊMES tirages du hasard, sans puis avec le passif. Deux
mesures par contexte :
  • PART : sa part de la contribution (ce qui fait sa part d'or en zone, sa
    part du butin au raid) — c'est ce qui « favorise trop » un joueur ;
  • ÉQUIPE : l'efficacité du groupe (victoires ÷ actions, pondérées par les
    PV qui restent — en zone ils passent au combat suivant ; au raid, les
    dégâts portés au boss ; au défi, le score).
Le gain affiché est l'écart en % ; une ligne est signalée au-delà de
`STRONG` (fort) et `OUTLIER` (hors norme), et « selon l'usage » quand l'écart
entre ses contextes dépasse `SPREAD`.

Lancer :  python -m scripts.passive_balance [--level 50] [--write]
(le site admin › Objets › Équilibrage des passifs fait la même chose).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from app.domain.services.gear_passives import PASSIVES
from app.domain.services.party_combat_rules import EnemySetup
from app.domain.services.party_combat_service import PartyCombatService
from app.domain.services.reference_player import BASE_SPEED, expected_speed
from app.domain.services.reward_distribution_service import (
    RewardDistributionService,
    contribution_scores,
)
ROOT = Path(__file__).resolve().parents[1]


def sibling(name: str):
    """Un autre script de `scripts/`, chargé par son chemin (le paquet
    `tests/scripts` masque `scripts` pendant les tests ; même méthode que
    `restat_bosses`). Partagé via `sys.modules`."""
    import importlib.util
    import sys

    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


roles = sibling("reference_roles")
_restat = sibling("restat_mobs")
as_mob, standard = _restat.as_mob, _restat.standard
#: Dernier calcul (lu par le site admin) — hors git.
RESULT_PATH = ROOT / "var" / "passive_balance.json"

#: Seuils (gain sur le meilleur contexte).
STRONG = 0.20
OUTLIER = 0.40
#: Écart entre le meilleur et le pire contexte : « selon l'usage ».
SPREAD = 0.30

DEFAULT_LEVEL = 50
SEEDS = 80          # combats par mesure (mêmes graines avec et sans le passif)
RAID_SEEDS = 12
RAID_TURNS = 300

#: Rôle qui porte le passif, selon sa catégorie.
HOLDER = {"offense": "D", "enemy": "D", "defense": "T", "support": "S"}
TRIAL_ROLE = {"D": "dps", "T": "tank", "S": "soutien"}
PARTY = "DTS"


@dataclass(frozen=True)
class Context:
    code: str
    label: str
    desc: str


CONTEXTS: tuple[Context, ...] = (
    Context("solo", "Solo", "Seul contre un monstre standard de son niveau (pas pour un soigneur, "
                            "qui n'attaque jamais)."),
    Context("court", "Zone — combat court", "Le trio contre un monstre qu'il domine : "
                                            "quelques actions, comme un joueur au-dessus de sa zone."),
    Context("zone", "Zone — combat normal", "Le trio contre un monstre standard à sa mesure."),
    Context("meute", "Meute de 3", "Le trio contre trois monstres standard."),
    Context("raid", "Raid", f"Le trio contre un boss, {RAID_TURNS} actions."),
    Context("defi", "Défi de rôle", "Le défi du rôle du porteur, toutes ses variantes."),
)


# ------------------------------------------------------------- combats --
def _with(passives, code: str, on: bool):
    gear = set(passives.gear) - {code}
    if on:
        gear.add(code)
    return replace(passives, gear=frozenset(gear))


def _party(level: int, code: str, on: bool, compo: str = PARTY):
    members, passives, tactics = roles.party(compo, level)
    holder = compo.index(HOLDER[PASSIVES[code].kind]) + 1
    passives = {pid: _with(p, code, on and pid == holder) for pid, p in passives.items()}
    return members, passives, tactics, holder


def _healers(passives) -> set[int]:
    return {pid for pid, p in passives.items() if getattr(p, "healer", False)}


def _mob(level: int, hp_mult: float = 1.0, atk_mult: float = 1.0, code: str = "m"):
    hp, atk, deff = standard(level)
    stats = dict(max_hp=round(hp * hp_mult), attack=round(atk * atk_mult), defense=round(deff),
                 speed=round(5 * expected_speed(level) / BASE_SPEED),
                 crit_chance=0, crit_damage=100, dodge=0)
    return as_mob(code, stats)


def _group(level: int, code: str, on: bool, enemies, *, max_turns: int = 0, compo: str = PARTY,
           seeds: int = SEEDS, raid: bool = False) -> tuple[float, float]:
    """(part moyenne du porteur, efficacité de l'équipe)."""
    shares, wins, turns, boss_dmg, kept = [], 0, [], [], []
    for seed in range(seeds):
        random.seed(seed)
        members, passives, tactics, holder = _party(level, code, on, compo)
        result = PartyCombatService().fight_party_vs_mobs(
            members, [replace(e) for e in enemies], passives_by_player=passives,
            tactics_by_player=tactics, max_turns=max_turns)
        rows = result.contributions
        if raid:
            scores = contribution_scores(rows)
            total = sum(scores.values()) or 1.0
            shares.append(scores.get(holder, 0.0) / total)
            boss_dmg.append(sum(c.damage_dealt for c in rows))
        else:
            share = RewardDistributionService().compute_contribution_shares(rows, _healers(passives))
            shares.append(share.get(holder, 0.0))
            wins += result.victory
            turns.append(result.turns)
            # En zone, les PV restent d'un combat à l'autre : ceux qu'on garde comptent.
            kept.append(sum(c.final_hp for c in rows) / max(1, sum(c.max_hp for c in rows)))
    if raid:
        return statistics.mean(shares), statistics.mean(boss_dmg)
    team = (wins / seeds) / max(1.0, statistics.mean(turns)) * (0.5 + statistics.mean(kept) / 2)
    return statistics.mean(shares), team


def _trial(level: int, code: str, on: bool) -> float:
    from app.domain.services.role_trial_service import VARIANTS, run_trial

    letter = HOLDER[PASSIVES[code].kind]
    build = roles.build(roles.ROLE_OF[letter], level)
    passives = _with(build.passives, code, on)
    role = TRIAL_ROLE[letter]
    scores = [run_trial(role, variant, player_id=1, name="ref", stats=build.stats, passives=passives,
                        tactic=build.tactic, seed=seed).score
              for variant in VARIANTS[role] for seed in range(2)]
    return statistics.mean(scores)


def _gain(with_: float | None, without: float | None) -> float | None:
    if with_ is None or without is None or without <= 0:
        return None
    return with_ / without - 1


def measure(code: str, level: int) -> dict[str, dict]:
    """{contexte: {"share": gain, "team": gain}} d'un passif (None = sans objet)."""
    letter = HOLDER[PASSIVES[code].kind]
    cells: dict[str, dict] = {}

    def pair(fn):
        return fn(False), fn(True)

    if letter != "S":   # un soigneur seul n'attaque jamais
        (_, t0), (_, t1) = pair(lambda on: _group(level, code, on, [EnemySetup(mob=_mob(level))],
                                                  compo=letter))
        cells["solo"] = {"share": None, "team": _gain(t1, t0)}
    for ctx, enemies in (
        ("court", [EnemySetup(mob=_mob(level, hp_mult=0.6))]),
        ("zone", [EnemySetup(mob=_mob(level, hp_mult=3))]),
        ("meute", [EnemySetup(mob=_mob(level, code=f"m{i}")) for i in range(3)]),
    ):
        (s0, t0), (s1, t1) = pair(lambda on, e=enemies: _group(level, code, on, e))
        cells[ctx] = {"share": _gain(s1, s0), "team": _gain(t1, t0)}
    boss = [EnemySetup(mob=_mob(level, hp_mult=10_000, atk_mult=1.5, code="boss"), is_boss=True)]
    (s0, t0), (s1, t1) = pair(lambda on: _group(level, code, on, boss, max_turns=RAID_TURNS,
                                                seeds=RAID_SEEDS, raid=True))
    cells["raid"] = {"share": _gain(s1, s0), "team": _gain(t1, t0)}
    cells["defi"] = {"share": None, "team": _gain(_trial(level, code, True), _trial(level, code, False))}
    return cells


# ------------------------------------------------------------- verdict --
def best_gain(cell: dict) -> float | None:
    values = [v for v in (cell.get("share"), cell.get("team")) if v is not None]
    return max(values) if values else None


def verdict(cells: dict[str, dict]) -> dict:
    gains = {ctx: best_gain(cell) for ctx, cell in cells.items()}
    known = [g for g in gains.values() if g is not None]
    if not known:
        return {"level": "na", "max": None, "spread": None, "where": None}
    top = max(known)
    where = max((ctx for ctx, g in gains.items() if g is not None), key=lambda c: gains[c])
    spread = top - min(known)
    level = "outlier" if top >= OUTLIER else "strong" if top >= STRONG else "ok"
    return {"level": level, "max": top, "spread": spread, "where": where,
            "context_dependent": spread >= SPREAD}


def _items_by_passive() -> dict[str, dict]:
    items = json.loads((ROOT / "app/infrastructure/content/items.json").read_text(encoding="utf-8"))
    mobs = json.loads((ROOT / "app/infrastructure/content/mobs.json").read_text(encoding="utf-8"))
    worn_by = {m.get("gear_item_code"): m.get("name", m["code"]) for m in mobs if m.get("gear_item_code")}
    return {i["passive"]: {"code": i["code"], "name": i["name"], "mob": worn_by.get(i["code"], "")}
            for i in items if i.get("passive")}


def compute(level: int = DEFAULT_LEVEL, progress=None) -> dict:
    """Mesure tous les passifs ; `progress(fait, total)` est appelé en route."""
    started = time.monotonic()
    items = _items_by_passive()
    codes = [c for c, p in PASSIVES.items() if p.kind in HOLDER]
    rows = []
    for n, code in enumerate(codes):
        p = PASSIVES[code]
        cells = measure(code, level)
        rows.append({"code": code, "name": p.name, "kind": p.kind, "description": p.description,
                     "holder": roles.ROLE_OF[HOLDER[p.kind]], "item": items.get(code),
                     "cells": cells, "verdict": verdict(cells)})
        if progress:
            progress(n + 1, len(codes))
    economy = [{"code": c, "name": p.name, "description": p.description, "item": items.get(c)}
               for c, p in PASSIVES.items() if p.kind not in HOLDER]
    rows.sort(key=lambda r: -(r["verdict"]["max"] or 0))
    return {
        "computed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "level": level, "seeds": SEEDS, "raid_seeds": RAID_SEEDS,
        "seconds": round(time.monotonic() - started),
        "thresholds": {"strong": STRONG, "outlier": OUTLIER, "spread": SPREAD},
        "contexts": [{"code": c.code, "label": c.label, "desc": c.desc} for c in CONTEXTS],
        "rows": rows, "economy": economy,
    }


def save(result: dict, path: Path = RESULT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load(path: Path = RESULT_PATH) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--level", type=int, default=DEFAULT_LEVEL)
    parser.add_argument("--write", action="store_true", help="enregistrer pour le site admin")
    args = parser.parse_args()
    result = compute(args.level, progress=lambda n, t: print(f"\r{n}/{t}", end="", flush=True))
    print(f"\n{result['seconds']} s — niveau {result['level']}")
    for row in result["rows"]:
        v = row["verdict"]
        flag = {"outlier": "🔴", "strong": "🟠", "ok": "🟢"}.get(v["level"], "·")
        cells = "  ".join(f"{ctx}:{best_gain(c) * 100:+.0f}%" for ctx, c in row["cells"].items()
                          if best_gain(c) is not None)
        print(f"{flag} {row['name']:<26} {cells}")
    if args.write:
        save(result)
        print(f"→ {RESULT_PATH}")


if __name__ == "__main__":
    main()
