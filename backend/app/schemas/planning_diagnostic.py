from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PlanningDiagnosticValidationError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_path: list[str | int] = Field(max_length=24)
    error_type: str = Field(min_length=1, max_length=64)


class PlanningDiagnosticCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invocation_sequence: int = Field(ge=1, le=4)
    generation_unit_id: str = Field(min_length=1, max_length=96)
    invocation_kind: Literal["initial", "repair"]
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    message_roles: list[Literal["system", "user", "assistant", "tool", "other"]] = Field(
        default_factory=list,
        max_length=32,
    )
    message_content_lengths: list[int] = Field(default_factory=list, max_length=32)
    request_parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    response_length_bytes: int | None = Field(default=None, ge=0)
    raw_response_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )
    finish_reason: Literal["stop", "length", "content_filter", "tool_calls", "other", "missing"] | None = None
    usage: dict[str, int] = Field(default_factory=dict)
    extracted_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )
    normalized_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )
    structure_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )
    fence_detected: bool = False
    prose_detected: bool = False
    suspected_truncation: bool = False
    json_status: Literal["not_observed", "valid_json", "syntax_error"] = "not_observed"
    schema_status: Literal["not_observed", "valid", "invalid"] = "not_observed"
    validation_error_count: int = Field(default=0, ge=0)
    validation_errors: list[PlanningDiagnosticValidationError] = Field(
        default_factory=list,
        max_length=64,
    )
    structure_changed_from_previous: bool | None = None


class PlanningDiagnosticFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["planning.diagnostic.v1"] = "planning.diagnostic.v1"
    fixture_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    diagnostic_session_id: str = Field(min_length=1, max_length=96)
    task_id: int = Field(ge=1)
    status: Literal["active", "failed", "not_reproduced", "exported"]
    physical_dispatch_limit: Literal[4] = 4
    diagnosis_dispatch_limit: Literal[1] = 1
    transport_retry_limit: Literal[0] = 0
    sdk_retry_disabled: Literal[True] = True
    task_timeout_seconds: int = Field(ge=1, le=3600)
    fixture_size_limit_bytes: Literal[262144] = 262144
    physical_dispatch_count: int = Field(ge=0, le=4)
    budget_provider_request_count: int | None = Field(default=None, ge=0)
    agent_log_attempt_count: int | None = Field(default=None, ge=0)
    transport_dispatch_count: int | None = Field(default=None, ge=0)
    course_artifact_count: int | None = Field(default=None, ge=0)
    sidecar_artifact_count: int | None = Field(default=None, ge=0)
    reconciliation_status: Literal["pending", "balanced"] = "pending"
    calls: list[PlanningDiagnosticCall] = Field(default_factory=list, max_length=4)
