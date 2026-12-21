"""Alumbrado: facturación real y teórica de WeLight por cuadro y día.

Revision ID: 025_alumbrado_facturacion
Revises: 024_alumbrado_energia_diaria
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "025_alumbrado_facturacion"
down_revision: Union[str, None] = "024_alumbrado_energia_diaria"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("alumbrado_energia_diaria", sa.Column("coste", sa.Numeric(12, 2)))
    op.add_column("alumbrado_energia_diaria", sa.Column("coste_teorico", sa.Numeric(12, 2)))


def downgrade() -> None:
    op.drop_column("alumbrado_energia_diaria", "coste_teorico")
    op.drop_column("alumbrado_energia_diaria", "coste")
