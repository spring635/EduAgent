"""Stage 14C PBL persistence models (20260805_1300).

项目式学习（PBL）试点四层结构：template → session → submission → evaluation
（设计依据 docs/designs/stage14-14c-pbl-storm-rfc.md §3.1；参照 OATutor
problem→steps→hint 链模式，仅借鉴数据设计，不引入其代码）。

工具白名单：模板级 JSON 声明允许的微任务类型（如 artifact/review/checklist），
服务层校验提交 payload 结构，**不执行任意代码**。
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

PBL_CONTRACT_VERSION = "pbl.persistence.v1"
PBL_EVALUATOR_TYPES = ("rule", "mock")
PBL_SESSION_STATUSES = ("not_started", "in_progress", "completed", "abandoned")


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class PblTemplate(Base):
    """PBL 模板：里程碑/微任务结构与工具白名单（版本化，append-only 由新行表达）。"""

    __tablename__ = "pbl_template"
    __table_args__ = (
        UniqueConstraint(
            "course_id",
            "template_id",
            "ruleset_version",
            name="uq_pbl_template_course_id_version",
        ),
        CheckConstraint(
            "status IN ('active', 'retired')",
            name="ck_pbl_template_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default=PBL_CONTRACT_VERSION
    )
    template_id: Mapped[str] = mapped_column(String(64), nullable=False)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # [{"milestone":"m1","title":"...","microtasks":[{"key":"t1","knowledge_point_key":"...","max_score":5,"criteria":[...]}]}]
    milestone_schema: Mapped[dict] = mapped_column(JSON, nullable=False)
    tool_whitelist: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False, default="demo")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PblSession(Base):
    """PBL 会话：用户在某模板上的进度。"""

    __tablename__ = "pbl_session"
    __table_args__ = (
        UniqueConstraint("session_uuid", name="uq_pbl_session_uuid"),
        CheckConstraint(
            f"status IN ({_quoted(PBL_SESSION_STATUSES)})",
            name="ck_pbl_session_status",
        ),
        Index("ix_pbl_session_user", "user_id", "template_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_uuid: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), nullable=False
    )
    template_id: Mapped[int] = mapped_column(
        ForeignKey("pbl_template.id", ondelete="RESTRICT"), nullable=False
    )
    milestone_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_started")
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False, default="demo")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PblSubmission(Base):
    """PBL 提交：单个微任务产物（有限结构，payload 由模板白名单约束）。"""

    __tablename__ = "pbl_submission"
    __table_args__ = (
        UniqueConstraint(
            "session_id", "microtask_key", name="uq_pbl_submission_microtask"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("pbl_session.id", ondelete="CASCADE"), index=True, nullable=False
    )
    microtask_key: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PblEvaluation(Base):
    """PBL 评估：确定性规则评分结果（不执行代码，不调用 LLM）。"""

    __tablename__ = "pbl_evaluation"
    __table_args__ = (
        UniqueConstraint("submission_id", name="uq_pbl_evaluation_submission"),
        CheckConstraint(
            f"evaluator IN ({_quoted(PBL_EVALUATOR_TYPES)})",
            name="ck_pbl_evaluation_evaluator",
        ),
        CheckConstraint("score >= 0", name="ck_pbl_evaluation_score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    submission_id: Mapped[int] = mapped_column(
        ForeignKey("pbl_submission.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    evaluator: Mapped[str] = mapped_column(String(16), nullable=False, default="rule")
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    criteria: Mapped[dict] = mapped_column(JSON, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PblEvidenceDecision(Base):
    """Versioned human/administrative decision approving a PBL evidence chain."""

    __tablename__ = "pbl_evidence_decision"
    __table_args__ = (
        UniqueConstraint(
            "decision_key",
            "decision_revision",
            name="uq_pbl_evidence_decision_revision",
        ),
        CheckConstraint(
            "status IN ('approved', 'revoked')",
            name="ck_pbl_evidence_decision_status",
        ),
        CheckConstraint(
            "decision_revision >= 1",
            name="ck_pbl_evidence_decision_revision",
        ),
        CheckConstraint(
            "data_scope IN ('formal', 'demo', 'test')",
            name="ck_pbl_evidence_decision_scope",
        ),
        Index("ix_pbl_evidence_decision_course_scope", "course_id", "data_scope"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    decision_key: Mapped[str] = mapped_column(String(128), nullable=False)
    decision_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    decision_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL"), index=True
    )
    reason: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PblEvaluationEvidenceBinding(Base):
    """Immutable approved mapping/Decision lineage for a PBL evaluation."""

    __tablename__ = "pbl_evaluation_evidence_binding"
    __table_args__ = (
        UniqueConstraint(
            "pbl_evaluation_id", name="uq_pbl_evaluation_evidence_binding_eval"
        ),
        CheckConstraint(
            "status IN ('approved', 'revoked')",
            name="ck_pbl_evaluation_evidence_binding_status",
        ),
        CheckConstraint(
            "mapping_version >= 1",
            name="ck_pbl_evaluation_evidence_binding_mapping_version",
        ),
        CheckConstraint(
            "data_scope IN ('formal', 'demo', 'test')",
            name="ck_pbl_evaluation_evidence_binding_scope",
        ),
        Index(
            "ix_pbl_evaluation_evidence_binding_course_scope",
            "course_id",
            "data_scope",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    pbl_evaluation_id: Mapped[int] = mapped_column(
        ForeignKey("pbl_evaluation.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    approved_mapping_id: Mapped[int] = mapped_column(
        ForeignKey("course_knowledge_point_mapping.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    decision_id: Mapped[int] = mapped_column(
        ForeignKey("pbl_evidence_decision.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_lineage_id: Mapped[int | None] = mapped_column(
        ForeignKey("artifact_source_lineage.id", ondelete="SET NULL"), index=True
    )
    mapping_version: Mapped[int] = mapped_column(Integer, nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
