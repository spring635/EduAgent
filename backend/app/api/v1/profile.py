from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.profile_service import get_my_profile
from app.services.profile_service import get_profile_update_logs
from app.services.profile_service import get_questionnaire_config
from app.services.profile_service import submit_questionnaire

router = APIRouter(prefix="/profile", tags=["profile"])


class SubmitQuestionnaireRequest(BaseModel):
    questionnaire_version: str = Field(..., min_length=1, max_length=32)
    answers: dict[str, object] = Field(default_factory=dict)

    @field_validator("questionnaire_version")
    @classmethod
    def strip_questionnaire_version(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("field cannot be blank")
        return stripped


@router.get("/questionnaire")
async def get_profile_questionnaire(
    request: Request,
):
    return success_response(
        data=get_questionnaire_config(),
        trace_id=request.state.trace_id,
    )


@router.get("/me")
async def get_current_profile(
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_my_profile(db, user_id=current_user.id),
        trace_id=request.state.trace_id,
    )


@router.get("/update-logs")
async def get_current_profile_update_logs(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_profile_update_logs(
            db,
            user_id=current_user.id,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/questionnaire")
async def submit_profile_questionnaire(
    payload: SubmitQuestionnaireRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = submit_questionnaire(
        db,
        user_id=current_user.id,
        questionnaire_version=payload.questionnaire_version,
        answers=payload.answers,
    )
    return success_response(
        data=result,
        trace_id=request.state.trace_id,
    )
