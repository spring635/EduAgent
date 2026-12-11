"""add truth-label fields to review_log

Revision ID: 20260804_1900
Revises: 20260804_1800
Create Date: 2026-08-04

阶段 11A 真值标签整改（docs/designs/stage11a-truth-label-matrix.md §4.2）：
- review_log（append-only 复习日志，真人操作产生）补 execution_mode / provider_role 两列，
  默认 human_authored + none（与全局 EXECUTION_MODES / PROVIDER_ROLES 枚举一致）；
- 旧行以 server_default 直接可读，不回填逻辑变化；失败走 Alembic 回滚，不留半状态；
- 仅 op.add_column：SQLite 下对已有表加 CheckConstraint 需 recreate 表，
  会破坏挂载于 review_schedule_snapshot / review_log 的 scope_guard 与
  immutability 触发器（20260803_1500 创建）。遵循阶段 4 给 generation_task
  加列的先例（20260730_1100 纯 add_column 无约束），模型层亦不加新约束，
  枚举完整性由复习日志写入路径显式固定（human_authored + none）。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260804_1900"
down_revision: str | Sequence[str] | None = "20260804_1800"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "review_log",
        sa.Column(
            "execution_mode",
            sa.String(length=32),
            server_default="human_authored",
            nullable=False,
        ),
    )
    op.add_column(
        "review_log",
        sa.Column(
            "provider_role",
            sa.String(length=16),
            server_default="none",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("review_log", "provider_role")
    op.drop_column("review_log", "execution_mode")
