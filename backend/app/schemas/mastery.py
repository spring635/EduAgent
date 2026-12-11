"""Public and persistence-safe contracts for Stage 7 mastery projection."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.mastery import (
    MASTERY_ELIGIBILITY_CONTRACT_VERSION,
    MASTERY_KNOWLEDGE_POINT_CONTRACT_VERSION,
    MASTERY_LEARNING_EVENT_CONTRACT_VERSION,
    MASTERY_MAPPING_CONTRACT_VERSION,
    MASTERY_PROJECTION_CONTRACT_VERSION,
)


MasteryDataScope = Literal["formal", "demo", "test"]
PublicMasteryDataScope = Literal["formal", "demo"]
MasteryStatus = Literal[
    "unmeasured",
    "exposed",
    "learning",
    "needs_reassessment",
    "mastered",
]
MasteryEvidenceLevel = Literal[
    "none",
    "exposure_only",
    "insufficient",
    "threshold_met",
    "reassessment_required",
]

MASTERY_READ_CONTRACT_VERSION = "mastery.read.v1"
MASTERY_ALGORITHM_VERSION = "mastery.rules.v1"


class FrozenMasteryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MasteryKnowledgePointPayload(FrozenMasteryModel):
    contract_version: Literal["mastery.knowledge-point.v1"] = (
        MASTERY_KNOWLEDGE_POINT_CONTRACT_VERSION
    )
    namespace: str = Field(min_length=1, max_length=64)
    knowledge_key: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=160)
    data_scope: MasteryDataScope
    version: int = Field(default=1, ge=1)


class MasteryMappingPayload(FrozenMasteryModel):
    contract_version: Literal["mastery.mapping.v1"] = MASTERY_MAPPING_CONTRACT_VERSION
    data_scope: MasteryDataScope
    mapping_version: int = Field(default=1, ge=1)
    review_status: Literal["approved", "needs_review", "rejected"]
    question_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    reference_answer_sha256: str | None = Field(
        default=None, min_length=64, max_length=64
    )
    scoring_rule_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    grading_mode: Literal[
        "automatic_exact", "option_match", "human_review", "unverified"
    ]
    source_lineage_id: int | None = Field(default=None, ge=1)
    formal_gate_refs: dict[str, str] | None = None

    @field_validator(
        "question_sha256", "reference_answer_sha256", "scoring_rule_sha256"
    )
    @classmethod
    def hash_is_lowercase(cls, value: str | None) -> str | None:
        if value is not None and value != value.lower():
            raise ValueError("sha256 must be lowercase")
        return value


class MasteryLearningEventPayload(FrozenMasteryModel):
    contract_version: Literal["mastery.learning-event.v1"] = (
        MASTERY_LEARNING_EVENT_CONTRACT_VERSION
    )
    stable_event_key: str = Field(min_length=1, max_length=160)
    event_kind: Literal[
        "exposure",
        "assessment",
        "practice",
        "hint",
        "retry",
        "feedback",
        "correction",
        "void",
    ]
    data_scope: MasteryDataScope
    execution_mode: Literal[
        "real_provider", "offline_rule", "seed", "mock", "fallback", "human_authored"
    ]
    provider_role: Literal[
        "generation", "embedding", "reranker", "parser", "media", "none"
    ]
    occurred_at: datetime
    source_submission_id: int | None = Field(default=None, ge=1)
    course_test_item_id: int | None = Field(default=None, ge=1)
    question_mapping_id: int | None = Field(default=None, ge=1)
    is_correct: bool | None = None
    supersedes_truth_id: int | None = Field(default=None, ge=1)


class MasteryEligibilityPayload(FrozenMasteryModel):
    contract_version: Literal["mastery.eligibility.v1"] = (
        MASTERY_ELIGIBILITY_CONTRACT_VERSION
    )
    qualification_status: Literal["eligible", "observation_only", "voided"]
    eligibility_reason_code: str = Field(min_length=1, max_length=128)
    formal_gate_refs: dict[str, str] | None = None


class MasteryProjectionPayload(FrozenMasteryModel):
    contract_version: Literal["mastery.projection.v1"] = MASTERY_PROJECTION_CONTRACT_VERSION
    algorithm_version: Literal["mastery.rules.v1"] = MASTERY_ALGORITHM_VERSION
    input_sha256: str = Field(min_length=64, max_length=64)
    data_scope: MasteryDataScope


class MasteryReadSummary(FrozenMasteryModel):
    unmeasured: int = Field(ge=0)
    exposed: int = Field(ge=0)
    learning: int = Field(ge=0)
    needs_reassessment: int = Field(ge=0)
    mastered: int = Field(ge=0)


class MasteryReadItem(FrozenMasteryModel):
    knowledge_key: str
    label: str
    status: MasteryStatus
    evidence_level: MasteryEvidenceLevel
    eligible_observation_count: int = Field(ge=0)
    required_observation_count: int = Field(default=2, ge=1)
    distinct_question_count: int = Field(ge=0)
    distinct_submission_count: int = Field(ge=0)
    weighted_accuracy: float | None = Field(default=None, ge=0, le=1)
    latest_evidence_at: datetime | None = None
    explanation: str
    remedial_hint: str | None = None


class MasteryReadResponse(FrozenMasteryModel):
    contract_version: Literal["mastery.read.v1"] = MASTERY_READ_CONTRACT_VERSION
    data_scope: PublicMasteryDataScope
    algorithm_version: Literal["mastery.rules.v1"] = MASTERY_ALGORITHM_VERSION
    catalog_status: Literal["materialized", "not_materialized"]
    summary: MasteryReadSummary
    items: list[MasteryReadItem]
    weak_points: list[str]


def validate_mastery_event_payload(
    event: MasteryLearningEventPayload,
    eligibility: MasteryEligibilityPayload,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return JSON-ready, secret-free event and eligibility payloads.

    Raw learner answers, question text, reference answers and prompts are not
    part of this contract.  The caller can persist those in the pre-existing
    protected submission storage but must never copy them into Stage 7 truth.
    """

    return (
        event.model_dump(mode="json"),
        eligibility.model_dump(mode="json"),
    )
