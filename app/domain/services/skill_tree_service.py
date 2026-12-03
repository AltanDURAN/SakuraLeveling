from app.domain.entities.skill_node import SkillNode
from app.domain.entities.skill_tree_definition import SkillTreeDefinition
from app.domain.services.combat_passives import FEATURES, CombatPassives
from app.domain.value_objects.skill_bonuses import SkillBonuses


# Mapping effet du JSON -> attribut de SkillBonuses. Les types absents sont
# poliment ignorés (permet d'étendre l'arbre sans casser les anciens loaders).
_EFFECT_FIELD_MAP: dict[str, str] = {
    # Nœuds plats (moteur infini)
    "atk_flat": "atk_flat",
    "def_flat": "def_flat",
    "hp_max_flat": "hp_max_flat",
    # Nœuds % (plafonnés)
    "atk_percent": "atk_percent",
    "def_percent": "def_percent",
    "hp_max_percent": "hp_max_percent",
    "crit_chance_flat": "crit_chance_flat",
    "crit_damage_flat": "crit_damage_flat",
    "dodge_flat": "dodge_flat",
    "speed_flat": "speed_flat",
    "hp_regeneration_flat": "hp_regeneration_flat",
    "mana_max_flat": "mana_max_flat",
    "mana_regeneration_flat": "mana_regeneration_flat",
    "xp_drop_percent": "xp_drop_percent",
    "gold_drop_percent": "gold_drop_percent",
    "drop_rate_multiplier": "drop_rate_multiplier",
    "defense_to_attack_percent": "defense_to_attack_percent",
}

# Plafonds anti-explosion (règle d'équilibrage V2). Les % de stat ne peuvent
# pas dépasser +200% (×3) ; les % d'économie +100% ; le multiplicateur de drop
# ×2. Les nœuds PLATS (atk/def/hp_max) ne sont JAMAIS plafonnés — ils sont le
# moteur de progression infinie. Au-delà du cap, prendre des nœuds % est inutile
# (le contenu de l'arbre front-load les % et bascule sur le flat dans le tail).
# Passifs de combat (cf. combat_passives.py) : type d'effet → champ.
_PASSIVE_PCT_FIELDS: dict[str, str] = {
    "damage_dealt_percent": "damage_dealt_pct",
    "damage_taken_reduction_percent": "damage_taken_reduction_pct",
    "armor_penetration_percent": "armor_penetration_pct",
    "taunt_chance_percent": "taunt_chance_pct",
    "splash_damage_percent": "splash_damage_pct",
    "team_shield_percent": "team_shield_pct",
    "redirect_ally_damage_percent": "redirect_ally_damage_pct",
    "lifesteal_percent": "lifesteal_pct",
    "heal_received_percent": "heal_received_pct",
    "heal_buff_percent": "heal_buff_pct",
    "speed_per_ally": "speed_per_ally",
    "team_damage_percent": "team_damage_pct",
    "threat_percent": "threat_pct",
    "ally_heal_on_hit_percent": "ally_heal_on_hit_pct",
}
_PASSIVE_FLAGS: dict[str, str] = {
    "last_stand": "last_stand",
    "healer_spell": "healer",
    "mage_affinity_bonus": "mage",
}

_PCT_STAT_CAP = 2.0       # +200% sur atk/def/hp_max
_PCT_ECONOMY_CAP = 1.0    # +100% sur xp/gold drop
_DROP_MULT_CAP = 2.0      # ×2 sur le drop rate


class SkillTreeService:
    """Logique pure de l'arbre de compétences : agrégation de bonus, validation
    d'investissement, calcul d'état pour le rendu."""

    def __init__(self, definition: SkillTreeDefinition):
        self.definition = definition

    # ---------- Agrégation des bonus ----------

    def aggregate_bonuses(self, allocations: dict[str, int]) -> SkillBonuses:
        """Somme les effets de tous les niveaux investis, puis plafonne les %."""
        atk_flat = 0
        def_flat = 0
        hp_max_flat = 0
        atk_percent = 0.0
        def_percent = 0.0
        hp_max_percent = 0.0
        crit_chance_flat = 0
        crit_damage_flat = 0
        dodge_flat = 0
        speed_flat = 0
        hp_regeneration_flat = 0
        mana_max_flat = 0
        mana_regeneration_flat = 0
        xp_drop_percent = 0.0
        gold_drop_percent = 0.0
        drop_rate_multiplier = 1.0
        defense_to_attack_percent = 0.0

        # Niveaux EFFECTIFS : une case de départ est acquise d'office, ses
        # effets s'appliquent donc sans qu'on y ait investi quoi que ce soit.
        effective: dict[str, int] = dict(allocations)
        for node in self.definition:
            if getattr(node, "start", False):
                effective[node.code] = node.max_level

        for skill_code, level in effective.items():
            if level <= 0:
                continue
            node = self.definition.get(skill_code)
            if node is None:
                continue

            for effect in node.effects:
                if effect.type not in _EFFECT_FIELD_MAP:
                    continue

                # `values` représente le bonus *cumulé* à chaque palier :
                # values[0] = bonus à lvl 1, values[1] = bonus à lvl 2, etc.
                # On indexe directement par level-1 (clamp si level dépasse).
                idx = min(level, len(effect.values)) - 1
                if idx < 0:
                    continue
                cumulative = effect.values[idx]

                match effect.type:
                    case "atk_flat":
                        atk_flat += int(cumulative)
                    case "def_flat":
                        def_flat += int(cumulative)
                    case "hp_max_flat":
                        hp_max_flat += int(cumulative)
                    case "atk_percent":
                        atk_percent += cumulative / 100.0
                    case "def_percent":
                        def_percent += cumulative / 100.0
                    case "hp_max_percent":
                        hp_max_percent += cumulative / 100.0
                    case "crit_chance_flat":
                        crit_chance_flat += float(cumulative)   # demi-valeurs (paliers, 03/12/2026)
                    case "crit_damage_flat":
                        crit_damage_flat += float(cumulative)   # demi-valeurs (paliers, 03/12/2026)
                    case "dodge_flat":
                        dodge_flat += float(cumulative)   # demi-valeurs (paliers, 03/12/2026)
                    case "speed_flat":
                        # Demi-points possibles (0,5 par case) : la vitesse
                        # FINALE est tronquée par StatsService.
                        speed_flat += float(cumulative)
                    case "hp_regeneration_flat":
                        hp_regeneration_flat += float(cumulative)   # demi-valeurs (paliers, 03/12/2026)
                    case "mana_max_flat":
                        mana_max_flat += float(cumulative)   # demi-valeurs (paliers, 03/12/2026)
                    case "mana_regeneration_flat":
                        mana_regeneration_flat += float(cumulative)   # demi-valeurs (paliers, 03/12/2026)
                    case "xp_drop_percent":
                        xp_drop_percent += cumulative / 100.0
                    case "gold_drop_percent":
                        gold_drop_percent += cumulative / 100.0
                    case "drop_rate_multiplier":
                        # Les paliers s'additionnent en pourcentage, mais le résultat
                        # est appliqué de manière multiplicative au taux de base.
                        # +5% de chance = drop_rate_multiplier = 1.05.
                        drop_rate_multiplier += cumulative / 100.0
                    case "defense_to_attack_percent":
                        defense_to_attack_percent += cumulative / 100.0

        # Multiplicateurs de critique (Assassin) : ils MULTIPLIENT la stat
        # finale (appliqués par StatsService après les caps).
        crit_chance_multiplier = 1.0
        crit_damage_multiplier = 1.0
        for node, level, effect in self._active_effects(allocations):
            value = self._value_at(effect, level)
            if effect.type == "crit_chance_multiplier" and value:
                crit_chance_multiplier *= float(value)
            elif effect.type == "crit_damage_multiplier" and value:
                crit_damage_multiplier *= float(value)

        # Plafonds anti-explosion sur les % (les flats restent illimités).
        atk_percent = min(atk_percent, _PCT_STAT_CAP)
        def_percent = min(def_percent, _PCT_STAT_CAP)
        hp_max_percent = min(hp_max_percent, _PCT_STAT_CAP)
        xp_drop_percent = min(xp_drop_percent, _PCT_ECONOMY_CAP)
        gold_drop_percent = min(gold_drop_percent, _PCT_ECONOMY_CAP)
        drop_rate_multiplier = min(drop_rate_multiplier, _DROP_MULT_CAP)

        return SkillBonuses(
            atk_flat=atk_flat,
            def_flat=def_flat,
            hp_max_flat=hp_max_flat,
            atk_percent=atk_percent,
            def_percent=def_percent,
            hp_max_percent=hp_max_percent,
            crit_chance_flat=crit_chance_flat,
            crit_damage_flat=crit_damage_flat,
            dodge_flat=dodge_flat,
            speed_flat=speed_flat,
            hp_regeneration_flat=hp_regeneration_flat,
            mana_max_flat=mana_max_flat,
            mana_regeneration_flat=mana_regeneration_flat,
            xp_drop_percent=xp_drop_percent,
            gold_drop_percent=gold_drop_percent,
            drop_rate_multiplier=drop_rate_multiplier,
            crit_chance_multiplier=crit_chance_multiplier,
            crit_damage_multiplier=crit_damage_multiplier,
            defense_to_attack_percent=defense_to_attack_percent,
        )

    # ---------- Passifs de combat, classes, fonctionnalités ----------

    def _effective_levels(self, allocations: dict[str, int]) -> dict[str, int]:
        levels = {code: lvl for code, lvl in allocations.items() if lvl > 0}
        for node in self.definition:
            if getattr(node, "start", False):
                levels[node.code] = node.max_level
        return levels

    def _active_effects(self, allocations: dict[str, int]):
        """(nœud, niveau, effet) pour chaque effet d'une case investie."""
        for code, level in self._effective_levels(allocations).items():
            node = self.definition.get(code)
            if node is None:
                continue
            for effect in node.effects:
                yield node, min(level, node.max_level), effect

    @staticmethod
    def _value_at(effect, level: int):
        if not effect.values or level <= 0:
            return 0
        return effect.values[min(level, len(effect.values)) - 1]

    def combat_passives(self, allocations: dict[str, int]) -> CombatPassives:
        """Effets de combat des cases investies (valeurs cumulées au niveau)."""
        acc: dict[str, float] = {}
        flags: set[str] = set()
        heal_mult = 1.0
        classes: list[str] = []
        for node, level, effect in self._active_effects(allocations):
            value = self._value_at(effect, level)
            if effect.type in _PASSIVE_PCT_FIELDS:
                try:
                    acc[_PASSIVE_PCT_FIELDS[effect.type]] = (
                        acc.get(_PASSIVE_PCT_FIELDS[effect.type], 0.0) + float(value)
                    )
                except (TypeError, ValueError):
                    continue
            elif effect.type in _PASSIVE_FLAGS and value:
                flags.add(_PASSIVE_FLAGS[effect.type])
            elif effect.type == "heal_power_multiplier" and value:
                heal_mult *= float(value)
            elif effect.type == "grant_class" and value:
                classes.append(str(value))
        return CombatPassives(
            **{k: v for k, v in acc.items() if k != "speed_per_ally"},
            speed_per_ally=int(acc.get("speed_per_ally", 0)),
            heal_power_multiplier=heal_mult,
            **{flag: True for flag in flags},
            classes=tuple(dict.fromkeys(classes)),
        )

    def class_names(self, allocations: dict[str, int]) -> list[str]:
        """Noms des classes obtenues (cases « accorde la classe » investies)."""
        names: list[str] = []
        for node, _level, effect in self._active_effects(allocations):
            if effect.type == "grant_class" and node.name not in names:
                names.append(node.name)
        return names

    def unlocked_features(self, allocations: dict[str, int]) -> set[str]:
        """Fonctionnalités « Confort » débloquées (case montée au maximum)."""
        out: set[str] = set()
        for node, level, effect in self._active_effects(allocations):
            if effect.type != "unlock_feature" or level < node.max_level:
                continue
            for value in effect.values:
                if value in FEATURES:
                    out.add(value)
        return out

    def nodes_granting_feature(self, feature: str) -> list:
        """Les cases qui débloquent `feature` (pour retrouver ses détenteurs)."""
        return [
            node for node in self.definition
            if any(e.type == "unlock_feature" and feature in e.values for e in node.effects)
        ]

    # ---------- État d'un nœud ----------

    def compute_node_state(
        self, allocations: dict[str, int], skill_code: str
    ) -> str:
        """Renvoie 'maxed' | 'in_progress' | 'unlockable' | 'locked'."""
        node = self.definition.get(skill_code)
        if node is None:
            return "locked"

        current_level = self._level(allocations, node)

        if current_level >= node.max_level:
            return "maxed"
        if current_level > 0:
            return "in_progress"
        if self._prerequisites_satisfied(allocations, node) and self.rule_lock(allocations, node) is None:
            return "unlockable"
        return "locked"

    @staticmethod
    def _level(allocations: dict[str, int], node: SkillNode) -> int:
        """Niveau effectif d'un nœud. Une case de DÉPART est acquise d'office :
        le joueur la possède dès le début de l'aventure, sans rien investir."""
        if getattr(node, "start", False):
            return node.max_level
        return allocations.get(node.code, 0)

    def _prerequisites_satisfied(
        self, allocations: dict[str, int], node: SkillNode
    ) -> bool:
        """Les cases reliées en amont doivent être COMPLÈTEMENT montées (pas
        juste niveau 1).

        Règle `all` (défaut) : TOUTES — c'est ce qui fait qu'une classe à la
        jonction de deux voies exige d'avoir poussé les deux.
        Règle `any` : UNE SEULE suffit — deux chemins mènent au même nœud.
        """
        prereqs = [
            self.definition.get(code) for code in node.prerequisites
        ]
        prereqs = [p for p in prereqs if p is not None]
        if not prereqs:
            return True
        maxed = [self._level(allocations, p) >= p.max_level for p in prereqs]
        if getattr(node, "unlock_rule", "all") == "any":
            return any(maxed)
        return all(maxed)

    # ---------- Règles de spécialisation : seuil de voie, exclusivité ----------

    def voie_codes(self, voie: str) -> frozenset[str]:
        """Cases d'une voie : sa case d'entrée et tout ce qui en descend
        (jonctions comprises — elles comptent pour les deux voies)."""
        cache = self.__dict__.setdefault("_voie_cache", {})
        if voie not in cache:
            children: dict[str, list[str]] = {}
            for link in self.definition.links:
                children.setdefault(link.source, []).append(link.target)
            seen: set[str] = set()
            frontier = [voie]
            while frontier:
                code = frontier.pop()
                if code in seen or self.definition.get(code) is None:
                    continue
                seen.add(code)
                frontier.extend(children.get(code, []))
            cache[voie] = frozenset(seen)
        return cache[voie]

    def voie_points(self, allocations: dict[str, int], voie: str) -> int:
        """Points investis dans les cases de la voie."""
        total = 0
        for code in self.voie_codes(voie):
            node = self.definition.get(code)
            level = allocations.get(code, 0)
            if node is not None and level > 0 and not getattr(node, "start", False):
                total += node.cumulative_cost(level)
        return total

    def rule_lock(self, allocations: dict[str, int], node: SkillNode) -> str | None:
        """Raison pour laquelle une case pas encore prise reste fermée par une
        RÈGLE (en plus des liens), ou None. Saison 1, étape 3 de la refonte
        des rôles (25/10/2026) :
          • exclusivité — une seule spécialisation (Assassin, Rempart,
            Soigneur) : en prendre une ferme les deux autres ;
          • seuil de voie — il faut avoir « tout misé » sur la voie."""
        if allocations.get(node.code, 0) > 0 or getattr(node, "start", False):
            return None
        group = getattr(node, "exclusive_group", "")
        if group:
            taken = next((other for other in self.definition
                          if other.code != node.code and other.exclusive_group == group
                          and allocations.get(other.code, 0) > 0), None)
            if taken is not None:
                return f"tu as déjà {taken.name} — une seule {group} possible"
        req = getattr(node, "voie_requirement", None)
        if req:
            have = self.voie_points(allocations, req["voie"])
            if have < req["points"]:
                voie = self.definition.get(req["voie"])
                label = voie.name if voie is not None else req["voie"]
                return f"{req['points']} points dans la {label} requis ({have}/{req['points']})"
        return None

    # ---------- Liste des compétences débloquables ----------

    def compute_unlockable_skills(
        self, allocations: dict[str, int], limit: int = 25
    ) -> list[SkillNode]:
        """Renvoie les nœuds que le joueur peut investir maintenant : prérequis
        remplis ET niveau actuel < max_level. Trié par profondeur (parents avant
        enfants) puis par code, plafonné à `limit`.

        La limite par défaut est 25 (max d'options dans un Discord Select Menu)
        pour rester cohérent avec le rendu visuel de l'arbre : si l'image montre
        un nœud "débloquable" mais qu'on le tronque ici, le joueur ne peut pas
        le sélectionner, et on a un bug de divergence front/back.
        """
        candidates: list[SkillNode] = []
        for node in self.definition:
            current_level = self._level(allocations, node)
            if current_level >= node.max_level:
                continue
            if not self._prerequisites_satisfied(allocations, node):
                continue
            if self.rule_lock(allocations, node) is not None:
                continue
            candidates.append(node)

        candidates.sort(key=lambda n: (self._depth(n), n.code))
        return candidates[:limit]

    def _depth(self, node: SkillNode, _visited: frozenset[str] = frozenset()) -> int:
        """Profondeur (longueur du chemin depuis la racine, mémorisée à la volée).

        `_visited` accumule le chemin courant pour rompre une éventuelle boucle
        de prérequis (A→B→C→A) — la donnée actuelle est acyclique, mais sans
        garde le moindre cycle dans skill_tree.json planterait le bot en
        RecursionError au prochain compute_unlockable_skills. Cf. audit B2.
        """
        if not node.prerequisites:
            return 0
        if node.code in _visited:
            return 0  # cycle détecté → on coupe la branche au lieu de récurser à l'infini
        next_visited = _visited | {node.code}
        return 1 + max(
            (
                self._depth(self.definition.get(p), next_visited)
                for p in node.prerequisites
                if self.definition.get(p) is not None
            ),
            default=0,
        )

    # ---------- Validation d'un investissement ----------

    def validate_investment(
        self,
        allocations: dict[str, int],
        available_points: int,
        skill_code: str,
    ) -> tuple[bool, str, int]:
        """Vérifie si on peut investir +1 niveau dans `skill_code`.

        Renvoie (ok, message, cost). Si ok=False, message décrit la raison.
        """
        node = self.definition.get(skill_code)
        if node is None:
            return False, f"Compétence inconnue : `{skill_code}`.", 0

        if getattr(node, "start", False):
            return (
                False,
                f"**{node.name}** est une case de départ : elle est acquise d'office.",
                0,
            )

        current_level = allocations.get(skill_code, 0)
        target_level = current_level + 1

        if current_level >= node.max_level:
            return (
                False,
                f"**{node.name}** est déjà au niveau maximum ({node.max_level}/{node.max_level}).",
                0,
            )

        if not self._prerequisites_satisfied(allocations, node):
            missing = []
            for p in node.prerequisites:
                prereq = self.definition.get(p)
                if prereq is None:
                    continue
                lvl = self._level(allocations, prereq)
                if lvl < prereq.max_level:
                    missing.append(f"{prereq.name} ({lvl}/{prereq.max_level})")
            rule = (
                "une des cases reliées doit être montée au maximum"
                if getattr(node, "unlock_rule", "all") == "any" and len(missing) > 1
                else "la/les case(s) précédente(s) doivent être MAXÉES d'abord"
            )
            return (
                False,
                f"**{node.name}** est verrouillé : {rule} → {', '.join(missing)}.",
                0,
            )

        lock = self.rule_lock(allocations, node)
        if lock is not None:
            return False, f"**{node.name}** est verrouillé : {lock}.", 0

        cost = node.cost_for_level(target_level)
        if available_points < cost:
            return (
                False,
                f"Points insuffisants : il te manque **{cost - available_points}** "
                f"point(s) pour débloquer **{node.name}** (niveau {target_level}).",
                cost,
            )

        return (
            True,
            f"**{node.name}** investi au niveau {target_level}/{node.max_level} "
            f"(coût : {cost} pts).",
            cost,
        )

    # ---------- Refund total (utilisé par le reset) ----------

    def compute_total_refund(self, allocations: dict[str, int]) -> int:
        total = 0
        for skill_code, level in allocations.items():
            node = self.definition.get(skill_code)
            # Une case de départ n'a jamais rien coûté : rien à rembourser.
            if node is None or level <= 0 or getattr(node, "start", False):
                continue
            total += node.cumulative_cost(level)
        return total
