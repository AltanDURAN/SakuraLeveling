from app.domain.entities.mob_definition import MobDefinition
from app.domain.value_objects.stats import Stats


# Paliers de rang fondés sur le power score. Pour chaque palier, le rang
# s'applique tant que le score est STRICTEMENT inférieur à la borne.
# Au-delà du dernier palier, on retombe sur le rang max "Ω" (Challenger).
#
# Les bornes sont DÉRIVÉES de la puissance d'un joueur TYPIQUE — la médiane
# des quatre profils de `scripts/reference_roles.py` (DPS, Tank, Support,
# généraliste) — : un sous-rang tous les 5 niveaux, la borne d'un rang = la
# puissance typique au début du palier suivant. Un joueur typique de niveau
# 100 affiche S ; S+, SS et SSS couvrent ce qui va au-delà (raretés hautes,
# mythiques, affinités), Ω au-delà de SSS+. ⚠️ Avant (25/10/2026), les bornes
# suivaient le joueur de référence, sans classes ni vrai arbre : un joueur
# investi affichait S+ dès le niveau 70.
#
# Si la formule `calculate_from_stats`, l'arbre ou l'équipement attendu
# changent : `python -m scripts.calibrate_power_ranks --write`.
_RANK_THRESHOLDS: list[tuple[int, str]] = [
    (206, "F-"), (383, "F"), (686, "F+"),
    (966, "E-"), (1_352, "E"), (2_259, "E+"),
    (2_998, "D-"), (3_992, "D"), (4_886, "D+"),
    (7_610, "C-"), (8_898, "C"), (10_460, "C+"),
    (14_968, "B-"), (16_978, "B"), (19_589, "B+"),
    (22_354, "A-"), (24_996, "A"), (28_086, "A+"),
    (30_905, "S-"), (42_500, "S"), (68_100, "S+"),
    (113_000, "SS-"), (201_100, "SS"), (408_300, "SS+"),
    (918_700, "SSS-"), (2_048_700, "SSS"), (4_404_700, "SSS+"),
]
# Rang pinacle (Challenger), tail infini au-delà du dernier palier.
_RANK_MAX = "Ω"


# Combien de "coups encaissés" vaut 1 point de défense en PV effectifs.
# La défense est SOUSTRACTIVE en combat (chaque coup encaissé est réduit de
# DEF), donc sur un combat de ~20-30 coups, 1 DEF économise ~25 PV de dégâts.
# C'est ce qui rend la défense valorisée comme des PV-plats dans le score
# (cohérent avec le combat), et NON comme un pourcentage.
_DEF_EFFECTIVE_HITS = 25

# Facteur d'échelle : cale le score du joueur de référence niveau 1 vers ~150
# et niveau 100 vers ~13 000 (entrée du rang S). Purement cosmétique.
_SCALE = 42


#: HEALER (Clerc, Soigneur — 04/12/2026) : il n'attaque plus, sa part
#: offensive est son SOIN de base (`heal_amount`, PV max et mana max, sans le
#: ×2 du Soigneur) × ce facteur, calé pour que le soutien de référence ait la
#: puissance du généraliste de son niveau (0,88× au niveau 10, 1,16× au 100 ;
#: mesuré avec `scripts/reference_roles.py`). Avant : ATK × 1,45.
HEALER_POWER_FACTOR = 0.24   # 0,20 avec le soin 6 % / 25 % ; ×1,2 pour le soin 5 % / 20 % (04/12/2026 au soir)


class PowerScoreService:
    def calculate_from_stats(self, stats: Stats, passives=None) -> int:
        """Power score = puissance offensive × PV effectifs.

        Offensive : attaque, amplifiée par l'espérance de crit et la vitesse.
        PV effectifs : PV + défense convertie en PV-plats (cohérent avec le
        combat soustractif), le tout divisé par le taux de survie à l'esquive.
        `passives` (CombatPassives) : le kit de soutien compte aussi
        (`HEALER_POWER_FACTOR`).
        """
        # Espérance de bonus crit : chance × (multiplicateur − neutre).
        # crit_damage est en convention 100 = neutre, 150 = ×1.5, donc le
        # bonus réel est (crit_damage − 100). (Avant : bug qui utilisait
        # crit_damage entier → sur-évaluait massivement le crit.)
        crit_bonus = (stats.crit_chance / 100) * max(0, stats.crit_damage - 100) / 100
        offensive = stats.attack * (1 + crit_bonus) * (1 + stats.speed / 100)
        healer = passives is not None and getattr(passives, "healer", False)
        if healer:
            # Healer (04/12/2026) : il n'attaque plus, sa force est son SOIN
            # (PV max et mana max), pas son attaque.
            from app.domain.services.combat_passives import heal_amount

            offensive = heal_amount(stats.max_hp, stats.mana_max) * (1 + stats.speed / 100)

        # PV effectifs : défense en PV-plats (PAS en %), cohérent avec la
        # soustraction en combat. L'esquive multiplie la survie.
        effective_hp = (
            stats.max_hp + stats.defense * _DEF_EFFECTIVE_HITS
        ) / max(0.01, 1 - stats.dodge / 100)

        score = offensive * effective_hp / _SCALE
        if healer:
            score *= HEALER_POWER_FACTOR
        return max(1, int(score))

    def calculate_from_mob(self, mob: MobDefinition) -> int:
        mob_stats = Stats(
            max_hp=mob.max_hp,
            attack=mob.attack,
            defense=mob.defense,
            crit_chance=mob.crit_chance,
            crit_damage=mob.crit_damage,
            dodge=mob.dodge,
            hp_regeneration=mob.hp_regeneration,
            speed=mob.speed,
        )
        return self.calculate_from_stats(mob_stats)

    def calculate_party_score(self, players_stats: list[Stats]) -> int:
        return sum(self.calculate_from_stats(stats) for stats in players_stats)

    def format_score(self, score: int) -> str:
        """LE format de la puissance, partout (bannière, combats, épreuves) :
        exact jusqu'à 99 999 — « 1K » cachait jusqu'à 999 points alors que les
        seuils des épreuves de rang se lisent à l'unité (revue de novembre)."""
        from app.shared.formatters import format_int

        if score < 100_000:
            return format_int(score)
        if score < 1_000_000:
            return f"{score // 1_000} K"
        return f"{score / 1_000_000:.1f} M".replace(".", ",")

    def calculate_and_format_from_stats(self, stats: Stats) -> str:
        return self.format_score(self.calculate_from_stats(stats))

    def calculate_and_format_from_mob(self, mob: MobDefinition) -> str:
        return self.format_score(self.calculate_from_mob(mob))

    def calculate_and_format_party_score(self, players_stats: list[Stats]) -> str:
        return self.format_score(self.calculate_party_score(players_stats))

    def compute_rank(self, score: int) -> str:
        """Renvoie le rang correspondant à un power score (F- → SSS+).

        Itération linéaire — la liste fait <30 entrées, l'overhead est nul
        comparé à la lisibilité d'avoir le mapping en données pures.
        """
        for threshold, label in _RANK_THRESHOLDS:
            if score < threshold:
                return label
        return _RANK_MAX

    def compute_rank_from_stats(self, stats: Stats) -> str:
        return self.compute_rank(self.calculate_from_stats(stats))
