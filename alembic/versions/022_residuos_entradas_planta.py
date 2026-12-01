"""Descargas de residuos en planta (siGEUS · Plantas → Entradas): toneladas reales.

Revision ID: 022_residuos_entradas_planta
Revises: 021_residuos_sigeus
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "022_residuos_entradas_planta"
down_revision: Union[str, None] = "021_residuos_sigeus"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "residuos_recogidas_diarias", sa.Column("kg_planta", sa.Numeric(12, 1), nullable=True)
    )
    op.add_column(
        "residuos_recogidas_diarias", sa.Column("descargas_planta", sa.Integer(), nullable=True)
    )
    op.create_table(
        "residuos_entradas_planta",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("sigeus_id", sa.Integer(), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("descarga", sa.DateTime(timezone=True), nullable=True),
        sa.Column("inicio", sa.DateTime(timezone=True), nullable=True),
        sa.Column("vehiculo_id", sa.Integer(), nullable=True),
        sa.Column("matricula", sa.String(30), nullable=False, server_default=""),
        sa.Column("tipo_vehiculo", sa.String(60), nullable=False, server_default=""),
        sa.Column("fraccion", sa.String(20), nullable=True),
        sa.Column("residuo", sa.String(80), nullable=False, server_default=""),
        sa.Column("ler", sa.String(20), nullable=False, server_default=""),
        sa.Column("planta", sa.String(120), nullable=False, server_default=""),
        sa.Column("kg_planta", sa.Numeric(12, 1), nullable=False, server_default="0"),
        sa.Column("kg_ruta", sa.Numeric(12, 1), nullable=False, server_default="0"),
        sa.Column("levantamientos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ruta", sa.String(120), nullable=False, server_default=""),
        sa.Column("desviacion_pct", sa.Numeric(8, 2), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_residuos_entradas_planta_sigeus_id",
        "residuos_entradas_planta",
        ["sigeus_id"],
        unique=True,
    )
    op.create_index("ix_residuos_entradas_planta_fecha", "residuos_entradas_planta", ["fecha"])
    op.create_index(
        "ix_residuos_entradas_planta_fraccion", "residuos_entradas_planta", ["fraccion"]
    )


def downgrade() -> None:
    op.drop_index("ix_residuos_entradas_planta_fraccion", table_name="residuos_entradas_planta")
    op.drop_index("ix_residuos_entradas_planta_fecha", table_name="residuos_entradas_planta")
    op.drop_index("ix_residuos_entradas_planta_sigeus_id", table_name="residuos_entradas_planta")
    op.drop_table("residuos_entradas_planta")
    op.drop_column("residuos_recogidas_diarias", "descargas_planta")
    op.drop_column("residuos_recogidas_diarias", "kg_planta")
