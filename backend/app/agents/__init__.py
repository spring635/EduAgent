"""Agent executors used by the generation pipeline."""

from app.agents.assessment_agent import (
    AssessmentAgent,
    AssessmentError,
    generate_assessment_by_rules,
)
from app.agents.content_generation_agent import (
    ContentGenerationAgent,
    ContentGenerationError,
    generate_chapter_content_by_template,
)
from app.agents.course_content_agent import (
    CourseContentAgent,
    CourseContentError,
    generate_course_content_by_rules,
)
from app.agents.course_planning_agent import (
    CoursePlanningAgent,
    CoursePlanningError,
    plan_course_by_rules,
)
from app.agents.decision_agent import (
    DecisionAgent,
    DecisionAgentError,
    arbitrate_generation_decision,
)
from app.agents.learning_assessment_agent import (
    LearningAssessmentAgent,
    LearningAssessmentError,
    assess_learning_by_rules,
)
from app.agents.profile_diagnosis_agent import (
    ProfileDiagnosisAgent,
    ProfileDiagnosisError,
    diagnose_profile_by_rules,
)
from app.agents.quality_audit_agent import (
    QualityAuditAgent,
    QualityAuditError,
    audit_quality_by_rules,
)
from app.agents.resource_recommendation_agent import (
    ResourceRecommendationAgent,
    ResourceRecommendationError,
    recommend_resources_by_rules,
)
from app.agents.voice_output_agent import (
    VoiceOutputAgent,
    VoiceOutputError,
    generate_voice_output_mock,
)

__all__ = [
    "AssessmentAgent",
    "AssessmentError",
    "ContentGenerationAgent",
    "ContentGenerationError",
    "CourseContentAgent",
    "CourseContentError",
    "CoursePlanningAgent",
    "CoursePlanningError",
    "DecisionAgent",
    "DecisionAgentError",
    "LearningAssessmentAgent",
    "LearningAssessmentError",
    "ProfileDiagnosisAgent",
    "ProfileDiagnosisError",
    "QualityAuditAgent",
    "QualityAuditError",
    "ResourceRecommendationAgent",
    "ResourceRecommendationError",
    "VoiceOutputAgent",
    "VoiceOutputError",
    "assess_learning_by_rules",
    "audit_quality_by_rules",
    "arbitrate_generation_decision",
    "diagnose_profile_by_rules",
    "generate_chapter_content_by_template",
    "generate_assessment_by_rules",
    "generate_course_content_by_rules",
    "plan_course_by_rules",
    "recommend_resources_by_rules",
    "generate_voice_output_mock",
]
