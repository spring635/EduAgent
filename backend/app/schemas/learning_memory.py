"""Strict public contracts for consent-gated evidence learning memory."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.learning_memory import (
    LEARNING_MEMORY_CONTRACT_VERSION,
    MEMORY_CONSENT_CONTRACT_VERSION,
    MEMORY_PROJECTION_CONTRACT_VERSION,
)


LearningMemoryDataScope = Literal["formal", "demo", "test"]
PublicLearningMemoryDataScope = Literal["formal", "demo"]
MemoryLayer = Literal["L2", "L3"]
MemoryConsentPurpose = Literal[
    "scene_learning_memory",
    "cross_scene_personalization",
]
MemoryConsentDecision = Literal["granted", "withdrawn"]
MemoryProvenanceType = Literal[
    "observed",
    "rule_derived",
    "llm_inferred",
    "user_confirmed",
]

MEMORY_READ_CONTRACT_VERSION = "memory.read.v1"
MEMORY_CONSENT_READ_CONTRACT_VERSION = "memory.consent.v1"
MEMORY_ACTION_CONTRACT_VERSION = "memory.action.v1"
MEMORY_ALGORITHM_VERSION = "memory.rules.v1"

_SAFE_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")


class FrozenMemoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MemoryConsentRequest(FrozenMemoryModel):
    action: Literal["grant", "withdraw"]
    client_request_id: str | None = Field(default=None, min_length=8, max_length=128)


class MemoryFactActionRequest(FrozenMemoryModel):
    action: Literal["correct", "withdraw"]
    value: str | None = Field(default=None, min_length=1, max_length=160)
    client_request_id: str | None = Field(default=None, min_length=8, max_length=128)

    @model_validator(mode="after")
    def validate_action_payload(self) -> "MemoryFactActionRequest":
        if self.action == "correct" and self.value is None:
            raise ValueError("value is required for a correction")
        if self.action == "withdraw" and self.value is not None:
            raise ValueError("value is not accepted when withdrawing a fact")
        if self.value is not None and not _SAFE_CODE.fullmatch(self.value):
            raise ValueError("value must be a safe semantic code")
        return self


class ForgetLearningMemoryRequest(FrozenMemoryModel):
    action: Literal["forget_all"]
    client_request_id: str | None = Field(default=None, min_length=8, max_length=128)


class MemoryConsentRead(FrozenMemoryModel):
    purpose: MemoryConsentPurpose
    decision: MemoryConsentDecision
    occurred_at: datetime | None = None
    active: bool


class MemoryEvidenceRead(FrozenMemoryModel):
    role: str
    source_kind: Literal[
        "learning_event",
        "learning_event_truth",
        "memory_fact",
    ]
    source_id: int
    stable_event_key: str | None = None
    event_kind: str | None = None
    layer: MemoryLayer | None = None


class MemoryFactRead(FrozenMemoryModel):
    id: int
    layer: MemoryLayer
    course_id: int | None = None
    scene_kind: str | None = None
    fact_key: str
    value_code: str
    provenance_type: MemoryProvenanceType
    observed_at: datetime
    expires_at: datetime
    supersedes_fact_id: int | None = None
    evidence: list[MemoryEvidenceRead]


class MemoryConflictRead(FrozenMemoryModel):
    id: int
    layer: MemoryLayer
    fact_key: str
    priority: int
    left_fact_id: int
    right_fact_id: int
    detected_at: datetime


class MemoryReadResponse(FrozenMemoryModel):
    contract_version: Literal["memory.read.v1"] = MEMORY_READ_CONTRACT_VERSION
    model_contract_version: Literal["memory.evidence.v1"] = (
        LEARNING_MEMORY_CONTRACT_VERSION
    )
    projection_contract_version: Literal["memory.projection.v1"] = (
        MEMORY_PROJECTION_CONTRACT_VERSION
    )
    data_scope: PublicLearningMemoryDataScope
    as_of: datetime
    algorithm_version: Literal["memory.rules.v1"] = MEMORY_ALGORITHM_VERSION
    consents: list[MemoryConsentRead]
    facts: list[MemoryFactRead]
    conflicts: list[MemoryConflictRead]
    expired_fact_count: int = Field(ge=0)
    invalidated_fact_count: int = Field(ge=0)


class MemoryConsentActionResponse(FrozenMemoryModel):
    contract_version: Literal["memory.consent.v1"] = MEMORY_CONSENT_READ_CONTRACT_VERSION
    purpose: MemoryConsentPurpose
    decision: MemoryConsentDecision
    data_scope: PublicLearningMemoryDataScope
    occurred_at: datetime
    active: bool
    rebuild: dict[str, int | str]


class MemoryActionResponse(FrozenMemoryModel):
    contract_version: Literal["memory.action.v1"] = MEMORY_ACTION_CONTRACT_VERSION
    action: Literal["correct", "withdraw", "forget_all"]
    fact_id: int | None = None
    original_learning_records_deleted: Literal[False] = False
    rebuild: dict[str, int | str]


def validate_memory_semantic_code(value: str, *, field_name: str = "value") -> str:
    """Refuse free-form source text before it can enter a memory fact."""

    if not _SAFE_CODE.fullmatch(value):
        raise ValueError(f"{field_name} must be a safe semantic code")
    return value
