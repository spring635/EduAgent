from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.learning_overview_service import get_learning_overview


router = APIRouter(prefix="/learning", tags=["learning"])


@router.get("/overview")
async def read_learning_overview(
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_learning_overview(db, user_id=current_user.id),
        trace_id=request.state.trace_id,
    )
