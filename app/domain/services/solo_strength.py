"""Force « seul » de chaque joueur contre les ennemis d'un combat de zone
(05/12/2026, décision de l'auteur) — la base du partage de l'or.

Jugé sur 552 vrais combats de groupe rejoués (valeur de Shapley : ce que
chaque joueur ajoute réellement à la victoire, sur tous les sous-groupes) :
rejouer chaque joueur SEUL contre les mêmes ennemis colle à la vraie
contribution à 2,3 points près, quand les statistiques du combat (dégâts,
encaissé, soins) s'en écartaient de 19 points — pire que le partage égal.

Valeur d'un essai : victoire = 1 + `HP_WEIGHT` × part des PV restants ;
défaite = `LOSS_WEIGHT` × part des PV ennemis retirés (pour départager quand
personne ne gagne seul). Moyenne sur `SEEDS` tirages fixes : le résultat ne
dépend pas du hasard du combat réel. L'état du générateur aléatoire est
rendu tel quel."""

from __future__ import annotations

import random
import statistics

SEEDS = 6
HP_WEIGHT = 0.3
LOSS_WEIGHT = 0.5


def _value(result, enemies_hp: int) -> float:
    if result.victory:
        return 1.0 + HP_WEIGHT * statistics.mean(
            c.final_hp / max(1, c.max_hp) for c in result.contributions)
    left = sum(max(0, e.get("remaining_hp", 0)) for e in result.enemies)
    return LOSS_WEIGHT * max(0.0, 1 - left / max(1, enemies_hp))


def solo_strengths(party: list[dict], enemies: list, *, passives_by_player: dict | None = None,
                   tactics_by_player: dict | None = None, title_bonuses_by_player: dict | None = None,
                   player_ids=None, seeds: int = SEEDS) -> dict[int, float]:
    """{player_id: force seul} des joueurs `player_ids` (tous par défaut) :
    chacun rejoué seul, PV et mana pleins, contre les mêmes ennemis."""
    from app.domain.services.party_combat_service import PartyCombatService

    wanted = set(player_ids) if player_ids is not None else {m["player_id"] for m in party}
    enemies_hp = sum(e.mob.max_hp for e in enemies)
    state = random.getstate()
    out: dict[int, float] = {}
    try:
        for member in party:
            pid = member["player_id"]
            if pid not in wanted:
                continue
            stats = member["stats"]
            solo = {**member, "current_hp": stats.max_hp, "max_hp": stats.max_hp,
                    "current_mana": member.get("mana_max", stats.mana_max)}
            values = []
            for seed in range(seeds):
                random.seed(10_000 + seed)
                result = PartyCombatService().fight_party_vs_mobs(
                    [solo], enemies,
                    passives_by_player={pid: (passives_by_player or {}).get(pid)} if passives_by_player and pid in passives_by_player else None,
                    tactics_by_player={pid: tactics_by_player[pid]} if tactics_by_player and pid in tactics_by_player else None,
                    title_bonuses_by_player={pid: title_bonuses_by_player[pid]} if title_bonuses_by_player and pid in title_bonuses_by_player else None,
                )
                values.append(_value(result, enemies_hp))
            out[pid] = statistics.mean(values)
    finally:
        random.setstate(state)
    return out
