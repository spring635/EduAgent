"""add goal frozen outline (Phase 1.1 plan-first)

Revision ID: 20260822_1700
Revises: 20260809_1620
Create Date: 2026-08-22

Learning goals can freeze a confirmed planning outline:
``plan_outline`` holds the ``goal.frozen_outline.v1`` envelope (plan +
outline_hash + confirmed_at), ``outline_hash`` is a queryable copy of the
anchor hash, and ``outline_frozen_at`` records the confirmation instant.
Generation tasks snapshot the frozen outline at creation and replay it in the
planning stage instead of re-planning.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260822_1700"
down_revision: str | Sequence[str] | None = "20260809_1620"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("learning_goal") as batch_op:
        batch_op.add_column(sa.Column("plan_outline", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("outline_hash", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("outline_frozen_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("learning_goal") as batch_op:
        batch_op.drop_column("outline_frozen_at")
        batch_op.drop_column("outline_hash")
        batch_op.drop_column("plan_outline")
