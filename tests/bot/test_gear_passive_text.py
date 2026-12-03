"""Le passif d'une pièce dit ce qu'il fait (01/12/2026, demande de l'auteur) :
`/equipement_liste`, le récapitulatif de combat, `/equiper`."""

from types import SimpleNamespace

from app.bot.embeds.battle_summary_embeds import build_rewards_page_embed
from app.bot.embeds.gear_passive_text import passive_line
from app.bot.views.equip_confirm_view import build_equip_confirm_embed
from app.bot.views.equipment_list_view import passive_lines
from app.domain.services.gear_passives import PASSIVES
from app.domain.value_objects.battle_summary import BattleSummary
from app.domain.value_objects.player_reward import PlayerReward
from app.domain.value_objects.player_contribution import PlayerContribution

CODE = next(iter(PASSIVES))
PASSIVE = PASSIVES[CODE]


def test_la_ligne_dit_ce_que_fait_le_passif():
    active = passive_line(CODE, "epic", piece="Lame")
    assert active.startswith("✨") and PASSIVE.name in active and PASSIVE.description in active
    assert "(Lame)" in active
    locked = passive_line(CODE, "common")
    assert locked.startswith("🔒") and "épique" in locked and PASSIVE.description in locked
    assert passive_line("", "epic") is None


def _gear(name: str, rarity: str, passive: str = CODE):
    return SimpleNamespace(rarity=rarity, item_definition=SimpleNamespace(name=name, passive=passive))


def test_la_liste_donne_un_passif_par_piece_la_copie_la_plus_rare_d_abord():
    lines = passive_lines([_gear("Lame", "epic"), _gear("Lame", "common"), _gear("Anneau", "rare", "")])
    assert len(lines) == 1 and lines[0].startswith("✨")


def test_le_recapitulatif_donne_le_passif_d_une_piece_epique():
    def page(rarity: str) -> str:
        reward = PlayerReward(
            player_id=1, user_id=1, name="J", avatar_url="", gold=10, xp=10,
            contribution=PlayerContribution(player_id=1, user_id=1, name="J", survived=True),
            gear=[("Lame", rarity)], gear_passives={"Lame": CODE})
        summary = BattleSummary(outcome="victory", mob_name="Slime", mob_image_name="",
                                mob_family="slime", turns=5, rewards=[reward])
        embed = build_rewards_page_embed(summary)
        return "\n".join(f.value for f in embed.fields)

    assert PASSIVE.description in page("epic")
    assert PASSIVE.description not in page("rare")      # sous l'épique : rien de plus


def test_equiper_montre_le_passif_gagne_et_perdu():
    embed = build_equip_confirm_embed(item_name="Lame", slot="weapon", replacing_name="Épée",
                                      diffs=[], passives=["Gagné : ✨ A", "Perdu : ✨ B"])
    field = next(f for f in embed.fields if f.name == "Passifs")
    assert "Gagné" in field.value and "Perdu" in field.value


def test_equiper_ne_propose_que_mieux_qu_une_piece_identique_portee():
    """03/12/2026, demande de l'auteur : une Perle épique portée ne fait plus
    proposer les Perles rares ou communes ; une autre pièce reste proposée."""
    from app.bot.cogs.equipment_cog import equip_choices

    def g(item_id, rarity, slot=None, forge=0):
        return SimpleNamespace(item_definition=SimpleNamespace(id=item_id), rarity=rarity,
                               forge_level=forge, equipped=slot is not None)

    worn = g(1, "epic", "accessoire_1")
    owned = [g(1, "legendary"), worn, g(1, "epic"), g(1, "epic", forge=2), g(1, "rare"), g(2, "common")]
    kept = [(x.item_definition.id, x.rarity, x.forge_level) for x in equip_choices(owned)]
    assert kept == [(1, "legendary", 0), (1, "epic", 2), (2, "common", 0)]
