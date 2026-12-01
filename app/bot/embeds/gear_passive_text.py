"""Le passif d'une pièce, en clair (01/12/2026, demande de l'auteur).

Avant, le joueur ne voyait que le NOM du passif (`/equipement_liste`) ; ce
qu'il fait n'était écrit que dans `/bestiaire monstres`, sur la page du
monstre qui porte la pièce. Une seule mise en forme pour `/equipement_liste`,
le récapitulatif de combat et `/equiper`."""

from __future__ import annotations

from app.domain.services.gear_passives import get_passive
from app.domain.services.gear_service import PASSIVE_MIN_RARITY, RARITY_LABELS, passive_active


def passive_line(passive_code: str | None, rarity: str, *, piece: str | None = None) -> str | None:
    """« ✨ **Nom** (pièce) — ce qu'il fait », ou 🔒 tant que la pièce est
    sous l'épique ; None si la pièce n'a pas de passif."""
    passive = get_passive(passive_code or "")
    if passive is None:
        return None
    who = f" ({piece})" if piece else ""
    if passive_active(rarity):
        return f"✨ **{passive.name}**{who} — {passive.full_description}"
    level = RARITY_LABELS[PASSIVE_MIN_RARITY].lower()
    return f"🔒 **{passive.name}**{who} — s'éveille dès la rareté {level} : {passive.full_description}"
