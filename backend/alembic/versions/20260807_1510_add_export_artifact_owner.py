"""add owner_user_id to export_artifact for download/delete authz

Revision ID: 20260807_1510
Revises: 20260807_1500
Create Date: 2026-08-07

阶段 9–14 整改（审查 #3，P0）：`GET/DELETE /courses/exports/{artifact_uuid}`
此前完全没有鉴权、属主或课程权限检查，一旦 URL 泄漏即可匿名下载/删除
PPTX、离线包与音频。

本迁移：
- 为 export_artifact 增加 `owner_user_id`（可空，兼容存量行；存量行按
  fail-closed 处理：无属主时仅 admin / 课程属主可删）。
- 删除/下载权限在 API 层强制（exports.py），本迁移只负责数据列与 FK。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260807_1510"
down_revision: str | Sequence[str] | None = "20260807_1500"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "export_artifact",
        sa.Column("owner_user_id", sa.Integer(), nullable=True),
    )
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("export_artifact", recreate="always") as batch_op:
            batch_op.create_foreign_key(
                "fk_export_artifact_owner_user_id",
                "user_account",
                ["owner_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
    else:
        op.create_foreign_key(
            "fk_export_artifact_owner_user_id",
            "export_artifact",
            "user_account",
            ["owner_user_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(
        "ix_export_artifact_owner_user_id",
        "export_artifact",
        ["owner_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_export_artifact_owner_user_id", table_name="export_artifact")
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("export_artifact", recreate="always") as batch_op:
            batch_op.drop_constraint(
                "fk_export_artifact_owner_user_id", type_="foreignkey"
            )
    else:
        op.drop_constraint(
            "fk_export_artifact_owner_user_id", "export_artifact", type_="foreignkey"
        )
    op.drop_column("export_artifact", "owner_user_id")
