from fastapi import APIRouter, Depends, Request

from app.agents.assessment_agent import AssessmentAgent
from app.core.deps import require_user
from app.core.response import success_response
from app.models.user import UserAccount
from app.schemas.assessment import AssessmentRequest

router = APIRouter(prefix="/assessments", tags=["assessments"])


@router.post("/generate")
async def generate_assessment(
    payload: AssessmentRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=AssessmentAgent().generate(payload),
        trace_id=request.state.trace_id,
    )
