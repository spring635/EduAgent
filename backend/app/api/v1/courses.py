from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import get_optional_current_user
from app.core.deps import require_user
from app.core.exceptions import AppException
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.schemas.course_content import CourseContentRequest
from app.schemas.course_planning import CoursePlanningApiRequest
from app.services.agent_chain_service import AgentChainGenerationRequest
from app.services.agent_chain_service import generate_agent_chain
from app.services.course_content_service import generate_chapter_content
from app.services.course_generation_orchestrator import CourseGenerationMvpRequest
from app.services.course_generation_orchestrator import generate_course_mvp
from app.services.course_planning_service import plan_course_outline
from app.services.course_service import get_course_learning_path
from app.services.course_service import get_course_package
from app.services.course_service import get_course_practice_guide
from app.services.course_service import get_course_review_report
from app.services.course_service import get_course_slides
from app.services.course_service import get_course_test_items
from app.services.generation_service import get_preview_course_for_user

router = APIRouter(prefix="/courses", tags=["courses"])


@router.post("/chapters/generate")
async def generate_course_chapter_content(
    payload: CourseContentRequest,
    request: Request,
    _current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=generate_chapter_content(payload),
        trace_id=request.state.trace_id,
    )


@router.post("/plan")
async def plan_course(
    payload: CoursePlanningApiRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=plan_course_outline(
            db,
            user_id=current_user.id,
            payload=payload,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/generate-mvp")
async def generate_course_mvp_pipeline(
    payload: CourseGenerationMvpRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=generate_course_mvp(
            db,
            user_id=current_user.id,
            payload=payload,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/generate-agent-chain")
async def generate_course_agent_chain(
    payload: AgentChainGenerationRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    return success_response(
        data=await generate_agent_chain(
            db,
            user_id=current_user.id,
            payload=payload,
            trace_id=request.state.trace_id,
        ),
        trace_id=request.state.trace_id,
    )


@router.post("/{course_id}/generate-full")
async def generate_full_course_from_preview(
    course_id: int,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(require_user),
):
    get_preview_course_for_user(
        db,
        user_id=current_user.id,
        preview_course_id=course_id,
    )
    raise AppException(
        code=409,
        message="formal_generation_requires_authorized_session",
        error={
            "reason_code": "formal_session_required",
            "user_message": "正式课程生成需要受控授权；当前预览课程已保留。",
        },
    )


@router.get("/{course_id}")
async def read_course_package(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount | None = Depends(get_optional_current_user),
):
    return success_response(
        data=get_course_package(db, course_id=course_id, current_user=current_user),
        trace_id=request.state.trace_id,
    )


@router.get("/{course_id}/slides")
async def read_course_slides(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount | None = Depends(get_optional_current_user),
):
    return success_response(
        data=get_course_slides(db, course_id=course_id, current_user=current_user),
        trace_id=request.state.trace_id,
    )


@router.get("/{course_id}/practice-guide")
async def read_course_practice_guide(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount | None = Depends(get_optional_current_user),
):
    return success_response(
        data=get_course_practice_guide(
            db,
            course_id=course_id,
            current_user=current_user,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/{course_id}/test-items")
async def read_course_test_items(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount | None = Depends(get_optional_current_user),
):
    return success_response(
        data=get_course_test_items(db, course_id=course_id, current_user=current_user),
        trace_id=request.state.trace_id,
    )


@router.get("/{course_id}/learning-path")
async def read_course_learning_path(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount | None = Depends(get_optional_current_user),
):
    return success_response(
        data=get_course_learning_path(
            db,
            course_id=course_id,
            current_user=current_user,
        ),
        trace_id=request.state.trace_id,
    )


@router.get("/{course_id}/review-report")
async def read_course_review_report(
    course_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount | None = Depends(get_optional_current_user),
):
    return success_response(
        data=get_course_review_report(
            db,
            course_id=course_id,
            current_user=current_user,
        ),
        trace_id=request.state.trace_id,
    )
