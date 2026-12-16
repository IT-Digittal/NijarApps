"""Telecontrol del agua (Aqualia): catálogo de puntos y lecturas de sus señales.

Revision ID: 023_agua_telecontrol
Revises: 022_residuos_entradas_planta
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "023_agua_telecontrol"
down_revision: Union[str, None] = "022_residuos_entradas_planta"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agua_puntos",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("codigo", sa.String(80), nullable=False),
        sa.Column("nombre", sa.String(200), nullable=False, server_default=""),
        sa.Column("tipo", sa.String(40), nullable=False, server_default="otro"),
        sa.Column("latitud", sa.Float(), nullable=True),
        sa.Column("longitud", sa.Float(), nullable=True),
        sa.Column("variables", sa.JSON(), nullable=True),
        sa.Column("origen", sa.String(30), nullable=False, server_default="aqualia"),
        sa.Column("metadatos", sa.JSON(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_agua_puntos_codigo", "agua_puntos", ["codigo"], unique=True)
    op.create_index("ix_agua_puntos_tipo", "agua_puntos", ["tipo"])

    op.create_table(
        "agua_lecturas",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("punto_codigo", sa.String(80), nullable=False),
        sa.Column("variable", sa.String(40), nullable=False),
        sa.Column("valor", sa.Float(), nullable=False),
        sa.Column("momento", sa.DateTime(timezone=True), nullable=False),
        sa.Column("unidad", sa.String(20), nullable=False, server_default=""),
        sa.Column("calidad", sa.String(20), nullable=True),
        sa.Column(
            "recibido_en", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "punto_codigo", "variable", "momento", name="uq_agua_lecturas_clave"
        ),
    )
    op.create_index("ix_agua_lecturas_punto_codigo", "agua_lecturas", ["punto_codigo"])
    op.create_index("ix_agua_lecturas_momento", "agua_lecturas", ["momento"])


def downgrade() -> None:
    op.drop_index("ix_agua_lecturas_momento", table_name="agua_lecturas")
    op.drop_index("ix_agua_lecturas_punto_codigo", table_name="agua_lecturas")
    op.drop_table("agua_lecturas")
    op.drop_index("ix_agua_puntos_tipo", table_name="agua_puntos")
    op.drop_index("ix_agua_puntos_codigo", table_name="agua_puntos")
    op.drop_table("agua_puntos")
