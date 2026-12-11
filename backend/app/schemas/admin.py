"""Shared, deliberately small contracts for the first admin-console API.

The admin console returns plain JSON dictionaries for its read models because
the sources are heterogeneous (database rows, a file-backed knowledge base,
and a historical formal-gate snapshot).  These schemas capture the few stable
cross-endpoint envelopes that both the API and clients can rely on.
"""

from __future__ import annotations

from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator


T = TypeVar("T")


class AdminAvailability(BaseModel, Generic[T]):
    """An explicit availability union for data that may not exist yet.

    ``unavailable`` always has ``data=None``.  This makes an absent evidence
    artefact distinguishable from a genuinely empty collection.
    """

    model_config = ConfigDict(extra="forbid")

    availability: Literal["available", "partial", "unavailable"]
    data: T | None = None
    reason_code: str | None = None


class AdminPage(BaseModel, Generic[T]):
    model_config = ConfigDict(extra="forbid")

    items: list[T] = Field(default_factory=list)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class AdminMetricPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(ge=1, le=365)
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"


class AdminDataProvenance(BaseModel):
    """Safe source metadata shared by dashboard and operations responses."""

    model_config = ConfigDict(extra="forbid")

    data_scope: str
    includes_demo: bool
    data_sources: list[str] = Field(default_factory=list)


class AdminCancelResult(BaseModel):
    """Safe acknowledgement for an audited task-cancellation attempt."""

    model_config = ConfigDict(extra="forbid")

    task_id: int = Field(ge=1)
    status: Literal["cancelled"]
    changed: bool


class AdminUserPatch(BaseModel):
    """The deliberately narrow administrator account-change contract.

    ``updated_at`` is an optimistic-concurrency token sourced from the safe
    user projection.  The request cannot alter any credential or profile
    field, and unknown request fields are rejected rather than ignored.
    """

    model_config = ConfigDict(extra="forbid")

    expected_updated_at: datetime
    status: Literal["active", "disabled"] | None = None
    role: Literal["user", "admin"] | None = None

    @model_validator(mode="after")
    def require_a_change(self) -> "AdminUserPatch":
        if self.status is None and self.role is None:
            raise ValueError("admin_user_patch_requires_status_or_role")
        return self
