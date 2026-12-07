"""Récapitulatif d'un combat de zone (07/12/2026, décisions de l'auteur) : l'or
reçu, puis d'où il vient (limitation par rang, bonus personnel) ; l'XP sur une
autre ligne, avec ses bonus."""

from app.bot.embeds.battle_summary_embeds import _gold_line, _xp_line
from app.domain.value_objects.player_reward import PlayerReward


def _reward(**kw) -> PlayerReward:
    return PlayerReward(player_id=1, user_id=1, name="A", avatar_url="", **kw)


def test_or_aide_et_bonus():
    line = _gold_line(_reward(gold=51, xp=0, gold_adjust=3, gold_bonus=6))
    assert line.endswith("**51** or  (+3 aidé · +6 bonus)")


def test_or_limite():
    assert _gold_line(_reward(gold=27, xp=0, gold_adjust=-10)).endswith("**27** or  (−10 limité)")


def test_or_sans_detail():
    assert _gold_line(_reward(gold=40, xp=0)).endswith("**40** or")


def test_xp_bonus_et_bonus_debutant():
    line = _xp_line(_reward(gold=0, xp=470, xp_bonus=20, xp_newcomer=150, newcomer_bonus=True))
    assert line == "⭐ **470** XP  (+20 bonus · +150 bonus débutant)"
