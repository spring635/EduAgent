from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.learning_service import add_my_course
from app.services.learning_service import complete_course
from app.services.learning_service import delete_my_course
from app.services.learning_service import get_my_courses
from app.services.learning_service import update_course_progress

router = APIRouter(prefix="/my", tags=["my-learning"])

MyCourseStatus = Literal["saved", "learning", "completed", "archived"]


class AddMyCourseRequest(BaseModel):
    course_id: int = Field(..., ge=1)


class UpdateCourseProgressRequest(BaseModel):
    progress: Decimal = Field(..., ge=0, le=100)
    current_slide_no: int | None = Field(default=None, ge=1)
    status: MyCourseStatus | None = None


@router.post("/courses")
async def add_current_user_course(
    payload: AddMyCourseRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    add_my_course(db, user_id=current_user.id, course_id=payload.course_id)
    return success_response(data={}, trace_id=request.state.trace_id)


@router.get("/courses")
async def list_current_user_courses(
    request: Request,
    status: MyCourseStatus | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=get_my_courses(
            db,
            user_id=current_user.id,
            status=status,
            page=page,
            page_size=page_size,
        ),
        trace_id=request.state.trace_id,
    )


@router.put("/courses/{course_id}/progress")
async def update_current_user_course_progress(
    course_id: int,
    payload: UpdateCourseProgressRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    update_course_progress(
        db,
        user_id=current_user.id,
        course_id=course_id,
        progress=payload.progress,
        current_slide_no=payload.current_slide_no,
        status=payload.status,
    )
    return success_response(data={}, trace_id=request.state.trace_id)


@router.post("/courses/{course_id}/complete")
async def complete_current_user_course(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    complete_course(db, user_id=current_user.id, course_id=course_id)
    return success_response(data={}, trace_id=request.state.trace_id)


@router.delete("/courses/{course_id}")
async def delete_current_user_course(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    delete_my_course(db, user_id=current_user.id, course_id=course_id)
    return success_response(data={}, trace_id=request.state.trace_id)
