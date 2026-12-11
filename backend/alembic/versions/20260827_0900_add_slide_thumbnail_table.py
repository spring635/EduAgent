"""add course_slide_thumbnail table

Revision ID: 20260827_0900
Revises: 20260822_1800
Create Date: 2026-08-27

为幻灯片缩略图功能新增 course_slide_thumbnail 表，按 course_id + slide_no
唯一约束，content_hash 用于缓存判断。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260827_0900"
down_revision: str | Sequence[str] | None = "20260822_1800"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "course_slide_thumbnail",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("slide_no", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False, server_default="400"),
        sa.Column("height", sa.Integer(), nullable=False, server_default="225"),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["course.id"],
            ondelete="CASCADE",
            name="fk_course_slide_thumbnail_course_id",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "course_id",
            "slide_no",
            name="uq_course_slide_thumbnail",
        ),
    )
    op.create_index(
        "ix_course_slide_thumbnail_course_id",
        "course_slide_thumbnail",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_course_slide_thumbnail_slide_no",
        "course_slide_thumbnail",
        ["slide_no"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_course_slide_thumbnail_slide_no",
        table_name="course_slide_thumbnail",
    )
    op.drop_index(
        "ix_course_slide_thumbnail_course_id",
        table_name="course_slide_thumbnail",
    )
    op.drop_table("course_slide_thumbnail")
