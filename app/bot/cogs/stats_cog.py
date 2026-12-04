"""Cog `/stats` : la feuille de personnage et l'investissement des points.

SAISON 1. Chaque niveau donne UN point de stats, que le joueur place lui-même
dans l'une des trois stats de base. C'est le seul moteur de puissance brute du
jeu : l'équipement et l'arbre ne font que multiplier ce socle.

Un point placé ne se reprend pas — le choix engage, c'est ce qui lui donne du
poids. La commande le dit avant de valider.
"""

from __future__ import annotations

import asyncio

import discord

from app.bot.views._base import ExpiringView
from discord import app_commands
from discord.ext import commands

from app.application.services.player_stats_resolver import resolve_player_stats
from app.bot.cogs._mixins import BetaChannelOnlyMixin
from app.domain.services.combat_passives import TACTICS, describe_tactic, make_mix, normalize_tactic
from app.domain.services import special_points as sp
from app.domain.services.progression_service import LEVEL_CAP, ProgressionService
from app.domain.services.stats_service import StatsService
from app.domain.value_objects.base_stats import STAT_POINT_GAIN, STAT_POINT_TARGETS
from app.infrastructure.db.repositories.equipment_repository import EquipmentRepository
from app.infrastructure.db.repositories.player_repository import PlayerRepository
from app.infrastructure.db.session import get_db_session
from app.shared.formatters import format_int

_ICONS = {"attack": "⚔️", "defense": "🛡️", "max_hp": "❤️"}


def _load(discord_id: int, username: str, display_name: str) -> dict:
    """Tout ce qu'il faut afficher, lu en une seule session."""
    with get_db_session() as session:
        profile = PlayerRepository(session).get_or_create_by_discord_id(
            discord_id=discord_id, username=username, display_name=display_name,
        )
        worn = EquipmentRepository(session).list_by_player_id(profile.player.id)
        final = resolve_player_stats(session, profile, worn)
        base = StatsService.base_stats_for(profile)
        progression = profile.progression
        return {
            "player_id": profile.player.id,
            "display_name": profile.player.display_name,
            "level": progression.level,
            "xp": progression.xp,
            "xp_required": ProgressionService().xp_required_for_next_level(
                progression.level,
            ),
            "stat_points": progression.stat_points,
            "points": {
                "attack": progression.points_attack,
                "defense": progression.points_defense,
                "max_hp": progression.points_max_hp,
            },
            "base": {
                "attack": base.attack,
                "defense": base.defense,
                "max_hp": base.max_hp,
            },
            "final": {
                "attack": final.attack,
                "defense": final.defense,
                "max_hp": final.max_hp,
            },
            "secondary": {
                "speed": final.speed, "crit_chance": final.crit_chance, "crit_damage": final.crit_damage,
                "dodge": final.dodge, "hp_regeneration": final.hp_regeneration, "mana_max": final.mana_max,
                "mana_regeneration": final.mana_regeneration,
            },
            "special": dict(progression.special),
            "special_available": progression.special_available,
        }


def _render(data: dict) -> tuple[discord.Embed, list[discord.File]]:
    """La feuille en image (DA du bot), l'embed texte en repli si le rendu
    échoue. À appeler dans un thread : Pillow bloquerait le bot."""
    try:
        from app.bot.rendering.stats_sheet import compose_stats_sheet
        from app.shared.paths import GENERATED_PROFILES_DIR

        GENERATED_PROFILES_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"stats_{data['player_id']}.png"
        path = GENERATED_PROFILES_DIR / filename
        compose_stats_sheet(str(path), data, gains=dict(STAT_POINT_GAIN), seed=data["player_id"])
        embed = discord.Embed(color=discord.Color.gold() if data["stat_points"] else discord.Color.blurple())
        embed.set_image(url=f"attachment://{filename}")
        return embed, [discord.File(str(path), filename=filename)]
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("Rendu de /stats en échec, repli sur l'embed texte")
        return _build_embed(data), []


def _build_embed(data: dict) -> discord.Embed:
    points = data["stat_points"]
    embed = discord.Embed(
        title=f"📊 Feuille de {data['display_name']}",
        description=(
            f"**{points} point{'s' if points > 1 else ''} de stats** à placer.\n"
            "_Un point placé est définitif : seul le parchemin d'oubli de Sorn (`/marchand`) les rend._"
            if points
            else "Aucun point à placer : tu en gagnes un à chaque niveau (combats, quêtes, `/tour`)."
        ),
        color=discord.Color.blurple() if points else discord.Color.dark_grey(),
    )

    for key, label in STAT_POINT_TARGETS.items():
        base = data["base"][key]
        final = data["final"][key]
        invested = data["points"][key]
        # On montre le socle ET le total : le joueur doit voir que son
        # équipement multiplie ce qu'il a investi, pas qu'il s'y ajoute.
        bonus = f"  (+{format_int(final - base)} d'équipement)" if final > base else ""
        embed.add_field(
            name=f"{_ICONS[key]} {label}",
            value=(
                f"**{format_int(final)}**{bonus}\n"
                f"socle {format_int(base)} · {invested} point(s) investi(s)"
            ),
            inline=False,
        )

    if data["level"] >= LEVEL_CAP:
        embed.set_footer(text=f"Niveau {LEVEL_CAP} — palier maximum de la saison")
    else:
        embed.set_footer(
            text=(
                f"Niveau {data['level']} · "
                f"{format_int(data['xp'])}/{format_int(data['xp_required'])} XP"
            )
        )
    return embed


class _AllocateButton(discord.ui.Button):
    def __init__(self, view: "StatsView", target: str) -> None:
        gain = STAT_POINT_GAIN[target]
        super().__init__(
            label=f"+{gain} {STAT_POINT_TARGETS[target]}",
            emoji=_ICONS[target],
            style=discord.ButtonStyle.success,
            disabled=view.data["stat_points"] <= 0,
        )
        self._owner = view
        self._target = target

    async def callback(self, interaction: discord.Interaction) -> None:
        parent = self._owner
        if interaction.user.id != parent.owner_id:
            await interaction.response.send_message(
                "❌ Ce n'est pas ta feuille.", ephemeral=True,
            )
            return

        def _invest() -> bool:
            with get_db_session() as session:
                return PlayerRepository(session).allocate_stat_point(
                    parent.data["player_id"], self._target, 1,
                )

        placed = await asyncio.to_thread(_invest)
        if not placed:
            await interaction.response.send_message(
                "❌ Plus aucun point disponible.", ephemeral=True,
            )
            return
        await parent.refresh(interaction)


class _SpecialSelect(discord.ui.Select):
    """Les points SPÉCIAUX (1 tous les 10 niveaux) : un menu, six stats."""

    def __init__(self, view: "StatsView") -> None:
        available = view.data.get("special_available", 0)
        placed = view.data.get("special") or {}
        options = [
            discord.SelectOption(
                label=sp.describe(stat)[:100], value=stat.key, emoji=stat.emoji,
                description=(f"Déjà placé : {placed.get(stat.key, 0)} point(s)"
                             if placed.get(stat.key) else None),
            )
            for stat in sp.SPECIAL_STATS
        ]
        if available:
            placeholder = f"🌟 Placer un point spécial ({available} disponible{'s' if available > 1 else ''})"
        else:
            nxt = (view.data["level"] // sp.EVERY + 1) * sp.EVERY
            placeholder = f"🌟 Points spéciaux : le prochain au niveau {nxt}"
        super().__init__(placeholder=placeholder, options=options, disabled=available <= 0, row=1)
        self._owner = view

    async def callback(self, interaction: discord.Interaction) -> None:
        parent = self._owner
        if interaction.user.id != parent.owner_id:
            await interaction.response.send_message("❌ Ce n'est pas ta feuille.", ephemeral=True)
            return
        key = self.values[0]

        def _invest() -> bool:
            with get_db_session() as session:
                return PlayerRepository(session).allocate_special_point(parent.data["player_id"], key)

        if not await asyncio.to_thread(_invest):
            await interaction.response.send_message("❌ Plus aucun point spécial disponible.", ephemeral=True)
            return
        await parent.refresh(interaction)


class StatsView(ExpiringView):
    def __init__(self, data: dict, owner_id: int, timeout: float = 180.0) -> None:
        super().__init__(timeout=timeout)
        self.data = data
        self.owner_id = owner_id
        self._build()

    def _build(self) -> None:
        self.clear_items()
        for target in STAT_POINT_TARGETS:
            self.add_item(_AllocateButton(self, target))
        if self.data["level"] >= sp.EVERY or self.data.get("special_available"):
            self.add_item(_SpecialSelect(self))

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.data = await asyncio.to_thread(
            _load, interaction.user.id, interaction.user.name,
            interaction.user.display_name,
        )
        self._build()
        await interaction.response.defer()
        embed, files = await asyncio.to_thread(_render, self.data)
        await interaction.edit_original_response(embed=embed, attachments=files, view=self)


class StatsCog(BetaChannelOnlyMixin, commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="stats",
        description="Ta feuille de personnage — place tes points de stats",
    )
    async def stats(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        data = await asyncio.to_thread(
            _load, interaction.user.id, interaction.user.name,
            interaction.user.display_name,
        )
        view = StatsView(data, owner_id=interaction.user.id)
        embed, files = await asyncio.to_thread(_render, data)
        await interaction.followup.send(embed=embed, files=files, view=view, ephemeral=True)


    @app_commands.command(
        name="tactique",
        description="Ta tactique de soin (healer) : qui tu soignes, simple ou avancée",
    )
    @app_commands.describe(
        choix="Laisse vide pour voir ta tactique actuelle",
        egoiste="Avancée : chance (en %) de te soigner toi-même",
        pragmatique="Avancée : chance (en %) de soigner celui qui encaisse le plus",
        all_in="Avancée : chance (en %) de soigner celui qui frappe le plus",
        empathique="Avancée : chance (en %) de soigner le plus bas en % de PV",
    )
    @app_commands.choices(choix=[
        *(app_commands.Choice(name=label, value=code) for code, (label, _) in TACTICS.items()),
        app_commands.Choice(name="Avancée (une chance par tactique, tirée à chaque soin)", value="avancee"),
    ])
    async def tactique(
        self, interaction: discord.Interaction,
        choix: app_commands.Choice[str] | None = None,
        egoiste: app_commands.Range[int, 0, 100] = 0,
        pragmatique: app_commands.Range[int, 0, 100] = 0,
        all_in: app_commands.Range[int, 0, 100] = 0,
        empathique: app_commands.Range[int, 0, 100] = 0,
    ) -> None:
        weights = {"egoiste": egoiste, "pragmatique": pragmatique, "all_in": all_in, "empathique": empathique}
        if choix is not None and choix.value == "avancee" and sum(weights.values()) <= 0:
            await interaction.response.send_message(
                "🎯 Pour une tactique **avancée**, donne une chance (en %) à au moins une tactique : "
                "`/tactique choix:Avancée egoiste:20 pragmatique:50 empathique:30`.", ephemeral=True)
            return

        def _run() -> str:
            with get_db_session() as session:
                repo = PlayerRepository(session)
                profile = repo.get_or_create_by_discord_id(
                    discord_id=interaction.user.id, username=interaction.user.name,
                    display_name=interaction.user.display_name,
                )
                if choix is not None:
                    value = make_mix(weights) if choix.value == "avancee" else choix.value
                    repo.set_combat_tactic(profile.player.id, value)
                    return normalize_tactic(value)
                return normalize_tactic(profile.player.combat_tactic)

        current = await asyncio.to_thread(_run)
        label, text = describe_tactic(current)
        others = "\n".join(
            f"• **{lbl}** — {txt}" for code, (lbl, txt) in TACTICS.items() if code != current
        )
        embed = discord.Embed(
            title=f"🎯 Tactique : {label}",
            description=(
                f"{text}\n\n"
                + ("✅ Enregistrée. Elle s'appliquera dès ton prochain combat.\n\n"
                   if choix is not None else "")
                + f"**Tactiques simples**\n{others}\n"
                "• **Avancée** — une chance par tactique, tirée au sort à CHAQUE soin "
                "(ex. `choix:Avancée pragmatique:60 empathique:40`).\n\n"
                "Elle décide qui tes soins visent (Clerc, Soigneur). Chaque soin sur une même "
                "personne vaut moins que le précédent (×0,9 sur toi, ×0,6 sur un allié) : "
                "varier les cibles compte."
            ),
            color=discord.Color.teal(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(StatsCog(bot))
