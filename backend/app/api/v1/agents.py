from fastapi import APIRouter, Depends, Request

from app.agents.content_generation_agent import ContentGenerationAgent
from app.agents.course_planning_agent import CoursePlanningAgent
from app.agents.learning_assessment_agent import LearningAssessmentAgent
from app.agents.resource_recommendation_agent import ResourceRecommendationAgent
from app.agents.voice_output_agent import VoiceOutputAgent
from app.core.deps import require_user
from app.core.response import success_response
from app.models.user import UserAccount
from app.schemas.content_generation import ChapterContentRequest
from app.schemas.course_planning import CoursePlanningRequest
from app.schemas.learning_assessment import LearningAssessmentRequest
from app.schemas.resource_recommendation import ResourceRecommendationRequest
from app.schemas.voice_output import VoiceOutputRequest

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("/course/plan")
async def plan_course_with_agent(
    payload: CoursePlanningRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    result = await CoursePlanningAgent().plan_async(payload)
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/content/generate-chapter")
async def generate_chapter_content_with_agent(
    payload: ChapterContentRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    result = await ContentGenerationAgent().generate_async(payload)
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/learning/assess")
async def assess_learning_with_agent(
    payload: LearningAssessmentRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    result = await LearningAssessmentAgent().assess_async(payload)
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/resources/recommend")
async def recommend_resources_with_agent(
    payload: ResourceRecommendationRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    result = await ResourceRecommendationAgent().recommend_async(payload)
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/voice/generate")
async def generate_voice_with_agent(
    payload: VoiceOutputRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    result = VoiceOutputAgent().generate(payload)
    return success_response(data=result, trace_id=request.state.trace_id)
