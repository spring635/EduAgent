from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


PERSONALIZED_RAG_CONTRACT_VERSION = "phase4.rag.v1"
PERSONALIZED_RAG_QUALITY_GATE_VERSION = "phase4.rag.quality.v1"

LearnerSegment = Literal["beginner", "backend_developer", "knowledge_operator"]
ResourceSource = Literal["real_llm", "rule_fallback", "seed", "mock"]
QualityStatus = Literal["approved", "warning", "rejected"]
Difficulty = Literal["foundational", "intermediate", "advanced"]
AssessmentDimension = Literal[
    "concept_understanding",
    "implementation_configuration",
    "troubleshooting",
    "effect_evaluation",
]
MeasurementStatus = Literal["measured", "partially_measured", "not_measured"]
KnowledgeTag = Literal[
    "rag_overview",
    "document_loading",
    "text_chunking",
    "vector_embedding",
    "retrieval",
    "prompt_assembly",
    "answer_generation",
    "source_attribution_display",
    "effect_evaluation",
    "service_deployment",
    "knowledge_operations",
    "permission_boundaries",
]
PERSONA_COMPLETION_TAGS: dict[LearnerSegment, frozenset[KnowledgeTag]] = {
    "beginner": frozenset({"rag_overview"}),
    "backend_developer": frozenset({"service_deployment"}),
    "knowledge_operator": frozenset(
        {"knowledge_operations", "permission_boundaries"}
    ),
}
QuestionType = Literal[
    "single_choice",
    "multiple_choice",
    "short_answer",
    "configuration",
    "scenario",
]
BoundedCodeText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=64),
]
BoundedShortText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=400),
]
BoundedLongText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=1200),
]

COMMON_RAG_TAGS: frozenset[KnowledgeTag] = frozenset(
    {
        "document_loading",
        "text_chunking",
        "vector_embedding",
        "retrieval",
        "prompt_assembly",
        "answer_generation",
        "source_attribution_display",
        "effect_evaluation",
    }
)
REQUIRED_ASSESSMENT_DIMENSIONS: frozenset[AssessmentDimension] = frozenset(
    {
        "concept_understanding",
        "implementation_configuration",
        "troubleshooting",
        "effect_evaluation",
    }
)


class PersonalizedRagBase(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    contract_version: Literal["phase4.rag.v1"] = (
        PERSONALIZED_RAG_CONTRACT_VERSION
    )


class PersonalizedRagResourceBase(PersonalizedRagBase):
    learner_segment: LearnerSegment
    resource_source: ResourceSource


class RagHandoutChapter(PersonalizedRagBase):
    chapter_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    title: str = Field(min_length=2, max_length=160)
    learning_objectives: list[BoundedShortText] = Field(min_length=1, max_length=6)
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=8)
    explanation: str = Field(min_length=50, max_length=6000)
    worked_example: str = Field(min_length=30, max_length=3000)
    common_misunderstandings: list[BoundedLongText] = Field(min_length=1, max_length=6)
    checkpoint: str = Field(min_length=10, max_length=1000)


class RagHandout(PersonalizedRagResourceBase):
    title: str = Field(min_length=2, max_length=200)
    summary: str = Field(min_length=20, max_length=1200)
    learning_objectives: list[BoundedShortText] = Field(min_length=2, max_length=48)
    chapters: list[RagHandoutChapter] = Field(min_length=4, max_length=12)

    @model_validator(mode="after")
    def validate_unique_chapters(self) -> Self:
        chapter_ids = [chapter.chapter_id for chapter in self.chapters]
        if len(chapter_ids) != len(set(chapter_ids)):
            raise ValueError("chapter_id values must be unique")
        return self


class RagPracticeStep(PersonalizedRagBase):
    step_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    title: str = Field(min_length=2, max_length=160)
    instruction: str = Field(min_length=10, max_length=1800)
    expected_observation: str = Field(min_length=8, max_length=1000)


class RagCommonError(PersonalizedRagBase):
    symptom: str = Field(min_length=4, max_length=800)
    likely_cause: str = Field(min_length=4, max_length=800)


class RagTroubleshootingItem(PersonalizedRagBase):
    check: str = Field(min_length=4, max_length=800)
    action: str = Field(min_length=4, max_length=1200)
    expected_result: str = Field(min_length=4, max_length=800)


class RagPracticeGuide(PersonalizedRagResourceBase):
    title: str = Field(min_length=2, max_length=200)
    objective: str = Field(min_length=10, max_length=1200)
    prerequisites: list[BoundedLongText] = Field(min_length=1, max_length=8)
    steps: list[RagPracticeStep] = Field(min_length=3, max_length=10)
    expected_deliverables: list[BoundedLongText] = Field(min_length=1, max_length=8)
    validation_criteria: list[BoundedLongText] = Field(min_length=1, max_length=10)
    common_errors: list[RagCommonError] = Field(min_length=1, max_length=8)
    troubleshooting: list[RagTroubleshootingItem] = Field(min_length=1, max_length=8)
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_unique_steps(self) -> Self:
        step_ids = [step.step_id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("step_id values must be unique")
        return self


class RagAssessmentOption(PersonalizedRagBase):
    label: str = Field(min_length=1, max_length=8)
    text: str = Field(min_length=1, max_length=600)


class RagAssessmentItem(PersonalizedRagResourceBase):
    item_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    question_type: QuestionType
    prompt: str = Field(min_length=10, max_length=2400)
    options: list[RagAssessmentOption] = Field(default_factory=list, max_length=6)
    reference_answer: str = Field(min_length=4, max_length=2000)
    explanation: str = Field(min_length=4, max_length=1600)
    assessment_dimension: AssessmentDimension
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=6)
    difficulty: Difficulty
    expected_capability: str = Field(min_length=6, max_length=800)
    score: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def validate_options_for_question_type(self) -> Self:
        choice_types = {"single_choice", "multiple_choice"}
        if self.question_type in choice_types and len(self.options) < 2:
            raise ValueError("choice questions require at least two options")
        if self.question_type not in choice_types and self.options:
            raise ValueError("non-choice questions cannot define options")
        return self


class RagAssessment(PersonalizedRagResourceBase):
    title: str = Field(min_length=2, max_length=200)
    items: list[RagAssessmentItem] = Field(min_length=4, max_length=12)

    @model_validator(mode="after")
    def validate_items(self) -> Self:
        item_ids = [item.item_id for item in self.items]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("item_id values must be unique")
        dimensions = {item.assessment_dimension for item in self.items}
        if not REQUIRED_ASSESSMENT_DIMENSIONS.issubset(dimensions):
            raise ValueError("assessment dimensions must include all required values")
        for item in self.items:
            if item.learner_segment != self.learner_segment:
                raise ValueError("assessment item learner segment does not match")
            if item.resource_source != self.resource_source:
                raise ValueError("assessment item resource source does not match")
        return self


class RagLearningPathNode(PersonalizedRagBase):
    node_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]*$")
    title: str = Field(min_length=2, max_length=160)
    goal: str = Field(min_length=8, max_length=1200)
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=8)
    required_deliverable: str = Field(min_length=4, max_length=800)
    completion_criteria: str = Field(min_length=8, max_length=1200)
    recommended_minutes: int = Field(ge=5, le=480)
    next_node_id: str | None = Field(
        default=None,
        max_length=64,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
    )


class RagLearningPath(PersonalizedRagResourceBase):
    nodes: list[RagLearningPathNode] = Field(min_length=3, max_length=8)
    current_node_id: str | None = Field(default=None, max_length=64)
    next_recommendation: str = Field(min_length=8, max_length=1200)

    @model_validator(mode="after")
    def validate_path_order(self) -> Self:
        node_ids = [node.node_id for node in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("node_id values must be unique")
        known = set(node_ids)
        if self.current_node_id is not None and self.current_node_id not in known:
            raise ValueError("current_node_id must refer to a path node")
        for index, node in enumerate(self.nodes):
            expected_next = self.nodes[index + 1].node_id if index + 1 < len(self.nodes) else None
            if node.next_node_id != expected_next:
                raise ValueError("next_node_id must follow path ordering")
        return self


class RagResourceSources(PersonalizedRagBase):
    handout: ResourceSource
    practice: ResourceSource
    assessment: ResourceSource
    learning_path: ResourceSource


class RagResourcePackage(PersonalizedRagBase):
    handout: RagHandout
    practice_guides: list[RagPracticeGuide] = Field(min_length=1, max_length=3)
    assessment: RagAssessment
    learning_path: RagLearningPath
    sources: RagResourceSources

    @model_validator(mode="after")
    def validate_resource_identity(self) -> Self:
        segment = self.handout.learner_segment
        resources: list[PersonalizedRagResourceBase] = [
            self.handout,
            *self.practice_guides,
            self.assessment,
            self.learning_path,
        ]
        if any(resource.learner_segment != segment for resource in resources):
            raise ValueError("resource learner segment does not match")
        expected_sources = [
            (self.handout.resource_source, self.sources.handout),
            *(
                (guide.resource_source, self.sources.practice)
                for guide in self.practice_guides
            ),
            (self.assessment.resource_source, self.sources.assessment),
            (self.learning_path.resource_source, self.sources.learning_path),
        ]
        if any(actual != expected for actual, expected in expected_sources):
            raise ValueError("resource source does not match package source")
        return self

    def course_structure_tags(self) -> frozenset[KnowledgeTag]:
        tags: set[KnowledgeTag] = set()
        for chapter in self.handout.chapters:
            tags.update(chapter.knowledge_tags)
        for guide in self.practice_guides:
            tags.update(guide.knowledge_tags)
        for item in self.assessment.items:
            tags.update(item.knowledge_tags)
        for node in self.learning_path.nodes:
            tags.update(node.knowledge_tags)
        return frozenset(tags)


class RagPracticeStepsStorage(PersonalizedRagResourceBase):
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=10)
    expected_deliverables: list[BoundedLongText] = Field(min_length=1, max_length=8)
    steps: list[RagPracticeStep] = Field(min_length=3, max_length=10)


class RagHandoutLearningObjectivesStorage(PersonalizedRagBase):
    chapter_id: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
    )
    chapter_objectives: list[BoundedShortText] = Field(min_length=1, max_length=6)


class RagAssessmentOptionListStorage(PersonalizedRagBase):
    options: list[RagAssessmentOption] = Field(default_factory=list, max_length=6)


class RagAssessmentItemStorage(PersonalizedRagResourceBase):
    assessment_title: str = Field(min_length=2, max_length=200)
    item_id: str = Field(min_length=1, max_length=64)
    assessment_dimension: AssessmentDimension
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=6)
    difficulty: Difficulty
    expected_capability: str = Field(min_length=6, max_length=800)


class RagLearningPathStorage(PersonalizedRagResourceBase):
    nodes: list[RagLearningPathNode] = Field(min_length=3, max_length=8)


QualityErrorCode = Literal[
    "schema_validation_failed",
    "missing_handout",
    "missing_practice",
    "missing_assessment",
    "missing_learning_path",
    "missing_common_rag_tag",
    "missing_persona_completion_tag",
    "incomplete_practice",
    "missing_assessment_dimension",
    "inconsistent_contract_version",
    "inconsistent_learner_segment",
    "inconsistent_resource_source",
    "duplicate_core_content",
    "missing_persona_anchor",
    "forbidden_evidence_field",
]
QualityWarningCode = Literal[
    "limited_error_variety",
    "limited_troubleshooting_variety",
    "limited_optional_depth",
]


class RagQualityGateResult(PersonalizedRagBase):
    quality_gate_version: Literal["phase4.rag.quality.v1"] = (
        PERSONALIZED_RAG_QUALITY_GATE_VERSION
    )
    status: QualityStatus
    can_start: bool
    error_codes: list[QualityErrorCode] = Field(default_factory=list, max_length=20)
    warning_codes: list[QualityWarningCode] = Field(default_factory=list, max_length=20)
    missing_tags: list[KnowledgeTag] = Field(default_factory=list, max_length=12)
    missing_dimensions: list[AssessmentDimension] = Field(default_factory=list, max_length=4)
    message: str = Field(min_length=4, max_length=1600)

    @model_validator(mode="after")
    def validate_status_semantics(self) -> Self:
        if self.status == "rejected" and self.can_start:
            raise ValueError("rejected quality result cannot start")
        if self.status != "rejected" and not self.can_start:
            raise ValueError("approved or warning quality result must be startable")
        if self.status == "approved" and (self.error_codes or self.warning_codes):
            raise ValueError("approved quality result cannot contain findings")
        if self.status == "warning" and (self.error_codes or not self.warning_codes):
            raise ValueError("warning quality result requires warnings only")
        if self.status == "rejected" and not self.error_codes:
            raise ValueError("rejected quality result requires an error code")
        return self


DataSufficiency = Literal["sufficient", "partial", "insufficient"]
DifficultyFitStatus = Literal["too_easy", "matched", "too_hard", "not_measured"]
WeakPointEvidenceSource = Literal["test_wrong_answer"]


class RagReportWeakPoint(PersonalizedRagBase):
    knowledge_tag: KnowledgeTag
    evidence_source: WeakPointEvidenceSource
    evidence_count: int = Field(ge=1)
    finding: str = Field(min_length=6, max_length=1000)
    next_action: str = Field(min_length=6, max_length=1000)


class RagDifficultyFit(PersonalizedRagBase):
    status: DifficultyFitStatus
    evidence: list[BoundedLongText] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_direct_evidence(self) -> Self:
        if self.status == "not_measured" and self.evidence:
            raise ValueError("not measured difficulty cannot contain evidence")
        if self.status != "not_measured" and not self.evidence:
            raise ValueError("measured difficulty evidence is required")
        return self


class RagTagCoverage(PersonalizedRagBase):
    covered_tags: list[KnowledgeTag] = Field(default_factory=list, max_length=12)
    unobserved_tags: list[KnowledgeTag] = Field(default_factory=list, max_length=12)


class RagReportSupportingData(PersonalizedRagBase):
    studied_courses: int = Field(ge=0)
    completed_nodes: int = Field(ge=0)
    answered_items: int = Field(ge=0)
    test_submissions: int = Field(ge=0)
    practice_submissions: int = Field(ge=0)
    feedback_count: int = Field(ge=0)


class RagLearningReport(PersonalizedRagResourceBase):
    data_sufficiency: DataSufficiency
    measurement_status: MeasurementStatus
    weak_points: list[RagReportWeakPoint] = Field(default_factory=list, max_length=12)
    difficulty_fit: RagDifficultyFit
    course_tag_coverage: RagTagCoverage
    learning_content_coverage: RagTagCoverage
    next_actions: list[BoundedLongText] = Field(min_length=1, max_length=8)
    supporting_data: RagReportSupportingData
    unmeasured_items: list[BoundedShortText] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_measurement_claims(self) -> Self:
        if self.measurement_status == "not_measured":
            if self.weak_points or self.difficulty_fit.status != "not_measured":
                raise ValueError("not measured report cannot claim weak points or fit")
        return self


class RagAuditInputSummary(PersonalizedRagBase):
    learner_segment: LearnerSegment | None = None
    task_id: int | None = Field(default=None, ge=1)
    input_character_count: int = Field(default=0, ge=0)
    requested_resource_count: int = Field(default=0, ge=0, le=16)


class RagSchemaValidationSummary(PersonalizedRagBase):
    status: Literal["passed", "failed"]
    errors: list[BoundedLongText] = Field(default_factory=list, max_length=20)


class RagAgentAuditRecord(PersonalizedRagBase):
    input_summary: RagAuditInputSummary
    resource_source: ResourceSource
    schema_validation: RagSchemaValidationSummary
    audit_events: list[
        Literal[
            "adapted",
            "validated",
            "quality_checked",
            "persisted",
            "fallback",
            "rejected",
        ]
    ] = Field(min_length=1, max_length=12)


class RagSeedProfileMarker(PersonalizedRagBase):
    seed_family: Literal["eduagent-rag-profiles"] = "eduagent-rag-profiles"
    seed_key: LearnerSegment
    seed_version: Literal["phase4-rag-v3"] = "phase4-rag-v3"


class RagSeedLearningPreferenceStorage(PersonalizedRagBase):
    style: str = Field(min_length=2, max_length=64)
    pace: str = Field(min_length=2, max_length=64)
    content_types: list[BoundedCodeText] = Field(min_length=1, max_length=8)
    profile_meta: RagSeedProfileMarker = Field(
        validation_alias="_profile_meta",
        serialization_alias="_profile_meta",
    )


class RagSeedAbilityScoresStorage(PersonalizedRagBase):
    concept_understanding: int | None = Field(default=None, ge=0, le=100)
    implementation_configuration: int | None = Field(default=None, ge=0, le=100)
    troubleshooting: int | None = Field(default=None, ge=0, le=100)
    effect_evaluation: int | None = Field(default=None, ge=0, le=100)


class RagSeedGoalStorage(PersonalizedRagBase):
    clarification_questions: list[BoundedLongText] = Field(default_factory=list, max_length=8)
    clarification_answers: dict[BoundedShortText, BoundedLongText] = Field(
        default_factory=dict,
        max_length=8,
    )


class RagSubmittedAnswer(PersonalizedRagBase):
    item_id: int = Field(ge=1)
    answer: str = Field(max_length=4000)


class RagTestSubmissionAnswersStorage(PersonalizedRagBase):
    items: list[RagSubmittedAnswer] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_unique_item_ids(self) -> Self:
        item_ids = [item.item_id for item in self.items]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("answer item_id values must be unique")
        return self


class RagWrongItem(PersonalizedRagBase):
    item_id: int = Field(ge=1)
    question: str = Field(min_length=1, max_length=2400)
    answer: str = Field(max_length=4000)
    correct_answer: str = Field(min_length=1, max_length=4000)
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=6)


class RagWrongItemsStorage(PersonalizedRagBase):
    items: list[RagWrongItem] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_unique_item_ids(self) -> Self:
        item_ids = [item.item_id for item in self.items]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("wrong item_id values must be unique")
        return self


class RagWeakPointsStorage(PersonalizedRagBase):
    knowledge_tags: list[KnowledgeTag] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_unique_tags(self) -> Self:
        if len(self.knowledge_tags) != len(set(self.knowledge_tags)):
            raise ValueError("weak point tags must be unique")
        return self


class RagDetectedPracticeError(PersonalizedRagBase):
    knowledge_tag: KnowledgeTag
    symptom: str = Field(min_length=2, max_length=1000)
    suggested_action: str = Field(min_length=4, max_length=1000)


class RagDetectedPracticeErrorsStorage(PersonalizedRagBase):
    items: list[RagDetectedPracticeError] = Field(default_factory=list, max_length=30)
