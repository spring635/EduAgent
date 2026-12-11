"""Stage 9 Typed Block 持久化模型（20260803_1700，EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01 授权）。

持久化设计（与 docs/designs/stage9-typed-block-content-contract-schema-v1.md §5.2 一致）：
- `typed_content_block`：稳定 Block 身份（block_id 全局唯一）+ active revision 指针
  （A→B→A 原子回滚 = 只改指针，不删 revision 行）；
- `typed_content_block_revision`：append-only 内容 revision（内容快照 + 治理状态）；
- `typed_content_block_gate_event`：治理事件 append-only（audit/gate/stale 变化）；
- 来源 lineage 复用既有 `ArtifactSourceLineage`（artifact_type=typed_content_block_revision），
  不另造弱化来源系统。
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
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.knowledge import DATA_SCOPES

TYPED_CONTENT_BLOCK_CONTRACT_VERSION = "typed.block.persistence.v1"
TYPED_CONTENT_BLOCK_REVISION_CONTRACT_VERSION = "typed.block.revision.persistence.v1"

# Stable Block identity is immutable and every revision must inherit it. The
# 1710 migration enforces this on SQLite; read/write services re-check it for
# other dialects and lightweight test databases as well.
TYPED_CONTENT_BLOCK_IDENTITY_FIELDS = (
    "block_id",
    "course_id",
    "data_scope",
    "legacy",
)

# 治理事件类型（append-only；与 block 合同字段正交）
GATE_EVENT_TYPES = (
    "audit_status_change",
    "gate_refs_change",
    "stale_change",
    "governance_revision_bump",
    "publish_attempt",
    "local_update",
    "backfill",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class TypedContentBlock(Base):
    """稳定 Block 身份表：block_id 全局唯一，active revision 指针可原子回滚。"""

    __tablename__ = "typed_content_block"
    __table_args__ = (
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_typed_content_block_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=TYPED_CONTENT_BLOCK_CONTRACT_VERSION,
        server_default=TYPED_CONTENT_BLOCK_CONTRACT_VERSION,
    )
    block_id: Mapped[str] = mapped_column(
        String(64),
        unique=True,  # 全局唯一稳定身份（§9 决议 6）
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    # active revision 指针：指向 typed_content_block_revision.id；
    # A→B→A 回滚 = 原子改指针（同一事务内），不删除 append-only revision 行
    active_revision_id: Mapped[int | None] = mapped_column(Integer, index=True)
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


class TypedContentBlockRevision(Base):
    """append-only 内容 revision：内容快照 + 治理状态（revision_hash 只覆盖内容身份）。"""

    __tablename__ = "typed_content_block_revision"
    __table_args__ = (
        UniqueConstraint("block_id", "revision_no", name="uq_typed_block_revision_no"),
        UniqueConstraint(
            "block_id", "revision_hash", name="uq_typed_block_revision_hash"
        ),
        CheckConstraint(
            "revision_no >= 1",
            name="ck_typed_block_revision_no",
        ),
        Index("ix_typed_block_revision_hash", "revision_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=TYPED_CONTENT_BLOCK_REVISION_CONTRACT_VERSION,
        server_default=TYPED_CONTENT_BLOCK_REVISION_CONTRACT_VERSION,
    )
    block_id: Mapped[str] = mapped_column(
        ForeignKey("typed_content_block.block_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_hash: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # 内容 SHA-256（见 content_block_revision.py）

    # 内容快照（与 TypedContentBlock 合同字段对应）
    schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    block_type: Mapped[str] = mapped_column(String(64), nullable=False)
    block_category: Mapped[str] = mapped_column(String(64), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(32), nullable=False)
    display_hint: Mapped[str | None] = mapped_column(String(240))
    knowledge_point_key: Mapped[str | None] = mapped_column(String(128))
    knowledge_point_id: Mapped[int | None] = mapped_column(Integer)
    knowledge_point_version: Mapped[int | None] = mapped_column(Integer)
    canonical_source_anchor: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    inherits_from: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    knowledge_tags: Mapped[list[str] | None] = mapped_column(JSON)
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
    legacy_production_mode: Mapped[str | None] = mapped_column(String(32))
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


class TypedContentBlockGateEvent(Base):
    """治理事件（append-only）：audit/gate/stale/governance 变化可追溯。"""

    __tablename__ = "typed_content_block_gate_event"
    __table_args__ = (
        CheckConstraint(
            f"event_type IN ({_quoted(GATE_EVENT_TYPES)})",
            name="ck_typed_block_gate_event_type",
        ),
        Index("ix_typed_block_gate_event_block", "block_id", "revision_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    block_id: Mapped[str] = mapped_column(
        ForeignKey("typed_content_block.block_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    revision_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
