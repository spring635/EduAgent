"""align orm index declarations with database baseline

Revision ID: 20260803_1650
Revises: 20260803_1600
Create Date: 2026-08-03

阶段 9 迁移基线清理（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
- 补齐既有数据库缺少的 `review_session.course_id` 索引
  （ORM 声明 index=True，但 20260803_1500 创建 review_session 时未建该索引）；
- `generation_task` 的 deadline / lease / idempotency 索引已在
  20260730_1100 迁移中建于数据库（unique index 形态），本迁移不重复建、
  不修改既有已发布迁移；ORM 声明已在 app/models/generation.py 中对齐
  （Index(unique=True) 与 index=True），由 alembic check 验证归零。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260803_1650"
down_revision: str | Sequence[str] | None = "20260803_1600"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {
        index["name"] for index in inspector.get_indexes("review_session")
    }
    # 幂等：目标库若已存在该索引（如 ORM create_all 生成的库）则跳过，避免 "index already exists"
    if "ix_review_session_course_id" not in existing:
        op.create_index(
            "ix_review_session_course_id",
            "review_session",
            ["course_id"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {
        index["name"] for index in inspector.get_indexes("review_session")
    }
    if "ix_review_session_course_id" in existing:
        op.drop_index("ix_review_session_course_id", table_name="review_session")
