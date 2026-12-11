"""Stage 12A read-only + Stage 12B controlled administration API.

Every route uses the database-reloaded ``require_admin`` boundary.  The
Stage 12A surface is strictly READ-ONLY (no hidden write path).  Stage 12B
adds the deliberately narrow, audited write surface: generation-task
cancellation and safe user status/role changes.  All projections mask
sensitive fields (email/phone/avatar) and keep Provider configuration, full
prompts and user privacy out of the response.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import require_admin
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.schemas.admin import AdminCancelResult
from app.schemas.admin import AdminUserPatch
from app.services.admin_generation_task_service import cancel_generation_task_as_admin
from app.services.admin_read_service import get_agent_run_detail
from app.services.admin_read_service import get_audit_event_detail
from app.services.admin_read_service import get_course_detail
from app.services.admin_read_service import get_dashboard
from app.services.admin_read_service import get_generation_task_detail
from app.services.admin_read_service import get_knowledge_base_detail
from app.services.admin_read_service import get_operations
from app.services.admin_read_service import get_roles
from app.services.admin_read_service import get_system_status
from app.services.admin_read_service import get_user_detail
from app.services.admin_read_service import list_agent_runs
from app.services.admin_read_service import list_agents
from app.services.admin_read_service import list_audit_events
from app.services.admin_read_service import list_courses
from app.services.admin_read_service import list_generation_tasks
from app.services.admin_read_service import list_knowledge_bases
from app.services.admin_read_service import list_resources
from app.services.admin_read_service import list_users
from app.services.admin_user_service import update_user_as_admin


router = APIRouter(prefix="/admin", tags=["admin"])


def _response(request: Request, data: object) -> dict[str, object]:
    return success_response(data=data, trace_id=request.state.trace_id)


@router.get("/ping")
async def admin_ping(
    request: Request,
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, {"status": "ok"})


@router.get("/dashboard")
async def admin_dashboard(
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_dashboard(db))


@router.get("/operations")
async def admin_operations(
    request: Request,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_operations(db, days=days))


@router.get("/generation-tasks")
async def admin_generation_tasks(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    status: str | None = None,
    stage: str | None = None,
    source: str | None = None,
    user_id: Annotated[int | None, Query(ge=1)] = None,
    course_id: Annotated[int | None, Query(ge=1)] = None,
    username: str | None = None,
    search: str | None = None,
    provider: str | None = None,
    has_repair: bool | None = None,
    has_fallback: bool | None = None,
    quality_gate: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_generation_tasks(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            status=status,
            stage=stage,
            source=source,
            user_id=user_id,
            course_id=course_id,
            username=username,
            search=search,
            provider=provider,
            has_repair=has_repair,
            has_fallback=has_fallback,
            quality_gate=quality_gate,
            created_from=created_from,
            created_to=created_to,
        ),
    )


@router.get("/generation-tasks/{task_id}")
async def admin_generation_task_detail(
    task_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_generation_task_detail(db, task_id=task_id))


@router.get("/agents")
async def admin_agents(
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, list_agents(db))


@router.get("/agent-runs")
async def admin_agent_runs(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    task_id: Annotated[int | None, Query(ge=1)] = None,
    agent_key: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_agent_runs(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            task_id=task_id,
            agent_key=agent_key,
            status=status,
        ),
    )


@router.get("/agent-runs/{run_id}")
async def admin_agent_run_detail(
    run_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_agent_run_detail(db, run_id=run_id))


@router.get("/audit-logs")
async def admin_audit_logs(
    event_source: Annotated[
        Literal[
            "generation_agent",
            "tutor_dispatch",
            "formal_acceptance",
            "admin_action",
        ],
        Query(),
    ],
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    result: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_audit_events(
            db,
            event_source=event_source,
            page=page,
            page_size=page_size,
            result=result,
        ),
    )


@router.get("/audit-logs/{event_id}")
async def admin_audit_log_detail(
    event_id: str,
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_audit_event_detail(db, event_id=event_id))


@router.get("/courses")
async def admin_courses(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    status: str | None = None,
    user_id: Annotated[int | None, Query(ge=1)] = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_courses(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            status=status,
            user_id=user_id,
            search=search,
        ),
    )


@router.get("/courses/{course_id}")
async def admin_course_detail(
    course_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_course_detail(db, course_id=course_id))


@router.get("/resources")
async def admin_resources(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "source_path",
    sort_order: Literal["asc", "desc"] = "asc",
    search: str | None = None,
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_resources(
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            search=search,
        ),
    )


@router.get("/knowledge-bases")
async def admin_knowledge_bases(
    request: Request,
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, list_knowledge_bases())


@router.get("/knowledge-bases/{knowledge_base_id}")
async def admin_knowledge_base_detail(
    knowledge_base_id: str,
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        get_knowledge_base_detail(
            knowledge_base_id=knowledge_base_id,
            page=page,
            page_size=page_size,
        ),
    )


@router.get("/users")
async def admin_users(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    role: str | None = None,
    status: str | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_users(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            role=role,
            status=status,
            search=search,
        ),
    )


@router.get("/users/{user_id}")
async def admin_user_detail(
    user_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_user_detail(db, user_id=user_id))


@router.get("/roles")
async def admin_roles(
    request: Request,
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_roles())


@router.get("/system-status")
async def admin_system_status(
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_system_status(db))


# ---------------------------------------------------------------------------
# Stage 12B controlled write surface (audited, narrow, fail-closed)
# ---------------------------------------------------------------------------


@router.post("/generation-tasks/{task_id}/cancel")
async def admin_cancel_generation_task(
    task_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    result = cancel_generation_task_as_admin(
        db,
        actor=current_admin,
        task_id=task_id,
        trace_id=getattr(request.state, "trace_id", None),
        client_ip=request.client.host if request.client is not None else None,
        user_agent=request.headers.get("user-agent"),
    )
    return _response(request, AdminCancelResult.model_validate(result).model_dump())


@router.patch("/users/{user_id}")
async def admin_update_user(
    user_id: Annotated[int, Path(ge=1)],
    payload: AdminUserPatch,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        update_user_as_admin(
            db,
            actor=current_admin,
            user_id=user_id,
            patch=payload,
            trace_id=getattr(request.state, "trace_id", None),
            client_ip=request.client.host if request.client is not None else None,
            user_agent=request.headers.get("user-agent"),
        ),
    )
