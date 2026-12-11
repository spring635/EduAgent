"""Stage 10 Scene/Action/Player Progress 持久化模型（20260804_1800）。

设计依据：docs/designs/stage10-scene-action-web-player-schema-v1.md
持久化模式仿阶段 9 typed_content_block：
- `scene`：稳定 Scene 身份（课程内 scene_id 唯一）+ active revision 指针
  （A→B→A 原子回滚 = 只改指针，不删 revision 行）；
- `scene_revision`：append-only 内容 revision（内容快照 + 治理状态，
  revision_hash 只覆盖内容身份，治理字段走 governance_revision）；
- `scene_action`：append-only Action revision（绑定 scene_revision_hash，
  revision 不匹配拒绝执行）；
- `scene_player_progress`：用户播放进度（幂等恢复 + generation 防旧响应）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.knowledge import DATA_SCOPES

SCENE_CONTRACT_VERSION = "scene.persistence.v1"
SCENE_REVISION_CONTRACT_VERSION = "scene.revision.persistence.v1"
SCENE_ACTION_CONTRACT_VERSION = "action.persistence.v1"
SCENE_PROGRESS_CONTRACT_VERSION = "player.progress.persistence.v1"
SCENE_PLAYER_OUTBOX_CONTRACT_VERSION = "scene.player.outbox.v1"

# 稳定 Scene 身份（不可漂移；服务层跨方言复核）
SCENE_IDENTITY_FIELDS = (
    "course_id",
    "data_scope",
    "scene_id",
    "legacy",
)

SCENE_TYPES = ("lecture", "quiz", "interactive", "pbl_lite")
EXECUTION_MODES = (
    "real_provider",
    "offline_rule",
    "seed",
    "mock",
    "fallback",
    "human_authored",
    "unknown",
)
PROVIDER_ROLES = ("generation", "embedding", "reranker", "parser", "media", "none")
AUDIT_STATUSES = ("pending", "passed", "warning", "rejected")

# 播放器状态机（不可逆终态：COMPLETED / TERMINAL）
PROGRESS_STATUSES = (
    "NOT_STARTED",
    "PLAYING",
    "PAUSED",
    "COMPLETED",
    "ERROR",
    "TERMINAL",
)

# 持久化 outbox 只保存可验证的播放器事件意图；真正投递由显式 dispatcher
# 完成，不能把失败伪装成已送达。
OUTBOX_DELIVERY_STATUSES = ("pending", "delivering", "delivered", "failed")


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class Scene(Base):
    """稳定 Scene 身份表：scene_id 全局唯一（与 Typed Block block_id 同模式），active revision 指针可原子回滚。"""

    __tablename__ = "scene"
    __table_args__ = (
        UniqueConstraint(
            "course_id",
            "data_scope",
            "scene_id",
            name="uq_scene_course_scope_id",
        ),
        # Enables child rows to carry an FK over both their internal key and
        # denormalized public identity; a bare scene_row_id is insufficient.
        UniqueConstraint(
            "id",
            "scene_id",
            "course_id",
            "data_scope",
            name="uq_scene_row_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_scene_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=SCENE_CONTRACT_VERSION,
        server_default=SCENE_CONTRACT_VERSION,
    )
    # `scene_id` 是课程内公开标识；稳定关系使用内部 `id`，避免同名 Scene
    # 在不同课程/作用域之间发生全局碰撞或错误外键关联。
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    # 审查 #2（P0）修复：DB 级 FK → scene_revision.id（迁移 20260807_1500）。
    # use_alter=True：与 scene_revision.scene_id → scene.scene_id 形成循环依赖，
    # 显式标记已知循环让 create_all/drop_all 排序忽略之。
    active_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("scene_revision.id", ondelete="SET NULL", use_alter=True),
        index=True,
    )
    legacy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class SceneRevision(Base):
    """append-only 内容 revision：内容快照 + 治理状态（revision_hash 只覆盖内容身份）。"""

    __tablename__ = "scene_revision"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_row_id", "scene_id", "course_id", "data_scope"],
            [
                "scene.id",
                "scene.scene_id",
                "scene.course_id",
                "scene.data_scope",
            ],
            name="fk_scene_revision_scene_identity",
            ondelete="CASCADE",
        ),
        UniqueConstraint("scene_row_id", "revision_no", name="uq_scene_revision_no"),
        UniqueConstraint("scene_row_id", "revision_hash", name="uq_scene_revision_hash"),
        CheckConstraint(
            "revision_no >= 1",
            name="ck_scene_revision_no",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_scene_revision_scope",
        ),
        CheckConstraint(
            f"scene_type IN ({_quoted(SCENE_TYPES)})",
            name="ck_scene_revision_type",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_scene_revision_exec_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_scene_revision_provider_role",
        ),
        Index("ix_scene_revision_hash", "revision_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=SCENE_REVISION_CONTRACT_VERSION,
        server_default=SCENE_REVISION_CONTRACT_VERSION,
    )
    scene_row_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    # 保留公开 scene_id 以供审计/导出；服务层要求它和 scene_row_id 身份一致。
    scene_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_type: Mapped[str] = mapped_column(String(32), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    chapter_key: Mapped[str | None] = mapped_column(String(64))
    learning_objectives: Mapped[list[str] | None] = mapped_column(JSON)
    knowledge_point_key: Mapped[str | None] = mapped_column(String(128))
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    actions: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    formal_gate_refs: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    audit_status: Mapped[str] = mapped_column(String(32), nullable=False)
    validator_version: Mapped[str] = mapped_column(String(64), nullable=False)
    stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    governance_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    legacy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    legacy_from: Mapped[str | None] = mapped_column(String(64))
    operator: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class SceneAction(Base):
    """append-only Action revision：绑定 scene_revision_hash，revision 不匹配拒绝执行。"""

    __tablename__ = "scene_action"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scene_row_id", "scene_id", "course_id", "data_scope"],
            [
                "scene.id",
                "scene.scene_id",
                "scene.course_id",
                "scene.data_scope",
            ],
            name="fk_scene_action_scene_identity",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "scene_row_id",
            "action_id",
            "scene_revision_hash",
            name="uq_scene_action_id_rev",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_scene_action_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_scene_action_exec_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_scene_action_provider_role",
        ),
        Index("ix_scene_action_rev_hash", "scene_row_id", "scene_revision_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=SCENE_ACTION_CONTRACT_VERSION,
        server_default=SCENE_ACTION_CONTRACT_VERSION,
    )
    scene_row_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    scene_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    action_id: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_revision_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    bind_block_id: Mapped[str | None] = mapped_column(String(64))
    canonical_source_anchor: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    knowledge_insufficient: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    operator: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ScenePlayerProgress(Base):
    """用户播放进度：幂等恢复 + generation 防旧响应（阶段 10 §4）。"""

    __tablename__ = "scene_player_progress"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "idempotency_key",
            name="uq_scene_progress_idem",
        ),
        CheckConstraint(
            f"status IN ({_quoted(PROGRESS_STATUSES)})",
            name="ck_scene_progress_status",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_scene_progress_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_scene_progress_exec_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_scene_progress_provider_role",
        ),
        Index(
            "ix_scene_progress_user_scene_revision",
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=SCENE_PROGRESS_CONTRACT_VERSION,
        server_default=SCENE_PROGRESS_CONTRACT_VERSION,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_revision_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_action_position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_block_id: Mapped[str | None] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ScenePlayerEventOutbox(Base):
    """播放器事件的事务性 outbox。

    ``attempt_no`` 是服务器在同一 Scene/revision/generation 维度内分配的
    事件尝试号；完整 ``idempotency_key`` 因而可审计地包含 Scene revision、
    generation 和 attempt，不能由客户端伪造。``delivery_attempts`` 则是
    transport 重试次数，两者不可混用。
    """

    __tablename__ = "scene_player_event_outbox"
    __table_args__ = (
        # 一个 progress 行只能产生一个 progress_saved 意图；scene interaction
        # 事件没有 progress_id，SQLite/PostgreSQL 都允许多个 NULL。
        UniqueConstraint("progress_id", name="uq_scene_player_outbox_progress"),
        # 客户端重复提交在同一 revision/generation 内只能命中同一 outbox；新
        # revision 或 generation 可以安全复用客户端键。
        UniqueConstraint(
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "event_type",
            "client_idempotency_key",
            name="uq_scene_player_outbox_client_idem",
        ),
        # 服务器分配的 event attempt 在一个播放代际内不可冲突。
        UniqueConstraint(
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "event_type",
            "attempt_no",
            name="uq_scene_player_outbox_attempt",
        ),
        UniqueConstraint("idempotency_key", name="uq_scene_player_outbox_idem"),
        CheckConstraint("generation >= 0", name="ck_scene_player_outbox_generation"),
        CheckConstraint("attempt_no >= 1", name="ck_scene_player_outbox_attempt"),
        CheckConstraint(
            "delivery_attempts >= 0", name="ck_scene_player_outbox_delivery_attempts"
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_scene_player_outbox_scope",
        ),
        CheckConstraint(
            f"delivery_status IN ({_quoted(OUTBOX_DELIVERY_STATUSES)})",
            name="ck_scene_player_outbox_status",
        ),
        Index(
            "ix_scene_player_outbox_delivery",
            "delivery_status",
            "next_attempt_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=SCENE_PLAYER_OUTBOX_CONTRACT_VERSION,
        server_default=SCENE_PLAYER_OUTBOX_CONTRACT_VERSION,
    )
    progress_id: Mapped[int | None] = mapped_column(
        ForeignKey("scene_player_progress.id", ondelete="CASCADE"),
        nullable=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    scene_id: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_revision_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    # ``player_progress_saved`` 或 SCENE_EVENT_TYPES 中的学习互动事件。
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    client_idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(512), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    delivery_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    delivery_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_error: Mapped[str | None] = mapped_column(String(1024))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 本地 LearningEvent consumer 成功后写入，确保重复 API 调用能返回原事件
    # 而不是把已投递记录误报为没有结果。
    delivered_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("learning_event.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
