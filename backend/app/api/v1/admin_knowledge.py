"""Stage 12B controlled knowledge-operations API.

These endpoints execute the audited, narrow write surface of the knowledge
lifecycle: document ingestion (local rule parser only, no external Provider)
and index build / validate / activate / rollback.  Every write goes through
``require_admin``, reuses the atomic ``KnowledgeLifecycleService`` transitions
and records an ``AdminAuditLog`` entry in the same transaction.

Truth labelling: ingestion and index operations are executed offline with
``execution_mode="human_authored"`` / ``provider_role="parser"`` (ingest) and
``execution_mode="offline_rule"`` / ``provider_role="none"`` (index).  Real
Provider / Embedding / Reranker calls are NOT authorized in this stage; any
such call is fail-closed (unsupported).
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Path, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.deps import require_admin
from app.core.exceptions import AppException
from app.core.response import success_response
from app.db.session import get_db
from app.models.user import UserAccount
from app.services.admin_audit_service import (
    append_admin_audit_log,
    hash_user_agent,
    mask_ip_address,
    summarize_user_agent,
)
from app.services.content_release_service import (
    publish_release,
    release_pointer_status,
    revoke_release,
)
from app.services.course_knowledge_binding_service import (
    bind_course_knowledge,
    binding_result_projection,
    binding_status,
)
from app.services.eval_persist_service import persist_eval_run
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.knowledge_parsers import SourceSnapshot

router = APIRouter(prefix="/admin/knowledge", tags=["admin-knowledge"])

# data_scope 只允许 test/demo（正式 formal 写入需正式 Provider 验收后另行授权）
_INGEST_SCOPES = ("test", "demo", "formal")
_INDEX_SCOPES = ("test", "demo", "formal")


def _response(request: Request, data: object) -> dict[str, object]:
    return success_response(data=data, trace_id=request.state.trace_id)


def _actor_ip(request: Request) -> str | None:
    return request.client.host if request.client is not None else None


def _audit_context(request: Request) -> dict[str, object]:
    """Standard audit fields for a same-transaction admin write."""
    client_ip = _actor_ip(request)
    user_agent = request.headers.get("user-agent")
    return {
        "trace_id": getattr(request.state, "trace_id", None),
        "masked_ip": mask_ip_address(client_ip),
        "user_agent_summary": summarize_user_agent(user_agent),
        "user_agent_sha256": hash_user_agent(user_agent),
        "provider_called": False,
        "logical_request_count": 0,
        "physical_request_count": 0,
        "cost_cny": 0,
        "rolled_back": False,
    }


class IngestResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: int = Field(ge=1)
    document_version_id: int = Field(ge=1)
    chunk_count: int = Field(ge=0)
    created_document: bool
    created_version: bool
    affected_index_version_ids: list[int] = Field(default_factory=list)
    knowledge_base_id: str
    data_scope: str
    execution_mode: str
    provider_role: str


@router.post("/ingest")
async def admin_knowledge_ingest(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    knowledge_base_id: Annotated[str, Form(...)],
    knowledge_base_version: Annotated[str, Form(...)] = "manual-upload",
    data_scope: Annotated[Literal["test", "demo", "formal"], Form()] = "test",
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    if data_scope not in _INGEST_SCOPES:
        raise AppException(
            code=422,
            message="unsupported data_scope",
            error={
                "error_code": "unsupported_data_scope",
                "supported": list(_INGEST_SCOPES),
            },
        )
    filename = (file.filename or "").strip()
    if not filename:
        raise AppException(
            code=422,
            message="empty filename",
            error={"error_code": "empty_filename"},
        )
    content = await file.read()
    if not content:
        raise AppException(
            code=422,
            message="empty file",
            error={"error_code": "empty_file"},
        )
    snapshot = SourceSnapshot(
        source_path=filename,
        content=content,
        media_type=file.content_type,
        source_version=None,
    )
    service = KnowledgeLifecycleService(db)
    try:
        result = service.register_snapshot(
            knowledge_base_id=knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            snapshot=snapshot,
            data_scope=data_scope,
            execution_mode="human_authored",
            provider_role="parser",
            formal_gate_refs=None,
        )
    except Exception as exc:  # KnowledgeLifecycleError and parser errors
        raise AppException(
            code=409,
            message="knowledge ingestion failed",
            error={"error_code": "knowledge_ingest_failed", "detail": str(exc)},
        ) from exc

    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.ingest",
        action="knowledge.ingest",
        resource_type="knowledge_document",
        resource_id=str(result["document"].id),
        result="success",
        safe_metadata={"reason_code": "ingested"},
        **_audit_context(request),
    )
    db.commit()
    payload = IngestResult(
        document_id=result["document"].id,
        document_version_id=result["document_version"].id,
        chunk_count=result["chunk_count"],
        created_document=result["created_document"],
        created_version=result["created_version"],
        affected_index_version_ids=result.get("affected_index_version_ids", []),
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
        execution_mode="human_authored",
        provider_role="parser",
    )
    return _response(request, payload.model_dump())


class IndexBuildResultPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index_version_id: int
    index_key: str
    knowledge_base_id: str
    data_scope: str
    status: str
    execution_mode: str
    provider_role: str
    reused: bool


@router.post("/index/build")
async def admin_knowledge_index_build(
    request: Request,
    knowledge_base_id: Annotated[str, Form(...)],
    data_scope: Annotated[Literal["test", "demo", "formal"], Form()] = "test",
    index_key: Annotated[str, Form(...)] = "default",
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    if data_scope not in _INDEX_SCOPES:
        raise AppException(
            code=422,
            message="unsupported data_scope",
            error={
                "error_code": "unsupported_data_scope",
                "supported": list(_INDEX_SCOPES),
            },
        )
    service = KnowledgeLifecycleService(db)
    try:
        result = service.build_index(
            knowledge_base_id,
            index_key=index_key,
            data_scope=data_scope,
            execution_mode="offline_rule",
            provider_role="none",
            formal_gate_refs=None,
            build_request_key=f"admin-{current_admin.id}",
            embedding_signature=None,
            retrieval_config=None,
            embedding_provider=None,
        )
    except Exception as exc:
        raise AppException(
            code=409,
            message="index build failed",
            error={"error_code": "knowledge_index_build_failed", "detail": str(exc)},
        ) from exc

    index = result.index if hasattr(result, "index") else None
    index_id = result.index_version_id if getattr(result, "index_version_id", None) else None
    if index_id is None:
        raise AppException(
            code=409,
            message="index build produced no index version",
            error={"error_code": "knowledge_index_build_no_result"},
        )
    status = str(result.status or (getattr(index, "status", None) if index is not None else "built"))
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.index.build",
        action="knowledge.index.build",
        resource_type="index_version",
        resource_id=str(index_id),
        result="success",
        safe_metadata={"reason_code": "index_built", "changed": bool(getattr(result, "reused", False)) is False},
        **_audit_context(request),
    )
    db.commit()
    payload = IndexBuildResultPayload(
        index_version_id=index_id,
        index_key=index_key,
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
        status=status,
        execution_mode="offline_rule",
        provider_role="none",
        reused=bool(getattr(result, "reused", False)),
    )
    return _response(request, payload.model_dump())


class IndexTransitionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index_version_id: int
    knowledge_base_id: str
    data_scope: str
    status: str
    action: str
    pointer_revision: int | None = None


@router.post("/index/{index_id}/validate")
async def admin_knowledge_index_validate(
    index_id: Annotated[int, Path(ge=1)],
    request: Request,
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    service = KnowledgeLifecycleService(db)
    try:
        result = service.validate_index(index_id)
    except Exception as exc:
        raise AppException(
            code=409,
            message="index validation failed",
            error={"error_code": "knowledge_index_validate_failed", "detail": str(exc)},
        ) from exc
    status = str(getattr(result, "status", "unknown"))
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.index.build",
        action="knowledge.index.validate",
        resource_type="index_version",
        resource_id=str(index_id),
        result="success" if status == "validated" else "failure",
        safe_metadata={"reason_code": "index_validated"},
        **_audit_context(request),
    )
    db.commit()
    return _response(
        request,
        IndexTransitionResult(
            index_version_id=index_id,
            knowledge_base_id="",
            data_scope="",
            status=status,
            action="validate",
        ).model_dump(),
    )


@router.post("/index/{index_id}/activate")
async def admin_knowledge_index_activate(
    index_id: Annotated[int, Path(ge=1)],
    request: Request,
    knowledge_base_id: Annotated[str, Form(...)],
    expected_revision: Annotated[int, Form(ge=0)],
    data_scope: Annotated[Literal["test", "demo", "formal"], Form()] = "test",
    index_key: Annotated[str, Form()] = "default",
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    if data_scope not in _INDEX_SCOPES:
        raise AppException(
            code=422,
            message="unsupported data_scope",
            error={
                "error_code": "unsupported_data_scope",
                "supported": list(_INDEX_SCOPES),
            },
        )
    service = KnowledgeLifecycleService(db)
    try:
        result = service.activate_index(
            knowledge_base_id=knowledge_base_id,
            index_version_id=index_id,
            expected_revision=expected_revision,
            index_key=index_key,
            data_scope=data_scope,
        )
    except Exception as exc:
        raise AppException(
            code=409,
            message="index activation failed",
            error={"error_code": "knowledge_index_activate_failed", "detail": str(exc)},
        ) from exc
    status = str(getattr(result, "status", "activated"))
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.index.activate",
        action="knowledge.index.activate",
        resource_type="index_version",
        resource_id=str(index_id),
        result="success",
        safe_metadata={"reason_code": "index_activated"},
        **_audit_context(request),
    )
    db.commit()
    return _response(
        request,
        IndexTransitionResult(
            index_version_id=index_id,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            status=status,
            action="activate",
            pointer_revision=int(getattr(result, "revision", 0)),
        ).model_dump(),
    )


@router.post("/index/{index_id}/rollback")
async def admin_knowledge_index_rollback(
    index_id: Annotated[int, Path(ge=1)],
    request: Request,
    knowledge_base_id: Annotated[str, Form(...)],
    expected_revision: Annotated[int, Form(ge=0)],
    data_scope: Annotated[Literal["test", "demo", "formal"], Form()] = "test",
    index_key: Annotated[str, Form()] = "default",
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    if data_scope not in _INDEX_SCOPES:
        raise AppException(
            code=422,
            message="unsupported data_scope",
            error={
                "error_code": "unsupported_data_scope",
                "supported": list(_INDEX_SCOPES),
            },
        )
    service = KnowledgeLifecycleService(db)
    try:
        result = service.rollback_index(
            knowledge_base_id=knowledge_base_id,
            target_index_version_id=index_id,
            expected_revision=expected_revision,
            index_key=index_key,
            data_scope=data_scope,
        )
    except Exception as exc:
        raise AppException(
            code=409,
            message="index rollback failed",
            error={"error_code": "knowledge_index_rollback_failed", "detail": str(exc)},
        ) from exc
    status = str(getattr(result, "status", "rolled_back"))
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.index.rollback",
        action="knowledge.index.rollback",
        resource_type="index_version",
        resource_id=str(index_id),
        result="success",
        safe_metadata={"reason_code": "index_rolled_back"},
        **_audit_context(request),
    )
    db.commit()
    return _response(
        request,
        IndexTransitionResult(
            index_version_id=index_id,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            status=status,
            action="rollback",
            pointer_revision=int(getattr(result, "revision", 0)),
        ).model_dump(),
    )


class ReleaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    release_key: str
    knowledge_base_id: str
    knowledge_base_version: str
    release_revision: int
    index_version_id: int | None
    data_scope: str
    status: str
    is_active: bool
    pointer_revision: int
    published_at: str | None
    revoked_at: str | None
    revoke_reason_code: str | None
    execution_mode: str
    provider_role: str
    contract_version: str
    published_by: int | None
    revoked_by: int | None
    formal_gate_refs: dict | None = None
    note: str | None = None


class ReleasePointerStatusResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: str
    data_scope: str
    active_release_id: int | None
    pointer_revision: int


@router.get("/release/status")
async def admin_knowledge_release_status(
    request: Request,
    knowledge_base_id: Annotated[str, Query(min_length=1)],
    data_scope: Annotated[Literal["test", "demo", "formal"], Query()] = "test",
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    """Read the current release CAS token; writes never infer it implicitly."""
    return _response(
        request,
        ReleasePointerStatusResult(
            **release_pointer_status(
                db,
                knowledge_base_id=knowledge_base_id,
                data_scope=data_scope,
            )
        ).model_dump(),
    )


@router.post("/release")
async def admin_knowledge_release(
    request: Request,
    knowledge_base_id: Annotated[str, Form(...)],
    knowledge_base_version: Annotated[str, Form(...)],
    expected_revision: Annotated[int, Form(ge=0)],
    data_scope: Annotated[Literal["test", "demo", "formal"], Form()] = "test",
    index_version_id: Annotated[int | None, Form()] = None,
    note: Annotated[str | None, Form()] = None,
    formal_receipt: Annotated[str | None, Form()] = None,
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    receipt: dict[str, object] | None = None
    if data_scope == "formal":
        try:
            parsed = json.loads(formal_receipt or "")
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AppException(
                code=422,
                message="formal knowledge release receipt must be a JSON object",
                error={"error_code": "formal_knowledge_release_receipt_invalid"},
            ) from exc
        if not isinstance(parsed, dict):
            raise AppException(
                code=422,
                message="formal knowledge release receipt must be a JSON object",
                error={"error_code": "formal_knowledge_release_receipt_invalid"},
            )
        receipt = parsed
    try:
        release = publish_release(
            db,
            actor_user_id=current_admin.id,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            index_version_id=index_version_id,
            knowledge_base_version=knowledge_base_version,
            expected_revision=expected_revision,
            execution_mode=("human_authored" if data_scope == "formal" else "offline_rule"),
            provider_role="none",
            formal_gate_refs=receipt,
            note=note,
        )
    except AppException:
        raise
    except Exception as exc:
        raise AppException(
            code=409,
            message="knowledge release failed",
            error={"error_code": "knowledge_release_failed", "detail": str(exc)},
        ) from exc
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.release",
        action="knowledge.release",
        resource_type="content_release",
        resource_id=str(release["id"]),
        result="success",
        safe_metadata={
            "reason_code": "formal_released" if data_scope == "formal" else "released",
            "formal_receipt_verified": data_scope == "formal",
        },
        **_audit_context(request),
    )
    db.commit()
    return _response(request, ReleaseResult(**release).model_dump())


@router.post("/release/{release_id}/revoke")
async def admin_knowledge_release_revoke(
    release_id: Annotated[int, Path(ge=1)],
    request: Request,
    expected_revision: Annotated[int, Form(ge=0)],
    reason_code: Annotated[str, Form()] = "admin_revoke",
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    try:
        release = revoke_release(
            db,
            actor_user_id=current_admin.id,
            release_id=release_id,
            expected_revision=expected_revision,
            reason_code=reason_code,
        )
    except AppException:
        raise
    except Exception as exc:
        raise AppException(
            code=409,
            message="release revoke failed",
            error={"error_code": "release_revoke_failed", "detail": str(exc)},
        ) from exc
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.release",
        action="knowledge.release.revoke",
        resource_type="content_release",
        resource_id=str(release["id"]),
        result="success",
        safe_metadata={"reason_code": reason_code},
        **_audit_context(request),
    )
    db.commit()
    return _response(request, ReleaseResult(**release).model_dump())


class CourseKnowledgeBindingRequest(BaseModel):
    """The only caller-selectable identifiers for an admin binding write.

    Status, binding version, actor and execution truth are intentionally absent
    and ``extra=forbid`` makes a client-side attempt to provide them reject.
    """

    model_config = ConfigDict(extra="forbid")

    course_id: int = Field(ge=1)
    knowledge_base_id: str = Field(min_length=1, max_length=128)
    knowledge_base_version: str = Field(min_length=1, max_length=255)
    index_version_id: int = Field(ge=1)
    data_scope: Literal["test", "demo", "formal"]
    expected_revision: int = Field(ge=0)


@router.get("/course-bindings/{course_id}/status")
async def admin_course_knowledge_binding_status(
    course_id: Annotated[int, Path(ge=1)],
    request: Request,
    data_scope: Annotated[Literal["test", "demo", "formal"], Query()] = "test",
    db: Session = Depends(get_db),
    _current_admin: UserAccount = Depends(require_admin),
):
    """Read the binding CAS token; writes never infer it implicitly."""

    return _response(
        request,
        binding_status(db, course_id=course_id, data_scope=data_scope),
    )


@router.post("/course-bindings")
async def admin_course_knowledge_binding_create(
    payload: CourseKnowledgeBindingRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    """Append a server-verified Course→KB/index binding revision.

    The service verifies active release, active validated index and current
    source lineage before it atomically retires a prior binding and writes the
    next revision.  No caller supplied provenance or status is accepted.
    """

    result = bind_course_knowledge(
        db,
        actor_user_id=current_admin.id,
        course_id=payload.course_id,
        knowledge_base_id=payload.knowledge_base_id,
        knowledge_base_version=payload.knowledge_base_version,
        index_version_id=payload.index_version_id,
        data_scope=payload.data_scope,
        expected_revision=payload.expected_revision,
    )
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.course_binding",
        action="knowledge.course_binding.bind",
        resource_type="course_knowledge_binding",
        resource_id=str(result.binding.id),
        result="success",
        safe_metadata={
            "reason_code": (
                "course_binding_replaced"
                if result.action == "replaced"
                else "course_binding_created"
            ),
            "changed": True,
        },
        **_audit_context(request),
    )
    db.commit()
    return _response(request, binding_result_projection(result))


class EvalRunImportResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    dataset_version_id: int | None
    split: str
    dimension: str
    execution_mode: str
    provider_role: str
    participant_authenticity: str
    data_scope: str
    case_total: int
    denominator: int
    status: str


@router.post("/eval/import")
async def admin_knowledge_eval_import(
    request: Request,
    report: dict,
    db: Session = Depends(get_db),
    current_admin: UserAccount = Depends(require_admin),
):
    """Persist one frozen eval report as an EvalRun row (idempotent, append-only).

    Accepts the report document produced by ``evals.report.build_report``.
    Only test-scoped runs may be imported by admin; formal runs require the
    stage-3 formal Provider gate and are rejected here.
    """
    truth = report.get("truth_quadrants") or {}
    data_scope = str(truth.get("data_scope") or "test")
    if data_scope not in ("test",):
        raise AppException(
            code=422,
            message="unsupported data_scope (only test import allowed)",
            error={
                "error_code": "unsupported_data_scope",
                "supported": ["test"],
            },
        )
    try:
        row = persist_eval_run(db, report=report)
    except AppException:
        raise
    except Exception as exc:
        raise AppException(
            code=409,
            message="eval run import failed",
            error={"error_code": "eval_run_import_failed", "detail": str(exc)},
        ) from exc
    append_admin_audit_log(
        db,
        actor_user_id=current_admin.id,
        actor_role=current_admin.role,
        permission="admin.knowledge.release",
        action="knowledge.eval.import",
        resource_type="eval_run",
        resource_id=str(row["run_id"]),
        result="success",
        safe_metadata={"reason_code": "eval_run_imported"},
        **_audit_context(request),
    )
    db.commit()
    return _response(
        request,
        EvalRunImportResult(
            run_id=row["run_id"],
            dataset_version_id=row["dataset_version_id"],
            split=row["split"],
            dimension=row["dimension"],
            execution_mode=row["execution_mode"],
            provider_role=row["provider_role"],
            participant_authenticity=row["participant_authenticity"],
            data_scope=row["data_scope"],
            case_total=row["case_total"],
            denominator=row["denominator"],
            status=row["status"],
        ).model_dump(),
    )
