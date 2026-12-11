"""restore the released Stage 12B content release ledger

Revision ID: 20260805_1100
Revises: 20260805_1000
Create Date: 2026-08-05

``20260805_1100`` was already released by Stage 12B with this physical
meaning.  A later Stage 14 branch reused the revision id for
``export_artifact``; that conflicting meaning is reconciled by 1105 instead.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260805_1100"
down_revision: str | None = "20260805_1000"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "content_release",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("release_key", sa.String(length=160), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("knowledge_base_version", sa.String(length=255), nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=True),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("published_by", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason_code", sa.String(length=128), nullable=True),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("formal_gate_refs", sa.JSON(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["index_version_id"],
            ["index_version.id"],
        ),
        sa.ForeignKeyConstraint(
            ["published_by"],
            ["user_account.id"],
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by"],
            ["user_account.id"],
        ),
        sa.CheckConstraint(
            "status IN ('published', 'revoked')",
            name="ck_content_release_status",
        ),
        sa.CheckConstraint(
            "data_scope IN ('test', 'demo', 'formal')",
            name="ck_content_release_scope",
        ),
        sa.CheckConstraint(
            "length(trim(release_key)) BETWEEN 1 AND 160",
            name="ck_content_release_key",
        ),
        sa.CheckConstraint(
            "length(trim(knowledge_base_id)) BETWEEN 1 AND 128",
            name="ck_content_release_kb",
        ),
        sa.CheckConstraint(
            "(status = 'published' AND revoked_at IS NULL) "
            "OR (status = 'revoked' AND revoked_at IS NOT NULL)",
            name="ck_content_release_revoke_state",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "release_key",
            name="uq_content_release_key",
        ),
    )
    op.create_index(
        "ix_content_release_kb_scope_status",
        "content_release",
        ["knowledge_base_id", "data_scope", "status"],
        unique=False,
    )
    op.create_index(
        "ix_content_release_index_version_id",
        "content_release",
        ["index_version_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_content_release_index_version_id",
        table_name="content_release",
    )
    op.drop_index(
        "ix_content_release_kb_scope_status",
        table_name="content_release",
    )
    op.drop_table("content_release")
