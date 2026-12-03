"""Cases de stats de l'arbre en 3 paliers, points spéciaux de /stats

Revision ID: a4d8e2b6c913
Revises: e2a7c4f9b315
Create Date: 2026-12-03 21:00:00

Demandes de l'auteur (03/12/2026) :

• Arbre : une case de stat coûtait 3 points pour UN niveau (« 1 % d'attaque
  pour 3 points ») ; elle a désormais 3 paliers d'1 point (0,5 % chacun).
  Une case déjà prise (niveau 1, 3 points) devient une case à 3/3 : mêmes
  points dépensés, rien à rembourser.

• /stats : un point SPÉCIAL tous les 10 niveaux, pour les stats secondaires.
  Les points disponibles se déduisent du niveau (niveau // 10 − dépensés) :
  seuls les points PLACÉS sont stockés, une colonne par stat.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "a4d8e2b6c913"
down_revision: Union[str, Sequence[str], None] = "e2a7c4f9b315"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Cases de stats passées à 3 paliers (liste figée au 03/12/2026).
CONVERTED = (
    "passif_1",
    "passif_4",
    "passif_5",
    "passif_6",
    "passif_7",
    "passif_8",
    "passif_9",
    "stat_1",
    "actif_1",
    "actif_2",
    "actif_3",
    "actif_6",
    "actif_7",
    "actif_8",
    "actif_9",
    "actif_10",
    "actif_11",
    "stat_3",
    "stat_4",
    "stat_7",
    "stat_8",
    "stat_9",
    "stat_10",
    "stat_2",
    "stat_6",
    "passif_2",
    "passif_10",
    "type_1_8",
    "type_1_10",
    "type_1_1",
    "type_1_2",
    "type_1_4",
    "type_1_5",
    "type_1_7",
    "type_1_9",
    "type_1_12",
    "type_1_13",
    "type_1_14",
    "type_1_15",
    "passif_13",
    "passif_15",
    "passif_17",
    "passif_18",
    "passif_3",
    "passif_19",
    "passif_21",
    "passif_22",
    "passif_23",
    "passif_24",
    "passif_26",
    "passif_27",
)

SPECIAL_COLUMNS = (
    "special_crit_chance", "special_crit_damage", "special_dodge",
    "special_mana_max", "special_mana_regeneration", "special_hp_regeneration",
)


def _in_list() -> str:
    return ", ".join(f"'{code}'" for code in CONVERTED)


def upgrade() -> None:
    op.execute(
        "UPDATE player_skill_allocations SET level = 3 "
        f"WHERE level = 1 AND skill_code IN ({_in_list()})"
    )
    with op.batch_alter_table("player_progressions") as batch:
        for column in SPECIAL_COLUMNS:
            batch.add_column(sa.Column(column, sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("player_progressions") as batch:
        for column in SPECIAL_COLUMNS:
            batch.drop_column(column)
    # Retour à une case d'un niveau à 3 points : une case complète redevient
    # prise ; une case entamée (1 ou 2 paliers) est retirée, ses points perdus
    # (pas de remboursement automatique en arrière).
    op.execute(f"UPDATE player_skill_allocations SET level = 1 WHERE level = 3 AND skill_code IN ({_in_list()})")
    op.execute(f"DELETE FROM player_skill_allocations WHERE level = 2 AND skill_code IN ({_in_list()})")
