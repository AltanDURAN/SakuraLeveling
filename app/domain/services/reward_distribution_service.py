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
#: Partage par la FORCE « SEUL » (05/12/2026, décisions de l'auteur, cf.
#: `solo_strength`) : poids = force seul (normalisée), mêlée à
#: `DAMAGE_BLEND` de la part des dégâts réellement infligés pour les
#: non-soigneurs (seul, un DPS meurt vite ; en groupe il est protégé et tue),
#: et ×`HEALER_GOLD_BONUS` pour les soigneurs (ils farment mal seuls et
#: dépendent des groupes — choix d'équité de l'auteur). Mesuré sur des groupes
#: de référence (1,00 = part égale) : DPS 1,06, tank 0,97, soigneur 0,85,
#: polyvalent 1,15 ; la répartition par statistiques donnait au soigneur 1,19
#: et au DPS 0,90 (Ruinflex 41 % contre Altan alors qu'il méritait ~85 %).
DAMAGE_BLEND = 0.10   # 0,20 le 05/12 ; 0,10 le 07/12 (décision de l'auteur : pénalisait les joueurs faibles en groupe)
HEALER_GOLD_BONUS = 1.6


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
        réparti entre les SURVIVANTS au prorata d'un score de contribution
        multi-métriques (dégâts infligés, dégâts tankés, PV soignés, chaque
        catégorie pesant selon `contribution_scores`). Pool fixe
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
        solo_strength: dict | None = None,
        healers=(),
    ) -> dict[int, float]:
        """Renvoie pour chaque survivant sa part de contribution (0..1) au combat.
        Avec `solo_strength` (combat de zone à plusieurs) : la force « seul »,
        sinon les statistiques du combat (`contribution_scores`)."""

        survivors = [c for c in contributions if c.survived]
        result: dict[int, float] = {c.player_id: 0.0 for c in contributions}

        if not survivors:
            return result

        if solo_strength:
            healer_ids = set(healers)
            total_solo = sum(max(0.0, solo_strength.get(c.player_id, 0.0)) for c in survivors)
            total_dmg = sum(c.damage_dealt for c in survivors)
            weights = {}
            for c in survivors:
                solo = (max(0.0, solo_strength.get(c.player_id, 0.0)) / total_solo if total_solo > 0
                        else 1.0 / len(survivors))
                if c.player_id in healer_ids:
                    weights[c.player_id] = solo * HEALER_GOLD_BONUS
                else:
                    dmg = c.damage_dealt / total_dmg if total_dmg > 0 else 0.0
                    weights[c.player_id] = (1 - DAMAGE_BLEND) * solo + DAMAGE_BLEND * dmg
            total = sum(weights.values())
            for c in survivors:
                result[c.player_id] = weights[c.player_id] / total if total > 0 else 1.0 / len(survivors)
            return result

        scores = contribution_scores(survivors)
        total_score = sum(scores.values())

        if total_score <= 0:
            equal = 1.0 / len(survivors)
            for survivor in survivors:
                result[survivor.player_id] = equal
            return result

        for survivor in survivors:
            result[survivor.player_id] = scores[survivor.player_id] / total_score

        return result

    def distribute_gold(
        self,
        mob_gold_reward: int,
        contributions: list[PlayerContribution],
        solo_strength: dict | None = None,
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

        shares = self.compute_contribution_shares(contributions, solo_strength, healers)
        # Plancher (GOLD_FLOOR_SHARE de la part égale, au moins GOLD_FLOOR_MIN),
        # puis le reste du pool selon la contribution. Si les planchers
        # dépassent le pool (3 pièces, 4 joueurs), ils sont payés quand même.
        floor = max(GOLD_FLOOR_MIN, int(mob_gold_reward * GOLD_FLOOR_SHARE / len(contributions)))
        rest = max(0, mob_gold_reward - floor * len(survivors))
        for survivor in survivors:
            result[survivor.player_id] = floor + int(rest * shares[survivor.player_id])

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
