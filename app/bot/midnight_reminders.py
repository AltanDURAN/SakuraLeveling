"""Rappels de minuit (03/12/2026, demande de l'auteur) : la case de l'Avent
dans #événements, la jauge de l'offrande dans le général.

Un rappel par jour de Paris, posté pendant la première heure de la journée
(un bot arrêté à minuit ne rattrape pas son rappel à 15 h). Le jour déjà
rappelé est retenu en base (`seasonal_announcements`, clé `<nom>:<jour>`) :
un redémarrage ne le reposte pas."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.infrastructure.db.repositories.seasonal_repository import SeasonalRepository
from app.infrastructure.db.session import get_db_session

PARIS = ZoneInfo("Europe/Paris")
#: Le rappel part pendant cette heure-là (heure de Paris).
HOUR = 0


def due_key(name: str, now: datetime | None = None) -> str | None:
    """La clé du rappel de ce jour s'il faut le poster maintenant, sinon None."""
    local = (now or datetime.now(UTC)).astimezone(PARIS)
    if local.hour != HOUR:
        return None
    key = f"{name}:{local.date().isoformat()}"
    with get_db_session() as session:
        if key in SeasonalRepository(session).announced():
            return None
    return key


def mark(key: str, channel_id: int | None = None, message_id: int | None = None) -> None:
    with get_db_session() as session:
        SeasonalRepository(session).mark_announced(key, channel_id, message_id)
        session.commit()                   # la session ne valide pas seule
