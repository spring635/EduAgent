from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.goal_service import confirm_goal_plan
from app.services.goal_service import confirm_learning_goal
from app.services.goal_service import get_goal_frozen_plan
from app.services.goal_service import preview_goal_plan
from app.services.goal_service import recognize_learning_goal_async
from app.services.goal_service import submit_goal_clarification

router = APIRouter(prefix="/goals", tags=["goals"])


class RecognizeGoalRequest(BaseModel):
    raw_input: str = Field(..., min_length=1, max_length=2000)

    @field_validator("raw_input")
    @classmethod
    def strip_raw_input(cls, value: str) -> str:
        stripped = " ".join(value.strip().split())
        if not stripped:
            raise ValueError("field cannot be blank")
        return stripped


class SubmitClarificationRequest(BaseModel):
    answers: dict[str, str] = Field(..., min_length=1)

    @field_validator("answers")
    @classmethod
    def strip_answers(cls, value: dict[str, str]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for question, answer in value.items():
            stripped_question = " ".join(question.strip().split())
            stripped_answer = " ".join(answer.strip().split())
            if not stripped_question or not stripped_answer:
                raise ValueError("question and answer cannot be blank")
            normalized[stripped_question] = stripped_answer
        if not normalized:
            raise ValueError("answers cannot be blank")
        return normalized


@router.post("/recognize")
async def recognize_goal(
    payload: RecognizeGoalRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = await recognize_learning_goal_async(
        db,
        user_id=current_user.id,
        raw_input=payload.raw_input,
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/{goal_id}/clarification")
async def submit_clarification(
    goal_id: int,
    payload: SubmitClarificationRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = submit_goal_clarification(
        db,
        user_id=current_user.id,
        goal_id=goal_id,
        answers=payload.answers,
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/{goal_id}/confirm")
async def confirm_goal(
    goal_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = confirm_learning_goal(
        db,
        user_id=current_user.id,
        goal_id=goal_id,
    )
    return success_response(data=result, trace_id=request.state.trace_id)


class ConfirmPlanRequest(BaseModel):
    plan: dict[str, object] = Field(..., description="Confirmed planning draft")


@router.post("/{goal_id}/plan-preview")
async def plan_preview(
    goal_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    """Phase 1.1: produce a planning draft for user review (not frozen)."""
    result = preview_goal_plan(db, user_id=current_user.id, goal_id=goal_id)
    return success_response(data=result, trace_id=request.state.trace_id)


@router.post("/{goal_id}/confirm-plan")
async def confirm_plan(
    goal_id: int,
    payload: ConfirmPlanRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    """Phase 1.1: freeze the confirmed outline onto the goal."""
    result = confirm_goal_plan(
        db,
        user_id=current_user.id,
        goal_id=goal_id,
        plan=payload.plan,
    )
    return success_response(data=result, trace_id=request.state.trace_id)


@router.get("/{goal_id}/plan")
async def get_frozen_plan(
    goal_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = get_goal_frozen_plan(db, user_id=current_user.id, goal_id=goal_id)
    return success_response(data=result, trace_id=request.state.trace_id)
