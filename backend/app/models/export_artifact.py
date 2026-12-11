"""Stage 14 export artifact persistence model (20260805_1100).

14A（PPTX/offline package）与 14B（audio）、14D（graph_index）、14C（research_note）
共用一张 append-only 产物记录表：任何导出/合成产物都带内容来源 revision hash、
生成方式（provider）与校验和，失败不落半成品（status=failed 仅记录失败事实，
不写入文件路径）。

设计依据：docs/designs/stage14-14a-pptx-offline-rfc.md §3.3。
"""

from __future__ import annotations

from datetime import datetime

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

EXPORT_ARTIFACT_CONTRACT_VERSION = "export.artifact.persistence.v1"

# 产物类型（14A—14D 各自试点；互不冒充）
ARTIFACT_KINDS = (
    "pptx",
    "offline_html",
    "audio",
    "graph_index",
    "research_note",
)

# 产物状态：generated=成功落盘；failed=生成失败；deleted=已按保留策略删除；
# deletion_failed=删除未完成且文件仍受严格访问控制，绝不伪装为已删除。
ARTIFACT_STATUSES = ("generated", "failed", "deleted", "deletion_failed")
ARTIFACT_LIFECYCLE_STATUSES = (
    "active",
    "generation_failed",
    "expired",
    "consent_revoked",
    "deleted",
    "deletion_failed",
)
ARTIFACT_DATA_SCOPES = ("formal", "demo", "test")
DELETION_ATTEMPT_STATUSES = ("requested", "completed", "failed")

# 生成方式（真值四维的 provider 轴，取知识/内容链现有枚举）
ARTIFACT_PROVIDERS = (
    "offline_rule",
    "mock",
    "seed",
    "fallback",
    "local_tts",
    "siliconflow",
    "mimo",
    "local_llm",
    "human_authored",
    "none",
)


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class ExportArtifact(Base):
    """导出/合成产物记录（append-only；删除 = 标记 deleted + 删除文件）。"""

    __tablename__ = "export_artifact"
    __table_args__ = (
        CheckConstraint(
            f"artifact_kind IN ({_quoted(ARTIFACT_KINDS)})",
            name="ck_export_artifact_kind",
        ),
        CheckConstraint(
            f"status IN ({_quoted(ARTIFACT_STATUSES)})",
            name="ck_export_artifact_status",
        ),
        CheckConstraint(
            "data_scope IS NULL OR "
            f"data_scope IN ({_quoted(ARTIFACT_DATA_SCOPES)})",
            name="ck_export_artifact_scope",
        ),
        CheckConstraint(
            "lifecycle_status IS NULL OR "
            f"lifecycle_status IN ({_quoted(ARTIFACT_LIFECYCLE_STATUSES)})",
            name="ck_export_artifact_lifecycle",
        ),
        CheckConstraint(
            "deletion_attempts >= 0",
            name="ck_export_artifact_deletion_attempts",
        ),
        UniqueConstraint("storage_key", name="uq_export_artifact_storage_key"),
        CheckConstraint(
            f"provider IN ({_quoted(ARTIFACT_PROVIDERS)})",
            name="ck_export_artifact_provider",
        ),
        Index("ix_export_artifact_course_kind", "course_id", "artifact_kind"),
        Index("ix_export_artifact_course_scope", "course_id", "data_scope"),
        Index("ix_export_artifact_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=EXPORT_ARTIFACT_CONTRACT_VERSION,
        server_default=EXPORT_ARTIFACT_CONTRACT_VERSION,
    )
    artifact_uuid: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )
    artifact_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # 可空：通用朗读（read-aloud）等无课程上下文的产物允许 course_id 为空，
    # 下载/删除按属主鉴权（exports.py）。
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    # 审查 #3（P0）修复：产物属主（下载/删除权限判定；迁移 20260807_1510）。
    # 存量行可为 NULL（fail-closed：无属主时仅 admin / 课程属主可删）。
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL"),
        index=True,
    )
    # 内容来源 revision hash：stale 导出拒绝（内容变更后必须重新导出）
    content_revision_hash: Mapped[str | None] = mapped_column(String(64))
    # ``file_path`` is retained only for legacy provenance.  New file-backed
    # artifacts must use a UUID-owned relative ``storage_key``; runtime access
    # refuses legacy paths rather than resolving them against the host CWD.
    file_path: Mapped[str | None] = mapped_column(String(512))
    storage_key: Mapped[str | None] = mapped_column(String(512))
    checksum_sha256: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    meta_json: Mapped[dict | None] = mapped_column(JSON)
    # Nullable only for pre-repair records.  New service writes require these
    # fields and old rows are fail-closed at download/delete time.
    data_scope: Mapped[str | None] = mapped_column(String(16), index=True)
    consent_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("tts_consent.id", ondelete="SET NULL"),
        index=True,
    )
    revoked_by_consent_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("tts_consent.id", ondelete="SET NULL"),
        index=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    integrity_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    lifecycle_status: Mapped[str | None] = mapped_column(String(32), index=True)
    deletion_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    last_deletion_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    deletion_failure_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ArtifactDeletionAttempt(Base):
    """Append-only deletion/revocation work ledger for a concrete artifact."""

    __tablename__ = "artifact_deletion_attempt"
    __table_args__ = (
        UniqueConstraint(
            "artifact_id",
            "attempt_no",
            name="uq_artifact_deletion_attempt_number",
        ),
        CheckConstraint("attempt_no >= 1", name="ck_artifact_deletion_attempt_no"),
        CheckConstraint(
            f"status IN ({_quoted(DELETION_ATTEMPT_STATUSES)})",
            name="ck_artifact_deletion_attempt_status",
        ),
        Index("ix_artifact_deletion_attempt_artifact", "artifact_id", "attempted_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    artifact_id: Mapped[int] = mapped_column(
        ForeignKey("export_artifact.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_by_consent_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("tts_consent.id", ondelete="SET NULL"),
        index=True,
    )
    reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(128))
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
