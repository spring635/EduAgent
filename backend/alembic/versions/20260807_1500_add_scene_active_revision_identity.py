"""add FK + identity guard for scene.active_revision_id

Revision ID: 20260807_1500
Revises: 20260805_1400
Create Date: 2026-08-07

阶段 9–14 整改（审查 #2，P0）：`scene.active_revision_id` 此前没有外键/身份约束，
课程 A 的指针可以指向课程 B 的 revision，读取时直接返回他课内容（跨课程泄漏）。

本迁移：
- 清理存量脏指针：`scene.active_revision_id` 指向的 revision 若不存在，或
  revision 的 course_id/scene_id/data_scope 与 scene 稳定身份不一致，一律置 NULL
  （fail-closed：宁可无 active revision，也不允许跨身份投影）。
- 为 `scene.active_revision_id` 添加 ForeignKey → `scene_revision.id`。
- SQLite 加 FK 需 batch recreate；scene 表无 raw-SQL 触发器（1800 迁移已声明
  仅使用纯 SQLAlchemy 约束），batch recreate 安全。
- 服务层读取强校验在 scene_service.load_active_scene 中实施（本迁移只负责
  数据与约束层）。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260807_1500"
down_revision: str | Sequence[str] | None = "20260805_1400"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _clean_cross_identity_pointers() -> None:
    """把指向不存在或跨身份 revision 的 active 指针置 NULL。

    fail-closed 原则：无法证明指向正确时宁可丢弃 active 指针（读取方按
    "scene has no active revision" 处理），也不返回他课内容。
    """
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT s.id, s.course_id, s.scene_id, s.data_scope, s.active_revision_id "
            "FROM scene s WHERE s.active_revision_id IS NOT NULL"
        )
    ).fetchall()
    for row in rows:
        scene_id, course_id, scene_key, data_scope, active_revision_id = (
            row.id,
            row.course_id,
            row.scene_id,
            row.data_scope,
            row.active_revision_id,
        )
        rev = conn.execute(
            sa.text(
                "SELECT course_id, scene_id, data_scope FROM scene_revision WHERE id = :rid"
            ),
            {"rid": active_revision_id},
        ).fetchone()
        if rev is None or not (
            rev.course_id == course_id
            and rev.scene_id == scene_key
            and rev.data_scope == data_scope
        ):
            conn.execute(
                sa.text(
                    "UPDATE scene SET active_revision_id = NULL WHERE id = :sid"
                ),
                {"sid": scene_id},
            )


def upgrade() -> None:
    _clean_cross_identity_pointers()
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("scene", recreate="always") as batch_op:
            batch_op.create_foreign_key(
                "fk_scene_active_revision_id",
                "scene_revision",
                ["active_revision_id"],
                ["id"],
                ondelete="SET NULL",
            )
    else:
        op.create_foreign_key(
            "fk_scene_active_revision_id",
            "scene",
            "scene_revision",
            ["active_revision_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("scene", recreate="always") as batch_op:
            batch_op.drop_constraint("fk_scene_active_revision_id", type_="foreignkey")
    else:
        op.drop_constraint(
            "fk_scene_active_revision_id", "scene", type_="foreignkey"
        )
