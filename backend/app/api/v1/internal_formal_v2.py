"""Capability-only import boundary for a custodian-signed v2 terminal report.

There is intentionally no HTTP route here for trust-anchor registration or
reservation.  Those operations remain server/coordinator-only.  The endpoint
accepts a one-time HMAC capability and a strictly validated safe report; it
does not authenticate an administrator claim or accept arbitrary PASS data.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.core.response import success_response
from app.db.session import get_db
from app.services.formal_evidence_service import (
    FormalEvidenceError,
    import_signed_v2_terminal_report,
    load_formal_v2_execution_ticket_secret,
)


router = APIRouter(prefix="/internal/formal-v2", tags=["internal-formal-v2"])


class FormalV2TerminalReportImportRequest(BaseModel):
    """Wire envelope only; report field validation remains in the ledger service."""

    model_config = ConfigDict(extra="forbid")

    execution_ticket: str = Field(min_length=1, max_length=4096)
    report: dict[str, Any]


@router.post("/terminal-report")
def import_terminal_report(
    payload: FormalV2TerminalReportImportRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Consume one server-issued capability and import its signed safe report."""

    try:
        ticket_secret = load_formal_v2_execution_ticket_secret()
        result = import_signed_v2_terminal_report(
            db,
            execution_ticket=payload.execution_ticket,
            ticket_secret=ticket_secret,
            report=payload.report,
        )
    except FormalEvidenceError as exc:
        # Do not echo a ticket, report detail, signature or private holdout
        # content.  The service has already consumed a valid reservation on a
        # malformed terminal report, so callers must never retry by force.
        raise AppException(
            code=409,
            message="formal v2 terminal report rejected",
            error={"error_code": "formal_v2_terminal_report_rejected"},
        ) from exc
    return success_response(data=result, trace_id=request.state.trace_id)
