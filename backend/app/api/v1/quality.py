from fastapi import APIRouter, Depends, Request

from app.core.deps import require_user
from app.core.response import success_response
from app.models.user import UserAccount
from app.schemas.quality_audit import QualityAuditRequest
from app.services.quality_audit_service import audit_quality

router = APIRouter(prefix="/quality", tags=["quality"])


@router.post("/audit")
async def audit_quality_result(
    payload: QualityAuditRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=audit_quality(payload),
        trace_id=request.state.trace_id,
    )
