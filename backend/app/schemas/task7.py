from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from app.schemas.evidence_sidecar import CanonicalChunkRef, RequiredPointChunkBinding
from app.schemas.generation_source import ContentSource, ExecutionMode, ProfileSource


TASK7_TUTOR_CITATION_CONTRACT_VERSION = "task7.tutor-citation.v1"
TASK7_TUTOR_GROUNDING_RECEIPT_CONTRACT_VERSION = (
    "task7.tutor-grounding-receipt.v1"
)
TASK7_TUTOR_ANSWER_CONTRACT_VERSION = "task7.tutor-answer.v1"
TASK7_LEARNING_EVENT_CONTRACT_VERSION = "task7.learning-event.v1"
TASK7_RECOMMENDATION_ACTION_CONTRACT_VERSION = "task7.recommendation-action.v1"

Sha256 = Annotated[
    str,
    StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
CitationId = Annotated[
    str,
    StringConstraints(
        min_length=68,
        max_length=68,
        pattern=r"^cit_[0-9a-f]{64}$",
    ),
]
TutorLearnerSegment = Literal[
    "beginner",
    "backend_developer",
    "knowledge_operator",
    "unknown",
]
TutorKnowledgeStatus = Literal[
    "grounded",
    "partially_grounded",
    "knowledge_insufficient",
    "unsupported",
]
TutorAnswerType = Literal[
    "direct_answer",
    "concept_explanation",
    "guided_question",
    "remedial_hint",
    "insufficiency_notice",
    "safety_refusal",
]
TutorMessageStatus = Literal[
    "pending",
    "success",
    "knowledge_insufficient",
    "unsupported",
    "fallback",
    "timeout",
    "error",
]
TutorRequestStatus = Literal[
    "reserved",
    "running",
    "success",
    "knowledge_insufficient",
    "unsupported",
    "fallback",
    "timeout",
    "error",
]
RecommendationStatus = Literal[
    "pending",
    "accepted",
    "ignored",
    "snoozed",
    "completed",
    "withdrawn",
]


class FrozenTask7Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TutorCitation(FrozenTask7Model):
    contract_version: Literal["task7.tutor-citation.v1"] = (
        TASK7_TUTOR_CITATION_CONTRACT_VERSION
    )
    citation_id: CitationId
    knowledge_base_id: str = Field(min_length=1)
    knowledge_base_version: str = Field(min_length=1)
    chunk_id: str = Field(min_length=1)
    chunk_version: Sha256
    document_title: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    source_version: str = Field(min_length=1)
    identity_version: str = Field(min_length=1)
    heading: str = Field(min_length=1)
    heading_path: tuple[str, ...] = Field(min_length=1)
    occurrence_index: int = Field(ge=1)
    parser_version: str = Field(min_length=1)
    excerpt: str = Field(min_length=1, max_length=600)
    content_sha256: Sha256
    snapshot_sha256: Sha256
    verification_status: Literal["verified"] = "verified"
    verification_reasons: tuple[str, ...] = ()


class TutorCitationPublic(FrozenTask7Model):
    citation_id: CitationId
    document_title: str = Field(min_length=1)
    heading: str = Field(min_length=1)
    excerpt: str = Field(min_length=1, max_length=600)
    source_label: str = Field(min_length=1)
    knowledge_base_version: str = Field(min_length=1)
    verification_status: Literal["verified"] = "verified"


class TutorGroundingReceipt(FrozenTask7Model):
    contract_version: Literal["task7.tutor-grounding-receipt.v1"] = (
        TASK7_TUTOR_GROUNDING_RECEIPT_CONTRACT_VERSION
    )
    request_id: int = Field(ge=1)
    assistant_message_id: int | None = Field(default=None, ge=1)
    contributing_dispatch_id: int | None = Field(default=None, ge=1)
    contributing_attempt_no: int = Field(ge=0)
    dispatch_attempt_sha256s: tuple[Sha256, ...] = ()
    knowledge_base_id: str = Field(min_length=1)
    knowledge_base_version: str = Field(min_length=1)
    manifest_status: Literal["verified", "unverified"]
    manifest_reasons: tuple[str, ...] = ()
    retrieval_query_sha256: Sha256
    retrieval_strategy: str = Field(
        default="knowledge.keyword-baseline.v1",
        min_length=1,
        max_length=128,
    )
    retrieval_fallback_used: bool = False
    retrieval_hybrid_success: bool = False
    retrieval_safety_reason_code: str = Field(
        default="untraced_keyword_baseline",
        min_length=1,
        max_length=128,
    )
    retrieved_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    requested_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    consumed_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    used_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    required_point_ids: tuple[str, ...] = ()
    point_chunk_bindings: tuple[RequiredPointChunkBinding, ...] = ()
    missing_point_ids: tuple[str, ...] = ()
    grounding_context_sha256: Sha256
    final_request_sha256: Sha256
    accepted_output_sha256: Sha256
    execution_mode: ExecutionMode
    physical_dispatch_count: int = Field(ge=0)
    receipt_sha256: Sha256

    @model_validator(mode="after")
    def validate_grounding_sets(self) -> Self:
        retrieved = _chunk_identity_set(self.retrieved_chunk_refs, "retrieved")
        requested = _chunk_identity_set(self.requested_chunk_refs, "requested")
        consumed = _chunk_identity_set(self.consumed_chunk_refs, "consumed")
        used = _chunk_identity_set(self.used_chunk_refs, "used")
        if not requested.issubset(retrieved):
            raise ValueError("requested chunks must be retrieved")
        if not consumed.issubset(requested):
            raise ValueError("consumed chunks must be requested")
        if not used.issubset(consumed):
            raise ValueError("used chunks must be consumed")
        if len(self.required_point_ids) != len(set(self.required_point_ids)):
            raise ValueError("required point ids must be unique")
        if len(self.missing_point_ids) != len(set(self.missing_point_ids)):
            raise ValueError("missing point ids must be unique")
        binding_point_ids = tuple(
            binding.required_point_id for binding in self.point_chunk_bindings
        )
        if len(binding_point_ids) != len(set(binding_point_ids)):
            raise ValueError("point bindings must be unique")
        if set(binding_point_ids).intersection(self.missing_point_ids):
            raise ValueError("a required point cannot be both bound and missing")
        if set(binding_point_ids).union(self.missing_point_ids) != set(
            self.required_point_ids
        ):
            raise ValueError("required points must be exactly bound or missing")
        used_chunk_ids = {ref.chunk_id for ref in self.used_chunk_refs}
        bound_chunk_ids = {
            chunk_id
            for binding in self.point_chunk_bindings
            for chunk_id in binding.chunk_ids
        }
        if not bound_chunk_ids.issubset(used_chunk_ids):
            raise ValueError("point bindings must reference used chunks")
        if self.execution_mode == "deterministic" and self.contributing_dispatch_id:
            raise ValueError("deterministic fallback cannot claim Provider contribution")
        if self.contributing_dispatch_id is None and self.contributing_attempt_no != 0:
            raise ValueError("missing contributing dispatch requires attempt 0")
        if self.retrieval_fallback_used and self.retrieval_hybrid_success:
            raise ValueError(
                "retrieval fallback cannot claim hybrid success"
            )
        return self


class TutorAnswerBlock(FrozenTask7Model):
    block_id: str = Field(min_length=1, max_length=64)
    block_type: Literal["factual", "instruction", "meta", "question"]
    text: str = Field(min_length=1, max_length=1500)
    citation_ids: tuple[CitationId, ...] = Field(default_factory=tuple, max_length=4)

    @model_validator(mode="after")
    def validate_citation_ids_are_unique(self) -> Self:
        if len(self.citation_ids) != len(set(self.citation_ids)):
            raise ValueError("block citation ids must be unique")
        return self


class TutorSafeUsage(FrozenTask7Model):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    request_count: int = Field(default=0, ge=0)
    finish_reason: str | None = Field(default=None, max_length=64)
    latency_ms: int | None = Field(default=None, ge=0)
    usage_complete: bool = False


class TutorSuggestedAction(FrozenTask7Model):
    action_type: Literal[
        "clarify_question",
        "open_resource",
        "open_chapter",
        "retry_assessment",
        "view_recommendation",
        "contact_support",
    ]
    label: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=300)
    course_id: int | None = Field(default=None, ge=1)
    chapter_id: str | None = Field(default=None, max_length=128)
    resource_id: str | None = Field(default=None, max_length=128)
    recommendation_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_target_fields(self) -> Self:
        if self.action_type == "open_resource" and not self.resource_id:
            raise ValueError("open_resource requires resource_id")
        if self.action_type == "open_chapter" and not self.chapter_id:
            raise ValueError("open_chapter requires chapter_id")
        if self.action_type == "view_recommendation" and not self.recommendation_id:
            raise ValueError("view_recommendation requires recommendation_id")
        return self


class TutorAnswer(FrozenTask7Model):
    contract_version: Literal["task7.tutor-answer.v1"] = (
        TASK7_TUTOR_ANSWER_CONTRACT_VERSION
    )
    answer: str = Field(min_length=1, max_length=8000)
    answer_blocks: tuple[TutorAnswerBlock, ...] = Field(min_length=1, max_length=12)
    answer_type: TutorAnswerType
    learner_segment: TutorLearnerSegment
    course_id: int = Field(ge=1)
    chapter_id: str | None = Field(default=None, max_length=128)
    slide_no: int | None = Field(default=None, ge=1)
    knowledge_status: TutorKnowledgeStatus
    citations: tuple[TutorCitation, ...] = Field(default_factory=tuple, max_length=8)
    grounding_receipt_id: int | None = Field(default=None, ge=1)
    missing_points: tuple[str, ...] = Field(default_factory=tuple, max_length=8)
    suggested_actions: tuple[TutorSuggestedAction, ...] = Field(
        default_factory=tuple,
        max_length=6,
    )
    source: ContentSource
    course_source: ContentSource
    course_seed_family: str | None = Field(default=None, max_length=64)
    course_seed_key: str | None = Field(default=None, max_length=128)
    course_seed_version: str | None = Field(default=None, max_length=64)
    profile_source: ProfileSource
    profile_seed_family: str | None = Field(default=None, max_length=64)
    profile_seed_key: str | None = Field(default=None, max_length=128)
    profile_seed_version: str | None = Field(default=None, max_length=64)
    fallback_used: bool = False
    retrieval_strategy: str = Field(
        default="knowledge.keyword-baseline.v1",
        min_length=1,
        max_length=128,
    )
    retrieval_fallback_used: bool = False
    retrieval_hybrid_success: bool = False
    retrieval_safety_reason_code: str = Field(
        default="untraced_keyword_baseline",
        min_length=1,
        max_length=128,
    )
    execution_mode: ExecutionMode
    error_code: str | None = Field(default=None, max_length=128)
    safe_usage: TutorSafeUsage

    @model_validator(mode="after")
    def validate_answer_integrity(self) -> Self:
        citation_ids = tuple(item.citation_id for item in self.citations)
        if len(citation_ids) != len(set(citation_ids)):
            raise ValueError("citation ids must be unique")
        block_ids = tuple(item.block_id for item in self.answer_blocks)
        if len(block_ids) != len(set(block_ids)):
            raise ValueError("answer block ids must be unique")
        normalized_answer = "\n\n".join(block.text for block in self.answer_blocks)
        if self.answer.strip() != normalized_answer.strip():
            raise ValueError("answer must equal normalized answer block text")
        known_citations = set(citation_ids)
        for block in self.answer_blocks:
            if not set(block.citation_ids).issubset(known_citations):
                raise ValueError("block citation ids must exist in citations")
        factual_blocks = [
            block for block in self.answer_blocks if block.block_type == "factual"
        ]
        if self.knowledge_status in {"grounded", "partially_grounded"}:
            if not self.citations:
                raise ValueError("grounded answer requires at least one citation")
            if any(not block.citation_ids for block in factual_blocks):
                raise ValueError("grounded factual blocks require citations")
        if self.knowledge_status == "grounded" and self.missing_points:
            raise ValueError("grounded answer cannot contain missing points")
        if self.knowledge_status == "partially_grounded" and not self.missing_points:
            raise ValueError("partially grounded answer requires missing points")
        if self.knowledge_status in {"knowledge_insufficient", "unsupported"}:
            if factual_blocks:
                raise ValueError("insufficient or unsupported answers cannot be factual")
            if self.knowledge_status == "knowledge_insufficient" and (
                not self.missing_points and not self.error_code
            ):
                raise ValueError("knowledge insufficient answer requires a reason")
        if self.source in {"rule_fallback", "seed", "mock"} and self.execution_mode == "live":
            raise ValueError("non-real sources cannot use live execution mode")
        if self.retrieval_fallback_used and self.retrieval_hybrid_success:
            raise ValueError(
                "retrieval fallback cannot claim hybrid success"
            )
        return self


class CanonicalChunkEvidenceRef(FrozenTask7Model):
    evidence_type: Literal["canonical_chunk"]
    grounding_receipt_id: int | None = Field(default=None, ge=1)
    grounding_receipt_sha256: Sha256
    chunk_id: str = Field(min_length=1)
    chunk_version: Sha256
    content_sha256: Sha256


class TutorInteractionEvidenceRef(FrozenTask7Model):
    evidence_type: Literal["tutor_interaction"]
    tutor_request_id: int = Field(ge=1)
    tutor_message_id: int | None = Field(default=None, ge=1)
    grounding_receipt_id: int | None = Field(default=None, ge=1)
    grounding_receipt_sha256: Sha256
    used_chunk_refs: tuple[CanonicalChunkRef, ...] = Field(min_length=1, max_length=8)


class TestSubmissionEvidenceRef(FrozenTask7Model):
    evidence_type: Literal["test_submission"]
    test_submission_id: int = Field(ge=1)
    item_id: str = Field(min_length=1, max_length=128)
    measured_correct: Literal[False]


class PracticeSubmissionEvidenceRef(FrozenTask7Model):
    evidence_type: Literal["practice_submission"]
    practice_submission_id: int = Field(ge=1)
    practice_guide_id: int = Field(ge=1)
    completion_status: str = Field(min_length=1, max_length=64)


class LearningRecordEvidenceRef(FrozenTask7Model):
    evidence_type: Literal["learning_record"]
    learning_record_id: int = Field(ge=1)
    measured_field: str = Field(min_length=1, max_length=64)
    measured_value: str | int | float | bool


class UserFeedbackEvidenceRef(FrozenTask7Model):
    evidence_type: Literal["user_feedback"]
    user_feedback_id: int = Field(ge=1)
    difficulty_feedback: str | None = Field(default=None, max_length=64)
    content_rating: int | None = Field(default=None, ge=1, le=5)
    usefulness_rating: int | None = Field(default=None, ge=1, le=5)


LearningEvidenceRef = Annotated[
    CanonicalChunkEvidenceRef
    | TutorInteractionEvidenceRef
    | TestSubmissionEvidenceRef
    | PracticeSubmissionEvidenceRef
    | LearningRecordEvidenceRef
    | UserFeedbackEvidenceRef,
    Field(discriminator="evidence_type"),
]


class LearningEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: str = Field(min_length=1, max_length=64)
    evidence_refs: tuple[LearningEvidenceRef, ...] = Field(min_length=1, max_length=8)
    reason: str = Field(min_length=1, max_length=1000)
    source: ContentSource
    execution_mode: ExecutionMode
    fallback_used: bool = False

    @model_validator(mode="after")
    def validate_unique_evidence_refs(self) -> Self:
        signatures = tuple(ref.model_dump_json() for ref in self.evidence_refs)
        if len(signatures) != len(set(signatures)):
            raise ValueError("evidence refs must be unique")
        return self


class UserProfileBaselineEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: Literal["projection_baseline_user_profile"]
    scope: Literal["user_profile"]
    history_complete: Literal[False]
    profile_id: int = Field(ge=1)
    profile_snapshot: dict[str, object]
    snapshot_sha256: Sha256


class CoursePathBaselineEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: Literal["projection_baseline_course_path"]
    scope: Literal["course_path"]
    history_complete: Literal[False]
    course_id: int = Field(ge=1)
    learning_path_id: int | None = Field(default=None, ge=1)
    next_recommendation: str | None = Field(default=None, max_length=10000)
    snapshot_sha256: Sha256


class LearningObservationEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: Literal["learning_observation"]
    observation_type: Literal[
        "tutor_question", "test_result", "practice_result", "progress", "user_feedback"
    ]
    knowledge_key: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=120)
    observed_value: str | int | float | bool
    measurement_status: Literal["measured", "rule_derived", "model_suggested", "unverified"]
    reason_code: str = Field(min_length=1, max_length=1000)


class RecommendationCreatedEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: Literal["recommendation_created"]
    decision_type: Literal["recommend"]
    candidate_knowledge_keys: tuple[str, ...] = Field(min_length=1, max_length=8)
    recommendation_type: str = Field(min_length=1, max_length=64)
    reason_code: str = Field(min_length=1, max_length=1000)
    source_event_ids: tuple[int, ...] = Field(min_length=1, max_length=20)


class TutorInteractionEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: Literal["tutor_interaction"]
    session_id: int = Field(ge=1)
    request_id: int = Field(ge=1)
    user_message_id: int | None = Field(default=None, ge=1)
    assistant_message_id: int | None = Field(default=None, ge=1)
    terminal_status: str = Field(min_length=1, max_length=64)
    knowledge_status: TutorKnowledgeStatus
    chapter_id: str | None = Field(default=None, max_length=128)
    slide_no: int | None = Field(default=None, ge=1)
    grounding_receipt_id: int = Field(ge=1)
    grounding_receipt_sha256: Sha256
    recommendation_ids: tuple[int, ...] = Field(default_factory=tuple, max_length=8)


class RecommendationActionEventPayload(FrozenTask7Model):
    contract_version: Literal["task7.learning-event.v1"] = (
        TASK7_LEARNING_EVENT_CONTRACT_VERSION
    )
    event_type: Literal[
        "recommendation_accepted",
        "recommendation_ignored",
        "recommendation_snoozed",
        "recommendation_reopened",
        "recommendation_completed",
        "recommendation_undone",
        "recommendation_withdrawn",
    ]
    recommendation_id: int = Field(ge=1)
    action: Literal[
        "accept", "ignore", "later", "reopen", "complete", "undo", "system_withdraw"
    ]
    from_status: RecommendationStatus
    to_status: RecommendationStatus
    expected_version: int | None = Field(default=None, ge=1)
    resulting_version: int | None = Field(default=None, ge=1)
    action_request_id: int | None = Field(default=None, ge=1)
    snoozed_until: datetime | None = None
    resolved_knowledge_keys: tuple[str, ...] = Field(default_factory=tuple, max_length=8)
    compensates_event_id: int | None = Field(default=None, ge=1)
    withdrawal_reason_code: str | None = Field(default=None, max_length=1000)


Task7EventPayload = Annotated[
    UserProfileBaselineEventPayload
    | CoursePathBaselineEventPayload
    | LearningObservationEventPayload
    | RecommendationCreatedEventPayload
    | TutorInteractionEventPayload
    | RecommendationActionEventPayload,
    Field(discriminator="event_type"),
]
_TASK7_EVENT_PAYLOAD_ADAPTER = TypeAdapter(Task7EventPayload)


def validate_task7_event_payload(value: dict[str, object]) -> dict[str, object]:
    return _TASK7_EVENT_PAYLOAD_ADAPTER.validate_python(value).model_dump(mode="json")


class ManualConfirmRule(FrozenTask7Model):
    rule_type: Literal["manual_confirm"]


class AssessmentThresholdRule(FrozenTask7Model):
    rule_type: Literal["assessment_threshold"]
    assessment_item_ids: tuple[str, ...] = Field(min_length=1, max_length=20)
    min_correct_rate: float = Field(ge=0, le=1)


class PracticeCompletedRule(FrozenTask7Model):
    rule_type: Literal["practice_completed"]
    practice_guide_ids: tuple[int, ...] = Field(min_length=1, max_length=20)


class ChapterCompletedRule(FrozenTask7Model):
    rule_type: Literal["chapter_completed"]
    chapter_id: str = Field(min_length=1, max_length=128)
    min_progress_percent: int = Field(ge=1, le=100)


class ReviewChecklistRule(FrozenTask7Model):
    rule_type: Literal["review_checklist"]
    checklist_item_ids: tuple[str, ...] = Field(min_length=1, max_length=20)


CompletionRule = Annotated[
    ManualConfirmRule
    | AssessmentThresholdRule
    | PracticeCompletedRule
    | ChapterCompletedRule
    | ReviewChecklistRule,
    Field(discriminator="rule_type"),
]


class RecommendationPayloadBase(FrozenTask7Model):
    contract_version: Literal["task7.recommendation-action.v1"] = (
        TASK7_RECOMMENDATION_ACTION_CONTRACT_VERSION
    )
    recommendation_type: str
    title: str = Field(min_length=1, max_length=160)
    target_knowledge_keys: tuple[str, ...] = Field(min_length=1, max_length=8)
    learning_objectives: tuple[str, ...] = Field(min_length=1, max_length=5)
    estimated_minutes: int = Field(ge=1, le=240)
    source_event_ids: tuple[int, ...] = Field(min_length=1, max_length=20)
    citations: tuple[TutorCitationPublic, ...] = Field(min_length=1, max_length=8)
    completion_rule: CompletionRule

    @model_validator(mode="after")
    def validate_unique_common_ids(self) -> Self:
        if len(self.target_knowledge_keys) != len(set(self.target_knowledge_keys)):
            raise ValueError("target knowledge keys must be unique")
        if len(self.source_event_ids) != len(set(self.source_event_ids)):
            raise ValueError("source event ids must be unique")
        return self


class RemedialExercisePayload(RecommendationPayloadBase):
    recommendation_type: Literal["remedial_exercise"]
    exercise_mode: Literal["existing_items", "evidence_derived"]
    assessment_item_ids: tuple[str, ...] = Field(default_factory=tuple, max_length=20)
    instructions: tuple[str, ...] = Field(min_length=1, max_length=8)
    checkpoints: tuple[str, ...] = Field(min_length=1, max_length=8)


class MicroLessonPayload(RecommendationPayloadBase):
    recommendation_type: Literal["micro_lesson"]
    summary: str = Field(min_length=1, max_length=1200)
    key_points: tuple[str, ...] = Field(min_length=1, max_length=6)
    worked_example: str = Field(min_length=1, max_length=2000)
    checkpoint_question: str = Field(min_length=1, max_length=2000)
    reference_answer: str = Field(min_length=1, max_length=2000)


class ReviewTaskPayload(RecommendationPayloadBase):
    recommendation_type: Literal["review_task"]
    review_scope: str = Field(min_length=1, max_length=128)
    resource_refs: tuple[str, ...] = Field(min_length=1, max_length=12)
    due_at: datetime | None = None
    review_steps: tuple[str, ...] = Field(min_length=1, max_length=8)


class ResourceRecommendationPayload(RecommendationPayloadBase):
    recommendation_type: Literal["resource_recommendation"]
    resource_refs: tuple[str, ...] = Field(min_length=1, max_length=12)
    selection_reason: str = Field(min_length=1, max_length=1000)


class NextChapterRecommendationPayload(RecommendationPayloadBase):
    recommendation_type: Literal["next_chapter_recommendation"]
    chapter_id: str = Field(min_length=1, max_length=128)
    prerequisite_checks: tuple[str, ...] = Field(default_factory=tuple, max_length=8)


class RetryAssessmentRecommendationPayload(RecommendationPayloadBase):
    recommendation_type: Literal["retry_assessment_recommendation"]
    course_id: int = Field(ge=1)
    assessment_item_ids: tuple[str, ...] = Field(min_length=1, max_length=20)
    retry_scope: str = Field(min_length=1, max_length=128)


RecommendationActionPayload = Annotated[
    RemedialExercisePayload
    | MicroLessonPayload
    | ReviewTaskPayload
    | ResourceRecommendationPayload
    | NextChapterRecommendationPayload
    | RetryAssessmentRecommendationPayload,
    Field(discriminator="recommendation_type"),
]


class RecommendationActionBase(FrozenTask7Model):
    client_request_id: str = Field(min_length=1, max_length=128)
    expected_version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=1000)


class RecommendationAcceptAction(RecommendationActionBase):
    action: Literal["accept"]


class RecommendationIgnoreAction(RecommendationActionBase):
    action: Literal["ignore"]


class RecommendationLaterAction(RecommendationActionBase):
    action: Literal["later"]
    snoozed_until: datetime


class RecommendationReopenAction(RecommendationActionBase):
    action: Literal["reopen"]


class RecommendationUndoAction(RecommendationActionBase):
    action: Literal["undo"]


class RecommendationCompleteAction(RecommendationActionBase):
    action: Literal["complete"]
    evidence_refs: tuple[LearningEvidenceRef, ...] = Field(min_length=1, max_length=8)


RecommendationUserAction = Annotated[
    RecommendationAcceptAction
    | RecommendationIgnoreAction
    | RecommendationLaterAction
    | RecommendationReopenAction
    | RecommendationUndoAction
    | RecommendationCompleteAction,
    Field(discriminator="action"),
]


def _chunk_identity(ref: CanonicalChunkRef) -> tuple[str, str, str, str]:
    return (
        ref.knowledge_base_id,
        ref.knowledge_base_version,
        ref.chunk_id,
        ref.chunk_version,
    )


def _chunk_identity_set(
    refs: tuple[CanonicalChunkRef, ...],
    label: str,
) -> set[tuple[str, str, str, str]]:
    identities = tuple(_chunk_identity(ref) for ref in refs)
    if len(identities) != len(set(identities)):
        raise ValueError(f"{label} chunks must be unique")
    return set(identities)
