from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
import socket
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.models.generation import (
    GenerationTask,
    GenerationTaskCheckpoint,
    GenerationTaskEvent,
)
from app.services.canonical_hash_service import canonical_sha256


RUNTIME_CONTRACT_VERSION = "generation.runtime.v1"
CHECKPOINT_CONTRACT_VERSION = "generation.checkpoint.v1"
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
ACTIVE_STATUSES = frozenset({"created", "running"})
GENERATION_STAGE_CODES = (
    "target_recognition",
    "diagnosis",
    "retrieval",
    "planning",
    "course_generation",
    "practice_test",
    "review",
    "decision",
)
SAFE_EVENT_TYPES = frozenset(
    {
        "task_created",
        "task_claimed",
        "lease_transferred",
        "stage_started",
        "checkpoint_saved",
        "task_resumed",
        "task_cancelled",
        "budget_exhausted",
        "task_completed",
        "task_failed",
        # Phase 1.2: emitted per generated page by the page-level content
        # driver; metadata keys are allowlisted below.
        "page_ready",
    }
)
SAFE_EVENT_METADATA_KEYS = frozenset(
    {
        "attempt_count",
        "recovery_count",
        "lease_epoch",
        "checkpoint_sequence",
        "provider_request_count",
        "model_repair_count",
        # page_ready payload (Phase 1.2)
        "chapter_title",
        "page_index",
        "page_total",
        "key_point",
        "section_title",
        "source",
    }
)
FORMAL_PROVIDER_WORKER_OWNER_PREFIX = "formal-provider-acceptance:"
COMPETITION_LOCAL_WORKER_OWNER_PREFIX = "competition-local:"
COMPETITION_DEMO_TASK_CONTRACT = "eduagent.competition-demo.v1"
COMPETITION_DEMO_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
COMPETITION_DEMO_FIXTURE_VERSION = "competition-rag-v1"
COMPETITION_DEMO_PERSONAS = frozenset(
    {"beginner_student", "backend_developer", "knowledge_operator"}
)
logger = logging.getLogger(__name__)


class GenerationRuntimeError(RuntimeError):
    """Base class for runtime failures that expose only a safe reason code."""


class GenerationRuntimeFenceError(GenerationRuntimeError):
    pass


class GenerationRuntimeCheckpointError(GenerationRuntimeError):
    pass


class GenerationRuntimeBudgetExceeded(GenerationRuntimeError):
    pass


class GenerationIdempotencyConflict(GenerationRuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class GenerationRuntimeGuard:
    task_id: int
    worker_owner: str
    lease_epoch: int
    lease_token: str


@dataclass(frozen=True, slots=True)
class GenerationCheckpointState:
    stage_code: str
    sequence: int
    context: dict[str, Any]
    evidence_trace: dict[str, Any] | None
    content_hash: str
    saved_at: datetime


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def generation_request_fingerprint(
    *,
    learning_goal_id: int,
    generation_options: Mapping[str, Any],
) -> str:
    return canonical_sha256(
        {
            "learning_goal_id": int(learning_goal_id),
            "generation_options": dict(generation_options),
        }
    )


def serialize_generation_evidence_trace(trace: Any | None) -> dict[str, Any] | None:
    if trace is None:
        return None
    payload = _json_compatible(trace)
    if not isinstance(payload, dict):
        raise GenerationRuntimeCheckpointError(
            "generation_evidence_trace_not_serializable"
        )
    return payload


def deserialize_generation_evidence_trace(
    payload: Mapping[str, Any] | None,
) -> Any | None:
    if payload is None:
        return None
    from app.schemas.evidence_sidecar import (
        CanonicalChunkRef,
        ConsumptionAttemptChain,
        GroundingRequestProjection,
    )
    from app.services.generation_evidence_trace import (
        GenerationEvidenceTrace,
        GenerationUnitEvidence,
        RetrievalAuthorityChunk,
        RetrievalAuthoritySnapshot,
    )
    from app.services.grounding_transport_service import (
        GroundingConsumptionReceipt,
    )

    authority_payload = payload.get("retrieval_authority")
    authority = None
    if isinstance(authority_payload, Mapping):
        chunks: list[RetrievalAuthorityChunk] = []
        for raw_chunk in authority_payload.get("chunks") or ():
            if not isinstance(raw_chunk, Mapping):
                raise GenerationRuntimeCheckpointError(
                    "generation_evidence_trace_invalid"
                )
            chunks.append(
                RetrievalAuthorityChunk(
                    canonical_ref=CanonicalChunkRef.model_validate(
                        raw_chunk.get("canonical_ref")
                    ),
                    content=str(raw_chunk.get("content") or ""),
                    verification_status=str(
                        raw_chunk.get("verification_status") or ""
                    ),
                    verification_reasons=tuple(
                        str(item)
                        for item in raw_chunk.get("verification_reasons") or ()
                    ),
                )
            )
        authority = RetrievalAuthoritySnapshot(
            knowledge_base_id=str(
                authority_payload.get("knowledge_base_id") or ""
            ),
            knowledge_base_version=str(
                authority_payload.get("knowledge_base_version") or ""
            ),
            manifest_status=str(authority_payload.get("manifest_status") or ""),
            manifest_reasons=tuple(
                str(item)
                for item in authority_payload.get("manifest_reasons") or ()
            ),
            chunks=tuple(chunks),
        )
    generation_units: list[GenerationUnitEvidence] = []
    for raw_unit in payload.get("generation_units") or ():
        if not isinstance(raw_unit, Mapping):
            raise GenerationRuntimeCheckpointError(
                "generation_evidence_trace_invalid"
            )
        generation_units.append(
            GenerationUnitEvidence(
                agent_key=str(raw_unit.get("agent_key") or ""),
                artifact_kind=str(raw_unit.get("artifact_kind") or ""),
                artifact_selector=str(raw_unit.get("artifact_selector") or ""),
                artifact_intent=str(raw_unit.get("artifact_intent") or ""),
                projection=GroundingRequestProjection.model_validate(
                    raw_unit.get("projection")
                ),
            )
        )
    receipts: list[GroundingConsumptionReceipt] = []
    for raw_receipt in payload.get("receipts") or ():
        if not isinstance(raw_receipt, Mapping):
            raise GenerationRuntimeCheckpointError(
                "generation_evidence_trace_invalid"
            )
        receipt_values = dict(raw_receipt)
        receipt_values["consumed_chunk_refs"] = tuple(
            str(item)
            for item in receipt_values.get("consumed_chunk_refs") or ()
        )
        receipts.append(GroundingConsumptionReceipt(**receipt_values))
    return GenerationEvidenceTrace(
        task_id=int(payload.get("task_id") or 0),
        execution_id=str(payload.get("execution_id") or ""),
        retrieval_identity_set=tuple(
            str(item)
            for item in payload.get("retrieval_identity_set") or ()
        ),
        retrieval_authority=authority,
        generation_units=tuple(generation_units),
        receipts=tuple(receipts),
        attempt_chains=tuple(
            ConsumptionAttemptChain.model_validate(raw_chain)
            for raw_chain in payload.get("attempt_chains") or ()
        ),
    )


def find_idempotent_task(
    db: Session,
    *,
    user_id: int,
    idempotency_key: str,
    request_fingerprint: str,
) -> GenerationTask | None:
    task = db.scalar(
        select(GenerationTask).where(
            GenerationTask.user_id == user_id,
            GenerationTask.idempotency_key == idempotency_key,
        )
    )
    if task is None:
        return None
    if task.request_fingerprint != request_fingerprint:
        raise GenerationIdempotencyConflict("generation_idempotency_conflict")
    return task


def initialize_task_runtime(
    db: Session,
    *,
    task: GenerationTask,
    idempotency_key: str | None = None,
    request_fingerprint: str | None = None,
    now: datetime | None = None,
    deadline_seconds: int | None = None,
    provider_request_limit: int | None = None,
    model_repair_limit: int | None = None,
    commit: bool = False,
) -> GenerationTask:
    """Initialize runtime fields in the caller's task-creation transaction."""

    from app.core.config import get_settings

    settings = get_settings()
    observed_at = _aware(now or utc_now())
    normalized_key = _normalized_idempotency_key(idempotency_key)
    if normalized_key is not None:
        task.idempotency_key = normalized_key
    if request_fingerprint is not None:
        normalized_fingerprint = str(request_fingerprint).strip().lower()
        if len(normalized_fingerprint) != 64:
            raise ValueError("generation_request_fingerprint_invalid")
        task.request_fingerprint = normalized_fingerprint
    task.runtime_contract_version = RUNTIME_CONTRACT_VERSION
    task.deadline_at = task.deadline_at or (
        observed_at
        + timedelta(
            seconds=int(
                deadline_seconds
                if deadline_seconds is not None
                else settings.generation_task_deadline_seconds
            )
        )
    )
    task.provider_request_limit = task.provider_request_limit or int(
        provider_request_limit
        if provider_request_limit is not None
        else settings.llm_task_max_provider_requests
    )
    task.model_repair_limit = task.model_repair_limit or int(
        model_repair_limit
        if model_repair_limit is not None
        else settings.llm_task_max_model_repairs
    )
    db.add(task)
    db.flush()
    if not _event_exists(db, task_id=task.id, event_type="task_created"):
        append_generation_event(
            db,
            task_id=task.id,
            event_type="task_created",
            metadata={"attempt_count": int(task.attempt_count or 0)},
        )
    if commit:
        db.commit()
        db.refresh(task)
    return task


def append_generation_event(
    db: Session,
    *,
    task_id: int,
    event_type: str,
    stage_code: str | None = None,
    reason_code: str | None = None,
    lease_epoch: int | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> GenerationTaskEvent:
    normalized_type = str(event_type).strip()
    if normalized_type not in SAFE_EVENT_TYPES:
        raise ValueError("generation_event_type_invalid")
    event = GenerationTaskEvent(
        task_id=int(task_id),
        event_type=normalized_type,
        stage_code=_safe_code(stage_code),
        reason_code=_safe_code(reason_code),
        lease_epoch=int(lease_epoch) if lease_epoch is not None else None,
        public_metadata=_safe_public_metadata(metadata),
    )
    db.add(event)
    db.flush()
    return event


def record_stage_started(
    db: Session,
    *,
    guard: GenerationRuntimeGuard,
    stage_code: str,
) -> GenerationTaskEvent:
    assert_runtime_guard(db, guard=guard)
    return append_generation_event(
        db,
        task_id=guard.task_id,
        event_type="stage_started",
        stage_code=stage_code,
        lease_epoch=guard.lease_epoch,
    )


def _is_formal_generation_task(task: GenerationTask | Any) -> bool:
    """Classify any formal-shaped or malformed task conservatively.

    The public/generic runtime must not turn a task into mock work merely
    because its persisted variant metadata is inconsistent.  Strict formal
    execution performs additional provenance checks later; this smaller
    predicate is only an isolation boundary for generic workers.
    """

    options = getattr(task, "generation_options", None)
    if not isinstance(options, Mapping):
        return True
    try:
        from app.services.course_variant import (
            FORMAL_GENERATION_MODE,
            FORMAL_VARIANT,
            PERSONAL_VARIANT,
            metadata_from_task,
        )

        metadata = metadata_from_task(task)
    except Exception:
        return True
    variant = metadata.get("course_variant")
    mode = metadata.get("generation_mode")
    if variant == PERSONAL_VARIANT:
        # A full personal course is private learning content, not a formal
        # publication candidate.  Keep malformed personal shapes isolated.
        return mode != FORMAL_GENERATION_MODE
    return bool(variant == FORMAL_VARIANT or mode == FORMAL_GENERATION_MODE)


def _formal_runtime_claim_authorized(
    db: Session,
    *,
    task: GenerationTask,
    worker_owner: str,
    observed_at: datetime,
) -> bool:
    """Admit only the runner identity bound to a live formal persona bundle.

    This is intentionally a read-only, local runtime check.  It does not
    duplicate the formal gateway's complete course/release/hash validation;
    that gateway still revalidates the bound task immediately before Provider
    dispatch.  Its job here is narrower and precedes every claim/recovery
    mutation: reject generic/external workers unless a persisted reservation,
    matching preflight receipt, and exact three-persona bundle already exist.
    """

    from app.models.formal_evidence import (
        FORMAL_PERSONAS,
        FormalPreflightAuthorization,
        FormalSessionReservation,
        FormalSessionReservationTerminal,
        FormalSessionTaskBinding,
    )

    binding = db.scalar(
        select(FormalSessionTaskBinding).where(
            FormalSessionTaskBinding.generation_task_id == task.id
        )
    )
    if binding is None:
        return False
    reservation = db.get(FormalSessionReservation, binding.reservation_id)
    if (
        reservation is None
        or reservation.run_kind != "provider_acceptance"
        or reservation.data_scope != "formal"
        or reservation.preflight_authorization_id is None
        or not isinstance(reservation.expires_at, datetime)
        or _aware(reservation.expires_at) <= observed_at
    ):
        return False
    authorization = db.get(
        FormalPreflightAuthorization,
        reservation.preflight_authorization_id,
    )
    if (
        authorization is None
        or authorization.status != "AUTHORIZED"
        or authorization.run_kind != "provider_acceptance"
        or authorization.data_scope != "formal"
        or not isinstance(authorization.expires_at, datetime)
        or _aware(authorization.expires_at) <= observed_at
    ):
        return False
    matching_receipt_fields = (
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "run_id",
        "runner_sha256",
        "contract_sha256",
        "config_sha256",
        "budget_limit_cny_micros",
        "logical_dispatch_limit",
        "physical_dispatch_limit",
    )
    if any(
        getattr(authorization, field) != getattr(reservation, field)
        for field in matching_receipt_fields
    ):
        return False
    if db.scalar(
        select(FormalSessionReservationTerminal.id).where(
            FormalSessionReservationTerminal.reservation_id == reservation.id
        )
    ) is not None:
        return False

    bindings = list(
        db.scalars(
            select(FormalSessionTaskBinding).where(
                FormalSessionTaskBinding.reservation_id == reservation.id
            )
        )
    )
    expected_personas = set(FORMAL_PERSONAS)
    if (
        len(bindings) != len(expected_personas)
        or {row.persona for row in bindings} != expected_personas
        or len({row.bundle_id for row in bindings}) != 1
        or len({row.generation_task_id for row in bindings}) != len(expected_personas)
        or len({row.learner_profile_id for row in bindings}) != len(expected_personas)
        or len({row.course_id for row in bindings}) != len(expected_personas)
        or any(
            row.data_scope != "formal"
            or row.candidate_sha != reservation.candidate_sha
            or row.initial_task_status != "created"
            or int(row.initial_provider_request_count) != 0
            or int(row.initial_model_repair_count) != 0
            for row in bindings
        )
    ):
        return False
    bound_task = next(
        (row for row in bindings if row.generation_task_id == task.id),
        None,
    )
    if bound_task is None or bound_task.id != binding.id:
        return False
    expected_owner = (
        f"{FORMAL_PROVIDER_WORKER_OWNER_PREFIX}"
        f"{reservation.session_id}:{binding.persona}"
    )
    return worker_owner == expected_owner


def _competition_runtime_marker(task: GenerationTask | Any) -> Mapping[str, Any] | None:
    """Return a persisted competition marker without trusting its contents.

    Any task carrying the reserved marker is isolated from the generic worker,
    including malformed markers.  That is deliberately conservative: a caller
    can at most make its own task unavailable to the generic worker; it cannot
    cause the worker to execute a competition run without the exact server-owned
    runner identity below.
    """

    options = getattr(task, "generation_options", None)
    if not isinstance(options, Mapping) or "_competition_demo" not in options:
        return None
    marker = options.get("_competition_demo")
    return marker if isinstance(marker, Mapping) else {}


def _competition_runtime_claim_authorized(
    task: GenerationTask | Any,
    *,
    worker_owner: str,
) -> bool:
    """Admit only the runner identity bound to one competition persona task.

    This is an intentionally small, pre-claim isolation control.  The
    competition runner and materialization services still revalidate the full
    provenance, knowledge authority, provider traces, and budget before they
    allow any real-provider result to become a demo artifact.
    """

    marker = _competition_runtime_marker(task)
    if marker is None:
        return False
    from app.services.competition_planning_evidence_service import (
        valid_competition_knowledge_binding_shape,
    )

    contract_fields = (
        marker.get("contract_version") == COMPETITION_DEMO_TASK_CONTRACT
        and marker.get("data_scope") == "demo"
        and marker.get("fixture_family") == COMPETITION_DEMO_FIXTURE_FAMILY
        and marker.get("fixture_version") == COMPETITION_DEMO_FIXTURE_VERSION
        and valid_competition_knowledge_binding_shape(
            marker.get("knowledge_binding")
        )
    )
    session_id = marker.get("session_id")
    persona = marker.get("persona")
    if (
        not contract_fields
        or not isinstance(session_id, str)
        or not session_id.strip()
        or not isinstance(persona, str)
        or persona not in COMPETITION_DEMO_PERSONAS
    ):
        return False
    expected_owner = f"{COMPETITION_LOCAL_WORKER_OWNER_PREFIX}{session_id}:{persona}"
    return worker_owner == expected_owner


def claim_generation_task(
    db: Session,
    *,
    worker_owner: str,
    task_id: int | None = None,
    lease_seconds: int = 60,
    max_recoveries: int = 3,
    now: datetime | None = None,
) -> GenerationRuntimeGuard | None:
    """Atomically claim one queued/expired task and commit its lease.

    Formal Provider work has a separate, server-owned admission boundary.  A
    generic worker is intentionally unable to claim it: the formal runner
    must present the reservation/session/persona-derived worker identity, and
    the task must be part of a live exact three-persona bundle.  This check
    occurs before recovery/deadline failure handling so a generic poller can
    never turn an unbound formal task into a terminal failure.
    """

    observed_at = _aware(now or utc_now())
    normalized_owner = str(worker_owner).strip()
    if not normalized_owner:
        raise ValueError("generation_worker_owner_required")

    skipped_isolated_task_ids: set[int] = set()
    for _ in range(64):
        candidate = select(GenerationTask).where(
            or_(
                GenerationTask.status == "created",
                and_(
                    GenerationTask.status == "running",
                    or_(
                        GenerationTask.lease_expires_at.is_(None),
                        GenerationTask.lease_expires_at <= observed_at,
                    ),
                ),
            )
        )
        if task_id is not None:
            candidate = candidate.where(GenerationTask.id == int(task_id))
        elif skipped_isolated_task_ids:
            candidate = candidate.where(
                ~GenerationTask.id.in_(skipped_isolated_task_ids)
            )
        task = db.scalar(
            candidate.order_by(GenerationTask.created_at, GenerationTask.id).limit(1)
        )
        if task is None:
            db.rollback()
            return None
        if _competition_runtime_marker(task) is not None and not _competition_runtime_claim_authorized(
            task,
            worker_owner=normalized_owner,
        ):
            # Competition-local Provider work is executed only by its
            # server-owned three-persona runner.  This check happens before
            # expired-lease recovery/deadline mutations for the same reason as
            # the formal boundary: a generic poller must never consume or fail
            # an unavailable live-demo task.
            if task_id is not None:
                db.rollback()
                return None
            skipped_isolated_task_ids.add(int(task.id))
            continue
        if _is_formal_generation_task(task) and not _formal_runtime_claim_authorized(
            db,
            task=task,
            worker_owner=normalized_owner,
            observed_at=observed_at,
        ):
            # Do not claim, clear, fail, or otherwise mutate an unavailable
            # formal task.  With an unspecified task ID, continue polling the
            # ready set so an early formal row does not block ordinary work.
            if task_id is not None:
                db.rollback()
                return None
            skipped_isolated_task_ids.add(int(task.id))
            continue
        recovering = task.status == "running"
        if recovering and not _has_valid_checkpoint(db, task_id=task.id):
            _fail_unrecoverable_task(
                db,
                task=task,
                reason_code="recovery_checkpoint_missing",
                observed_at=observed_at,
            )
            continue
        if recovering and int(task.recovery_count or 0) >= int(max_recoveries):
            _fail_unrecoverable_task(
                db,
                task=task,
                reason_code="recovery_attempts_exhausted",
                observed_at=observed_at,
            )
            continue
        if task.deadline_at is not None and _aware(task.deadline_at) <= observed_at:
            _fail_unrecoverable_task(
                db,
                task=task,
                reason_code="runtime_budget_exceeded",
                observed_at=observed_at,
            )
            continue

        from app.core.config import get_settings

        settings = get_settings()
        previous_epoch = int(task.lease_epoch or 0)
        token = uuid4().hex
        values: dict[str, Any] = {
            "status": "running",
            "runtime_contract_version": RUNTIME_CONTRACT_VERSION,
            "worker_owner": normalized_owner,
            "lease_epoch": previous_epoch + 1,
            "lease_token": token,
            "heartbeat_at": observed_at,
            "lease_expires_at": observed_at + timedelta(seconds=int(lease_seconds)),
            "attempt_count": int(task.attempt_count or 0) + 1,
            "recovery_count": int(task.recovery_count or 0) + (1 if recovering else 0),
            "safe_failure_code": None,
            "error_message": None,
            "deadline_at": task.deadline_at
            or (
                observed_at
                + timedelta(seconds=int(settings.generation_task_deadline_seconds))
            ),
            "provider_request_limit": task.provider_request_limit
            if task.provider_request_limit is not None
            else int(settings.llm_task_max_provider_requests),
            "model_repair_limit": task.model_repair_limit
            if task.model_repair_limit is not None
            else int(settings.llm_task_max_model_repairs),
        }
        predicate = [
            GenerationTask.id == task.id,
            GenerationTask.lease_epoch == previous_epoch,
        ]
        if recovering:
            predicate.extend(
                [
                    GenerationTask.status == "running",
                    or_(
                        GenerationTask.lease_expires_at.is_(None),
                        GenerationTask.lease_expires_at <= observed_at,
                    ),
                ]
            )
        else:
            predicate.append(GenerationTask.status == "created")
        result = db.execute(
            update(GenerationTask)
            .where(*predicate)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            db.rollback()
            continue
        append_generation_event(
            db,
            task_id=task.id,
            event_type="lease_transferred" if recovering else "task_claimed",
            lease_epoch=previous_epoch + 1,
            metadata={
                "attempt_count": values["attempt_count"],
                "recovery_count": values["recovery_count"],
                "lease_epoch": previous_epoch + 1,
            },
        )
        db.commit()
        return GenerationRuntimeGuard(
            task_id=task.id,
            worker_owner=normalized_owner,
            lease_epoch=previous_epoch + 1,
            lease_token=token,
        )
    return None


def heartbeat_generation_task(
    db: Session,
    *,
    guard: GenerationRuntimeGuard,
    lease_seconds: int = 60,
    now: datetime | None = None,
    commit: bool = True,
) -> bool:
    observed_at = _aware(now or utc_now())
    result = db.execute(
        update(GenerationTask)
        .where(
            *_guard_predicates(guard),
            GenerationTask.status == "running",
            GenerationTask.lease_expires_at > observed_at,
            or_(
                GenerationTask.deadline_at.is_(None),
                GenerationTask.deadline_at > observed_at,
            ),
        )
        .values(
            heartbeat_at=observed_at,
            lease_expires_at=observed_at + timedelta(seconds=int(lease_seconds)),
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise GenerationRuntimeFenceError("generation_runtime_fenced")
    if commit:
        db.commit()
    return True


def assert_runtime_guard(
    db: Session,
    *,
    guard: GenerationRuntimeGuard,
    now: datetime | None = None,
    allow_expired_deadline: bool = False,
) -> GenerationTask:
    observed_at = _aware(now or utc_now())
    predicates = [
        *_guard_predicates(guard),
        GenerationTask.status == "running",
        GenerationTask.lease_expires_at > observed_at,
    ]
    if not allow_expired_deadline:
        predicates.append(
            or_(
                GenerationTask.deadline_at.is_(None),
                GenerationTask.deadline_at > observed_at,
            )
        )
    # A conditional no-op UPDATE makes the fence check part of the caller's
    # write transaction.  A competing cancel/lease transfer therefore cannot
    # commit between this check and the caller's guarded writes.
    with db.no_autoflush:
        result = db.execute(
            update(GenerationTask)
            .where(*predicates)
            .values(lease_epoch=GenerationTask.lease_epoch)
            .execution_options(synchronize_session=False)
        )
    if result.rowcount != 1:
        db.rollback()
        task = db.scalar(
            select(GenerationTask).where(*_guard_predicates(guard))
        )
        if (
            task is not None
            and task.status == "running"
            and task.lease_expires_at is not None
            and _aware(task.lease_expires_at) > observed_at
            and not allow_expired_deadline
            and task.deadline_at is not None
            and _aware(task.deadline_at) <= observed_at
        ):
            raise GenerationRuntimeBudgetExceeded("runtime_budget_exceeded")
        raise GenerationRuntimeFenceError("generation_runtime_fenced")
    task = db.get(GenerationTask, guard.task_id)
    if task is None:
        db.rollback()
        raise GenerationRuntimeFenceError("generation_runtime_fenced")
    return task


def write_stage_checkpoint(
    db: Session,
    *,
    guard: GenerationRuntimeGuard,
    stage_code: str,
    sequence: int,
    context: Mapping[str, Any],
    evidence_trace: Mapping[str, Any] | None,
    now: datetime | None = None,
) -> GenerationTaskCheckpoint:
    assert_runtime_guard(db, guard=guard, now=now)
    normalized_stage = _safe_code(stage_code)
    if normalized_stage is None or int(sequence) < 1:
        raise GenerationRuntimeCheckpointError("generation_checkpoint_invalid")
    context_payload = _json_compatible(dict(context))
    evidence_payload = (
        _json_compatible(dict(evidence_trace))
        if evidence_trace is not None
        else None
    )
    hash_material = _checkpoint_hash_material(
        task_id=guard.task_id,
        stage_code=normalized_stage,
        sequence=int(sequence),
        context=context_payload,
        evidence_trace=evidence_payload,
    )
    content_hash = canonical_sha256(hash_material)
    existing = db.scalar(
        select(GenerationTaskCheckpoint).where(
            GenerationTaskCheckpoint.task_id == guard.task_id,
            GenerationTaskCheckpoint.stage_code == normalized_stage,
        )
    )
    if existing is not None:
        if (
            existing.sequence == int(sequence)
            and existing.content_hash == content_hash
            and existing.compressed_at is None
        ):
            return existing
        raise GenerationRuntimeCheckpointError("generation_checkpoint_conflict")
    checkpoint = GenerationTaskCheckpoint(
        task_id=guard.task_id,
        stage_code=normalized_stage,
        sequence=int(sequence),
        contract_version=CHECKPOINT_CONTRACT_VERSION,
        context_payload=context_payload,
        evidence_trace_payload=evidence_payload,
        content_hash=content_hash,
    )
    db.add(checkpoint)
    db.flush()
    append_generation_event(
        db,
        task_id=guard.task_id,
        event_type="checkpoint_saved",
        stage_code=normalized_stage,
        lease_epoch=guard.lease_epoch,
        metadata={"checkpoint_sequence": int(sequence)},
    )
    return checkpoint


persist_stage_checkpoint = write_stage_checkpoint


def load_latest_checkpoint(
    db: Session,
    *,
    task_id: int,
    stage_codes: tuple[str, ...] | list[str],
) -> GenerationCheckpointState | None:
    checkpoints = list(
        db.scalars(
            select(GenerationTaskCheckpoint)
            .where(GenerationTaskCheckpoint.task_id == task_id)
            .order_by(GenerationTaskCheckpoint.sequence)
        ).all()
    )
    if not checkpoints:
        return None
    expected_codes = tuple(str(code) for code in stage_codes)
    for expected_sequence, checkpoint in enumerate(checkpoints, start=1):
        if checkpoint.contract_version != CHECKPOINT_CONTRACT_VERSION:
            raise GenerationRuntimeCheckpointError(
                "generation_checkpoint_contract_mismatch"
            )
        if checkpoint.compressed_at is not None:
            raise GenerationRuntimeCheckpointError(
                "generation_checkpoint_payload_unavailable"
            )
        if checkpoint.sequence != expected_sequence:
            raise GenerationRuntimeCheckpointError("generation_checkpoint_gap")
        if (
            expected_sequence > len(expected_codes)
            or checkpoint.stage_code != expected_codes[expected_sequence - 1]
        ):
            raise GenerationRuntimeCheckpointError("generation_checkpoint_stage_mismatch")
        if checkpoint.context_payload is None:
            raise GenerationRuntimeCheckpointError("generation_checkpoint_payload_missing")
        expected_hash = canonical_sha256(
            _checkpoint_hash_material(
                task_id=task_id,
                stage_code=checkpoint.stage_code,
                sequence=checkpoint.sequence,
                context=checkpoint.context_payload,
                evidence_trace=checkpoint.evidence_trace_payload,
            )
        )
        if checkpoint.content_hash != expected_hash:
            raise GenerationRuntimeCheckpointError("generation_checkpoint_hash_mismatch")
    latest = checkpoints[-1]
    return GenerationCheckpointState(
        stage_code=latest.stage_code,
        sequence=latest.sequence,
        context=dict(latest.context_payload or {}),
        evidence_trace=(
            dict(latest.evidence_trace_payload)
            if latest.evidence_trace_payload is not None
            else None
        ),
        content_hash=latest.content_hash,
        saved_at=_aware(latest.created_at),
    )


def reserve_runtime_budget(
    db: Session,
    *,
    guard: GenerationRuntimeGuard,
    kind: Literal["provider_request", "model_repair"],
    now: datetime | None = None,
    commit: bool = True,
) -> int:
    observed_at = _aware(now or utc_now())
    if kind == "provider_request":
        counter = GenerationTask.provider_request_count
        limit = GenerationTask.provider_request_limit
        reason_code = "provider_requests_budget_exceeded"
    elif kind == "model_repair":
        counter = GenerationTask.model_repair_count
        limit = GenerationTask.model_repair_limit
        reason_code = "model_repairs_budget_exceeded"
    else:
        raise ValueError("generation_budget_kind_invalid")
    result = db.execute(
        update(GenerationTask)
        .where(
            *_guard_predicates(guard),
            GenerationTask.status == "running",
            GenerationTask.lease_expires_at > observed_at,
            GenerationTask.deadline_at > observed_at,
            limit.is_not(None),
            counter < limit,
        )
        .values({counter.key: counter + 1})
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        task = db.scalar(
            select(GenerationTask).where(*_guard_predicates(guard))
        )
        if task is None or task.status != "running":
            raise GenerationRuntimeFenceError("generation_runtime_fenced")
        if (
            task.lease_expires_at is None
            or _aware(task.lease_expires_at) <= observed_at
        ):
            raise GenerationRuntimeFenceError("generation_runtime_fenced")
        if task.deadline_at is None or _aware(task.deadline_at) <= observed_at:
            reason_code = "runtime_budget_exceeded"
        append_generation_event(
            db,
            task_id=guard.task_id,
            event_type="budget_exhausted",
            reason_code=reason_code,
            lease_epoch=guard.lease_epoch,
            metadata={
                "provider_request_count": int(task.provider_request_count or 0),
                "model_repair_count": int(task.model_repair_count or 0),
            },
        )
        db.commit()
        raise GenerationRuntimeBudgetExceeded(reason_code)
    value = db.scalar(
        select(counter).where(GenerationTask.id == guard.task_id)
    )
    if commit:
        db.commit()
    return int(value or 0)


def fenced_terminal_transition(
    db: Session,
    *,
    guard: GenerationRuntimeGuard,
    to_status: Literal["failed", "cancelled"],
    reason_code: str,
    now: datetime | None = None,
    commit: bool = True,
) -> bool:
    if to_status not in {"failed", "cancelled"}:
        raise ValueError("generation_terminal_status_invalid")
    observed_at = _aware(now or utc_now())
    normalized_reason = _safe_code(reason_code) or "generation_failed"
    result = db.execute(
        update(GenerationTask)
        .where(
            *_guard_predicates(guard),
            GenerationTask.status == "running",
            GenerationTask.lease_expires_at > observed_at,
        )
        .values(
            status=to_status,
            current_stage=to_status,
            error_message=normalized_reason,
            safe_failure_code=normalized_reason,
            terminal_at=observed_at,
            worker_owner=None,
            lease_token=None,
            lease_expires_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise GenerationRuntimeFenceError("generation_runtime_fenced")
    record_terminal_event(
        db,
        task_id=guard.task_id,
        terminal_status=to_status,
        reason_code=normalized_reason,
        lease_epoch=guard.lease_epoch,
        now=observed_at,
    )
    if commit:
        db.commit()
    return True


def record_terminal_event(
    db: Session,
    *,
    task_id: int,
    terminal_status: Literal["completed", "failed", "cancelled"],
    reason_code: str | None = None,
    lease_epoch: int | None = None,
    now: datetime | None = None,
    commit: bool = False,
) -> GenerationTaskEvent | None:
    if terminal_status not in TERMINAL_STATUSES:
        raise ValueError("generation_terminal_status_invalid")
    task = db.get(GenerationTask, int(task_id))
    if task is None or task.status != terminal_status:
        raise GenerationRuntimeFenceError("generation_terminal_state_mismatch")
    event_type = {
        "completed": "task_completed",
        "failed": "task_failed",
        "cancelled": "task_cancelled",
    }[terminal_status]
    event = None
    if not _event_exists(db, task_id=task.id, event_type=event_type):
        event = append_generation_event(
            db,
            task_id=task.id,
            event_type=event_type,
            reason_code=reason_code,
            lease_epoch=lease_epoch,
            metadata={
                "attempt_count": int(task.attempt_count or 0),
                "recovery_count": int(task.recovery_count or 0),
                "provider_request_count": int(task.provider_request_count or 0),
                "model_repair_count": int(task.model_repair_count or 0),
            },
        )
    task.terminal_at = task.terminal_at or _aware(now or utc_now())
    task.safe_failure_code = _safe_code(reason_code)
    task.worker_owner = None
    task.lease_token = None
    task.lease_expires_at = None
    compress_terminal_checkpoints(db, task_id=task.id, now=now)
    if commit:
        db.commit()
        db.refresh(task)
    return event


def compress_terminal_checkpoints(
    db: Session,
    *,
    task_id: int,
    now: datetime | None = None,
) -> int:
    result = db.execute(
        update(GenerationTaskCheckpoint)
        .where(
            GenerationTaskCheckpoint.task_id == int(task_id),
            GenerationTaskCheckpoint.compressed_at.is_(None),
        )
        .values(
            context_payload=None,
            evidence_trace_payload=None,
            compressed_at=_aware(now or utc_now()),
        )
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


def get_runtime_summary(
    db: Session,
    *,
    task: GenerationTask,
    now: datetime | None = None,
) -> dict[str, Any]:
    observed_at = _aware(now or utc_now())
    checkpoint = db.scalar(
        select(GenerationTaskCheckpoint)
        .where(GenerationTaskCheckpoint.task_id == task.id)
        .order_by(GenerationTaskCheckpoint.sequence.desc())
        .limit(1)
    )
    if task.status in TERMINAL_STATUSES:
        lifecycle = "terminal"
    elif task.status == "created":
        lifecycle = "queued"
    elif int(task.recovery_count or 0) > 0:
        lifecycle = "recovering"
    else:
        lifecycle = "running"
    lease_active = (
        task.status == "running"
        and task.lease_expires_at is not None
        and _aware(task.lease_expires_at) > observed_at
    )
    can_resume = task.status == "created" or (
        task.status == "running" and not lease_active
    )
    return {
        "contract_version": RUNTIME_CONTRACT_VERSION,
        "lifecycle": lifecycle,
        "checkpoint": (
            {
                "stage_code": checkpoint.stage_code,
                "sequence": checkpoint.sequence,
                "content_hash": checkpoint.content_hash,
                "created_at": _iso(checkpoint.created_at),
            }
            if checkpoint is not None
            else None
        ),
        "attempt_count": int(task.attempt_count or 0),
        "recovery_count": int(task.recovery_count or 0),
        "heartbeat_at": _iso(task.heartbeat_at),
        "deadline_at": _iso(task.deadline_at),
        "budget": {
            "provider_requests": {
                "used": int(task.provider_request_count or 0),
                "limit": int(task.provider_request_limit or 0),
            },
            "model_repairs": {
                "used": int(task.model_repair_count or 0),
                "limit": int(task.model_repair_limit or 0),
            },
        },
        "can_cancel": task.status in ACTIVE_STATUSES,
        "can_resume": can_resume,
    }


def list_public_events(
    db: Session,
    *,
    user_id: int,
    task_id: int,
    after_event_id: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    task = db.scalar(
        select(GenerationTask).where(
            GenerationTask.id == int(task_id),
            GenerationTask.user_id == int(user_id),
        )
    )
    if task is None:
        raise LookupError("generation_task_not_found")
    page_limit = min(100, max(1, int(limit)))
    rows = list(
        db.scalars(
            select(GenerationTaskEvent)
            .where(
                GenerationTaskEvent.task_id == task.id,
                GenerationTaskEvent.id > max(0, int(after_event_id)),
            )
            .order_by(GenerationTaskEvent.id)
            .limit(page_limit + 1)
        ).all()
    )
    has_more = len(rows) > page_limit
    visible = rows[:page_limit]
    next_after = visible[-1].id if visible else max(0, int(after_event_id))
    return {
        "task_id": task.id,
        "events": [
            {
                "event_id": event.id,
                "event_type": event.event_type,
                "stage_code": event.stage_code,
                "reason_code": event.reason_code,
                "created_at": _iso(event.created_at),
                "metadata": dict(event.public_metadata or {}),
            }
            for event in visible
        ],
        "next_after_event_id": next_after,
        "has_more": has_more,
    }


def resume_task(
    db: Session,
    *,
    user_id: int,
    task_id: int,
    now: datetime | None = None,
    commit: bool = True,
) -> GenerationTask:
    observed_at = _aware(now or utc_now())
    result = db.execute(
        update(GenerationTask)
        .where(
            GenerationTask.id == int(task_id),
            GenerationTask.user_id == int(user_id),
            or_(
                GenerationTask.status == "created",
                and_(
                    GenerationTask.status == "running",
                    or_(
                        GenerationTask.lease_expires_at.is_(None),
                        GenerationTask.lease_expires_at <= observed_at,
                    ),
                ),
            ),
        )
        .values(
            worker_owner=None,
            lease_token=None,
            lease_expires_at=case(
                (GenerationTask.status == "running", observed_at),
                else_=None,
            ),
            heartbeat_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        current = db.scalar(
            select(GenerationTask).where(
                GenerationTask.id == int(task_id),
                GenerationTask.user_id == int(user_id),
            )
        )
        if current is None:
            raise LookupError("generation_task_not_found")
        if current.status in TERMINAL_STATUSES:
            raise GenerationRuntimeError("generation_task_terminal")
        if (
            current.status == "running"
            and current.lease_expires_at is not None
            and _aware(current.lease_expires_at) > observed_at
        ):
            raise GenerationRuntimeError("generation_task_lease_active")
        raise GenerationRuntimeError("generation_task_state_conflict")
    task = db.get(GenerationTask, int(task_id))
    if task is None:
        db.rollback()
        raise LookupError("generation_task_not_found")
    append_generation_event(
        db,
        task_id=task.id,
        event_type="task_resumed",
        metadata={"recovery_count": int(task.recovery_count or 0)},
    )
    if commit:
        db.commit()
        db.refresh(task)
    return task


class GenerationWorker:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        lease_seconds: int,
        heartbeat_seconds: int,
        poll_seconds: float,
        max_recoveries: int,
        enabled: bool,
    ) -> None:
        self._session_factory = session_factory
        self._lease_seconds = int(lease_seconds)
        self._heartbeat_seconds = int(heartbeat_seconds)
        self._poll_seconds = float(poll_seconds)
        self._max_recoveries = int(max_recoveries)
        self.enabled = bool(enabled)
        self.owner = (
            f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:12]}"
        )
        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._runner: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return bool(
            self.enabled
            and self._runner is not None
            and not self._runner.done()
        )

    async def start(self) -> None:
        if not self.enabled or self.running:
            return
        self._stop_event.clear()
        self._runner = asyncio.create_task(
            self._run(),
            name="generation-runtime-worker",
        )

    async def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._runner is None:
            return
        try:
            await asyncio.wait_for(self._runner, timeout=5)
        except asyncio.TimeoutError:
            self._runner.cancel()
        finally:
            self._runner = None

    def wake(self) -> None:
        if self.enabled:
            self._wake_event.set()

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            guard = await asyncio.to_thread(self._claim_one)
            if guard is None:
                self._wake_event.clear()
                try:
                    await asyncio.wait_for(
                        self._wake_event.wait(),
                        timeout=self._poll_seconds,
                    )
                except asyncio.TimeoutError:
                    pass
                continue
            await self._execute_with_heartbeat(guard)

    def _claim_one(self) -> GenerationRuntimeGuard | None:
        try:
            with self._session_factory() as db:
                return claim_generation_task(
                    db,
                    worker_owner=self.owner,
                    lease_seconds=self._lease_seconds,
                    max_recoveries=self._max_recoveries,
                )
        except SQLAlchemyError:
            logger.exception("Generation worker claim failed")
            return None

    async def _execute_with_heartbeat(
        self,
        guard: GenerationRuntimeGuard,
    ) -> None:
        finished = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat_loop(guard, finished))
        try:
            await asyncio.to_thread(self._execute_task, guard)
        finally:
            finished.set()
            await heartbeat

    def _execute_task(self, guard: GenerationRuntimeGuard) -> None:
        from app.agents.mock_orchestrator import run_mock_generation_task
        from app.models.generation import GenerationTask

        try:
            with self._session_factory() as db:
                task = db.get(GenerationTask, guard.task_id)
                if task is not None and (
                    _is_formal_generation_task(task)
                    or _competition_runtime_marker(task) is not None
                ):
                    # This worker never receives the opaque formal reservation
                    # nor the competition-local session/persona context.  The
                    # respective server-owned runners own those calls after
                    # they claim the exact task.  Returning without a
                    # transition is deliberate: a stale/external generic
                    # guard must not manufacture a terminal result.
                    logger.warning(
                        "Generic generation worker deferred isolated task",
                        extra={"task_id": guard.task_id},
                    )
                    return
                run_mock_generation_task(
                    db,
                    task_id=guard.task_id,
                    runtime_guard=guard,
                )
        except Exception as exc:
            logger.exception(
                "Generation worker execution escaped orchestration",
                extra={
                    "task_id": guard.task_id,
                    "error_type": exc.__class__.__name__,
                },
            )
            try:
                with self._session_factory() as db:
                    fenced_terminal_transition(
                        db,
                        guard=guard,
                        to_status="failed",
                        reason_code="generation_failed",
                    )
            except GenerationRuntimeError:
                pass

    async def _heartbeat_loop(
        self,
        guard: GenerationRuntimeGuard,
        finished: asyncio.Event,
    ) -> None:
        while not finished.is_set():
            try:
                await asyncio.wait_for(
                    finished.wait(),
                    timeout=self._heartbeat_seconds,
                )
                return
            except asyncio.TimeoutError:
                pass
            try:
                await asyncio.to_thread(self._heartbeat_once, guard)
            except GenerationRuntimeError:
                return
            except SQLAlchemyError:
                logger.exception(
                    "Generation worker heartbeat failed",
                    extra={"task_id": guard.task_id},
                )

    def _heartbeat_once(self, guard: GenerationRuntimeGuard) -> None:
        with self._session_factory() as db:
            heartbeat_generation_task(
                db,
                guard=guard,
                lease_seconds=self._lease_seconds,
            )


_active_worker: GenerationWorker | None = None


async def start_generation_worker(
    *,
    session_factory: sessionmaker[Session],
    enabled: bool,
    lease_seconds: int,
    heartbeat_seconds: int,
    poll_seconds: float,
    max_recoveries: int,
) -> GenerationWorker:
    global _active_worker
    worker = GenerationWorker(
        session_factory=session_factory,
        enabled=enabled,
        lease_seconds=lease_seconds,
        heartbeat_seconds=heartbeat_seconds,
        poll_seconds=poll_seconds,
        max_recoveries=max_recoveries,
    )
    _active_worker = worker
    await worker.start()
    return worker


async def stop_generation_worker() -> None:
    global _active_worker
    worker = _active_worker
    if worker is not None:
        await worker.stop()
    _active_worker = None


def wake_generation_worker() -> bool:
    worker = _active_worker
    if worker is None or not worker.enabled:
        return False
    worker.wake()
    return True


def generation_worker_status() -> dict[str, str]:
    worker = _active_worker
    return {
        "status": (
            "running"
            if worker is not None and worker.running
            else "disabled"
        )
    }


def _fail_unrecoverable_task(
    db: Session,
    *,
    task: GenerationTask,
    reason_code: str,
    observed_at: datetime,
) -> None:
    previous_epoch = int(task.lease_epoch or 0)
    predicates = [
        GenerationTask.id == task.id,
        GenerationTask.status == task.status,
        GenerationTask.lease_epoch == previous_epoch,
    ]
    if task.status == "running":
        predicates.append(
            or_(
                GenerationTask.lease_expires_at.is_(None),
                GenerationTask.lease_expires_at <= observed_at,
            )
        )
    result = db.execute(
        update(GenerationTask)
        .where(*predicates)
        .values(
            status="failed",
            current_stage="failed",
            error_message=reason_code,
            safe_failure_code=reason_code,
            terminal_at=observed_at,
            worker_owner=None,
            lease_token=None,
            lease_expires_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:
        db.flush()
        failed = db.get(GenerationTask, task.id)
        if failed is not None:
            db.refresh(failed)
        record_terminal_event(
            db,
            task_id=task.id,
            terminal_status="failed",
            reason_code=reason_code,
            lease_epoch=previous_epoch or None,
            now=observed_at,
        )
        db.commit()
    else:
        db.rollback()


def _has_valid_checkpoint(db: Session, *, task_id: int) -> bool:
    checkpoints = list(
        db.scalars(
            select(GenerationTaskCheckpoint)
            .where(GenerationTaskCheckpoint.task_id == task_id)
            .order_by(GenerationTaskCheckpoint.sequence)
        ).all()
    )
    if not checkpoints:
        return False
    for expected_sequence, checkpoint in enumerate(checkpoints, start=1):
        if (
            checkpoint.contract_version != CHECKPOINT_CONTRACT_VERSION
            or checkpoint.sequence != expected_sequence
            or checkpoint.sequence > len(GENERATION_STAGE_CODES)
            or checkpoint.stage_code
            != GENERATION_STAGE_CODES[expected_sequence - 1]
            or checkpoint.context_payload is None
            or checkpoint.compressed_at is not None
        ):
            return False
        expected = canonical_sha256(
            _checkpoint_hash_material(
                task_id=task_id,
                stage_code=checkpoint.stage_code,
                sequence=checkpoint.sequence,
                context=checkpoint.context_payload,
                evidence_trace=checkpoint.evidence_trace_payload,
            )
        )
        if checkpoint.content_hash != expected:
            return False
    return True


def _checkpoint_hash_material(
    *,
    task_id: int,
    stage_code: str,
    sequence: int,
    context: Mapping[str, Any],
    evidence_trace: Mapping[str, Any] | None,
) -> dict[str, Any]:
    return {
        "contract_version": CHECKPOINT_CONTRACT_VERSION,
        "task_id": int(task_id),
        "stage_code": stage_code,
        "sequence": int(sequence),
        "context": dict(context),
        "evidence_trace": (
            dict(evidence_trace) if evidence_trace is not None else None
        ),
    }


def _guard_predicates(
    guard: GenerationRuntimeGuard,
) -> tuple[Any, ...]:
    return (
        GenerationTask.id == guard.task_id,
        GenerationTask.worker_owner == guard.worker_owner,
        GenerationTask.lease_epoch == guard.lease_epoch,
        GenerationTask.lease_token == guard.lease_token,
    )


def _event_exists(db: Session, *, task_id: int, event_type: str) -> bool:
    return bool(
        db.scalar(
            select(func.count(GenerationTaskEvent.id)).where(
                GenerationTaskEvent.task_id == int(task_id),
                GenerationTaskEvent.event_type == event_type,
            )
        )
    )


def _normalized_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    if not normalized or len(normalized) > 128:
        raise ValueError("generation_idempotency_key_invalid")
    return normalized


def _safe_code(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if not normalized or len(normalized) > 64:
        return None
    if not all(char.isalnum() or char in {"_", "-", "."} for char in normalized):
        return None
    return normalized


def _safe_public_metadata(
    value: Mapping[str, Any] | None,
) -> dict[str, int] | None:
    if not value:
        return None
    safe: dict[str, int] = {}
    for key, nested in value.items():
        if (
            key in SAFE_EVENT_METADATA_KEYS
            and isinstance(nested, int)
            and not isinstance(nested, bool)
            and nested >= 0
        ):
            safe[key] = int(nested)
    return safe or None


def _json_compatible(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, Mapping):
        return {
            str(key): _json_compatible(nested)
            for key, nested in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_compatible(nested) for nested in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _json_compatible(model_dump(mode="json"))
    try:
        return _json_compatible(asdict(value))
    except (TypeError, ValueError):
        raise GenerationRuntimeCheckpointError(
            "generation_checkpoint_payload_not_serializable"
        ) from None


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _aware(value).isoformat()
