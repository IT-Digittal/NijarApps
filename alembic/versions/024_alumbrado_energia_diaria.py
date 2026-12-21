"""Alumbrado: consumo diario y horario de cada cuadro medido por la telegestión WeLight.

Revision ID: 024_alumbrado_energia_diaria
Revises: 023_agua_telecontrol
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "024_alumbrado_energia_diaria"
down_revision: Union[str, None] = "023_agua_telecontrol"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "alumbrado_energia_diaria",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("cuadro_codigo", sa.String(20), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("welight_id", sa.Integer(), nullable=True),
        sa.Column("kwh", sa.Numeric(12, 3), nullable=True),
        sa.Column("kvarh", sa.Numeric(12, 3), nullable=True),
        sa.Column("horas", sa.JSON(), nullable=True),
        sa.Column("horas_encendido", sa.Numeric(4, 1), nullable=True),
        sa.Column("origen", sa.String(20), nullable=False, server_default="welight"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("cuadro_codigo", "fecha", name="uq_alumbrado_energia_cuadro_dia"),
    )
    op.create_index(
        "ix_alumbrado_energia_diaria_cuadro_codigo", "alumbrado_energia_diaria", ["cuadro_codigo"]
    )
    op.create_index("ix_alumbrado_energia_fecha", "alumbrado_energia_diaria", ["fecha"])


def downgrade() -> None:
    op.drop_index("ix_alumbrado_energia_fecha", table_name="alumbrado_energia_diaria")
    op.drop_index(
        "ix_alumbrado_energia_diaria_cuadro_codigo", table_name="alumbrado_energia_diaria"
    )
    op.drop_table("alumbrado_energia_diaria")
