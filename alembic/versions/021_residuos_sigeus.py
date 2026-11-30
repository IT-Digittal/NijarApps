"""Residuos reales de siGEUS: recogidas diarias y metadatos de contenedores.

Revision ID: 021_residuos_sigeus
Revises: 020_normativa_municipal
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "021_residuos_sigeus"
down_revision: Union[str, None] = "020_normativa_municipal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("residuos_contenedores", sa.Column("metadatos", sa.JSON(), nullable=True))
    op.create_table(
        "residuos_recogidas_diarias",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("recogidas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contenedores", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("kg_total", sa.Numeric(12, 1), nullable=False, server_default="0"),
        sa.Column("recogidas_pesadas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pesadas_negativas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sin_asociar", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("vehiculos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detalle", sa.JSON(), nullable=True),
        sa.Column("origen", sa.String(20), nullable=False, server_default="sigeus"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_residuos_recogidas_diarias_fecha", "residuos_recogidas_diarias", ["fecha"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_residuos_recogidas_diarias_fecha", table_name="residuos_recogidas_diarias")
    op.drop_table("residuos_recogidas_diarias")
    op.drop_column("residuos_contenedores", "metadatos")
