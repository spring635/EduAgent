"""Read the fixed, historical formal-acceptance snapshot for the admin console.

The admin console deliberately consumes this versioned JSON resource instead of
parsing the formal report at runtime.  It is a historical projection only:
loading it never starts a Provider request, replays a session, or recomputes a
formal gate result.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


FORMAL_GATE_SNAPSHOT_SCHEMA_VERSION = "admin.formal-gate-snapshot.v1"
DEFAULT_FORMAL_GATE_SNAPSHOT_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "admin_formal_gate_snapshot.json"
)

Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
GitCommitSha = Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]


class AdminFormalGateSnapshotError(RuntimeError):
    """Raised when the checked-in historical snapshot cannot be safely read."""


class AdminFormalProviderSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_type: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)


class AdminFormalGateState(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    goal_mode: Literal["GOAL_MODE_BLOCKED"]
    block_reason: Literal["PROVIDER_OUTPUT_NON_ADHERENCE_REPEATED"]
    real_llm: Literal["NOT_VERIFIED"]
    phase4_6_exit_gate: Literal["FAIL"]
    task7_formal_gate: Literal["BLOCKED"]


class AdminFormalRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    logical_dispatches: int = Field(ge=0)
    physical_dispatches: int = Field(ge=0)
    http_status_counts: dict[str, int]
    transport_retries: int = Field(ge=0)
    model_repairs: int = Field(ge=0)
    first_failed_stage: str = Field(min_length=1, max_length=64)
    fallback_stages: tuple[str, ...]
    formal_artifact_count: int = Field(ge=0)
    task7_row_count: int = Field(ge=0)
    actual_cost_cny: Decimal = Field(ge=Decimal("0"))

    @model_validator(mode="after")
    def validate_dispatch_counts(self) -> "AdminFormalRunSummary":
        if self.physical_dispatches < self.logical_dispatches:
            raise ValueError("physical_dispatches cannot be lower than logical_dispatches")
        if any(count < 0 for count in self.http_status_counts.values()):
            raise ValueError("http status counts cannot be negative")
        return self


class AdminFormalGateSnapshot(BaseModel):
    """The public, safe projection of the historical Run53 formal result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[FORMAL_GATE_SNAPSHOT_SCHEMA_VERSION]
    snapshot_status: Literal["historical"]
    is_live: Literal[False]
    captured_at: datetime
    report_date: date
    run_id: Literal["Run53"]
    session_id: Literal["full-formal-live-accept-20260726-53"]
    document_baseline_commit: GitCommitSha
    candidate_commit: GitCommitSha
    source_report_path: str = Field(min_length=1, max_length=512)
    source_report_sha256: Sha256
    runner_sha256: Sha256
    fixture_sha256: Sha256
    provider_summary: AdminFormalProviderSummary
    gate_state: AdminFormalGateState
    run_summary: AdminFormalRunSummary
    superseded_by: None = None

    @model_validator(mode="after")
    def validate_historical_projection(self) -> "AdminFormalGateSnapshot":
        if not self.source_report_path.startswith("docs/reviews/"):
            raise ValueError("source_report_path must be a repository-relative review path")
        if self.report_date > self.captured_at.date():
            raise ValueError("report_date cannot be later than captured_at")
        return self

    def to_api_dict(self) -> dict[str, Any]:
        """Return JSON-safe data for the admin API without reading any report file."""

        return self.model_dump(mode="json")


def load_admin_formal_gate_snapshot(
    snapshot_path: str | Path | None = None,
) -> AdminFormalGateSnapshot:
    """Validate a checked-in JSON snapshot without consulting Markdown or audits."""

    path = Path(snapshot_path) if snapshot_path is not None else DEFAULT_FORMAL_GATE_SNAPSHOT_PATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdminFormalGateSnapshotError(
            "admin formal gate snapshot is unavailable"
        ) from exc

    try:
        return AdminFormalGateSnapshot.model_validate(raw)
    except ValidationError as exc:
        raise AdminFormalGateSnapshotError(
            "admin formal gate snapshot failed validation"
        ) from exc


@lru_cache(maxsize=1)
def get_admin_formal_gate_snapshot() -> AdminFormalGateSnapshot:
    """Load the immutable bundled snapshot once per process."""

    return load_admin_formal_gate_snapshot()


def admin_formal_gate_snapshot_payload() -> dict[str, Any]:
    """Service entrypoint for admin API and dashboard callers."""

    return get_admin_formal_gate_snapshot().to_api_dict()
