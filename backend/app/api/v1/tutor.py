from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.schemas.tutor_api import CreateTutorMessage
from app.services.tutor_service import (
    create_tutor_message,
    delete_tutor_session,
    get_tutor_request,
    get_tutor_session,
    list_tutor_sessions,
)


router = APIRouter(tags=["tutor"])


@router.post("/courses/{course_id}/tutor/messages")
async def post_tutor_message(
    course_id: int,
    payload: CreateTutorMessage,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = create_tutor_message(
        db,
        user_id=current_user.id,
        course_id=course_id,
        payload=payload,
    )
    data = result.model_dump(mode="json")
    if "retry_after_seconds" in data:
        response.status_code = 202
        response.headers["Retry-After"] = str(data["retry_after_seconds"])
        response.headers["Location"] = f"/api/v1/tutor/requests/{data['request_id']}"
    elif data["request"]["replayed"]:
        response.headers["Idempotency-Replayed"] = "true"
    return success_response(data=data, trace_id=request.state.trace_id)


@router.get("/courses/{course_id}/tutor/sessions")
async def get_course_tutor_sessions(
    course_id: int,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = list_tutor_sessions(
        db,
        user_id=current_user.id,
        course_id=course_id,
        page=page,
        page_size=page_size,
    )
    return success_response(data=result.model_dump(mode="json"), trace_id=request.state.trace_id)


@router.get("/tutor/requests/{request_id}")
async def get_tutor_request_status(
    request_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = get_tutor_request(db, user_id=current_user.id, request_id=request_id)
    return success_response(data=result.model_dump(mode="json"), trace_id=request.state.trace_id)


@router.get("/tutor/sessions/{session_id}")
async def get_tutor_session_detail(
    session_id: int,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = get_tutor_session(
        db,
        user_id=current_user.id,
        session_id=session_id,
        page=page,
        page_size=page_size,
    )
    return success_response(data=result.model_dump(mode="json"), trace_id=request.state.trace_id)


@router.delete("/tutor/sessions/{session_id}")
async def delete_tutor_session_route(
    session_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    result = delete_tutor_session(db, user_id=current_user.id, session_id=session_id)
    return success_response(data=result.model_dump(mode="json"), trace_id=request.state.trace_id)
