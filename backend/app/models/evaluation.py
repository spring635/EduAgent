"""Append-only tracking of stage 13 evaluation dataset versions and runs.

EvalDatasetVersion records the frozen dataset identity; EvalRun records one
evaluation run with its truth quadrants (execution mode x provider role x
participant authenticity), outcome buckets and the report path. Neither table
is a source of knowledge, learning or content truth — they are evaluation
evidence only (data_scope must be carried on every row).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    event,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EvalDatasetVersion(Base):
    __tablename__ = "eval_dataset_version"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    dataset_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dataset_version: Mapped[str] = mapped_column(String(32), nullable=False)
    contract_version: Mapped[str] = mapped_column(String(64), nullable=False)
    personas: Mapped[list] = mapped_column(JSON, nullable=False)
    case_counts: Mapped[dict] = mapped_column(JSON, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    frozen_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    human_authored: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="1",
    )


class EvalRun(Base):
    __tablename__ = "eval_run"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    dataset_version_id: Mapped[int] = mapped_column(
        ForeignKey("eval_dataset_version.id"),
        index=True,
        nullable=False,
    )
    split: Mapped[str] = mapped_column(String(16), nullable=False)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    participant_authenticity: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    case_total: Mapped[int] = mapped_column(Integer, nullable=False)
    case_passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    case_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    case_timeout: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    case_fallback: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    case_aborted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    case_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    denominator: Mapped[int] = mapped_column(Integer, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    report_path: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(String(128))
    run_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)


class EvalSplitReservation(Base):
    """One durable reservation for an evaluation split/run.

    Runner processes may keep an isolated local state file for offline test
    fixtures, but any imported evidence must have a DB transaction boundary.
    In particular, a reservation cannot be separated from its resulting run
    and evidence ledger row by a process crash or a JSON read-modify-write
    race.
    """

    __tablename__ = "eval_split_reservation"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_eval_split_reservation_run_id"),
        Index(
            "uq_eval_split_reservation_holdout_once",
            "dataset_version_id",
            "split",
            unique=True,
            sqlite_where=text("split = 'holdout'"),
            postgresql_where=text("split = 'holdout'"),
        ),
        CheckConstraint(
            "split IN ('development', 'holdout')",
            name="ck_eval_split_reservation_split",
        ),
        CheckConstraint(
            "status IN ('RESERVED', 'COMPLETED', 'FAILED', 'TAINTED')",
            name="ck_eval_split_reservation_status",
        ),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_eval_split_reservation_candidate_sha",
        ),
        CheckConstraint(
            "(budget_limit_cny_micros IS NULL AND logical_dispatch_limit IS NULL "
            "AND physical_dispatch_limit IS NULL) OR "
            "(budget_limit_cny_micros >= 0 AND logical_dispatch_limit >= 0 "
            "AND physical_dispatch_limit >= logical_dispatch_limit)",
            name="ck_eval_split_reservation_formal_limits",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    dataset_version_id: Mapped[int] = mapped_column(
        ForeignKey("eval_dataset_version.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    split: Mapped[str] = mapped_column(String(16), nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    # Formal v2 reservations persist their hard budget/dispatch ceiling.  The
    # nullable shape preserves historical development reservations, while the
    # controlled v2 service requires all three fields before consuming a
    # signed terminal report.
    budget_limit_cny_micros: Mapped[int | None] = mapped_column(Integer)
    logical_dispatch_limit: Mapped[int | None] = mapped_column(Integer)
    physical_dispatch_limit: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )


class EvalRunEvidence(Base):
    """Canonical, append-only source document for an imported EvalRun."""

    __tablename__ = "eval_run_evidence"
    __table_args__ = (
        UniqueConstraint("eval_run_id", name="uq_eval_run_evidence_run"),
        UniqueConstraint("report_sha256", name="uq_eval_run_evidence_report_sha"),
        CheckConstraint(
            "length(report_sha256) = 64 AND report_sha256 = lower(report_sha256)",
            name="ck_eval_run_evidence_report_sha",
        ),
        CheckConstraint(
            "length(observation_receipt_sha256) = 64 "
            "AND observation_receipt_sha256 = lower(observation_receipt_sha256)",
            name="ck_eval_run_evidence_observation_receipt_sha",
        ),
        CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_eval_run_evidence_candidate_sha",
        ),
        CheckConstraint(
            "length(dataset_sha256) = 64 AND dataset_sha256 = lower(dataset_sha256)",
            name="ck_eval_run_evidence_dataset_sha",
        ),
        CheckConstraint(
            "length(freeze_sha256) = 64 AND freeze_sha256 = lower(freeze_sha256)",
            name="ck_eval_run_evidence_freeze_sha",
        ),
        CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_eval_run_evidence_config_sha",
        ),
        CheckConstraint(
            "length(input_sha256) = 64 AND input_sha256 = lower(input_sha256)",
            name="ck_eval_run_evidence_input_sha",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    eval_run_id: Mapped[int] = mapped_column(
        ForeignKey("eval_run.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    evidence_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_version: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_report_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    report_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    observation_receipt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    dataset_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    freeze_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reservation_run_id: Mapped[str] = mapped_column(
        ForeignKey("eval_split_reservation.run_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )


def _reject_eval_evidence_mutation(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("eval_run_evidence rows are append-only")


event.listen(EvalRunEvidence, "before_update", _reject_eval_evidence_mutation)
event.listen(EvalRunEvidence, "before_delete", _reject_eval_evidence_mutation)
