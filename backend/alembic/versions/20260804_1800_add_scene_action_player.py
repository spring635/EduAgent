"""add scene, action and player progress persistence

Revision ID: 20260804_1800
Revises: 20260803_1710
Create Date: 2026-08-04

阶段 10 Scene/Action/Web Player 持久化（设计稿 docs/designs/stage10-scene-action-web-player-schema-v1.md）：
- scene：稳定 Scene 身份（课程内 scene_id 唯一）+ active revision 指针（A→B→A 原子回滚）；
- scene_revision：append-only 内容 revision（内容快照 + 治理状态，revision_hash 只覆盖内容身份）；
- scene_action：append-only Action revision（绑定 scene_revision_hash，revision 不匹配拒绝执行）；
- scene_player_progress：按 (user_id, course_id, scene_id) 的用户播放进度（幂等恢复 + generation 防旧响应）；
- 仅使用纯 SQLAlchemy 约束（CheckConstraint/UniqueConstraint/Index），不含 raw-SQL trigger
  （PostgreSQL 方言等价性未认证，不新增该风险面）；
- 幂等回填：无（旧课程投影按需实时适配，不落库）。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260804_1800"
down_revision: str | Sequence[str] | None = "20260803_1710"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"
SCENE_TYPE_CHECK = "scene_type IN ('lecture', 'quiz', 'interactive', 'pbl_lite')"
EXECUTION_MODE_CHECK = (
    "execution_mode IN ('real_provider', 'offline_rule', 'seed', 'mock', "
    "'fallback', 'human_authored', 'unknown')"
)
PROVIDER_ROLE_CHECK = (
    "provider_role IN ('generation', 'embedding', 'reranker', 'parser', 'media', 'none')"
)
PROGRESS_STATUS_CHECK = (
    "status IN ('NOT_STARTED', 'PLAYING', 'PAUSED', 'COMPLETED', 'ERROR', 'TERMINAL')"
)


def upgrade() -> None:
    op.create_table(
        "scene",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="scene.persistence.v1",
            nullable=False,
        ),
        sa.Column("scene_id", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("active_revision_id", sa.Integer(), nullable=True),
        sa.Column("legacy", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_scene_scope"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scene_id", name="uq_scene_scene_id"),
    )
    op.create_index("ix_scene_course_id", "scene", ["course_id"], unique=False)
    op.create_index("ix_scene_active_revision_id", "scene", ["active_revision_id"], unique=False)

    op.create_table(
        "scene_revision",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="scene.revision.persistence.v1",
            nullable=False,
        ),
        sa.Column("scene_id", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("revision_hash", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("scene_type", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("chapter_key", sa.String(length=64), nullable=True),
        sa.Column("learning_objectives", sa.JSON(), nullable=True),
        sa.Column("knowledge_point_key", sa.String(length=128), nullable=True),
        sa.Column("blocks", sa.JSON(), nullable=False),
        sa.Column("actions", sa.JSON(), nullable=True),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("formal_gate_refs", sa.JSON(), nullable=True),
        sa.Column("audit_status", sa.String(length=32), nullable=False),
        sa.Column("validator_version", sa.String(length=64), nullable=False),
        sa.Column("stale", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "governance_revision",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("legacy", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("legacy_from", sa.String(length=64), nullable=True),
        sa.Column("operator", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_scene_revision_scope"),
        sa.CheckConstraint(SCENE_TYPE_CHECK, name="ck_scene_revision_type"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_scene_revision_exec_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_scene_revision_provider_role"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["scene_id"], ["scene.scene_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scene_id", "revision_no", name="uq_scene_revision_no"),
        sa.UniqueConstraint("scene_id", "revision_hash", name="uq_scene_revision_hash"),
    )
    op.create_index("ix_scene_revision_course_id", "scene_revision", ["course_id"], unique=False)
    op.create_index("ix_scene_revision_scene_id", "scene_revision", ["scene_id"], unique=False)
    op.create_index("ix_scene_revision_hash", "scene_revision", ["revision_hash"], unique=False)

    op.create_table(
        "scene_action",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="action.persistence.v1",
            nullable=False,
        ),
        sa.Column("scene_id", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("action_id", sa.String(length=64), nullable=False),
        sa.Column("scene_revision_hash", sa.String(length=64), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("bind_block_id", sa.String(length=64), nullable=True),
        sa.Column("canonical_source_anchor", sa.JSON(), nullable=True),
        sa.Column("knowledge_insufficient", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("operator", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_scene_action_scope"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_scene_action_exec_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_scene_action_provider_role"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["scene_id"], ["scene.scene_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "scene_id", "action_id", "scene_revision_hash", name="uq_scene_action_id_rev"
        ),
    )
    op.create_index("ix_scene_action_scene_id", "scene_action", ["scene_id"], unique=False)
    op.create_index("ix_scene_action_course_id", "scene_action", ["course_id"], unique=False)
    op.create_index(
        "ix_scene_action_rev_hash",
        "scene_action",
        ["scene_id", "scene_revision_hash"],
        unique=False,
    )

    op.create_table(
        "scene_player_progress",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="player.progress.persistence.v1",
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("scene_id", sa.String(length=64), nullable=False),
        sa.Column("scene_revision_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_action_position", sa.Integer(), nullable=False),
        sa.Column("last_block_id", sa.String(length=64), nullable=True),
        sa.Column("generation", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_scene_progress_scope"),
        sa.CheckConstraint(PROGRESS_STATUS_CHECK, name="ck_scene_progress_status"),
        sa.CheckConstraint(EXECUTION_MODE_CHECK, name="ck_scene_progress_exec_mode"),
        sa.CheckConstraint(PROVIDER_ROLE_CHECK, name="ck_scene_progress_provider_role"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "course_id",
            "scene_id",
            "idempotency_key",
            name="uq_scene_progress_idem",
        ),
    )
    op.create_index(
        "ix_scene_progress_user_scene",
        "scene_player_progress",
        ["user_id", "course_id", "scene_id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_player_progress_user_id",
        "scene_player_progress",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_player_progress_course_id",
        "scene_player_progress",
        ["course_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_scene_player_progress_course_id", table_name="scene_player_progress")
    op.drop_index("ix_scene_player_progress_user_id", table_name="scene_player_progress")
    op.drop_index("ix_scene_progress_user_scene", table_name="scene_player_progress")
    op.drop_table("scene_player_progress")
    op.drop_index("ix_scene_action_course_id", table_name="scene_action")
    op.drop_index("ix_scene_action_rev_hash", table_name="scene_action")
    op.drop_index("ix_scene_action_scene_id", table_name="scene_action")
    op.drop_table("scene_action")
    op.drop_index("ix_scene_revision_hash", table_name="scene_revision")
    op.drop_index("ix_scene_revision_scene_id", table_name="scene_revision")
    op.drop_index("ix_scene_revision_course_id", table_name="scene_revision")
    op.drop_table("scene_revision")
    op.drop_index("ix_scene_active_revision_id", table_name="scene")
    op.drop_index("ix_scene_course_id", table_name="scene")
    op.drop_table("scene")
