from dataclasses import dataclass, field

from app.domain.value_objects.party_battle_turn_log import PartyBattleTurnLog
from app.domain.value_objects.player_contribution import PlayerContribution


@dataclass
class PartyBattleResult:
    victory: bool
    turns: int
    mob_name: str
    mob_image_name: str
    mob_remaining_hp: int
    surviving_players: list[str]
    defeated_players: list[str]
    xp_gained: int
    gold_gained: int
    summary: str
    turn_logs: list[PartyBattleTurnLog]
    contributions: list[PlayerContribution] = field(default_factory=list)
    #: Un résultat par ennemi, dans l'ordre de la formation :
    #: {code, name, max_hp, remaining_hp, defeated}.
    enemies: list[dict] = field(default_factory=list)
    #: Combat de zone gagné à plusieurs (05/12/2026) : force « seul » de chaque
    #: survivant (`solo_strength`) et soigneurs (`healers`) — base du partage de l'or.
    solo_strength: dict = field(default_factory=dict)
    healers: list = field(default_factory=list)