import json
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.schemas.personalized_rag import (
    AssessmentDimension,
    Difficulty,
    KnowledgeTag,
    LearnerSegment,
)


class AssessmentProfileDiagnosis(BaseModel):
    model_config = ConfigDict(extra="allow")

    baseline_level: str | None = ""
    weaknesses: list[str] = Field(default_factory=list)
    recommended_difficulty: str | None = ""
    learning_style_suggestions: list[str] = Field(default_factory=list)
    diagnosis_summary: str | None = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class AssessmentRequest(BaseModel):
    course_title: str | None = Field(default=None, max_length=255)
    chapter_content: str = Field(..., min_length=1, max_length=6000)
    chapter_goal: str = Field(..., min_length=1, max_length=1000)
    difficulty: str = Field(..., min_length=1, max_length=64)
    chapter_title: str | None = Field(default=None, max_length=255)
    key_points: list[str] = Field(default_factory=list, max_length=10)
    profile_diagnosis_result: AssessmentProfileDiagnosis | None = None
    quiz_question_count: int = Field(default=4, ge=3, le=5)
    short_answer_question_count: int = Field(default=2, ge=1, le=3)
    learner_segment: LearnerSegment | None = None
    evidence_generation: dict[str, Any] | None = None

    @field_validator("chapter_content", mode="before")
    @classmethod
    def normalize_chapter_content(cls, value: Any) -> str:
        if isinstance(value, str):
            text = value
        elif isinstance(value, dict | list):
            text = json.dumps(value, ensure_ascii=False)
        elif value is None:
            text = ""
        else:
            text = str(value)
        stripped = " ".join(text.strip().split())
        return stripped[:6000]

    @field_validator("chapter_goal", "difficulty", mode="before")
    @classmethod
    def strip_required_text(cls, value: Any) -> str:
        if value is None:
            return ""
        return " ".join(str(value).strip().split())

    @field_validator("chapter_title")
    @classmethod
    def strip_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = " ".join(value.strip().split())
        return stripped or None

    @field_validator("key_points", mode="before")
    @classmethod
    def normalize_key_points(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(item) for item in value if item is not None]
        if isinstance(value, tuple | set):
            return [str(item) for item in value if item is not None]
        return []

    @field_validator("key_points")
    @classmethod
    def strip_key_points(cls, value: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for item in value:
            normalized = " ".join(str(item).strip().split())
            if not normalized or normalized in seen:
                continue
            result.append(normalized)
            seen.add(normalized)
        return result[:10]


class AssessmentOption(BaseModel):
    label: str = Field(..., min_length=1, max_length=8)
    text: str = Field(..., min_length=1, max_length=240)


class QuizQuestion(BaseModel):
    question_id: str = Field(..., min_length=1, max_length=64)
    question: str = Field(..., min_length=1, max_length=500)
    options: list[AssessmentOption] = Field(min_length=2, max_length=5)
    answer: str = Field(..., min_length=1, max_length=120)
    explanation: str = Field(..., min_length=1, max_length=500)
    related_knowledge_points: list[str] = Field(min_length=1, max_length=5)
    related_chapter_goal: str = Field(..., min_length=1, max_length=1000)
    difficulty: str = Field(..., min_length=1, max_length=64)
    score: int = Field(default=10, ge=1, le=100)


class ShortAnswerQuestion(BaseModel):
    question_id: str = Field(..., min_length=1, max_length=64)
    question: str = Field(..., min_length=1, max_length=500)
    reference_answer: str = Field(..., min_length=1, max_length=1000)
    related_knowledge_points: list[str] = Field(min_length=1, max_length=5)
    related_chapter_goal: str = Field(..., min_length=1, max_length=1000)
    difficulty: str = Field(..., min_length=1, max_length=64)
    score: int = Field(default=15, ge=1, le=100)


class PracticeTask(BaseModel):
    task_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=800)
    steps: list[str] = Field(min_length=2, max_length=6)
    deliverables: list[str] = Field(min_length=1, max_length=5)
    reference_answer: str = Field(..., min_length=1, max_length=1200)
    related_knowledge_points: list[str] = Field(min_length=1, max_length=6)
    related_chapter_goal: str = Field(..., min_length=1, max_length=1000)
    estimated_minutes: int = Field(default=35, ge=5, le=180)
    difficulty: str = Field(..., min_length=1, max_length=64)
    score: int = Field(default=40, ge=1, le=100)


class TieredPractices(BaseModel):
    basic: list[PracticeTask] = Field(default_factory=list, max_length=3)
    advanced: list[PracticeTask] = Field(default_factory=list, max_length=3)
    challenge: list[PracticeTask] = Field(default_factory=list, max_length=3)


class ChapterQuiz(BaseModel):
    quiz_questions: list[QuizQuestion] = Field(default_factory=list, max_length=5)
    short_answer_questions: list[ShortAnswerQuestion] = Field(default_factory=list, max_length=3)
    estimated_minutes: int = Field(default=30, ge=5, le=240)
    total_score: int = Field(default=0, ge=0, le=1000)


AssessmentItemType = Literal["quiz", "short_answer", "practice_task"]


class ReferenceAnswer(BaseModel):
    item_id: str = Field(..., min_length=1, max_length=64)
    item_type: AssessmentItemType
    answer: str = Field(..., min_length=1, max_length=1200)


class RubricCriterion(BaseModel):
    criterion: str = Field(..., min_length=1, max_length=240)
    points: int = Field(..., ge=1, le=100)


class Rubric(BaseModel):
    item_id: str = Field(..., min_length=1, max_length=64)
    item_type: AssessmentItemType
    criteria: list[RubricCriterion] = Field(min_length=1, max_length=5)
    total_score: int = Field(..., ge=1, le=100)


class AssessmentResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    quiz_questions: list[QuizQuestion] = Field(min_length=3, max_length=5)
    short_answer_questions: list[ShortAnswerQuestion] = Field(min_length=1, max_length=3)
    practice_tasks: list[PracticeTask] = Field(min_length=1, max_length=1)
    reference_answers: list[ReferenceAnswer] = Field(min_length=1)
    rubrics: list[Rubric] = Field(min_length=1)
    estimated_minutes: int = Field(..., ge=10, le=240)
    difficulty: str = Field(..., min_length=1, max_length=64)
    confidence: float = Field(..., ge=0.0, le=1.0)
    tiered_practices: TieredPractices | None = None
    chapter_quiz: ChapterQuiz | None = None
    source: Literal["llm", "fallback"] = "fallback"
    fallback_used: bool = False

    @model_validator(mode="after")
    def ensure_reference_answers_and_rubrics_cover_items(self) -> "AssessmentResponse":
        expected_ids = {
            *(item.question_id for item in self.quiz_questions),
            *(item.question_id for item in self.short_answer_questions),
            *(item.task_id for item in self.practice_tasks),
        }
        reference_ids = {item.item_id for item in self.reference_answers}
        rubric_ids = {item.item_id for item in self.rubrics}
        if not expected_ids <= reference_ids:
            raise ValueError("reference_answers must cover every assessment item")
        if not expected_ids <= rubric_ids:
            raise ValueError("rubrics must cover every assessment item")
        return self


class RagAssessmentOption(AssessmentOption):
    model_config = ConfigDict(extra="forbid")


class RagQuizQuestion(QuizQuestion):
    model_config = ConfigDict(extra="forbid")

    options: list[RagAssessmentOption] = Field(min_length=2, max_length=5)
    assessment_dimension: AssessmentDimension
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=6)
    learner_segment: LearnerSegment
    expected_capability: str = Field(min_length=6, max_length=800)
    difficulty: Difficulty


class RagShortAnswerQuestion(ShortAnswerQuestion):
    model_config = ConfigDict(extra="forbid")

    assessment_dimension: AssessmentDimension
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=6)
    learner_segment: LearnerSegment
    expected_capability: str = Field(min_length=6, max_length=800)
    explanation: str = Field(min_length=4, max_length=1600)
    difficulty: Difficulty


class AssessmentCommonError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symptom: str = Field(min_length=4, max_length=800)
    likely_cause: str = Field(min_length=4, max_length=800)


class AssessmentTroubleshootingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    check: str = Field(min_length=4, max_length=800)
    action: str = Field(min_length=4, max_length=1200)
    expected_result: str = Field(min_length=4, max_length=800)


RagPracticeInstruction = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=10),
]
RagPracticeObservation = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8),
]


class RagPracticeTask(PracticeTask):
    model_config = ConfigDict(extra="forbid")

    steps: list[RagPracticeInstruction] = Field(min_length=3, max_length=10)
    expected_observations: list[RagPracticeObservation] = Field(
        min_length=3,
        max_length=10,
    )
    prerequisites: list[str] = Field(min_length=1, max_length=8)
    validation_criteria: list[str] = Field(min_length=1, max_length=10)
    common_errors: list[AssessmentCommonError] = Field(min_length=1, max_length=8)
    troubleshooting: list[AssessmentTroubleshootingItem] = Field(
        min_length=1,
        max_length=8,
    )
    assessment_dimension: AssessmentDimension
    knowledge_tags: list[KnowledgeTag] = Field(min_length=1, max_length=6)
    learner_segment: LearnerSegment
    expected_capability: str = Field(min_length=6, max_length=800)
    difficulty: Difficulty

    @model_validator(mode="after")
    def ensure_steps_match_observations(self) -> "RagPracticeTask":
        if len(self.steps) != len(self.expected_observations):
            raise ValueError("expected_observations must match practice steps")
        return self


class RagReferenceAnswer(ReferenceAnswer):
    model_config = ConfigDict(extra="forbid")


class RagRubricCriterion(RubricCriterion):
    model_config = ConfigDict(extra="forbid")


class RagRubric(Rubric):
    model_config = ConfigDict(extra="forbid")

    criteria: list[RagRubricCriterion] = Field(min_length=1, max_length=5)


class RagAssessmentAgentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quiz_questions: list[RagQuizQuestion] = Field(min_length=3, max_length=5)
    short_answer_questions: list[RagShortAnswerQuestion] = Field(min_length=1, max_length=3)
    practice_tasks: list[RagPracticeTask] = Field(min_length=1, max_length=1)
    reference_answers: list[RagReferenceAnswer] = Field(min_length=1)
    rubrics: list[RagRubric] = Field(min_length=1)
    estimated_minutes: int = Field(..., ge=10, le=240)
    difficulty: Difficulty
    confidence: float = Field(..., ge=0.0, le=1.0)
    learner_segment: LearnerSegment
    source: Literal["llm", "fallback"] = "fallback"
    fallback_used: bool = False

    @model_validator(mode="after")
    def validate_phase4_assessment(self) -> "RagAssessmentAgentResponse":
        items = [*self.quiz_questions, *self.short_answer_questions]
        dimensions = {item.assessment_dimension for item in items}
        required = {
            "concept_understanding",
            "implementation_configuration",
            "troubleshooting",
            "effect_evaluation",
        }
        if dimensions != required:
            raise ValueError("RAG assessment must cover all four dimensions")
        if any(item.learner_segment != self.learner_segment for item in items):
            raise ValueError("assessment item learner segment does not match")
        if self.practice_tasks[0].learner_segment != self.learner_segment:
            raise ValueError("practice learner segment does not match")
        expected_ids = {
            *(item.question_id for item in self.quiz_questions),
            *(item.question_id for item in self.short_answer_questions),
            self.practice_tasks[0].task_id,
        }
        if not expected_ids <= {item.item_id for item in self.reference_answers}:
            raise ValueError("reference_answers must cover every assessment item")
        if not expected_ids <= {item.item_id for item in self.rubrics}:
            raise ValueError("rubrics must cover every assessment item")
        return self
