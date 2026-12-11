from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class GoalRecognitionResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    domain: str | None = ""
    topic: str | None = ""
    target_depth: str | None = ""
    intent_type: str | None = ""
    clarification_needed: bool = False
    clarification_questions: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class ProfileDiagnosisRequest(BaseModel):
    user_basic_info: dict[str, Any] = Field(default_factory=dict)
    questionnaire_answers: dict[str, Any] = Field(default_factory=dict)
    learning_background: dict[str, Any] | list[str] | str | None = None
    goal_recognition_result: GoalRecognitionResult = Field(
        default_factory=GoalRecognitionResult
    )
    raw_learning_goal: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def normalize_user_profile_alias(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        user_profile = data.get("user_profile")
        if not isinstance(user_profile, dict):
            return data

        user_basic_info = data.get("user_basic_info")
        if not isinstance(user_basic_info, dict):
            user_basic_info = {}
        data["user_basic_info"] = {**user_profile, **user_basic_info}

        questionnaire = data.get("questionnaire_answers")
        if not isinstance(questionnaire, dict):
            questionnaire = {}
        profile_questionnaire = user_profile.get("questionnaire_answers") or user_profile.get(
            "questionnaire_result"
        )
        if isinstance(profile_questionnaire, dict):
            questionnaire = {**profile_questionnaire, **questionnaire}
        data["questionnaire_answers"] = questionnaire

        if data.get("learning_background") is None:
            data["learning_background"] = (
                user_profile.get("learning_background")
                or user_profile.get("learning_base")
                or user_profile.get("学习基础")
            )
        return data

    @field_validator("user_basic_info", "questionnaire_answers", mode="before")
    @classmethod
    def default_mapping(cls, value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @field_validator("raw_learning_goal")
    @classmethod
    def strip_raw_learning_goal(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = " ".join(value.strip().split())
        return stripped or None


class ProfileDiagnosisResponse(BaseModel):
    base_level: str = "basic"
    baseline_level: str
    knowledge_gaps: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    recommended_difficulty: str
    learning_style_suggestion: str = ""
    learning_style_suggestions: list[str] = Field(default_factory=list)
    estimated_daily_minutes: int = Field(default=60, ge=10, le=480)
    diagnosis_summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    need_more_info: bool
    clarification_questions: list[str] = Field(default_factory=list)
    source: Literal["llm", "fallback"] = "fallback"
    fallback_used: bool = False
