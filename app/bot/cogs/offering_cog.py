"""Cog `/offrande` : l'offrande commune (27/10/2026, idée de l'auteur).

Tout le serveur verse de l'or dans une jauge ; pleine, elle invoque une
divinité au hasard qui bénit tout le monde pendant 24 h. Une fois par jour,
de plus en plus chère. Règles : `offering_service` ; jauge : `use_cases/offering`.
"""

from __future__ import annotations

import asyncio
import logging
from zoneinfo import ZoneInfo

import discord

from app.shared.formatters import text_bar
from discord import app_commands
from discord.ext import commands, tasks

from app.application.use_cases import offering
from app.bot import midnight_reminders
from app.bot.cogs._mixins import BetaChannelOnlyMixin
from app.domain.services import offering_service as osvc
from app.infrastructure.config.settings import settings
from app.infrastructure.db.repositories.player_repository import PlayerRepository
from app.infrastructure.db.session import get_db_session
from app.infrastructure.offering import offering_loader
from app.shared.enums import GOLD_EMOJI
from app.shared.formatters import format_int
from app.bot.rules_gate import GatedView

_logger = logging.getLogger("sakura.offering")
_PARIS = ZoneInfo("Europe/Paris")
_AMOUNTS = (1_000, 10_000, 100_000)


def _bar(value: int, target: int, width: int = 16) -> str:
    return text_bar(value, max(1, target), width)


def _new_year_until():
    """Fin des bénédictions du Nouvel An si elles sont en cours, sinon None."""
    from app.application.use_cases import seasonal

    try:
        return seasonal.new_year_window()[1] if seasonal.new_year_active() else None
    except Exception:  # noqa: BLE001 — un réglage illisible ne casse pas /offrande
        return None


def build_offering_embed(state: offering.OfferingStatus) -> discord.Embed:
    embed = discord.Embed(
        title="🙏 L'Offrande",
        description=("Tout le serveur verse de l'or dans la jauge. Pleine, elle **invoque une "
                     "divinité** qui bénit TOUT le monde pendant 24 h. Une fois par jour ; rien ne "
                     "se perd (le dépassement passe à la suivante). Chaque remplissage rend la "
                     "suivante plus chère, chaque jour sans la fait redescendre."),
        color=discord.Color.from_rgb(214, 170, 74),
    )
    if state.open:
        pct = round(100 * state.contributed / max(1, state.target))
        gauge = (f"{_bar(state.contributed, state.target)}\n**{format_int(state.contributed)} / "
                 f"{format_int(state.target)}** or ({pct} %)")
    else:
        gauge = (f"✅ Exaucée aujourd'hui. La suivante s'ouvre à minuit : "
                 f"**{format_int(state.contributed)} / {format_int(state.target)}** or déjà versés "
                 "(tu peux la préparer dès maintenant).")
    embed.add_field(name=f"Jauge n° {state.fills + 1}", value=gauge, inline=False)
    if state.blessing is not None and state.blessing_until is not None:
        until = state.blessing_until.astimezone(_PARIS).strftime("%d/%m à %H h %M")
        embed.add_field(name="✨ Bénédiction en cours",
                        value=f"{state.blessing.label}\n{state.blessing.blessing} — jusqu'au {until}",
                        inline=False)
    festive = _new_year_until()
    if festive is not None:
        embed.add_field(name="🎆 Nouvel An",
                        value=("Pour fêter la nouvelle année, **toutes les divinités** bénissent le serveur "
                               f"en même temps, jusqu'au {festive.astimezone(_PARIS).strftime('%d/%m à %H h %M')}."),
                        inline=False)
    if state.top:
        embed.add_field(name="Donateurs de cette jauge",
                        value="\n".join(f"• {name} — {format_int(amount)} or" for name, amount in state.top),
                        inline=False)
    embed.add_field(name="Les divinités",
                    value="\n".join(f"{d.emoji} **{d.name}** — {d.blessing}" for d in offering_loader.list_deities()),
                    inline=False)
    embed.set_footer(text=f"Ton don dans cette jauge : {format_int(state.mine)} or")
    return embed


def build_invocation_embed(deity: osvc.Deity, donor: str | None) -> discord.Embed:
    thanks = (f"merci à tous, et à **{donor}** qui l'a complétée" if donor
              else "les offrandes versées d'avance l'ont remplie dès minuit")
    return discord.Embed(
        title=f"{deity.emoji} {deity.name} répond à l'offrande !",
        description=(f"La jauge est pleine — {thanks}.\n"
                     f"**{deity.name}, {deity.title}**, bénit tout le serveur pendant 24 h :\n"
                     f"> {deity.blessing}"),
        color=discord.Color.from_rgb(214, 170, 74),
    )


def _profile(session, user):
    return PlayerRepository(session).get_or_create_by_discord_id(
        discord_id=user.id, username=user.name, display_name=user.display_name,
    )


def _status(user):
    with get_db_session() as session:
        return offering.status(session, _profile(session, user) if user is not None else None)


def build_reminder_embed(state: offering.OfferingStatus) -> discord.Embed:
    """Le rappel de minuit : où en est la jauge, et à quoi elle sert."""
    deities = " ".join(d.emoji for d in offering_loader.list_deities())
    if state.open:
        pct = round(100 * state.contributed / max(1, state.target))
        gauge = (f"{_bar(state.contributed, state.target)}\n**{format_int(state.contributed)} / "
                 f"{format_int(state.target)}** or ({pct} %)")
        text = ("Une nouvelle journée commence : la jauge de l'offrande est ouverte. Pleine, elle "
                f"invoque une divinité {deities} qui **bénit tout le serveur pendant 24 h**.\n\n"
                f"{gauge}\n\nChaque pièce compte : `/offrande`.")
    else:
        text = "✅ La jauge du jour est déjà pleine grâce aux dons d'avance ! La suivante se prépare avec `/offrande`."
    return discord.Embed(title="🙏 L'offrande du jour", description=text,
                         color=discord.Color.from_rgb(214, 170, 74))


def _give(user, amount: int):
    with get_db_session() as session:
        try:
            return offering.contribute(session, _profile(session, user), amount), None
        except offering.OfferingError as e:
            return None, str(e)


class AmountModal(discord.ui.Modal, title="Faire une offrande"):
    amount = discord.ui.TextInput(label="Montant (or)", placeholder="ex. 25000", max_length=12)

    def __init__(self, offering_view: "OfferingView") -> None:
        super().__init__()
        self.offering_view = offering_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = str(self.amount.value).replace(" ", "").replace(" ", "")
        if not raw.isdigit():
            await interaction.response.send_message("Un nombre entier, s'il te plaît.", ephemeral=True)
            return
        await self.offering_view.give(interaction, int(raw))


class OfferingView(GatedView):
    def __init__(self, cog: "OfferingCog", state: offering.OfferingStatus) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        for amount in _AMOUNTS:
            button = discord.ui.Button(label=f"Offrir {format_int(amount)}", emoji=GOLD_EMOJI,
                                       style=discord.ButtonStyle.primary)
            button.callback = self._giver(amount)
            self.add_item(button)
        other = discord.ui.Button(label="Autre montant…", style=discord.ButtonStyle.secondary)
        other.callback = self._ask
        self.add_item(other)

    def _giver(self, amount: int):
        async def callback(interaction: discord.Interaction) -> None:
            await self.give(interaction, amount)
        return callback

    async def _ask(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(AmountModal(self))

    async def give(self, interaction: discord.Interaction, amount: int) -> None:
        await interaction.response.defer(ephemeral=True)
        outcome, error = await asyncio.to_thread(_give, interaction.user, amount)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        note = "" if outcome.status.open or outcome.invoked else " — pour la jauge de demain."
        await interaction.followup.send(f"🙏 Tu offres **{format_int(outcome.given)}** or{note}", ephemeral=True)
        if outcome.invoked is not None:
            await self.cog.announce(outcome.invoked, interaction.user.display_name, interaction.channel_id)
        try:
            await interaction.message.edit(embed=build_offering_embed(outcome.status), view=self)
        except discord.HTTPException:
            _logger.warning("rafraîchissement de /offrande échoué", exc_info=True)


def _release():
    with get_db_session() as session:
        return offering.release(session)


class OfferingCog(BetaChannelOnlyMixin, commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.release_loop.start()

    def cog_unload(self) -> None:
        self.release_loop.cancel()

    @tasks.loop(minutes=5)
    async def release_loop(self) -> None:
        """Une jauge déjà pleine (dépassement, dons d'avance) s'exauce dès minuit."""
        try:
            deity = await asyncio.to_thread(_release)
            if deity is not None:
                await self.announce(deity, None)
        except Exception:
            _logger.exception("déclenchement de l'offrande échoué")
        try:
            await self.remind()
        except Exception:
            _logger.exception("rappel de l'offrande échoué")

    async def remind(self) -> None:
        """Chaque soir à minuit, la jauge du jour dans le général (03/12/2026,
        demande de l'auteur : personne n'avait versé une pièce en 48 h)."""
        if not settings.rank_announce_channel_id:
            return
        key = await asyncio.to_thread(midnight_reminders.due_key, "offering_reminder")
        if key is None:
            return
        channel = self.bot.get_channel(settings.rank_announce_channel_id)
        if channel is None:
            return
        state = await asyncio.to_thread(_status, None)
        message = await channel.send(embed=build_reminder_embed(state))
        await asyncio.to_thread(midnight_reminders.mark, key, channel.id, message.id)

    @release_loop.before_loop
    async def _before_release(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(name="offrande", description="L'offrande commune : remplis la jauge, invoque une divinité")
    async def offrande(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        state = await asyncio.to_thread(_status, interaction.user)
        await interaction.followup.send(embed=build_offering_embed(state), view=OfferingView(self, state))

    async def announce(self, deity: osvc.Deity, donor: str | None, channel_id: int | None = None) -> None:
        """La divinité invoquée : dans le salon général (et celui de la commande)."""
        embed = build_invocation_embed(deity, donor)
        targets = {channel_id} if channel_id else set()
        if settings.rank_announce_channel_id:
            targets.add(settings.rank_announce_channel_id)
        for channel_id in targets:
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                continue
            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                _logger.warning("annonce de l'offrande dans %s échouée", channel_id, exc_info=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(OfferingCog(bot))
