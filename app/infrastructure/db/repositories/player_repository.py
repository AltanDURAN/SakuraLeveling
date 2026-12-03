from datetime import datetime, UTC

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from app.domain.entities.player import Player
from app.domain.entities.player_profile import PlayerProfile
from app.domain.entities.player_progression import PlayerProgression
from app.domain.entities.player_resources import PlayerResources
from app.infrastructure.db.models.player_model import PlayerModel
from app.infrastructure.db.models.progression_model import PlayerProgressionModel
from app.infrastructure.db.models.resource_model import PlayerResourceModel
from app.infrastructure.db.repositories.element_affinity_repository import (
    ElementAffinityRepository,
)
from app.infrastructure.db.unit_of_work import commit as commit_session
from app.infrastructure.db.unit_of_work import locked_write
from app.infrastructure.monitoring.telemetry import record as record_event

#: Ce que tout nouveau personnage trouve dans son sac.
STARTING_ITEMS = (("potion_soin", 1),)


def special_of(progression) -> dict[str, int]:
    """Points spéciaux placés, lus sur le modèle (colonnes `special_<stat>`)."""
    from app.domain.services.special_points import SPECIAL_STATS

    return {s.key: int(getattr(progression, f"special_{s.key}", 0) or 0) for s in SPECIAL_STATS}


class PlayerRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_by_discord_id(self, discord_id: int) -> PlayerProfile | None:
        stmt = (
            select(PlayerModel)
            .options(
                joinedload(PlayerModel.progression),
                joinedload(PlayerModel.resources),
            )
            .where(PlayerModel.discord_id == discord_id)
        )

        player_model = self.session.execute(stmt).scalar_one_or_none()

        if player_model is None:
            return None

        return self._to_domain(player_model)

    def get_profile_by_player_id(self, player_id: int) -> PlayerProfile | None:
        stmt = (
            select(PlayerModel)
            .options(
                joinedload(PlayerModel.progression),
                joinedload(PlayerModel.resources),
            )
            .where(PlayerModel.id == player_id)
        )
        player_model = self.session.execute(stmt).scalar_one_or_none()
        return self._to_domain(player_model) if player_model else None

    def create_player(self, discord_id: int, username: str, display_name: str) -> PlayerProfile:
        now = datetime.now(UTC)

        player_model = PlayerModel(
            discord_id=discord_id,
            username=username,
            display_name=display_name,
            created_at=now,
            updated_at=now,
            last_seen_at=now,
        )

        progression_model = PlayerProgressionModel(
            level=1,
            xp=0,
            skill_points=0,
            created_at=now,
            updated_at=now,
        )

        resource_model = PlayerResourceModel(
            gold=0,
            created_at=now,
            updated_at=now,
        )

        player_model.progression = progression_model
        player_model.resources = resource_model

        self.session.add(player_model)
        commit_session(self.session)
        self.session.refresh(player_model)

        self._ensure_elemental_setup(player_model.id)
        self._give_starting_items(player_model.id)
        self.session.refresh(player_model)

        return self._to_domain(player_model)

    def _give_starting_items(self, player_id: int) -> None:
        """Le sac de départ : une potion pour tous, tutoriel suivi ou non
        (décision de l'auteur, 21/11/2026)."""
        from app.infrastructure.db.repositories.inventory_repository import InventoryRepository
        from app.infrastructure.db.repositories.item_repository import ItemRepository

        for code, quantity in STARTING_ITEMS:
            item = ItemRepository(self.session).get_by_code(code)
            if item is not None:
                InventoryRepository(self.session).add_item(player_id, item.id, quantity)

    def _ensure_elemental_setup(self, player_id: int) -> None:
        """Garantit que le joueur a ses 8 affinités élémentaires (la montée
        jusqu'à 100 se fait en farmant des essences). Idempotent : sert aussi
        de backfill paresseux pour les joueurs antérieurs au système."""
        ElementAffinityRepository(self.session).init_for_player(player_id, high=10)

    def get_or_create_by_discord_id(
        self,
        discord_id: int,
        username: str,
        display_name: str,
    ) -> PlayerProfile:
        existing = self.get_by_discord_id(discord_id)

        if existing is not None:
            self._update_identity_metadata(existing.player.id, username, display_name)
            self._ensure_elemental_setup(existing.player.id)  # backfill paresseux
            return self.get_by_discord_id(discord_id)  # refreshed

        return self.create_player(
            discord_id=discord_id,
            username=username,
            display_name=display_name,
        )
        
    def add_xp(self, player_id: int, amount: int) -> None:
        progression = self.session.get(PlayerProgressionModel, player_id)
        if progression is None:
            return

        # Clamp à 0 : aucun chemin légitime ne déduit de l'XP ; protège contre
        # un solde négatif si un admin passe un amount<0 par erreur.
        progression.xp = max(0, progression.xp + amount)
        progression.updated_at = datetime.now(UTC)
        commit_session(self.session)

    @locked_write
    def add_gold(self, player_id: int, gold: int, commit: bool = True, source: str = "") -> None:
        """`source` : d'où vient (ou où part) l'or, pour le journal de
        surveillance (`monitoring.kinds.GOLD_SOURCES`) — sans elle, le
        mouvement apparaît en « non étiqueté » dans l'économie."""
        resources = self.session.get(PlayerResourceModel, player_id)
        if resources is None:
            return

        # Clamp à 0 : les déductions légitimes (buy_from_shop, transfer, accept_trade,
        # marketplace) vérifient le solde en amont — le clamp est de la défense en
        # profondeur contre une race ou un appel admin malformé.
        before = resources.gold
        resources.gold = max(0, resources.gold + gold)
        resources.updated_at = datetime.now(UTC)
        if resources.gold != before:      # la variation RÉELLE (après le clamp)
            record_event(self.session, "gold", player_id=player_id, ref=source or "autre",
                         gold=resources.gold - before)
        commit_session(self.session) if commit else self.session.flush()

    @locked_write
    def set_gold(self, player_id: int, gold: int, source: str = "admin") -> None:
        resources = self.session.get(PlayerResourceModel, player_id)
        if resources is None:
            return

        before = resources.gold
        resources.gold = max(0, gold)
        resources.updated_at = datetime.now(UTC)
        if resources.gold != before:
            record_event(self.session, "gold", player_id=player_id, ref=source, gold=resources.gold - before)
        commit_session(self.session)

    def set_daily_streak(self, player_id: int, streak: int) -> None:
        resources = self.session.get(PlayerResourceModel, player_id)
        if resources is None:
            return
        resources.daily_streak = max(0, streak)
        resources.updated_at = datetime.now(UTC)
        commit_session(self.session)

    def set_combat_tactic(self, player_id: int, tactic: str) -> None:
        player_model = self.session.get(PlayerModel, player_id)
        if player_model is None:
            return
        player_model.combat_tactic = tactic
        player_model.updated_at = datetime.now(UTC)
        commit_session(self.session)

    def set_earned_rank(self, player_id: int, rank: str) -> None:
        player_model = self.session.get(PlayerModel, player_id)
        if player_model is None:
            return
        player_model.earned_rank = rank
        commit_session(self.session)

    def set_panoplie_bonus(self, player_id: int, bonus_type: str) -> None:
        player_model = self.session.get(PlayerModel, player_id)
        if player_model is None:
            return
        player_model.panoplie_bonus = bonus_type
        player_model.updated_at = datetime.now(UTC)
        commit_session(self.session)

    def get_combat_tactics(self, player_ids: list[int]) -> dict[int, str]:
        """Tactiques de plusieurs joueurs en une requête (combats de groupe)."""
        if not player_ids:
            return {}
        rows = self.session.execute(
            select(PlayerModel.id, PlayerModel.combat_tactic).where(PlayerModel.id.in_(player_ids))
        ).all()
        return {pid: (tactic or "egoiste") for pid, tactic in rows}

    def add_skill_points(self, player_id: int, amount: int) -> None:
        progression = self.session.get(PlayerProgressionModel, player_id)
        if progression is None:
            return
        progression.skill_points = max(0, progression.skill_points + amount)
        progression.updated_at = datetime.now(UTC)
        commit_session(self.session)

    def set_skill_points(self, player_id: int, amount: int) -> None:
        progression = self.session.get(PlayerProgressionModel, player_id)
        if progression is None:
            return
        progression.skill_points = max(0, amount)
        progression.updated_at = datetime.now(UTC)
        commit_session(self.session)

    def allocate_stat_point(
        self, player_id: int, target: str, amount: int = 1,
    ) -> bool:
        """Investit `amount` points de stats dans `target`.

        Tout ou rien : si le joueur n'a pas assez de points disponibles, rien
        n'est écrit. Évite qu'un double-clic place deux fois le même point.
        """
        from app.domain.value_objects.base_stats import STAT_POINT_GAIN

        if target not in STAT_POINT_GAIN or amount <= 0:
            return False
        column = getattr(PlayerProgressionModel, {
            "attack": "points_attack",
            "defense": "points_defense",
            "max_hp": "points_max_hp",
        }[target])
        # UNE écriture conditionnelle : le point n'est retiré que s'il est
        # encore là au moment d'écrire. Lire puis écrire en deux temps laissait
        # passer deux clics simultanés (+ATK et +DEF) avec un seul point —
        # reproduit le 13/11/2026 : 17 courses sur 200.
        self.session.flush()
        placed = self.session.execute(
            update(PlayerProgressionModel)
            .where(PlayerProgressionModel.player_id == player_id,
                   PlayerProgressionModel.stat_points >= amount)
            .values({column: column + amount,
                     PlayerProgressionModel.stat_points: PlayerProgressionModel.stat_points - amount,
                     PlayerProgressionModel.updated_at: datetime.now(UTC)})
            .execution_options(synchronize_session=False)
        ).rowcount
        if not placed:
            return False
        cached = self.session.get(PlayerProgressionModel, player_id)
        if cached is not None:
            self.session.expire(cached)            # la session relira les nouvelles valeurs
        commit_session(self.session)
        return True

    def allocate_special_point(self, player_id: int, key: str) -> bool:
        """Place un point SPÉCIAL dans `key`. Une écriture conditionnelle,
        comme `allocate_stat_point` : le point n'est placé que s'il en reste
        un (niveau // 10 > points déjà placés) au moment d'écrire."""
        from app.domain.services.special_points import BY_KEY, EVERY, SPECIAL_STATS

        if key not in BY_KEY:
            return False
        P = PlayerProgressionModel
        column = getattr(P, f"special_{key}")
        placed_total = sum((getattr(P, f"special_{s.key}") for s in SPECIAL_STATS[1:]),
                           getattr(P, f"special_{SPECIAL_STATS[0].key}"))
        self.session.flush()
        placed = self.session.execute(
            update(P)
            .where(P.player_id == player_id, (P.level / EVERY) - placed_total >= 1)
            .values({column: column + 1, P.updated_at: datetime.now(UTC)})
            .execution_options(synchronize_session=False)
        ).rowcount
        if not placed:
            return False
        cached = self.session.get(P, player_id)
        if cached is not None:
            self.session.expire(cached)
        commit_session(self.session)
        return True

    def reset_stat_points(self, player_id: int) -> int:
        """Reprend TOUS les points de stats placés (parchemin d'oubli) : ils
        reviennent à placer. Renvoie le nombre de points repris."""
        progression = self.session.get(PlayerProgressionModel, player_id)
        if progression is None:
            return 0
        from app.domain.services.special_points import SPECIAL_STATS

        refunded = (progression.points_attack or 0) + (progression.points_defense or 0) \
            + (progression.points_max_hp or 0)
        # Les points spéciaux reviennent aussi (03/12/2026) : ils se déduisent
        # du niveau, les remettre à 0 suffit.
        special = sum(getattr(progression, f"special_{s.key}", 0) or 0 for s in SPECIAL_STATS)
        if refunded or special:
            progression.points_attack = progression.points_defense = progression.points_max_hp = 0
            for s in SPECIAL_STATS:
                setattr(progression, f"special_{s.key}", 0)
            progression.stat_points = (progression.stat_points or 0) + refunded
            progression.updated_at = datetime.now(UTC)
            commit_session(self.session)
        return refunded + special

    def apply_progression(
        self,
        player_id: int,
        new_level: int,
        new_xp: int,
        new_skill_points: int,
        new_stat_points: int | None = None,
        source: str = "",
    ) -> None:
        """`source="admin"` : niveau donné à la main (exclu des mesures de
        rythme de la surveillance)."""
        progression = self.session.get(PlayerProgressionModel, player_id)
        if progression is None:
            return

        if new_level > progression.level:
            data = {"from": progression.level}
            if source:
                data["src"] = source
            record_event(self.session, "level_up", player_id=player_id, qty=new_level, data=data)
        if new_stat_points is not None:
            progression.stat_points = new_stat_points
        progression.level = new_level
        progression.xp = new_xp
        progression.skill_points = new_skill_points
        progression.updated_at = datetime.now(UTC)

        commit_session(self.session)

    def _update_identity_metadata(self, player_id: int, username: str, display_name: str) -> None:
        player_model = self.session.get(PlayerModel, player_id)
        if player_model is None:
            return

        player_model.username = username
        player_model.display_name = display_name
        player_model.last_seen_at = datetime.now(UTC)
        player_model.updated_at = datetime.now(UTC)

        commit_session(self.session)

    def list_all_profiles(self) -> list[PlayerProfile]:
        stmt = select(PlayerModel).options(
            joinedload(PlayerModel.progression),
            joinedload(PlayerModel.resources),
        )
        models = self.session.execute(stmt).scalars().all()
        return [self._to_domain(model) for model in models]

    def _to_domain(self, player_model: PlayerModel) -> PlayerProfile:
        player = Player(
            id=player_model.id,
            discord_id=player_model.discord_id,
            username=player_model.username,
            display_name=player_model.display_name,
            created_at=player_model.created_at,
            updated_at=player_model.updated_at,
            last_seen_at=player_model.last_seen_at,
            earned_rank=getattr(player_model, "earned_rank", None) or "F",
            combat_tactic=getattr(player_model, "combat_tactic", None) or "egoiste",
            panoplie_bonus=getattr(player_model, "panoplie_bonus", None) or "attack",
        )

        progression = PlayerProgression(
            player_id=player_model.progression.player_id,
            level=player_model.progression.level,
            xp=player_model.progression.xp,
            skill_points=player_model.progression.skill_points,
            created_at=player_model.progression.created_at,
            updated_at=player_model.progression.updated_at,
            stat_points=player_model.progression.stat_points,
            points_attack=player_model.progression.points_attack,
            points_defense=player_model.progression.points_defense,
            points_max_hp=player_model.progression.points_max_hp,
            special=special_of(player_model.progression),
        )

        resources = PlayerResources(
            player_id=player_model.resources.player_id,
            gold=player_model.resources.gold,
            daily_streak=player_model.resources.daily_streak,
            created_at=player_model.resources.created_at,
            updated_at=player_model.resources.updated_at,
        )

        return PlayerProfile(
            player=player,
            progression=progression,
            resources=resources,
        )