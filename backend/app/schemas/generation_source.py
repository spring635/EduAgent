from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


StageCode = Literal[
    "target_recognition",
    "profile_diagnosis",
    "retrieval",
    "planning",
    "content_generation",
    "assessment",
    "review",
    "decision",
    "correction",
    "completed",
    "failed",
    "cancelled",
]
ContentSource = Literal[
    "real_llm",
    "mixed",
    "rule_fallback",
    "seed",
    "mock",
    "unknown",
]
ExecutionMode = Literal[
    "live",
    "seed_fixture",
    "test_double",
    "reused",
    "deterministic",
]
ProfileSource = Literal["questionnaire", "diagnosed", "seed", "unknown"]
FailureCategory = Literal[
    "provider",
    "contract",
    "quality",
    "evidence",
    "budget",
    "cancelled",
    "internal",
]
FailureStageCode = Literal[
    "target_recognition",
    "profile_diagnosis",
    "retrieval",
    "planning",
    "content_generation",
    "assessment",
    "review",
    "decision",
    "correction",
    "package_build",
    "quality_gate",
    "persistence",
    "completed",
    "failed",
    "cancelled",
    "unknown",
]
FailureReasonCode = Literal[
    "all_chapter_assessments_failed",
    "all_full_chapter_content_failed",
    "cancelled_by_user",
    "chapter_assessment_failed",
    "chapter_content_failed",
    "decision_missing_required_materials",
    "generation_cancelled",
    "generation_failed",
    "invalid_schema",
    "json_parse_failed",
    "knowledge_insufficient",
    "llm_empty_response",
    "llm_invalid_json",
    "llm_timeout",
    "llm_unavailable",
    "missing_config",
    "model_repair_failed",
    "model_repairs_budget_exceeded",
    "partial_output_incomplete",
    "phase4_rag_quality_rejected",
    "provider_disabled",
    "provider_requests_budget_exceeded",
    "quality_correction_failed",
    "runtime_budget_exceeded",
    "schema_validation_failed",
]
QualityReasonCode = Literal[
    "duplicate_core_content",
    "forbidden_evidence_field",
    "incomplete_practice",
    "inconsistent_contract_version",
    "inconsistent_learner_segment",
    "inconsistent_resource_source",
    "missing_assessment",
    "missing_assessment_dimension",
    "missing_common_rag_tag",
    "missing_handout",
    "missing_learning_path",
    "missing_persona_anchor",
    "missing_persona_completion_tag",
    "missing_practice",
    "schema_validation_failed",
]


class GenerationFailurePublicV1(BaseModel):
    """Safe failure receipt returned with a terminal generation task.

    This deliberately contains only fixed codes and booleans. Detailed contract
    diagnostics remain in the internal audit path and must never leak Provider
    output, prompts, answers, exception text, or credentials.
    """

    model_config = ConfigDict(extra="ignore")

    contract_version: Literal["generation.failure.v1"] = "generation.failure.v1"
    category: FailureCategory
    stage_code: FailureStageCode
    reason_code: FailureReasonCode
    retryable: bool
    recommended_action: Literal[
        "edit_goal", "retry_later", "review_sources", "contact_admin", "none"
    ]
    fallback_used: bool = False
    quality_reason_codes: list[QualityReasonCode] = Field(default_factory=list)
    rollback_completed: bool = False
    artifacts_persisted: bool = False


class StageSourceSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stage_code: StageCode
    agent_name: str = ""
    display_name: str = ""
    source: Literal[
        "llm",
        "deterministic",
        "rule_fallback",
        "seed",
        "mock",
        "unknown",
    ] = "unknown"
    execution_mode: ExecutionMode = "live"
    provider: str | None = None
    model: str | None = None
    attempt_count: int = Field(default=0, ge=0)
    final_attempt_count: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0)
    repair_count: int = Field(default=0, ge=0)
    fallback_used: bool = False
    fallback_reason: str | None = None
    partial_output: bool = False
    partial_recovered: bool = False
    output_complete: bool = False
    contributes_to_result: bool = False
    synthetic_trace: bool = False
    seed_family: str | None = None
    seed_key: str | None = None
    seed_version: str | None = None
    origin_task_id: int | None = None
    origin_source: ContentSource | None = None
    origin_content_sha256: str | None = None
    error_code: str | None = None


class GenerationSourceSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    contract_version: Literal["1.0"] = "1.0"
    content_source: ContentSource = "unknown"
    execution_mode: ExecutionMode = "live"
    profile_source: ProfileSource = "unknown"
    profile_seed_family: str | None = None
    profile_seed_key: str | None = None
    profile_seed_version: str | None = None
    required_llm_stages: list[StageCode] = Field(default_factory=list)
    current_stage: StageCode = "target_recognition"
    source_breakdown: dict[str, StageSourceSummary] = Field(default_factory=dict)
    fallback_used: bool = False
    fallback_stages: list[StageCode] = Field(default_factory=list)
    fallback_reason: str | None = None
    fallback_reasons: list[str] = Field(default_factory=list)
    provider: str | None = None
    model: str | None = None
    attempt_count: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0)
    repair_count: int = Field(default=0, ge=0)
    partial_output: bool = False
    partial_recovered: bool = False
    output_complete: bool = False
    seed_involved: bool = False
    seed_family: str | None = None
    seed_key: str | None = None
    seed_version: str | None = None
    source_notice: str | None = None
    metrics_status: Literal["measured", "not_measured", "unavailable"] = (
        "not_measured"
    )
    synthetic_trace: bool = False
    origin_task_id: int | None = None
    origin_source: ContentSource | None = None
    origin_content_sha256: str | None = None
    error_code: str | None = None
    recoverable: bool = False
    resource_contract_version: Literal["phase4.rag.v1"] | None = None
    quality_gate_version: Literal["phase4.rag.quality.v1"] | None = None
