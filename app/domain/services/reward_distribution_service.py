from app.domain.value_objects.player_contribution import PlayerContribution

CONTRIBUTION_METRICS = ("damage_dealt", "damage_tanked", "hp_healed")
#: Une catégorie compte pleinement dès qu'elle pèse ce quart de la plus grosse.
#: En dessous, son poids fond d'autant : chaque catégorie valait un tiers quoi
#: qu'il arrive, et 8 PV soignés ramassaient un tiers de l'or (audit de
#: novembre 2026). Un vrai soigneur, un vrai tank pèsent bien plus que ça.
#: 10 % depuis le 04/12/2026 (décision de l'auteur) : à 25 %, les soins des
#: premiers niveaux ne pesaient rien (Marylïs, Clerc : 17 % de l'or en groupe).
FULL_WEIGHT_SHARE = 0.10
#: Plancher d'or d'un SURVIVANT en combat de zone (04/12/2026, décision de
#: l'auteur) : au moins 50 % de sa part égale (or ÷ nombre de PARTICIPANTS,
#: morts compris), et jamais moins d'1 pièce — 3 pièces pour 4 joueurs en
#: donnent 1 à chacun. Un mort touche toujours 0.
GOLD_FLOOR_SHARE = 0.50
GOLD_FLOOR_MIN = 1
#: Partage de l'or d'un combat de zone (07/12/2026, décisions de l'auteur) :
#: 100 % RÉEL — dégâts infligés + PV rendus aux alliés (sans le surplus) +
#: coups pris (force du coup AVANT Défense, esquives comprises : attirer les
#: coups est le rôle du tank, un bon tank perd peu de PV). Les soigneurs ×1,6
#: (un point de soin n'existe que si quelqu'un est blessé). Remplace la force
#: « seul » (05/12 → 07/12/2026).
HEALER_GOLD_BONUS = 1.6

#: Ordre des rangs (gagnés à l'épreuve, et rangs des zones).
RANK_ORDER = ("F", "E", "D", "C", "B", "A", "S", "SS", "SSS")
#: Limitation des joueurs trop forts pour la zone (07/12/2026, décision de
#: l'auteur) : à 2 rangs au-dessus de la zone, la MOITIÉ de l'or qui dépasse
#: le plancher part aux participants de rang plus bas ; à 3 rangs ou plus,
#: TOUT ce qui dépasse le plancher. Sans personne de rang plus bas : rien.
LIMIT_FROM_GAP = 2
FULL_LIMIT_GAP = 3


def rank_index(rank: str | None) -> int:
    return RANK_ORDER.index(rank) if rank in RANK_ORDER else 0


def _split_int(amount: int, weights: dict) -> dict:
    """Répartit `amount` pièces selon `weights`, au plus grand reste (total exact)."""
    total = sum(weights.values())
    if amount <= 0 or total <= 0:
        return {k: 0 for k in weights}
    exact = {k: amount * w / total for k, w in weights.items()}
    out = {k: int(v) for k, v in exact.items()}
    for k in sorted(exact, key=lambda k: exact[k] - out[k], reverse=True)[:amount - sum(out.values())]:
        out[k] += 1
    return out


def apply_rank_limits(gold: dict, floor: int, ranks: dict, zone_rank: str | None) -> dict:
    """Limitation par rang, EN CASCADE du plus haut rang au plus bas : chacun
    est limité sur tout ce qu'il a à son tour (dons reçus compris), et ce qu'il
    cède va aux rangs strictement plus bas, au prorata de l'écart de rang
    (le plus faible reçoit le plus). Renvoie {joueur: ajustement} (− limité,
    + aidé) ; `gold` n'est pas modifié."""
    out = dict(gold)
    if zone_rank not in RANK_ORDER or len(out) < 2:
        return {pid: 0 for pid in gold}
    zone = rank_index(zone_rank)
    for pid in sorted(out, key=lambda p: -rank_index(ranks.get(p))):
        mine = rank_index(ranks.get(pid))
        gap = mine - zone
        if gap < LIMIT_FROM_GAP:
            continue
        lower = {q: mine - rank_index(ranks.get(q)) for q in out if rank_index(ranks.get(q)) < mine}
        surplus = max(0, out[pid] - floor)
        give = surplus if gap >= FULL_LIMIT_GAP else surplus // 2
        if not lower or give <= 0:
            continue
        out[pid] -= give
        for q, part in _split_int(give, lower).items():
            out[q] += part
    return {pid: out[pid] - gold[pid] for pid in gold}


def contribution_scores(rows: list, key=lambda row: row.player_id) -> dict:
    """Score de chaque joueur : sa part de chaque catégorie, pondérée par le
    poids réel de la catégorie dans le combat."""
    totals = {metric: sum(getattr(row, metric) for row in rows) for metric in CONTRIBUTION_METRICS}
    biggest = max(totals.values(), default=0)
    scores = {key(row): 0.0 for row in rows}
    if biggest <= 0:
        return scores
    for metric, total in totals.items():
        if total <= 0:
            continue
        weight = min(1.0, total / (FULL_WEIGHT_SHARE * biggest))
        for row in rows:
            scores[key(row)] += weight * getattr(row, metric) / total
    return scores


class RewardDistributionService:
    """Calcule la répartition des récompenses d'un combat de groupe.

    Or : pool FIXE (= or_base du mob, PAS multiplié par le nombre de joueurs),
        réparti entre les SURVIVANTS : plancher, puis le reste selon la part
        RÉELLE (`compute_contribution_shares`), puis la limitation par rang
        (`apply_rank_limits`, appliquée par l'appelant). Pool fixe
        ⇒ l'or/heure d'un groupe ≈ l'or/heure d'un solo (on tue plus vite mais
        chacun touche une part plus petite). C'est le régulateur de l'économie :
        les power-levelés en co-op montent vite en XP mais manquent d'or ⇒
        sous-équipés ⇒ gatés par la difficulté. Mort en combat ⇒ 0 or.

    XP : ÉQUITABLE. Chaque participant reçoit le MÊME montant = xp_base du mob
        (plein, aucune variance de puissance), morts INCLUS. En co-op, l'XP
        totale créée est donc multipliée par la taille du groupe (récompense
        sociale assumée — l'or reste, lui, le frein).
    """

    def compute_contribution_shares(
        self,
        contributions: list[PlayerContribution],
        healers=(),
    ) -> dict[int, float]:
        """Part RÉELLE de chaque survivant (0..1) : dégâts + soins + coups pris
        (esquives comprises), ×`HEALER_GOLD_BONUS` pour les soigneurs. Personne
        n'a rien fait (combat d'un tour sans coup) : parts égales."""
        survivors = [c for c in contributions if c.survived]
        result: dict[int, float] = {c.player_id: 0.0 for c in contributions}
        if not survivors:
            return result
        healer_ids = set(healers)
        weights = {c.player_id: (c.damage_dealt + c.hp_healed + c.damage_tanked + c.damage_dodged)
                   * (HEALER_GOLD_BONUS if c.player_id in healer_ids else 1.0) for c in survivors}
        total = sum(weights.values())
        for c in survivors:
            result[c.player_id] = weights[c.player_id] / total if total > 0 else 1.0 / len(survivors)
        return result

    @staticmethod
    def gold_floor(mob_gold_reward: int, participants: int) -> int:
        return max(GOLD_FLOOR_MIN, int(mob_gold_reward * GOLD_FLOOR_SHARE / max(1, participants)))

    def distribute_gold(
        self,
        mob_gold_reward: int,
        contributions: list[PlayerContribution],
        healers=(),
    ) -> dict[int, int]:
        """Or = pool FIXE (or_base), réparti entre survivants par contribution.

        Le pool n'est PAS multiplié par le nombre de joueurs : un groupe de 5
        partage le même or_base qu'un solo. Couplé au fait qu'on tue plus vite
        en groupe, l'or/heure reste ≈ celui du solo → c'est le régulateur éco.
        """
        survivors = [c for c in contributions if c.survived]
        result: dict[int, int] = {c.player_id: 0 for c in contributions}

        if not survivors or mob_gold_reward <= 0:
            return result

        shares = self.compute_contribution_shares(contributions, healers)
        # Plancher (GOLD_FLOOR_SHARE de la part égale, au moins GOLD_FLOOR_MIN),
        # puis le reste du pool selon la contribution. Si les planchers
        # dépassent le pool (3 pièces, 4 joueurs), ils sont payés quand même.
        floor = self.gold_floor(mob_gold_reward, len(contributions))
        rest = max(0, mob_gold_reward - floor * len(survivors))
        split = _split_int(rest, {c.player_id: shares[c.player_id] for c in survivors})
        for survivor in survivors:
            result[survivor.player_id] = floor + split[survivor.player_id]

        return result

    @staticmethod
    def paid_shares(gold_per_player: dict[int, int]) -> dict[int, float]:
        """Part RÉELLE de l'or partagé (planchers compris), celle qu'affiche le
        récapitulatif (06/12/2026 : il montrait la contribution brute — « 2 % »
        pour un joueur payé au plancher). Vide si personne n'a touché d'or."""
        paid = sum(gold_per_player.values())
        return {pid: g / paid for pid, g in gold_per_player.items()} if paid > 0 else {}

    def distribute_xp(
        self,
        mob_xp_reward: int,
        contributions: list[PlayerContribution],
    ) -> dict[int, int]:
        """XP = même montant plein pour TOUS les participants, morts inclus.

        Aucune variance de puissance (supprimée) : chaque participant reçoit
        `mob_xp_reward`. Les morts gagnent l'XP (mais pas l'or, géré ailleurs).
        """
        result: dict[int, int] = {c.player_id: 0 for c in contributions}

        if mob_xp_reward <= 0:
            return result

        for contribution in contributions:
            result[contribution.player_id] = mob_xp_reward

        return result
