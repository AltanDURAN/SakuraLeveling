"""Points SPÉCIAUX de /stats (03/12/2026, demande de l'auteur).

Un point tous les 10 niveaux, pour les stats SECONDAIRES — jamais l'attaque,
la défense ou les PV, qui gardent leurs points de stats (1 par niveau).

Valeur d'un point : trois cases de l'arbre d'avant la refonte en paliers (une
case = 3 points ; 10 niveaux = 10 points d'arbre). L'arbre tenait déjà ces
stats pour équivalentes case à case (1 % de chance de critique = 5 points de
dégâts critiques = 1 % d'esquive = 5 de mana = 1 de régénération de mana =
5 de régénération de PV) : aucun choix n'écrase les autres.

La VITESSE n'y est pas (décision de l'auteur) : elle est entière en combat et
+1 donne +20 % d'actions à 5 de base — bien plus que tout le reste.

Les points DISPONIBLES ne sont pas stockés : niveau // 10 moins les points
placés. Un joueur déjà au-dessus du niveau 10 a les siens dès la sortie.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Un point spécial tous les N niveaux.
EVERY = 10


@dataclass(frozen=True)
class SpecialStat:
    key: str            # champ de `Stats` et suffixe de la colonne `special_<key>`
    value: float        # ce qu'apporte UN point
    label: str          # « +3 % de chance de critique »
    emoji: str


SPECIAL_STATS: tuple[SpecialStat, ...] = (
    SpecialStat("crit_chance", 3, "% de chance de critique", "🎯"),
    SpecialStat("crit_damage", 15, "points de dégâts critiques", "💥"),
    SpecialStat("dodge", 3, "% d'esquive", "💨"),
    SpecialStat("mana_max", 15, "de mana max", "🔷"),
    SpecialStat("mana_regeneration", 3, "de régénération de mana par minute", "💧"),
    SpecialStat("hp_regeneration", 15, "de régénération de PV par minute", "💚"),
)
BY_KEY = {s.key: s for s in SPECIAL_STATS}


def earned(level: int) -> int:
    """Points spéciaux gagnés à ce niveau (1 au niveau 10, 10 au niveau 100)."""
    return max(0, int(level or 0)) // EVERY


def spent(points: dict[str, int]) -> int:
    return sum(max(0, int(points.get(s.key, 0) or 0)) for s in SPECIAL_STATS)


def available(level: int, points: dict[str, int]) -> int:
    return max(0, earned(level) - spent(points))


def flat_bonuses(points: dict[str, int]) -> dict[str, float]:
    """Ce que les points placés ajoutent aux stats (valeurs plates)."""
    return {s.key: s.value * max(0, int(points.get(s.key, 0) or 0)) for s in SPECIAL_STATS}


def milestones_crossed(level_before: int, level_after: int) -> int:
    """Points spéciaux gagnés en passant de `level_before` à `level_after`."""
    return max(0, earned(level_after) - earned(level_before))


def describe(stat: SpecialStat, count: int = 1) -> str:
    value = stat.value * count
    text = str(int(value)) if float(value).is_integer() else f"{value:g}".replace(".", ",")
    return f"+{text} {stat.label}"
