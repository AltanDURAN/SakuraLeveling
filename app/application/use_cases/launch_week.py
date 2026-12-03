"""Semaine de lancement (03/12/2026, demande de l'auteur) : chaque jour
jusqu'au mardi 8 décembre inclus, tout joueur a au moins un Jeton de
réinitialisation d'arbre et un Parchemin d'oubli — de quoi essayer une
orientation, puis une autre, avant de s'y tenir.

Une recharge, pas un cadeau qui s'accumule : on complète jusqu'à 1, jamais
au-delà. Un objet déjà dans l'inventaire (acheté chez Sorn, gardé d'hier)
n'en fait pas recevoir un second."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.db.models.player_model import PlayerModel
from app.infrastructure.db.repositories.inventory_repository import InventoryRepository
from app.infrastructure.db.repositories.item_repository import ItemRepository
from app.infrastructure.db.unit_of_work import atomic

PARIS = ZoneInfo("Europe/Paris")
#: Dernier jour de recharge (jour de Paris, compris) : 7 jours après la sortie.
REFILL_UNTIL = date(2026, 12, 8)
#: Ce que la recharge complète, à un exemplaire chacun.
REFILL_ITEMS = ("jeton_arbre", "parchemin_oubli")


def refill_day(now: datetime | None = None) -> date | None:
    """Le jour de Paris si la recharge vaut encore, sinon None."""
    today = (now or datetime.now(UTC)).astimezone(PARIS).date()
    return today if today <= REFILL_UNTIL else None


def refill(session: Session) -> int:
    """Complète chaque joueur à un exemplaire de chaque objet. Renvoie le
    nombre d'objets donnés."""
    items = ItemRepository(session)
    inventory = InventoryRepository(session)
    wanted = [item for item in (items.get_by_code(code) for code in REFILL_ITEMS) if item is not None]
    given = 0
    with atomic(session):
        for player_id in session.execute(select(PlayerModel.id)).scalars():
            owned = {entry.item_definition.id: entry.quantity
                     for entry in inventory.list_by_player_id(player_id)}
            for item in wanted:
                if owned.get(item.id, 0) < 1:
                    inventory.add_item(player_id, item.id, 1, commit=False)
                    given += 1
    return given
