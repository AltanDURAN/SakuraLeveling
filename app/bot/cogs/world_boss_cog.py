"""Cog du système de world boss.

Système final V1 :
    • /boss_admin spawn <boss_code> [admin] force un spawn d'un boss défini
                                            dans boss_definitions.json
    • le catalogue des boss est dans `/bestiaire boss` (bestiaire_cog), à
      découvrir comme les monstres
    • View attachée au message du boss : Rejoindre / Quitter / Lancer combat
    • Le boss reste actif jusqu'à mort (HP persistés en DB entre combats)
    • Cooldown 1 combat / joueur / jour, reset à minuit (heure de Paris)
    • Modifiers du boss (immunity, enrage, crit_immunity) appliqués en combat
    • Auto-spawn loop : check toutes les heures. Si pas de boss actif et
      cooldown respawn 7j passé, tirage aléatoire pondéré (5%/heure) →
      spawn dans le canal boss

Reste à venir (besoin liste user) :
    • Bosses définitifs avec stats équilibrées
    • Particularités custom (modifiers étendus : phases, summons, etc.)
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
import discord
import sqlalchemy as sa
from discord import app_commands
from discord.ext import commands, tasks

# Combat quotidien : inscription de minuit à la fermeture, lancement auto à
# l'heure de l'assaut (Paris) — réglables depuis l'admin (Monde › Rythme).

from app.application.use_cases.world_boss import (
    CompleteWorldBossUseCase,
    LaunchPartyFightWorldBossUseCase,
    SpawnRandomWorldBossUseCase,
    SpawnWorldBossUseCase,
)
from app.bot.checks.admin_check import admin_only
from app.bot.embeds.world_boss_embeds import (
    build_boss_escaped_embed,
    build_boss_defeated_embed,
)
from app.domain.services import boss_selection_service
from app.domain.services.boss_modifier_service import BossModifierService
from app.domain.services.reward_distribution_service import contribution_scores
from app.domain.services.cooldown_service import CooldownService
from app.domain.services.stats_service import StatsService
from app.domain.services.world_boss_scaling_service import WorldBossScalingService
from app.domain.services.monitoring import kinds
from app.infrastructure.config.settings import settings
from app.infrastructure.db.models.monitoring_model import GameEventModel
from app.infrastructure.db.models.progression_model import PlayerProgressionModel
from app.infrastructure.db.repositories.cooldown_repository import CooldownRepository
from app.infrastructure.db.repositories.equipment_repository import EquipmentRepository
from app.infrastructure.db.repositories.inventory_repository import InventoryRepository
from app.infrastructure.db.repositories.item_repository import ItemRepository
from app.infrastructure.db.repositories.player_repository import PlayerRepository
from app.infrastructure.db.repositories.player_skill_allocation_repository import (
    PlayerSkillAllocationRepository,
)
from app.infrastructure.db.repositories.world_boss_repository import WorldBossRepository
from app.infrastructure.db.session import get_db_session
from app.infrastructure.pacing.pacing_loader import get_pacing
from app.domain.services import pacing_service
from app.infrastructure.world_boss.boss_definition_loader import (
    get_definition as get_boss_definition,
    list_definitions,
)
from app.shared.enums import ALL_ELEMENTS, ELEMENT_EMOJIS, ELEMENT_LABELS
from app.shared.formatters import format_int
from discord.utils import escape_markdown
from app.bot.views.world_boss_view import (  # noqa: F401 — sortis le 28/11/2026
    WorldBossView,
    _PARIS,
)


def _get_boss_channel(bot: commands.Bot):
    channel_id = settings.boss_channel_id or settings.encounter_channel_id
    return bot.get_channel(channel_id)


_logger = logging.getLogger("sakura.world_boss")


#: Un joueur est actif s'il a combattu dans ces derniers jours.
ACTIVE_DAYS = 14


def _active_levels(session) -> list[int]:
    """Niveaux des joueurs actifs : ils décident du boss de la semaine (cf.
    boss_selection_service). Le journal fait foi : un joueur qui ne combat plus
    ne doit pas retenir le serveur."""
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=ACTIVE_DAYS)
    rows = session.execute(
        sa.select(PlayerProgressionModel.level).where(PlayerProgressionModel.player_id.in_(
            sa.select(GameEventModel.player_id).where(
                GameEventModel.kind == kinds.COMBAT, GameEventModel.at >= since))))
    return [row[0] for row in rows]


class WorldBossCog(commands.Cog):
    """Cog admin + interactions joueur pour le world boss.

    Ajoute un loop horaire `auto_spawn_loop` qui peut faire apparaître un
    boss aléatoire si :
        • Aucun boss actif
        • Dernière défaite > 7 jours OU jamais spawné
        • Tirage 5% / heure (en moyenne ~1 spawn/jour après la fenêtre)
    """

    boss = app_commands.Group(name="boss", description="Le world boss : ta contribution et l'historique des raids")
    # À part : Discord masque un groupe entier, pas une sous-commande.
    boss_admin = app_commands.Group(name="boss_admin", description="World boss (admin)",
                                    default_permissions=discord.Permissions(administrator=True))

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        # Jour (Paris) du dernier assaut quotidien lancé par la boucle.
        self._last_fight_day = None
        # Annonces du raid déjà faites : (jour de Paris, annonce).
        self._announced: set = set()
        # Enregistre la view persistante : Discord pourra reconnecter les
        # clics (custom_id stables) même si le bot a redémarré.
        self.bot.add_view(WorldBossView(self))
        self.auto_spawn_loop.start()
        self.daily_fight_loop.start()
        self.raid_announce_loop.start()

    def cog_unload(self) -> None:
        self.auto_spawn_loop.cancel()
        self.daily_fight_loop.cancel()
        self.raid_announce_loop.cancel()

    async def _resolve_active_boss_id(self) -> int | None:
        """Id du boss actuellement actif, ou None. (Le même helper existe sur
        WorldBossView ; ici pour la boucle quotidienne du cog.)"""
        with get_db_session() as session:
            boss = WorldBossRepository(session).get_active()
        return boss.id if boss else None

    @tasks.loop(minutes=1)
    async def daily_fight_loop(self) -> None:
        """Combat quotidien automatique à l'heure de l'assaut (Paris, réglable
        depuis l'admin) : tous les inscrits du jour combattent le boss actif,
        puis la liste est vidée (le use case désinscrit chaque combattant).
        Sans inscrit, on ne fait rien. Vérifié chaque minute : un changement
        d'heure dans l'admin vaut dès le jour même ; un assaut manqué de peu
        (bot redémarré) est rattrapé."""
        await self._run_daily_fight()

    async def _run_daily_fight(self) -> None:
        """L'assaut du jour, une seule fois : lancé par le décompte pile à
        l'heure, ou par la boucle de la minute (filet, rattrapage)."""
        now = datetime.now(_PARIS)
        if not pacing_service.fight_due(get_pacing().raid, now, self._last_fight_day):
            return
        self._last_fight_day = now.date()   # posé AVANT tout await : pas de doublon
        try:
            boss_id = await self._resolve_active_boss_id()
            if boss_id is None:
                return
            with get_db_session() as session:
                joined = WorldBossRepository(session).count_joined(boss_id)
            if joined > 0:
                logging.getLogger(__name__).info(
                    "Combat quotidien world boss : %s inscrit(s)", joined
                )
                await self.launch_party_fight(boss_id)
            # Dernier jour de la semaine : un boss encore debout s'en va.
            if pacing_service.raid_ends_today(get_pacing().raid, now):
                boss_id = await self._resolve_active_boss_id()
                if boss_id is not None:
                    await self.boss_departs(boss_id)
        except Exception:
            logging.getLogger(__name__).exception("daily_fight_loop failed")

    @daily_fight_loop.before_loop
    async def _before_daily_fight(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Annonces du raid (07/12/2026, décision de l'auteur) : fermeture des
    # inscriptions, teaser 5 min avant, décompte 30 s avant (il lance
    # l'assaut à 0), réouverture à minuit — rôle Sakura Leveling mentionné.
    # ------------------------------------------------------------------

    @tasks.loop(seconds=5)
    async def raid_announce_loop(self) -> None:
        now = datetime.now(_PARIS)
        key = pacing_service.raid_announcement_due(get_pacing().raid, now, self._announced)
        if key is None:
            return
        self._announced.add((now.date(), key))
        try:
            await self._announce(key)
        except Exception:
            logging.getLogger(__name__).exception("annonce du raid « %s » échouée", key)

    @raid_announce_loop.before_loop
    async def _before_raid_announce(self) -> None:
        await self.bot.wait_until_ready()

    def _raid_snapshot(self):
        """(boss actif, noms des inscrits) ou (None, [])."""
        with get_db_session() as session:
            repo = WorldBossRepository(session)
            boss = repo.get_active()
            if boss is None or not boss.is_alive:
                return None, []
            players = PlayerRepository(session)
            names = []
            for part in repo.list_joined_participants(boss.id):
                profile = players.get_profile_by_player_id(part.player_id)
                if profile is not None:
                    names.append(profile.player.display_name)
            return boss, names

    async def _announce(self, key: str) -> None:
        from app.bot.embeds import raid_announcements as ra
        from app.infrastructure.config.settings import settings

        boss, names = self._raid_snapshot()
        channel = _get_boss_channel(self.bot)
        if boss is None or channel is None:
            return
        raid = get_pacing().raid
        role_id = settings.default_member_role_id
        role = f"<@&{role_id}>" if role_id else ""
        ping = discord.AllowedMentions(everyone=False, users=False,
                                       roles=[discord.Object(role_id)] if role_id else False)
        fight = pacing_service.fight_label(raid)
        if key == "reopen":
            await self._repost_banner(boss, ra.reopen_text(role, boss.name, boss.current_hp, boss.max_hp,
                                                           pacing_service.close_label(raid), fight), ping)
        elif key == "close":
            await channel.send(ra.close_text(role, boss.name, fight, names), allowed_mentions=ping)
        elif names and key == "teaser":
            await channel.send(ra.teaser_text(role, boss.name, fight, names, boss.current_hp),
                               allowed_mentions=ping)
            await self._teaser_in_general(ra.general_teaser_text(boss.name, channel.id, len(names)))
        elif names and key == "countdown":
            asyncio.create_task(self._countdown(channel, role, ping))

    async def _teaser_in_general(self, text: str) -> None:
        """Rappel court dans le salon général (08/12/2026, décision de
        l'auteur) : aller chercher ceux qui ne suivent pas le salon du boss.
        Sans mention (le rôle est déjà mentionné dans le salon du boss)."""
        from app.bot import access

        general = self.bot.get_channel(access.general_channel_id() or 0)
        if general is None:
            return
        try:
            await general.send(text, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logging.getLogger(__name__).warning("rappel du raid dans le général non posté", exc_info=True)

    async def _countdown(self, channel, role: str, ping) -> None:
        """Décompte de 30 s (un message modifié), puis l'assaut, pile à l'heure."""
        from app.bot.embeds import raid_announcements as ra

        raid = get_pacing().raid
        now = datetime.now(_PARIS)
        start = datetime.combine(now.date(), pacing_service.fight_time(raid), tzinfo=_PARIS)
        message = None
        try:
            message = await channel.send(ra.countdown_text(role, 30), allowed_mentions=ping)
        except discord.HTTPException:
            logging.getLogger(__name__).warning("décompte du raid non posté", exc_info=True)
        quiet = discord.AllowedMentions.none()
        for left in ra.COUNTDOWN_STEPS:
            wait = (start - timedelta(seconds=left) - datetime.now(_PARIS)).total_seconds()
            if wait > 0:
                await asyncio.sleep(wait)
            if message is not None:
                try:
                    await message.edit(content=ra.countdown_text(role, left), allowed_mentions=quiet)
                except discord.HTTPException:
                    pass
        await self._run_daily_fight()

    @tasks.loop(hours=1)
    async def auto_spawn_loop(self) -> None:
        try:
            raid = get_pacing().raid
            # Filet de sécurité : le bot était éteint au dernier assaut, le
            # boss de la semaine passée est encore là.
            with get_db_session() as session:
                active = WorldBossRepository(session).get_active()
            if active is not None and datetime.now(UTC) >= pacing_service.raid_deadline(
                    raid, active.spawned_at.replace(tzinfo=UTC)):
                await self.boss_departs(active.id)
            with get_db_session() as session:
                use_case = SpawnRandomWorldBossUseCase(
                    world_boss_repository=WorldBossRepository(session),
                    levels=_active_levels(session),
                    spawn_weekday=raid.spawn_weekday,
                    spawn_hour=raid.spawn_hour,
                    timezone=_PARIS,
                )
                decision = use_case.execute()
            if decision.spawned and decision.boss is not None:
                await self._post_boss_message(decision.boss)
        except Exception:
            # Un échec ne doit jamais planter le bot, mais il doit se voir.
            logging.getLogger(__name__).exception("auto_spawn_loop failed")

    @auto_spawn_loop.before_loop
    async def _before_auto_spawn(self) -> None:
        await self.bot.wait_until_ready()

    @boss_admin.command(
        name="spawn",
        description="[Admin] Spawn manuel d'un world boss défini",
    )
    @app_commands.describe(boss_code="Code du boss (autocomplete)",
                           element="Son élément (sinon tiré au hasard, comme chaque semaine)")
    @app_commands.choices(element=[
        app_commands.Choice(name=f"{ELEMENT_EMOJIS.get(e.value, '')} {ELEMENT_LABELS.get(e.value, e.value)}".strip(),
                            value=e.value)
        for e in ALL_ELEMENTS
    ])
    @admin_only
    async def boss_spawn(
        self,
        interaction: discord.Interaction,
        boss_code: str,
        element: app_commands.Choice[str] | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        with get_db_session() as session:
            use_case = SpawnWorldBossUseCase(
                world_boss_repository=WorldBossRepository(session),
            )
            result = use_case.execute(boss_code=boss_code, element=element.value if element else None)

        if not result.success or result.boss is None:
            await interaction.followup.send(result.message, ephemeral=True)
            return

        message = await self._post_boss_message(result.boss)
        if message is None:
            await interaction.followup.send(
                "❌ Channel boss introuvable (vérifier `BOSS_CHANNEL_ID`).",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"{result.message}\n📍 Posté dans le canal boss.", ephemeral=True
        )

    @boss_spawn.autocomplete("boss_code")
    async def boss_code_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        current_lower = current.lower()
        defs = list_definitions()
        out: list[app_commands.Choice[str]] = []
        for d in defs:
            if (
                current_lower in d.code.lower()
                or current_lower in d.name.lower()
                or current_lower in d.tier.lower()
            ):
                out.append(
                    app_commands.Choice(
                        name=f"[{d.tier}] {d.name} ({d.code})",
                        value=d.code,
                    )
                )
            if len(out) >= 25:
                break
        return out

    @boss_admin.command(
        name="stop",
        description="[Admin] Arrête le world boss en cours (pas de récompenses distribuées)",
    )
    @admin_only
    async def boss_stop(self, interaction: discord.Interaction) -> None:
        """Stoppe le boss actif : marque defeated, supprime le message
        Discord, sans distribuer de récompenses. Pour cleanup / debug."""
        await interaction.response.defer(ephemeral=True)
        with get_db_session() as session:
            repo = WorldBossRepository(session)
            boss = repo.get_active()
            if boss is None or not boss.is_alive:
                await interaction.followup.send(
                    "ℹ️ Aucun world boss actif à arrêter.", ephemeral=True,
                )
                return
            repo.mark_defeated(boss.id, killed=False)    # arrêté, pas abattu
            boss_name = boss.name
            message_id = boss.channel_message_id

        # Supprime le message Discord du boss (s'il existe encore)
        if message_id is not None:
            channel = _get_boss_channel(self.bot)
            if channel is not None:
                try:
                    msg = await channel.fetch_message(message_id)
                    await msg.delete()
                except (discord.NotFound, discord.Forbidden):
                    pass

        await interaction.followup.send(
            f"🛑 World boss **{boss_name}** arrêté (aucune récompense distribuée).",
            ephemeral=True,
        )

    @boss.command(
        name="moi",
        description="Ta contribution au raid : rang, dégâts, palier, progrès",
    )
    async def boss_me(self, interaction: discord.Interaction) -> None:
        """Vue JOUEUR : où j'en suis dans le raid de la semaine, et est-ce que
        je progresse par rapport à la semaine dernière."""
        await interaction.response.defer(ephemeral=True)
        from app.domain.services.contribution_tier_service import (
            next_tier, share_to_next, tier_for_share,
        )

        with get_db_session() as session:
            repo = WorldBossRepository(session)
            profile = PlayerRepository(session).get_by_discord_id(interaction.user.id)
            if profile is None:
                await interaction.followup.send(
                    "Crée d'abord ton profil avec `/profil`.", ephemeral=True)
                return
            pid = profile.player.id
            boss = repo.get_active()
            history = repo.list_history(limit=6)

            if boss is None:
                raid = get_pacing().raid
                first = min(d.level for d in list_definitions())
                await interaction.followup.send(
                    f"😴 Aucun raid en cours. Le prochain colosse se dresse "
                    f"**{pacing_service.WEEKDAYS[raid.spawn_weekday]}**, si au moins quatre "
                    f"aventuriers actifs ont atteint le niveau {first - boss_selection_service.MARGIN}. "
                    "`/boss historique` pour revoir les précédents.",
                    ephemeral=True)
                return

            metrics = repo.list_participations_with_metrics(boss.id)
            mine = next((m for m in metrics if m.player_id == pid), None)

            # Part de contribution : même formule que la distribution des
            # récompenses (dégâts, coups encaissés, soins).
            scores = contribution_scores(metrics)
            total = sum(scores.values()) or 1.0
            ranking = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)

            # Dégâts du raid PRÉCÉDENT, pour mesurer le progrès d'une semaine
            # à l'autre (c'est la question que se pose le joueur : est-ce que
            # je tape plus fort qu'avant ?).
            previous_damage = 0
            previous_week = ""
            for row in history:
                if row["id"] == boss.id:
                    continue
                prev_part = repo.get_participation(row["id"], pid)
                if prev_part is not None and prev_part.fights_count > 0:
                    previous_damage = prev_part.damage_dealt
                    previous_week = f"semaine {row['week']}"
                break

        if mine is None or mine.fights_count == 0:
            await interaction.followup.send(
                f"⚔️ **{boss.name}** t'attend : tu n'as pas encore frappé "
                "cette semaine.\nRejoins le raid : chaque jour à "
                f"**{pacing_service.fight_label(get_pacing().raid)}**, l'équipe lance l'assaut.",
                ephemeral=True)
            return

        share = scores[pid] / total
        rank = next(i for i, (p, _) in enumerate(ranking, 1) if p == pid)
        tier = tier_for_share(share)
        nxt = next_tier(share)

        embed = discord.Embed(
            title=f"⚔️ Ton raid — {boss.name}",
            description=f"Semaine en cours · **{len(metrics)}** combattants engagés",
            color=discord.Color.dark_red(),
        )
        embed.add_field(
            name="🏅 Ton rang",
            value=f"**#{rank}** sur {len(ranking)}\n{tier.format()}",
            inline=True,
        )
        embed.add_field(
            name="📊 Ta part",
            value=f"**{share * 100:.1f} %** de l'effort du raid",
            inline=True,
        )
        embed.add_field(
            name="⚔️ Tes assauts",
            value=f"**{mine.fights_count}** cette semaine",
            inline=True,
        )
        embed.add_field(
            name="💥 Dégâts infligés", value=f"**{format_int(mine.damage_dealt)}**",
            inline=True,
        )
        embed.add_field(
            name="🛡️ Dégâts encaissés", value=f"**{format_int(mine.damage_tanked)}**",
            inline=True,
        )
        embed.add_field(
            name="💚 Soins prodigués", value=f"**{format_int(mine.hp_healed)}**",
            inline=True,
        )
        if nxt is not None:
            manque = share_to_next(share) * 100
            embed.add_field(
                name="🎯 Palier suivant",
                value=(f"{nxt.icon} **{nxt.label}** : il te manque "
                       f"**{manque:.1f} %** de contribution "
                       f"(×{nxt.gold_multiplier} sur l'or final)"),
                inline=False,
            )
        else:
            embed.add_field(
                name="🎯 Palier",
                value="Tu es au **sommet** : palier maximal atteint. 💎",
                inline=False,
            )
        if previous_damage > 0:
            delta = mine.damage_dealt - previous_damage
            pct = delta / previous_damage * 100
            arrow = "📈" if delta > 0 else ("📉" if delta < 0 else "➡️")
            embed.add_field(
                name=f"{arrow} Progrès vs {previous_week or 'la semaine passée'}",
                value=(f"**{format_int(previous_damage)}** → "
                       f"**{format_int(mine.damage_dealt)}** "
                       f"({'+' if delta >= 0 else ''}{pct:.0f} %)"),
                inline=False,
            )
        embed.set_footer(text="Les récompenses sont versées à la mort du boss.")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @boss.command(
        name="historique",
        description="Les raids des semaines passées : progrès, MVP, dégâts",
    )
    async def boss_history(self, interaction: discord.Interaction) -> None:
        """Progression de semaine en semaine : c'est ici qu'on voit si la
        communauté frappe plus fort qu'avant."""
        await interaction.response.defer()
        with get_db_session() as session:
            repo = WorldBossRepository(session)
            history = repo.list_history(limit=8)
            player_repo = PlayerRepository(session)
            names: dict[int, str] = {}
            for row in history:
                pid = row["mvp_player_id"]
                if pid and pid not in names:
                    profile = player_repo.get_profile_by_player_id(pid)
                    names[pid] = profile.player.display_name if profile else f"#{pid}"

        if not history:
            await interaction.followup.send(
                "📜 Aucun raid dans les annales — le premier boss de la semaine "
                "vous attend."
            )
            return

        embed = discord.Embed(
            title="📜 Annales des raids",
            description=(
                "Les dernières semaines de guerre : les dégâts cumulés et le "
                "nombre de combattants mesurent les progrès du serveur."
            ),
            color=discord.Color.dark_gold(),
        )

        best_damage = max((r["total_damage"] for r in history), default=0)
        for row in history:
            issue = "🏆 terrassé" if row["killed"] else (
                "⏳ en cours" if row["defeated_at"] is None else "💨 survivant"
            )
            mvp = names.get(row["mvp_player_id"], "—")
            pct = (
                100 * (row["max_hp"] - max(0, row["current_hp"])) / row["max_hp"]
                if row["max_hp"] else 0
            )
            record = " 🔥 **record**" if (
                row["total_damage"] == best_damage and best_damage > 0
            ) else ""
            embed.add_field(
                name=f"Semaine {row['week']} — {row['name']} · {issue}{record}",
                value=(
                    f"💥 **{format_int(row['total_damage'])}** dégâts "
                    f"({pct:.0f} % de ses PV)\n"
                    f"👥 {row['warriors']} combattants · ⚔️ {row['assaults']} assauts\n"
                    f"🥇 MVP : **{escape_markdown(mvp)}** "
                    f"({format_int(row['mvp_damage'])})"
                ),
                inline=False,
            )
        await interaction.followup.send(embed=embed)

    # ---------- API publique pour le pont admin web ----------

    async def admin_launch_fight(self) -> tuple[bool, str]:
        """Assaut lancé depuis l'admin (file `admin_commands`, action
        `boss_fight`) : les inscrits du boss actif combattent tout de suite."""
        boss_id = await self._resolve_active_boss_id()
        if boss_id is None:
            return False, "Aucun world boss actif."
        with get_db_session() as session:
            joined = WorldBossRepository(session).count_joined(boss_id)
        if joined == 0:
            return False, "Aucun inscrit : pas d'assaut."
        await self.launch_party_fight(boss_id)
        return True, f"Assaut lancé ({joined} inscrit(s))."

    async def admin_spawn_boss(self, boss_code: str, element: str | None = None) -> tuple[bool, str]:
        """Spawn d'un boss demandé depuis l'admin WEB (via AdminBridgeCog).
        Même chemin que `/boss spawn`, sans interaction Discord ; sans
        `element`, il est tiré au hasard."""
        if not boss_code:
            return False, "Code de boss manquant."
        with get_db_session() as session:
            result = SpawnWorldBossUseCase(
                world_boss_repository=WorldBossRepository(session),
            ).execute(boss_code=boss_code, element=element or None)
        if not result.success or result.boss is None:
            return False, result.message
        message = await self._post_boss_message(result.boss)
        if message is None:
            return False, "Channel boss introuvable (vérifier BOSS_CHANNEL_ID)."
        return True, f"{result.message} — posté dans le canal boss."

    async def admin_stop_boss(self) -> tuple[bool, str]:
        """Arrêt du boss actif depuis l'admin WEB : marque defeated et supprime
        le message, sans distribuer de récompenses (comme `/boss stop`)."""
        with get_db_session() as session:
            repo = WorldBossRepository(session)
            boss = repo.get_active()
            if boss is None or not boss.is_alive:
                return False, "Aucun world boss actif à arrêter."
            repo.mark_defeated(boss.id, killed=False)    # arrêté, pas abattu
            boss_name, message_id = boss.name, boss.channel_message_id
        if message_id is not None:
            channel = _get_boss_channel(self.bot)
            if channel is not None:
                try:
                    msg = await channel.fetch_message(message_id)
                    await msg.delete()
                except (discord.NotFound, discord.Forbidden):
                    pass
        return True, f"World boss {boss_name} arrêté (aucune récompense distribuée)."

    # ---------- helpers ----------

    async def _post_boss_message(self, boss) -> discord.Message | None:
        """Annonce du raid en DEUX messages, pour éviter la surcharge :

        1. un message de RASSEMBLEMENT : ping, lore court et règles du raid
           (comment ça marche, quand on frappe, ce qu'on gagne) ;
        2. le message-IMAGE : la bannière porte tout l'état du raid (PV, phase,
           stats du boss, élément et faiblesses, classement, semaine). C'est ce
           second message qui porte les boutons et qui est rafraîchi — il n'a
           donc AUCUN embed, pour ne rien dupliquer de l'image.
        """
        channel = _get_boss_channel(self.bot)
        if channel is None:
            return None

        # ---------- 1. message de rassemblement ----------
        rules = discord.Embed(
            title=f"⚔️ Le raid de la semaine commence — {boss.name}",
            description=(
                "Un colosse se dresse. Il restera là **toute la semaine** : "
                "chaque PV que vous lui arrachez est **définitif**, il ne "
                "régénère jamais. Après le dernier assaut, s'il tient encore debout, il repart."
            ),
            color=discord.Color.dark_red(),
        )
        rules.add_field(
            name="🤝 Comment participer",
            value=(
                f"**Rejoindre** pour t'inscrire, avant **{pacing_service.close_label(get_pacing().raid)}**. "
                f"Chaque jour à **{pacing_service.fight_label(get_pacing().raid)}**, tous les inscrits "
                "lancent l'assaut ensemble."
            ),
            inline=False,
        )
        rules.add_field(
            name="⏳ Rythme",
            value=(
                "**1 assaut par jour et par joueur.** Plus vous êtes nombreux, "
                "plus l'équipe est forte : **+5 % de stats par combattant "
                "supplémentaire** (jusqu'à +50 %)."
            ),
            inline=False,
        )
        rules.add_field(
            name="🎁 Récompenses",
            value=(
                "À sa mort, tout le monde est payé **selon sa contribution** "
                "(dégâts infligés, dégâts encaissés, soins prodigués). "
                "Le podium et les meilleurs rôles reçoivent bien plus. "
                "S'il repart vivant, chacun touche sa part selon les PV retirés, sans butin ni titre.\n"
                "`/boss moi` pour ta contribution · `/boss historique` pour les "
                "semaines passées."
            ),
            inline=False,
        )
        try:
            await channel.send(content="@here", embed=rules)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("message de rassemblement échoué")

        # ---------- 2. message-image (porte les boutons + rafraîchi) ----------
        return await self._send_banner(channel, boss)

    async def _send_banner(self, channel, boss, content: str | None = None,
                           allowed_mentions=None) -> discord.Message | None:
        """Poste la bannière du raid AVEC ses boutons et en fait LE message du
        boss (celui que l'on rafraîchit). Au spawn, puis chaque nuit à minuit
        (08/12/2026, décision de l'auteur) : reposté en bas du salon avec
        l'annonce de réouverture, on rejoint sans remonter le fil."""
        view = WorldBossView(self)
        attachment = None
        try:
            from app.bot.rendering.world_boss_banner import compose_raid_banner
            from app.bot.runtime.raid_banner_builder import build_raid_banner_data
            from app.shared.paths import GENERATED_ENCOUNTERS_DIR
            with get_db_session() as session:
                banner_data = build_raid_banner_data(session, boss)
            out = GENERATED_ENCOUNTERS_DIR / f"world_boss_{boss.id}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(compose_raid_banner, str(out), banner_data)
            attachment = discord.File(str(out), filename=out.name)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("raid banner failed")

        send_kwargs: dict = {"view": view}
        if allowed_mentions is not None:
            send_kwargs["allowed_mentions"] = allowed_mentions
        if attachment is not None:
            send_kwargs["file"] = attachment
            if content:
                send_kwargs["content"] = content
        else:
            send_kwargs["content"] = (content + "\n\n" if content else "") + f"**{boss.name}** — bannière indisponible."
        message = await channel.send(**send_kwargs)
        with get_db_session() as session:
            WorldBossRepository(session).set_message_id(boss.id, message.id)
        return message

    async def _repost_banner(self, boss, content: str, allowed_mentions) -> None:
        """La bannière descend en bas du salon : nouvelle bannière (qui devient
        LE message du boss), puis l'ancienne est supprimée."""
        channel = _get_boss_channel(self.bot)
        if channel is None:
            return
        old_id = boss.channel_message_id
        await self._send_banner(channel, boss, content=content, allowed_mentions=allowed_mentions)
        if old_id:
            try:
                await (await channel.fetch_message(old_id)).delete()
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass

    async def announce_join(self, name: str) -> None:
        """Annonce publique d'une inscription (08/12/2026, décision de
        l'auteur) : que tout le monde voie l'engouement monter."""
        from app.bot.embeds import raid_announcements as ra

        boss, names = self._raid_snapshot()
        channel = _get_boss_channel(self.bot)
        if boss is None or channel is None:
            return
        try:
            await channel.send(ra.join_text(name, boss.name, len(names)),
                               allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logging.getLogger(__name__).warning("annonce d'inscription non postée", exc_info=True)

    async def refresh_boss_message(self, boss_id: int) -> None:
        try:
            with get_db_session() as session:
                repo = WorldBossRepository(session)
                boss = repo.get_by_id(boss_id)
                if boss is None or boss.channel_message_id is None:
                    return
                from app.bot.runtime.raid_banner_builder import (
                    build_raid_banner_data,
                )
                banner_data = build_raid_banner_data(session, boss)

            channel = _get_boss_channel(self.bot)
            if channel is None:
                return
            try:
                message = await channel.fetch_message(boss.channel_message_id)
            except discord.NotFound:
                return

            # Bannière de RAID : le visuel dédié à l'événement hebdomadaire
            # (barre de PV géante + phase + classement de contribution + jour
            # de la semaine). Remplace l'ancien rendu d'encounter générique,
            # qui donnait au boss l'allure d'un combat ordinaire.
            from app.bot.rendering.world_boss_banner import compose_raid_banner
            from app.shared.paths import GENERATED_ENCOUNTERS_DIR
            out = GENERATED_ENCOUNTERS_DIR / f"world_boss_{boss.id}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                # Rendu Pillow → hors de l'event loop (cf. audit B5).
                await asyncio.to_thread(compose_raid_banner, str(out), banner_data)
                attachment = discord.File(str(out), filename=out.name)
            except Exception:
                attachment = None

            # Aucun embed : toute l'information vit dans la bannière (pas de
            # doublon). Les boutons disparaissent quand le boss est mort.
            view = WorldBossView(self) if boss.is_alive else None
            if attachment is not None:
                await message.edit(content=None, embed=None, view=view,
                                   attachments=[attachment])
            else:
                await message.edit(view=view)
        except Exception:
            import logging
            logging.getLogger(__name__).exception(
                "refresh_boss_message failed",
            )

    async def launch_party_fight(self, boss_id: int) -> None:
        """Lance le combat collectif des inscrits du jour."""
        try:
            with get_db_session() as session:
                use_case = LaunchPartyFightWorldBossUseCase(
                    world_boss_repository=WorldBossRepository(session),
                    player_repository=PlayerRepository(session),
                    equipment_repository=EquipmentRepository(session),
                    skill_allocation_repository=PlayerSkillAllocationRepository(session),
                    cooldown_repository=CooldownRepository(session),
                    stats_service=StatsService(),
                    scaling_service=WorldBossScalingService(),
                    cooldown_service=CooldownService(),
                    modifier_service=BossModifierService(),
                )
                # PV avant l'assaut : sert à détecter le franchissement d'un
                # palier de phase (la dramaturgie de la semaine).
                boss_before = WorldBossRepository(session).get_by_id(boss_id)
                hp_before = boss_before.current_hp if boss_before else 0
                max_hp = boss_before.max_hp if boss_before else 0
                result = use_case.execute(boss_id)

            channel = _get_boss_channel(self.bot)
            if channel is not None:
                boss_def = get_boss_definition(boss_before.code) if boss_before else None
                milestone = None
                if not result.boss_defeated:
                    milestone = self._phase_milestone(hp_before, result.boss_remaining_hp, max_hp,
                                                      boss_def.phases if boss_def else None,
                                                      boss_before.name if boss_before else "")
                await self._play_assault(channel, boss_before, boss_def, result, milestone)
            await self.refresh_boss_message(boss_id)
            if result.boss_defeated:
                await self.complete_boss(boss_id)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("launch_party_fight failed")

    async def _play_assault(self, channel, boss, boss_def, result, milestone: str | None) -> None:
        """L'assaut en vidéo dans un message dédié (cf. `boss_fight_video`),
        gardé, puis son récapitulatif dans un message dessous. Sans vidéo
        (rendu impossible), le récapitulatif s'affiche tout de suite."""
        text = result.message + (f"\n\n{milestone}" if milestone else "")
        if not result.success or result.battle is None or boss is None:
            await channel.send(text)
            return
        try:
            message = await channel.send(embed=discord.Embed(
                title=f"⚔️ Assaut contre {boss.name}", description="_Le combat s'engage…_",
                color=discord.Color.dark_red()))
        except discord.HTTPException:
            await channel.send(text)
            return
        avatars = {}
        for fighter in result.fighters:
            user = channel.guild.get_member(fighter["discord_id"]) if channel.guild else None
            user = user or self.bot.get_user(fighter["discord_id"])
            if user is not None:
                avatars[fighter["player_id"]] = user.display_avatar.replace(size=128).url
        anim = None
        try:
            from app.bot.rendering.render_queue import BOSS_WAIT_S, video_slot

            # Une vidéo à la fois (mémoire), même pour le raid.
            async with video_slot(BOSS_WAIT_S) as granted:
                if granted:
                    anim = await asyncio.to_thread(self._render_assault_video, boss, boss_def, result, avatars)
        except Exception:
            logging.getLogger(__name__).exception("vidéo de l'assaut échouée")
        try:
            if anim is not None:
                embed = discord.Embed(title=f"⚔️ Assaut contre {boss.name}", color=discord.Color.dark_red())
                embed.set_image(url=f"attachment://{anim.path.name}")
                await message.edit(embed=embed, attachments=[discord.File(anim.path, filename=anim.path.name)])
                await asyncio.sleep(anim.duration_s + 1.0)
            # 07/12/2026 (décision de l'auteur) : la vidéo RESTE, pour ceux qui
            # n'ont pas vu l'assaut en direct ; la fiche récap vient dessous.
            recap = discord.Embed(
                title=f"⚔️ Assaut contre {boss.name} — terminé", description=text,
                color=discord.Color.gold() if result.boss_defeated else discord.Color.dark_red())
            # Chacun avec ses dégâts, son encaissé, ses soins et sa part :
            # tanks et soutiens comptent autant qu'on le voit (07/12/2026).
            try:
                from app.bot.embeds.limits import add_lines
                from app.bot.embeds.raid_announcements import assault_recap_lines

                lines, honors = assault_recap_lines(result.battle.contributions)
                if lines:
                    add_lines(recap, "👥 L'équipe — ⚔️ dégâts · 🛡️ encaissé · 💚 soins · part", lines)
                if honors:
                    recap.add_field(name="🏅 Distinctions", value="\n".join(honors), inline=False)
            except Exception:
                logging.getLogger(__name__).warning("fiche récap détaillée impossible", exc_info=True)
            if anim is not None:
                await channel.send(embed=recap)
            else:
                await message.edit(embed=recap, attachments=[])
        except discord.HTTPException:
            logging.getLogger(__name__).warning("message de l'assaut non mis à jour", exc_info=True)
            await channel.send(text)
        finally:
            if anim is not None:
                anim.path.unlink(missing_ok=True)   # Discord garde sa copie

    @staticmethod
    def _render_assault_video(boss, boss_def, result, avatars: dict[int, str]):
        """Le GIF de l'assaut, ou None s'il dépasse la taille d'un envoi même réduit."""
        from app.bot.rendering.boss_fight_video import arena_path, render_boss_video
        from app.bot.rendering.fight_animation import MAX_UPLOAD_BYTES, WIDTH
        from app.shared.paths import GENERATED_ENCOUNTERS_DIR

        battle = result.battle
        if not battle.turn_logs:
            return None
        names = {f["player_id"]: f["name"] for f in result.fighters}
        players = [{"player_id": p["player_id"], "name": names.get(p["player_id"], p.get("name", "")),
                    "avatar_url": avatars.get(p["player_id"], ""), "max_hp": p["max_hp"],
                    "current_hp": p["max_hp"]}
                   for p in battle.turn_logs[0].players_state if p.get("player_id") is not None]
        mobs = [{"name": e.mob.name, "image_name": e.mob.image_name, "element": e.mob.element,
                 "max_hp": e.mob.max_hp, "code": e.mob.code} for e in result.enemies]
        index = result.boss_index
        out = GENERATED_ENCOUNTERS_DIR / f"world_boss_{boss.id}_assault.gif"
        out.parent.mkdir(parents=True, exist_ok=True)
        for width in (WIDTH, 440):
            anim = render_boss_video(
                boss=mobs[index], guards=mobs[:index] + mobs[index + 1:], boss_index=index,
                players=players, logs=battle.turn_logs, boss_hp_before=result.boss_hp_before,
                phases=boss_def.phases if boss_def else [], out_path=out,
                background_path=arena_path(boss.code, boss.element or ""), width=width)
            if anim.size_bytes <= MAX_UPLOAD_BYTES:
                return anim
        out.unlink(missing_ok=True)
        return None

    @staticmethod
    def _phase_milestone(hp_before: int, hp_after: int, max_hp: int,
                         phases: list[dict] | None = None, boss_name: str = "") -> str | None:
        """Annonce quand le raid fait basculer le boss dans une nouvelle phase.

        Ces paliers sont le rythme dramatique de la semaine : ils récompensent
        l'effort collectif par un événement visible de tous, et rappellent au
        serveur que le combat progresse. Avec ses `phases` (boss_definitions),
        l'annonce dit ce qui change vraiment."""
        if max_hp <= 0 or hp_after >= hp_before:
            return None
        if phases:
            from app.bot.rendering.boss_fight_video import phase_number

            before, after = hp_before / max_hp * 100, hp_after / max_hp * 100
            crossed = [ph for ph in sorted(phases, key=lambda ph: -float(ph.get("below_pct", 0)))
                       if before > float(ph.get("below_pct", 0)) >= after]
            lines = [f"⚡ **{boss_name} entre en phase {phase_number(ph.get('name', ''), phases)} — "
                     f"« {ph.get('name', '')} »** (sous {ph.get('below_pct')} % de ses PV) : {ph.get('text', '')}"
                     .rstrip(" :") for ph in crossed]
            return "\n".join(lines) or None
        from app.bot.rendering.world_boss_banner import PHASES

        before = hp_before / max_hp
        after = hp_after / max_hp
        announces = {
            0.75: ("⚔️ **Première entaille sérieuse.** Le colosse saigne — "
                   "il entre en **COLÈRE**. Ses coups redoublent."),
            0.50: ("🔥 **La moitié est tombée.** Le monstre bascule en "
                   "**FUREUR** : plus rien ne le retient."),
            0.25: ("💀 **Dernier quart.** Le titan entre en **AGONIE** — "
                   "un ultime effort et il s'effondre. Tous à l'assaut !"),
        }
        for threshold, _, _ in PHASES[:-1]:
            if before > threshold >= after:
                return announces.get(threshold)
        return None

    async def boss_departs(self, boss_id: int) -> None:
        """Fin de la semaine : un boss encore debout repart, chaque combattant
        touche sa part selon les PV qu'on lui a retirés."""
        with get_db_session() as session:
            use_case = CompleteWorldBossUseCase(
                world_boss_repository=WorldBossRepository(session),
                player_repository=PlayerRepository(session),
                item_repository=ItemRepository(session),
                inventory_repository=InventoryRepository(session),
            )
            result = use_case.execute(boss_id, escaped=True)
            boss = WorldBossRepository(session).get_by_id(boss_id)
        await self.refresh_boss_message(boss_id)
        channel = _get_boss_channel(self.bot)
        if channel is None or boss is None:
            return
        await channel.send(embed=build_boss_escaped_embed(boss, result.rewards))

    async def complete_boss(self, boss_id: int) -> None:
        with get_db_session() as session:
            use_case = CompleteWorldBossUseCase(
                world_boss_repository=WorldBossRepository(session),
                player_repository=PlayerRepository(session),
                item_repository=ItemRepository(session),
                inventory_repository=InventoryRepository(session),
            )
            result = use_case.execute(boss_id)
            boss = WorldBossRepository(session).get_by_id(boss_id)

        channel = _get_boss_channel(self.bot)
        if channel is None or boss is None:
            return

        # Bannière de VICTOIRE : le tableau d'honneur complet de la semaine
        # (paliers, dégâts, encaissé, soins, or) — l'aboutissement du raid.
        attachment = None
        try:
            from app.bot.rendering.world_boss_banner import (
                VictoryBannerData, VictoryRow, compose_victory_banner,
            )
            from app.bot.runtime.raid_banner_builder import raid_day_index, week_label
            from app.shared.paths import GENERATED_ENCOUNTERS_DIR

            with get_db_session() as session:
                repo = WorldBossRepository(session)
                metrics = {
                    m.player_id: m
                    for m in repo.list_participations_with_metrics(boss_id)
                }
                history = repo.list_history(limit=20)
            total_damage = sum(m.damage_dealt for m in metrics.values())
            past = [h["total_damage"] for h in history if h["id"] != boss_id]
            rows = [
                VictoryRow(
                    display_name=r.display_name,
                    damage=r.damage,
                    tanked=metrics[r.player_id].damage_tanked if r.player_id in metrics else 0,
                    healed=metrics[r.player_id].hp_healed if r.player_id in metrics else 0,
                    tier_label=r.tier_label,
                    share=r.share,
                    gold=r.gold,
                )
                for r in result.rewards
            ]
            data = VictoryBannerData(
                boss_name=boss.name,
                image_name=boss.image_name or "",
                max_hp=boss.max_hp,
                week_label=week_label(boss.spawned_at),
                days_taken=raid_day_index(boss.spawned_at),
                warriors=len(metrics),
                assaults=sum(m.fights_count for m in metrics.values()),
                rows=rows,
                is_record=bool(past) and total_damage > max(past),
            )
            out = GENERATED_ENCOUNTERS_DIR / f"world_boss_victory_{boss_id}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(compose_victory_banner, str(out), data)
            attachment = discord.File(str(out), filename=out.name)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("victory banner failed")

        content = (
            f"🏆 **{boss.name} est tombé !** Le raid de la semaine est terminé — "
            "récompenses distribuées selon la contribution de chacun."
        )
        if attachment is not None:
            await channel.send(content=content, file=attachment)
        else:
            from app.bot.embeds.inventory_embeds import item_names

            names = await asyncio.to_thread(item_names, {code for r in result.rewards for code, _ in r.items})
            await channel.send(embed=build_boss_defeated_embed(boss, result.rewards, names))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(WorldBossCog(bot))
