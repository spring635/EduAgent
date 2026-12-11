from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.agents.profile_diagnosis_agent import ProfileDiagnosisAgent
from app.core.config import get_settings
from app.core.deps import require_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.schemas.profile_diagnosis import ProfileDiagnosisRequest
from app.services.rag_demo_seed_service import rag_demo_catalog

router = APIRouter(prefix="/profiles", tags=["profiles"])


@router.get("/rag-demo")
async def get_rag_demo_profiles(
    request: Request,
    db: Session = Depends(get_db),
):
    settings = get_settings()
    return success_response(
        data=rag_demo_catalog(db, enabled=settings.enable_rag_demo_seed),
        trace_id=request.state.trace_id,
    )


@router.post("/diagnose")
async def diagnose_profile(
    payload: ProfileDiagnosisRequest,
    request: Request,
    current_user: UserAccount = Depends(require_user),
):
    result = await ProfileDiagnosisAgent().diagnose_async(payload)
    return success_response(data=result, trace_id=request.state.trace_id)
