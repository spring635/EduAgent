"""Stage 12A read-only governance API.

All endpoints are GET-only behind ``require_admin``.  They expose knowledge
(documents / chunks / index / retrieval / lineage), task & decision truth
(multi-agent tasks, review-log truth dimensions) and learning-state
projections (learner profiles / mastery snapshots) plus a reproducible
governance overview.  No write, publish, re-index or revocation endpoint
exists here — those are Stage 12B controlled operations.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from app.core.deps import require_admin
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.admin_governance_read_service import (
    get_governance_overview,
    get_index_version_detail,
    get_knowledge_document_detail,
    get_multi_agent_task_detail,
    list_artifact_lineage,
    list_canonical_chunks,
    list_index_events,
    list_index_versions,
    list_knowledge_documents,
    list_learner_profiles,
    list_mastery_snapshots,
    list_multi_agent_tasks,
    list_retrieval_runs,
    list_review_logs,
)
from app.services.eval_persist_service import list_eval_runs
from app.services.admin_governance_read_service import list_test_items


router = APIRouter(prefix="/admin/governance", tags=["admin-governance"])


def _response(request: Request, data: object) -> dict[str, object]:
    return success_response(data=data, trace_id=request.state.trace_id)


@router.get("/overview")
async def admin_governance_overview(
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(request, get_governance_overview(db))


@router.get("/documents")
async def admin_governance_documents(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    data_scope: str | None = None,
    status: str | None = None,
    knowledge_base_id: str | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_knowledge_documents(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            data_scope=data_scope,
            status=status,
            knowledge_base_id=knowledge_base_id,
            search=search,
        ),
    )


@router.get("/documents/{document_id}")
async def admin_governance_document_detail(
    document_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request, get_knowledge_document_detail(db, document_id=document_id)
    )


@router.get("/chunks")
async def admin_governance_chunks(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "id",
    sort_order: Literal["asc", "desc"] = "desc",
    data_scope: str | None = None,
    knowledge_base_id: str | None = None,
    document_version_id: Annotated[int | None, Query(ge=1)] = None,
    verification_status: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_canonical_chunks(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            data_scope=data_scope,
            knowledge_base_id=knowledge_base_id,
            document_version_id=document_version_id,
            verification_status=verification_status,
        ),
    )


@router.get("/index-versions")
async def admin_governance_index_versions(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    data_scope: str | None = None,
    status: str | None = None,
    index_key: str | None = None,
    execution_mode: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_index_versions(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            data_scope=data_scope,
            status=status,
            index_key=index_key,
            execution_mode=execution_mode,
        ),
    )


@router.get("/index-versions/{index_id}")
async def admin_governance_index_version_detail(
    index_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request, get_index_version_detail(db, index_id=index_id)
    )


@router.get("/index-events")
async def admin_governance_index_events(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_order: Literal["asc", "desc"] = "desc",
    index_key: str | None = None,
    data_scope: str | None = None,
    event_type: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_index_events(
            db,
            page=page,
            page_size=page_size,
            sort_order=sort_order,
            index_key=index_key,
            data_scope=data_scope,
            event_type=event_type,
        ),
    )


@router.get("/retrieval-runs")
async def admin_governance_retrieval_runs(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    data_scope: str | None = None,
    purpose: str | None = None,
    status: str | None = None,
    fallback_used: bool | None = None,
    execution_mode: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_retrieval_runs(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            data_scope=data_scope,
            purpose=purpose,
            status=status,
            fallback_used=fallback_used,
            execution_mode=execution_mode,
        ),
    )


@router.get("/lineage")
async def admin_governance_lineage(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_order: Literal["asc", "desc"] = "desc",
    data_scope: str | None = None,
    artifact_type: str | None = None,
    resolution_status: str | None = None,
    freshness_status: str | None = None,
    review_status: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_artifact_lineage(
            db,
            page=page,
            page_size=page_size,
            sort_order=sort_order,
            data_scope=data_scope,
            artifact_type=artifact_type,
            resolution_status=resolution_status,
            freshness_status=freshness_status,
            review_status=review_status,
        ),
    )


@router.get("/multi-agent-tasks")
async def admin_governance_multi_agent_tasks(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    state: str | None = None,
    data_scope: str | None = None,
    execution_mode: str | None = None,
    generation_task_id: Annotated[int | None, Query(ge=1)] = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_multi_agent_tasks(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            state=state,
            data_scope=data_scope,
            execution_mode=execution_mode,
            generation_task_id=generation_task_id,
        ),
    )


@router.get("/multi-agent-tasks/{task_id}")
async def admin_governance_multi_agent_task_detail(
    task_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request, get_multi_agent_task_detail(db, task_id=task_id)
    )


@router.get("/review-logs")
async def admin_governance_review_logs(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_by: str = "reviewed_at",
    sort_order: Literal["asc", "desc"] = "desc",
    user_id: Annotated[int | None, Query(ge=1)] = None,
    course_id: Annotated[int | None, Query(ge=1)] = None,
    data_scope: str | None = None,
    execution_mode: str | None = None,
    qualification_status: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_review_logs(
            db,
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_order=sort_order,
            user_id=user_id,
            course_id=course_id,
            data_scope=data_scope,
            execution_mode=execution_mode,
            qualification_status=qualification_status,
        ),
    )


@router.get("/learner-profiles")
async def admin_governance_learner_profiles(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_order: Literal["asc", "desc"] = "desc",
    user_id: Annotated[int | None, Query(ge=1)] = None,
    profile_source: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_learner_profiles(
            db,
            page=page,
            page_size=page_size,
            sort_order=sort_order,
            user_id=user_id,
            profile_source=profile_source,
        ),
    )


@router.get("/mastery-snapshots")
async def admin_governance_mastery_snapshots(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    sort_order: Literal["asc", "desc"] = "desc",
    user_id: Annotated[int | None, Query(ge=1)] = None,
    course_id: Annotated[int | None, Query(ge=1)] = None,
    data_scope: str | None = None,
    evidence_level: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_mastery_snapshots(
            db,
            page=page,
            page_size=page_size,
            sort_order=sort_order,
            user_id=user_id,
            course_id=course_id,
            data_scope=data_scope,
            evidence_level=evidence_level,
        ),
    )


@router.get("/test-items")
async def admin_governance_test_items(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    course_id: Annotated[int | None, Query(ge=1)] = None,
    question_type: str | None = None,
    difficulty: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_test_items(
            db,
            page=page,
            page_size=page_size,
            course_id=course_id,
            question_type=question_type,
            difficulty=difficulty,
        ),
    )


@router.get("/eval-runs")
async def admin_governance_eval_runs(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    dimension: str | None = None,
    split: str | None = None,
    data_scope: str | None = None,
    execution_mode: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    return _response(
        request,
        list_eval_runs(
            db,
            page=page,
            page_size=page_size,
            dimension=dimension,
            split=split,
            data_scope=data_scope,
            execution_mode=execution_mode,
        ),
    )


@router.get("/releases")
async def admin_governance_releases(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    knowledge_base_id: str | None = None,
    data_scope: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    from app.services.content_release_service import list_releases

    return _response(
        request,
        list_releases(
            db,
            page=page,
            page_size=page_size,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            status=status,
        ),
    )
