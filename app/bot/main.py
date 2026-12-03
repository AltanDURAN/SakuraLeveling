"""Point d'entrée du bot Discord.

Configure le logging structuré + un gestionnaire d'erreur global pour les
slash commands (un user n'a jamais une erreur opaque, et l'erreur est journalisée
côté serveur), et tolère qu'un cog cassé n'empêche pas le démarrage des autres.
"""

import asyncio
import logging
import signal

import discord
from discord import app_commands
from discord.ext import commands

from app.infrastructure.config.settings import settings
from app.infrastructure.monitoring import telemetry


# Logging structuré dès le démarrage. Sans ça, en prod systemd, journalctl
# ne capte que les print/tracebacks bruts → diagnostic difficile (cf. audit A4).
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)-8s] %(name)s: %(message)s",
)
_logger = logging.getLogger("sakura.bot")


_COG_MODULES = [
    "app.bot.cogs.profile_cog",
    "app.bot.cogs.equipment_cog",
    "app.bot.cogs.economy_cog",
    "app.bot.cogs.encounter_cog",
    "app.bot.cogs.leaderboard_cog",
    "app.bot.cogs.admin_cog",
    "app.bot.cogs.shop_cog",
    "app.bot.cogs.seer_cog",
    "app.bot.cogs.skill_cog",
    "app.bot.cogs.onboarding_cog",
    "app.bot.cogs.trade_cog",
    "app.bot.cogs.world_boss_cog",
    "app.bot.cogs.event_cog",
    "app.bot.cogs.admin_bridge_cog",
    "app.bot.cogs.help_cog",
    "app.bot.cogs.title_cog",
    "app.bot.cogs.weekly_quest_cog",
    "app.bot.cogs.daily_quest_cog",
    "app.bot.cogs.brocante_cog",
    "app.bot.cogs.chad_cog",
    "app.bot.cogs.bestiaire_cog",
    "app.bot.cogs.panoplie_cog",
    "app.bot.cogs.artisan_cog",
    "app.bot.cogs.rank_trial_cog",
    "app.bot.cogs.role_trial_cog",
    "app.bot.cogs.tower_cog",
    "app.bot.cogs.offering_cog",
    "app.bot.cogs.lunar_cog",
    "app.bot.cogs.seasonal_cog",
    "app.bot.cogs.cards_cog",
    "app.bot.cogs.tutorial_cog",
    "app.bot.cogs.rules_cog",
    "app.bot.cogs.access_cog",
    "app.bot.cogs.channel_guides_cog",
    "app.bot.cogs.records_cog",
    "app.bot.cogs.stats_cog",
    "app.bot.cogs.notification_cog",
    "app.bot.cogs.cosmetic_cog",
    "app.bot.cogs.monitoring_cog",
    "app.bot.cogs.season_news_cog",
]


class SakuraTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Pendant le lancement d'une saison, seuls les admins passent ; puis il
        # faut avoir accepté le règlement (sinon il est proposé, avec son bouton).
        from app.bot import rules_gate, season_launch

        return await season_launch.allow(interaction) and await rules_gate.allow(interaction)


class SakuraBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        # Intent privilégié SERVER MEMBERS (activé dans le Dev Portal) : requis
        # pour l'event on_member_join (accueil des nouveaux joueurs).
        intents.members = True
        # Le bot n'a QUE des commandes slash : pas de préfixe « ! » (il aurait
        # besoin de l'intent du contenu des messages, d'où un avertissement à
        # chaque démarrage), et pas de voix (PyNaCl / davey non installés,
        # voulu) — on ne le répète plus dans le journal (audit du 28/11/2026).
        discord.VoiceClient.warn_nacl = False
        discord.VoiceClient.warn_dave = False
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, tree_cls=SakuraTree)

    async def setup_hook(self) -> None:
        # Tolérance par cog : si l'un plante au load, on logge et on continue
        # plutôt que de bloquer tout le démarrage (cf. audit A4).
        loaded, failed = 0, 0
        for module in _COG_MODULES:
            try:
                await self.load_extension(module)
                loaded += 1
            except Exception:
                failed += 1
                _logger.exception("Échec du chargement du cog %s", module)
        _logger.info("Cogs chargés : %d/%d (%d échec(s))",
                     loaded, len(_COG_MODULES), failed)
        await self.tree.sync()
        # systemd arrête le bot par SIGTERM : sans ça, le processus tombe d'un
        # coup et laisse des boutons morts dans les salons (déploiements).
        asyncio.get_running_loop().add_signal_handler(
            signal.SIGTERM, lambda: asyncio.ensure_future(self._stop_cleanly()))

    async def _stop_cleanly(self) -> None:
        encounters = self.get_cog("EncounterCog")
        try:
            if encounters is not None:
                await asyncio.wait_for(encounters.prepare_shutdown(), timeout=20)
        except Exception:  # noqa: BLE001 — l'arrêt passe avant tout
            _logger.exception("arrêt propre des combats impossible")
        await self.close()


bot = SakuraBot()


@bot.event
async def on_ready() -> None:
    _logger.info("Connecté en tant que %s (id=%s)", bot.user, bot.user.id if bot.user else "?")


@bot.tree.error
async def _on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    """Filet de sécurité global : un user n'a jamais d'erreur opaque, et la
    stack trace part dans les logs (cf. audit A4)."""
    if isinstance(error, app_commands.CheckFailure):
        # Refus ATTENDU (mauvais salon, commande admin) : la vérification a
        # déjà répondu au joueur. Avant le 31/10/2026, il recevait en plus
        # « Une erreur est survenue » et le journal une fausse trace d'erreur.
        _logger.info("Commande /%s refusée (user=%s, salon=%s)",
                     getattr(interaction.command, "qualified_name", "?"),
                     interaction.user.id, interaction.channel_id)
        if not interaction.response.is_done():
            try:
                await interaction.response.send_message("🚧 Cette commande n'est pas disponible ici : utilise un salon de commandes.", ephemeral=True)
            except discord.HTTPException:
                pass
        return
    _logger.exception(
        "Erreur slash command /%s (user=%s) : %s",
        getattr(interaction.command, "qualified_name", "?"),
        interaction.user.id, error,
    )
    # Surveillance : les erreurs de commandes alimentent une alerte.
    telemetry.interactions.push(interaction.user.id, getattr(interaction.command, "qualified_name", "?"),
                                kind="error")
    msg = "❌ Une erreur est survenue, elle a été notée. Réessaie dans un instant."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        # Interaction expirée ou doublement répondue — on a déjà loggé.
        pass


bot.run(settings.discord_token)
