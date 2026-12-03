"""Nouvelles de la saison (03/12/2026, demandes de l'auteur) :

  • chaque palier de 10 niveaux est annoncé dans le général, avec le POINT
    SPÉCIAL qu'il donne (`special_points`) — quelle que soit la façon de
    monter : combat, quête, tour, `/daily`. Avant, seul un combat de zone
    annonçait le palier (`EncounterCog._announce_milestones`, retiré) ;
  • à la sortie de la mise à jour, UNE note dans le général (points spéciaux
    déjà gagnés compris), au lieu d'une annonce par joueur et par palier ;
  • semaine de lancement : recharge quotidienne d'un Jeton d'arbre et d'un
    Parchemin d'oubli (`launch_week`).

Ce qui a été annoncé est retenu dans `seasonal_announcements` (clés
`special:<saison>:<joueur>:<palier>`) : un redémarrage ne reposte rien.
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands, tasks
from sqlalchemy import func, select

from app.application.use_cases import launch_week
from app.domain.services import special_points as sp
from app.infrastructure.config.settings import settings
from app.infrastructure.db.models.monitoring_model import GameEventModel
from app.infrastructure.db.models.player_model import PlayerModel
from app.infrastructure.db.models.progression_model import PlayerProgressionModel
from app.infrastructure.db.repositories.seasonal_repository import SeasonalRepository
from app.infrastructure.db.session import get_db_session

_logger = logging.getLogger("sakura.season_news")

#: La note de mise à jour du 03/12/2026 (postée une fois).
PATCH_KEY = "patch:2026-12-03"
#: Recharge de la semaine de lancement : `respec_refill:<jour>`.
REFILL_PREFIX = "respec_refill"
COLOR = discord.Color.from_rgb(214, 150, 255)


def _season_tag(session) -> int:
    """Identifiant de la saison en cours (le repère posé par son lancement) :
    un palier annoncé en saison 1 le sera de nouveau en saison 2."""
    return session.execute(select(func.max(GameEventModel.id)).where(GameEventModel.kind == "season")).scalar() or 0


def _special_key(season: int, player_id: int, palier: int) -> str:
    return f"special:{season}:{player_id}:{palier}"


def pending_milestones() -> tuple[list[tuple[int, str, int]], bool]:
    """(paliers pas encore annoncés : (joueur, nom, niveau du palier), note de
    mise à jour déjà postée ?)."""
    with get_db_session() as session:
        season = _season_tag(session)
        done = SeasonalRepository(session).announced()
        rows = session.execute(
            select(PlayerModel.id, PlayerModel.display_name, PlayerProgressionModel.level)
            .join(PlayerProgressionModel, PlayerProgressionModel.player_id == PlayerModel.id)
            .where(PlayerProgressionModel.level >= sp.EVERY)
        ).all()
    pending = [(pid, name, n * sp.EVERY)
               for pid, name, level in rows
               for n in range(1, sp.earned(level) + 1)
               if _special_key(season, pid, n * sp.EVERY) not in done]
    return pending, PATCH_KEY in done


def mark_milestones(items: list[tuple[int, str, int]], extra: tuple[str, ...] = ()) -> None:
    with get_db_session() as session:
        season = _season_tag(session)
        repo = SeasonalRepository(session)
        for pid, _, palier in items:
            repo.mark_announced(_special_key(season, pid, palier))
        for key in extra:
            repo.mark_announced(key)
        session.commit()                   # la session ne valide pas seule


def build_patch_embed(holders: list[tuple[str, int]]) -> discord.Embed:
    """La note de mise à jour : d'abord les points spéciaux (et qui en a déjà),
    puis le reste en bref."""
    stats = "\n".join(f"{s.emoji} {sp.describe(s)}" for s in sp.SPECIAL_STATS)
    lines = [
        "🌟 **Nouveau : les points spéciaux.** Tous les **10 niveaux**, tu gagnes un point à placer "
        "dans `/stats`, au choix :",
        stats,
    ]
    if holders:
        people = ", ".join(f"**{discord.utils.escape_markdown(name)}** ({count})" for name, count in holders)
        lines.append(f"\nDéjà gagnés, à placer tout de suite : {people}.")
    lines += [
        "",
        "🌳 **Arbre** : chaque case de stat se monte maintenant point par point (3 paliers d'1 point) "
        "et vaut 50 % de plus au total. Les cases déjà prises sont complètes, rien n'est perdu.",
        "📜 **Jusqu'à mardi 8 décembre** : chaque jour à minuit, tu reçois un **Jeton de réinitialisation "
        "d'arbre** et un **Parchemin d'oubli** si tu n'en as plus. Essaie, change d'avis, trouve ta voie.",
        "🔮 **Voyante** : un talent lu s'éveille, **+25 % d'essences** dans son élément.",
        "🎄 **Avent** : une case oubliée n'est plus perdue, elle s'ouvre avec celle du jour.",
        "⚔️ **Épreuve de rang** : 10 minutes d'attente après un échec, au lieu de 6 h.",
        "🛡️ **Contrecoup** : il ne dépasse plus l'attaque du coup reçu (les tanks frappaient plus fort "
        "que les DPS sur les monstres faibles).",
    ]
    embed = discord.Embed(title="🌸 Mise à jour du Grand Cerisier", description="\n".join(lines), color=COLOR)
    return embed


def build_milestone_message(name: str, palier: int) -> str:
    return (f"🌸 **{discord.utils.escape_markdown(name)}** atteint le **niveau {palier}** et gagne un "
            "🌟 **point spécial** ! À placer dans `/stats`.")


def _refill_due() -> str | None:
    day = launch_week.refill_day()
    if day is None:
        return None
    key = f"{REFILL_PREFIX}:{day.isoformat()}"
    with get_db_session() as session:
        if key in SeasonalRepository(session).announced():
            return None
    return key


def _refill(key: str) -> int:
    with get_db_session() as session:
        given = launch_week.refill(session)
        SeasonalRepository(session).mark_announced(key)
        session.commit()
    return given


class SeasonNewsCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.tick.start()

    def cog_unload(self) -> None:
        self.tick.cancel()

    async def announce_milestones(self) -> None:
        channel = self.bot.get_channel(settings.rank_announce_channel_id) if settings.rank_announce_channel_id else None
        if channel is None:
            return
        pending, patched = await asyncio.to_thread(pending_milestones)
        if not patched:
            # Première fois : UNE note pour tout le monde, pas une rafale de paliers.
            counts: dict[str, int] = {}
            for _, name, _ in pending:
                counts[name] = counts.get(name, 0) + 1
            holders = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            await channel.send(embed=build_patch_embed(holders), allowed_mentions=discord.AllowedMentions.none())
            await asyncio.to_thread(mark_milestones, pending, (PATCH_KEY,))
            return
        for pid, name, palier in pending:
            try:
                await channel.send(build_milestone_message(name, palier),
                                   allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                _logger.warning("annonce de palier impossible", exc_info=True)
                return
            await asyncio.to_thread(mark_milestones, [(pid, name, palier)])

    @tasks.loop(minutes=1)
    async def tick(self) -> None:
        try:
            key = await asyncio.to_thread(_refill_due)
            if key is not None:
                given = await asyncio.to_thread(_refill, key)
                _logger.info("semaine de lancement : %s objet(s) de remise à zéro rechargé(s)", given)
        except Exception:  # noqa: BLE001 — la boucle ne s'arrête jamais
            _logger.exception("recharge de la semaine de lancement échouée")
        try:
            await self.announce_milestones()
        except Exception:  # noqa: BLE001
            _logger.exception("annonces des paliers échouées")

    @tick.before_loop
    async def _wait_ready(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SeasonNewsCog(bot))
