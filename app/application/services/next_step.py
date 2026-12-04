"""« Prochaine étape » : la première chose utile à faire, affichée sous la
bannière de `/profil` (décision de l'auteur, 14/11/2026).

Un joueur accumulait des points sans le savoir, gardait des pièces sans les
porter, oubliait son booster offert : une seule ligne, la plus urgente."""

from __future__ import annotations

from datetime import UTC, datetime

from app.infrastructure.db.repositories.cooldown_repository import CooldownRepository
from app.infrastructure.db.repositories.gear_repository import GearRepository
from app.infrastructure.db.repositories.player_repository import PlayerRepository
from app.infrastructure.db.session import get_db_session

def _gear_to_wear(gear: list) -> bool:
    """Une pièce libre qui se porte SANS rien retirer (emplacement libre), ou
    une meilleure copie d'une pièce portée. Avant (jusqu'au 01/12/2026), une
    seconde Perle de gelée moins bonne que celle portée relançait la ligne
    sans fin : une même pièce ne se porte qu'une fois (signalé par l'auteur)."""
    from app.application.use_cases.equip_item import plan_equip
    from app.domain.services.gear_service import rarity_index

    worn = [g for g in gear if g.equipped]
    occupied = {g.equipped_slot: g.item_definition for g in worn}
    worn_by_piece = {g.item_definition.id: g for g in worn}

    def rank(g) -> tuple[int, int]:
        return rarity_index(g.rarity), g.forge_level or 0

    for g in gear:
        if g.equipped:
            continue
        same = worn_by_piece.get(g.item_definition.id)
        if same is not None:
            if rank(g) > rank(same):
                return True
            continue
        plan = plan_equip(g.item_definition, occupied)
        if plan is not None and plan.target_slot not in occupied and not plan.freed_slots:
            return True
    return False


def _trial_ready(session, profile) -> str | None:
    """Le rang dont l'épreuve est OUVERTE (puissance atteinte, pas d'attente) :
    en bêta, personne n'avait tenté `/epreuve` (revue du 20/11/2026)."""
    try:
        from app.application.services.combat_passives_resolver import resolve_player_power
        from app.application.services.player_stats_resolver import resolve_player_stats
        from app.domain.services.rank_trial_service import RankTrialService
        from app.infrastructure.db.repositories.equipment_repository import EquipmentRepository
        from app.infrastructure.rank_trials.rank_trial_loader import list_trials

        ranks = ("F", "E", "D", "C", "B", "A", "S", "SS", "SSS")
        trial = RankTrialService(list_trials(), ranks).trial_for(profile.player.earned_rank or "F")
        if trial is None or trial.closed:
            return None
        cooldown = CooldownRepository(session).get_by_player_and_action(profile.player.id, "rank_trial")
        if cooldown is not None and cooldown.next_available_at.replace(
                tzinfo=cooldown.next_available_at.tzinfo or UTC) > datetime.now(UTC):
            return None
        worn = EquipmentRepository(session).list_by_player_id(profile.player.id)
        power = resolve_player_power(session, profile.player.id, resolve_player_stats(session, profile, worn))
        return trial.rank if power >= trial.required_power else None
    except Exception:  # noqa: BLE001 — une ligne d'aide ne casse jamais le profil
        return None


def next_step(session, player_id: int) -> str | None:
    profile = PlayerRepository(session).get_profile_by_player_id(player_id)
    if profile is None:
        return None
    progression = profile.progression
    if progression.stat_points > 0:
        n = progression.stat_points
        return f"👉 **Prochaine étape** : tu as {n} point{'s' if n > 1 else ''} de stats à placer — `/stats`."
    special = getattr(progression, "special_available", 0)
    if special > 0:
        return (f"👉 **Prochaine étape** : tu as {special} point{'s' if special > 1 else ''} "
                f"spécia{'ux' if special > 1 else 'l'} à placer — `/stats`.")
    if progression.skill_points > 0:
        n = progression.skill_points
        return f"👉 **Prochaine étape** : tu as {n} point{'s' if n > 1 else ''} d'arbre à investir — `/arbre`."
    trial = _trial_ready(session, profile)
    if trial is not None:
        return (f"👉 **Prochaine étape** : tu as la puissance pour l'épreuve du **rang {trial}** — "
                "`/epreuve`. Elle ouvre une nouvelle zone.")
    if _gear_to_wear(GearRepository(session).list_owned(player_id)):
        return "👉 **Prochaine étape** : tu as une pièce que tu ne portes pas — `/equiper`."
    daily = CooldownRepository(session).get_by_player_and_action(player_id, "daily")
    due = daily is None or (daily.next_available_at.replace(tzinfo=daily.next_available_at.tzinfo or UTC)
                            <= datetime.now(UTC))
    if due:
        return "👉 **Prochaine étape** : ta solde du jour t'attend — `/daily`."
    try:
        from app.application.use_cases import cards

        if cards.collection(session, player_id).free_booster:
            from app.infrastructure.config.settings import settings

            return ("👉 **Prochaine étape** : un booster de cartes offert t'attend — `/booster`, "
                    f"dans {settings.cards_channel}.")
    except Exception:  # noqa: BLE001 — une ligne d'aide ne casse jamais le profil
        pass
    return None


def next_step_for(discord_id: int) -> str | None:
    """Depuis le bot (sa propre session ; jamais d'exception)."""
    try:
        with get_db_session() as session:
            profile = PlayerRepository(session).get_by_discord_id(discord_id)
            return next_step(session, profile.player.id) if profile else None
    except Exception:  # noqa: BLE001
        return None
