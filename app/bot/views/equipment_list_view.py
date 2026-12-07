"""View paginée de la liste des équipements possédés par un joueur.

Rendue en image Pillow (cohérent avec /equipement, /profile, /panoplie).
Une page = une catégorie d'équipement (12 catégories : casques, plastrons,
jambières, bottes, armes, boucliers, colliers, bracelets, bagues, ceintures,
capes, boucles d'oreilles). 12 boutons de navigation au pied du message.

Si une catégorie a > 9 items, navigation interne via boutons ◀ ▶.
"""

from __future__ import annotations

import asyncio

import discord

from app.bot.views._base import ExpiringView

from app.bot.rendering.item_card_grid import (
    CardSpec,
    compose_card_grid_page,
    item_asset_path,
)
from app.domain.entities.player_equipment_item import PlayerEquipmentItem
from app.domain.entities.player_inventory_item import PlayerInventoryItem
from app.shared.emoji_mappings import format_stat_bonuses_short
from app.shared.enums import CATEGORY_ICONS
from app.shared.paths import GENERATED_LISTS_DIR


# Ordre canonique des catégories en bouton.
PAGES: list[tuple[str, str, str]] = [
    ("arme",       "Armes",       "⚔️"),
    ("bouclier",   "Boucliers",   "🛡️"),
    ("tete",       "Tête",        "⛑️"),
    ("corps",      "Corps",       "👕"),
    ("accessoire", "Accessoires", "💍"),
]


_CATEGORY_ACCENT: dict[str, tuple[int, int, int, int]] = {
    "arme":       (235, 100, 100, 255),
    "bouclier":   (90, 160, 230, 255),
    "tete":       (235, 200, 100, 255),
    "corps":      (200, 130, 90, 255),
    "accessoire": (220, 180, 240, 255),
}


_PAGE_SIZE = 8  # 1 col × 8 rows (cards slim, stats à droite du nom)


def _equipped_def_ids(equipped: list[PlayerEquipmentItem]) -> set[int]:
    return {e.item_definition.id for e in equipped}


def _filter_for_category(items: list, category: str) -> list:
    """Copies possédées (PlayerGear) de la catégorie — déjà triées par rareté."""
    return [i for i in items if i.item_definition.category == category]


def group_copies(items: list) -> list[tuple[object, int]]:
    """Les copies IDENTIQUES (même pièce, rareté, forge, portée ou non) en une
    seule ligne avec leur nombre (07/12/2026, demande de l'auteur : trois
    lignes « Surin dentelé » commun l'une sous l'autre). L'ordre est gardé."""
    groups: dict[tuple, list] = {}
    for g in items:
        key = (g.item_definition.id, getattr(g, "rarity", "common"),
               getattr(g, "forge_level", 0) or 0, bool(getattr(g, "equipped", False)))
        groups.setdefault(key, []).append(g)
    return [(copies[0], len(copies)) for copies in groups.values()]


def _build_card(gear, equipped_def_ids: set[int], accent, count: int = 1) -> CardSpec:
    """Une carte par COPIE : couleur de rareté, stats de la copie, passif."""
    from app.domain.services.gear_passives import get_passive
    from app.domain.services.gear_service import (
        RARITY_COLORS,
        RARITY_EMOJIS,
        RARITY_LABELS,
        gear_stats,
        passive_active,
    )

    d = gear.item_definition
    rarity = getattr(gear, "rarity", "common")
    forge = getattr(gear, "forge_level", 0)
    bonuses_text = format_stat_bonuses_short(gear_stats(d.stat_bonuses, rarity, forge))
    passive = get_passive(getattr(d, "passive", ""))
    lines = [f"{RARITY_EMOJIS.get(rarity, '')} {RARITY_LABELS.get(rarity, rarity)}"]
    if passive is not None:
        lines[0] += (f"  ·  ✨ {passive.name}" if passive_active(rarity)
                     else f"  ·  🔒 {passive.name} (dès l'épique)")
    return CardSpec(
        name=d.name + (f" +{forge}" if forge else "") + (f"  ×{count}" if count > 1 else ""),
        icon_emoji=CATEGORY_ICONS.get(d.category, "📦"),
        icon_path=item_asset_path(d.code),
        accent=(*RARITY_COLORS.get(rarity, (150, 150, 160)), 255),
        right_text=bonuses_text or None,
        lines=lines,
        badge="✅" if getattr(gear, "equipped", False) else None,
        code=d.code,
        mythic=rarity == "mythic",
    )


def passive_lines(gears: list) -> list[str]:
    """Ce que font les passifs des pièces de la page, une ligne par passif,
    la copie la plus rare d'abord (01/12/2026 : on ne voyait que le nom)."""
    from app.bot.embeds.gear_passive_text import passive_line

    lines: list[str] = []
    seen: set[str] = set()
    for gear in gears:                       # déjà triées : rareté décroissante
        d = gear.item_definition
        code = getattr(d, "passive", "") or ""
        if not code or code in seen:
            continue
        seen.add(code)
        line = passive_line(code, getattr(gear, "rarity", "common"), piece=d.name)
        if line:
            lines.append(line)
    return lines


def _render_page(
    player_id: int,
    display_name: str,
    items: list[PlayerInventoryItem],
    equipped: list[PlayerEquipmentItem],
    category: str,
    page_index: int,
) -> tuple[str, int, int, list[str]]:
    """Rend l'image et renvoie (path, total_pages, total_items, passifs)."""
    GENERATED_LISTS_DIR.mkdir(parents=True, exist_ok=True)
    cat_items = _filter_for_category(items, category)
    total = len(cat_items)
    lines = group_copies(cat_items)
    total_pages = max(1, (len(lines) + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page_index = max(0, min(page_index, total_pages - 1))

    chunk = lines[page_index * _PAGE_SIZE:(page_index + 1) * _PAGE_SIZE]
    equipped_ids = _equipped_def_ids(equipped)
    accent = _CATEGORY_ACCENT.get(category)

    cards = [_build_card(it, equipped_ids, accent, count) for it, count in chunk]
    label, emoji = next(
        ((lbl, em) for cat, lbl, em in PAGES if cat == category),
        ("Objets", "📦"),
    )
    title = f"🎒  Équipement de {display_name}"
    page_suffix = f" — page {page_index + 1}/{total_pages}" if total_pages > 1 else ""
    subtitle = f"{emoji} {label} ({total}){page_suffix}"

    out = (
        GENERATED_LISTS_DIR
        / f"equipment_list_{player_id}_{category}_p{page_index + 1}.png"
    )
    path = compose_card_grid_page(
        str(out), title=title, subtitle=subtitle,
        cards=cards, cols=1, rows=_PAGE_SIZE, seed=player_id,
    )
    return path, total_pages, total, passive_lines([it for it, _ in chunk])


class _PrevCategoryButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary, emoji="◀", row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: EquipmentListView = self.view  # type: ignore[assignment]
        view._shift_category(-1)
        await view._send_update(interaction)


class _CategoryLabelButton(discord.ui.Button):
    """Bouton désactivé qui sert juste à afficher la catégorie courante."""

    def __init__(self) -> None:
        super().__init__(
            style=discord.ButtonStyle.primary,
            label="—",
            disabled=True, row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()


class _NextCategoryButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary, emoji="▶", row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: EquipmentListView = self.view  # type: ignore[assignment]
        view._shift_category(+1)
        await view._send_update(interaction)


class _PrevPageButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            emoji="⬅️", row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: EquipmentListView = self.view  # type: ignore[assignment]
        if view.page_index > 0:
            view.page_index -= 1
        await view._send_update(interaction)


class _PageLabelButton(discord.ui.Button):
    """Bouton désactivé affichant la pagination interne (page X/Y)."""

    def __init__(self) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="1/1", disabled=True, row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()


class _NextPageButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            style=discord.ButtonStyle.secondary,
            emoji="➡️", row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: EquipmentListView = self.view  # type: ignore[assignment]
        view.page_index += 1
        await view._send_update(interaction)


class EquipmentListView(ExpiringView):
    def __init__(
        self,
        player_id: int,
        display_name: str,
        items: list[PlayerInventoryItem],
        equipped: list[PlayerEquipmentItem],
        timeout: float = 300.0,
    ) -> None:
        super().__init__(timeout=timeout)
        self.player_id = player_id
        self.display_name = display_name
        self.items = items
        self.equipped = equipped
        self.page_index = 0

        # Liste des catégories dans l'ordre canonique de PAGES — toutes
        # affichables (compteur 0 inclus) pour garder la nav prévisible.
        self.category_keys: list[str] = [c for c, _, _ in PAGES]

        present_categories = {
            i.item_definition.category for i in items
            if any(c == i.item_definition.category for c, _, _ in PAGES)
        }
        self.current_page = next(
            (c for c, _, _ in PAGES if c in present_categories),
            PAGES[0][0],
        )

        # Row 0 : navigation catégorie (◀ label ▶)
        self.prev_cat_btn = _PrevCategoryButton()
        self.cat_label_btn = _CategoryLabelButton()
        self.next_cat_btn = _NextCategoryButton()
        self.add_item(self.prev_cat_btn)
        self.add_item(self.cat_label_btn)
        self.add_item(self.next_cat_btn)

        # Row 1 : pagination interne (◀ X/Y ▶) — affichée toujours, désactivée
        # quand 1 seule page.
        self.prev_page_btn = _PrevPageButton()
        self.page_label_btn = _PageLabelButton()
        self.next_page_btn = _NextPageButton()
        self.add_item(self.prev_page_btn)
        self.add_item(self.page_label_btn)
        self.add_item(self.next_page_btn)

    def _shift_category(self, delta: int) -> None:
        """Avance/recule d'une catégorie dans l'ordre canonique."""
        n = len(self.category_keys)
        if n == 0:
            return
        try:
            idx = self.category_keys.index(self.current_page)
        except ValueError:
            idx = 0
        new_idx = (idx + delta) % n
        self.current_page = self.category_keys[new_idx]
        self.page_index = 0

    def _category_meta(self, key: str) -> tuple[str, str, int]:
        label, emoji = next(
            ((lbl, em) for cat, lbl, em in PAGES if cat == key),
            ("Objets", "📦"),
        )
        count = sum(
            1 for i in self.items if i.item_definition.category == key
        )
        return label, emoji, count

    def _refresh_button_states(self, total_pages: int) -> None:
        # Mise à jour du label catégorie (toujours actif côté style).
        label, emoji, count = self._category_meta(self.current_page)
        self.cat_label_btn.label = f"{label} ({count})"
        self.cat_label_btn.emoji = emoji

        # Pagination interne
        self.page_label_btn.label = f"{self.page_index + 1}/{total_pages}"
        self.prev_page_btn.disabled = self.page_index == 0
        self.next_page_btn.disabled = self.page_index >= total_pages - 1

    def render_current(self) -> tuple[discord.Embed, discord.File, int, int]:
        path, total_pages, total, passives = _render_page(
            self.player_id, self.display_name, self.items, self.equipped,
            self.current_page, self.page_index,
        )
        self._refresh_button_states(total_pages)

        filename = path.rsplit("/", 1)[-1]
        embed = discord.Embed(color=discord.Color.dark_blue())
        if passives:
            from app.bot.embeds.limits import fit_lines

            embed.description = fit_lines(passives, budget=3900, more="… et {n} autre(s) passif(s)")
        embed.set_image(url=f"attachment://{filename}")
        file = discord.File(path, filename=filename)
        return embed, file, total_pages, total

    async def _send_update(self, interaction: discord.Interaction) -> None:
        # Rendu Pillow off-thread pour ne pas bloquer l'event loop.
        embed, file, _, _ = await asyncio.to_thread(self.render_current)
        await interaction.response.edit_message(
            embed=embed, attachments=[file], view=self,
        )
