from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


AuditStatus = Literal["pass", "warning", "failed"]
RiskLevel = Literal["low", "medium", "high"]
IssueSeverity = Literal["low", "medium", "high"]
AuditSource = Literal["rules", "llm", "fallback"]


class QualityAuditGoalResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    domain: str | None = ""
    topic: str | None = ""
    target_depth: str | None = ""
    intent_type: str | None = ""
    clarification_needed: bool = False
    clarification_questions: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class QualityAuditProfileDiagnosis(BaseModel):
    model_config = ConfigDict(extra="allow")

    baseline_level: str | None = ""
    current_level: str | None = ""
    weaknesses: list[str] = Field(default_factory=list)
    recommended_difficulty: str | None = ""
    learning_style_suggestions: list[str] = Field(default_factory=list)
    diagnosis_summary: str | None = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    need_more_info: bool = False
    clarification_questions: list[str] = Field(default_factory=list)


class QualityAuditRequest(BaseModel):
    raw_learning_goal: str = Field(..., min_length=1, max_length=2000)
    goal_recognition_result: QualityAuditGoalResult
    profile_diagnosis_result: QualityAuditProfileDiagnosis
    course_planning_result: dict[str, Any] | None = None
    chapter_content_result: dict[str, Any] | list[dict[str, Any]] | None = None
    assessment_result: dict[str, Any] | None = None

    @field_validator("raw_learning_goal")
    @classmethod
    def strip_raw_learning_goal(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        if not stripped:
            raise ValueError("raw_learning_goal cannot be blank")
        return stripped


class QualityAuditIssue(BaseModel):
    issue_type: str = Field(..., min_length=1, max_length=64)
    severity: IssueSeverity
    location: str = Field(default="", max_length=128)
    description: str = Field(..., min_length=1, max_length=600)
    suggestion: str = Field(..., min_length=1, max_length=600)
    evidence: str | None = Field(default=None, max_length=600)
    requires_regeneration: bool = False


class QualityAuditResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    audit_status: AuditStatus
    risk_level: RiskLevel
    issues: list[QualityAuditIssue] = Field(default_factory=list)
    revision_suggestions: list[str] = Field(default_factory=list)
    missing_key_points: list[str] = Field(default_factory=list)
    difficulty_match: float = Field(ge=0.0, le=1.0)
    topic_alignment: float = Field(ge=0.0, le=1.0)
    should_regenerate: bool
    confidence: float = Field(ge=0.0, le=1.0)
    source: AuditSource = "rules"
    fallback_used: bool = False
