"""Read-only current formal-gate projection for administrators.

No endpoint in this router accepts a PASS report or writes evidence.  Formal
evidence is imported only by the controlled runner services.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import require_admin
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.formal_evidence_service import get_current_formal_gate_projection


router = APIRouter(prefix="/admin/formal-gates", tags=["admin-formal-gates"])


@router.get("/current")
async def get_current_formal_gates(
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return success_response(
        data=get_current_formal_gate_projection(db),
        trace_id=request.state.trace_id,
    )
