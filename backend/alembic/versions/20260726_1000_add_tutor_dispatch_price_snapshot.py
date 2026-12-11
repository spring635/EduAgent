"""add tutor dispatch price snapshot

Revision ID: 20260726_1000
Revises: 20260726_0900
Create Date: 2026-07-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260726_1000"
down_revision: str | None = "20260726_0900"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tutor_provider_dispatch",
        sa.Column("input_cny_per_million_tokens", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "tutor_provider_dispatch",
        sa.Column("output_cny_per_million_tokens", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tutor_provider_dispatch", "output_cny_per_million_tokens")
    op.drop_column("tutor_provider_dispatch", "input_cny_per_million_tokens")
