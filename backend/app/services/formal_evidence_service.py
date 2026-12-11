"""Controlled formal-evidence writers and fail-closed verifiers.

This module deliberately has no HTTP write endpoint.  Formal runners call its
controlled functions after an authorized run; admin and client APIs only read
the derived projection.  It stores hashes and safe metadata, never prompts,
raw Provider output, holdout cases, private keys, or execution tickets.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from sqlalchemy import desc, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.models.evaluation import (
    EvalDatasetVersion,
    EvalRun,
    EvalRunEvidence,
    EvalSplitReservation,
)
from app.models.formal_evidence import (
    FORMAL_GATE_SUBJECT_TYPES,
    FORMAL_RUN_KINDS,
    FORMAL_RUN_STATUSES,
    EvaluationTrustAnchor,
    FormalAcceptanceRun,
    FormalGateArtifact,
    FormalPreflightAuthorization,
    FormalSessionReservation,
    FormalSessionReservationTerminal,
    FormalSessionTaskBinding,
    FORMAL_PERSONAS,
    FORMAL_PROVIDER_SESSION_RUN_KINDS,
)
from app.services.canonical_hash_service import canonical_json_bytes, canonical_sha256
from evals.config import DIMENSIONS, OUTCOME_BUCKETS


FORMAL_V2_REPORT_CONTRACT = "eduagent.formal-v2-report.v1"
FORMAL_V2_DATASET_CONTRACT = "eduagent.formal-v2-manifest.v1"
FORMAL_PROVIDER_SESSION_CONTRACT = "eduagent.formal-provider-session.v1"
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_KINDS = frozenset(FORMAL_RUN_KINDS)
_RUN_STATUSES = frozenset(FORMAL_RUN_STATUSES)
_SUBJECT_TYPES = frozenset(FORMAL_GATE_SUBJECT_TYPES)
_PROVIDER_SESSION_RUN_KINDS = frozenset(FORMAL_PROVIDER_SESSION_RUN_KINDS)
_FORMAL_PERSONAS = frozenset(FORMAL_PERSONAS)
_V2_TICKET_TTL_SECONDS = 4 * 60 * 60
_PROVIDER_TICKET_TTL_SECONDS = 4 * 60 * 60
_PREFLIGHT_AUTHORIZATION_TTL_SECONDS = 4 * 60 * 60
_V2_MAX_PHYSICAL_DISPATCHES = 200
_SAFE_TRACE_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SAFE_REASON_RE = re.compile(r"^[a-z][a-z0-9_:-]{0,127}$")
_FORMAL_V2_REPORT_FIELDS = frozenset(
    {
        "contract_version",
        "reservation_id",
        "run_id",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "dataset_id",
        "dataset_version",
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "runner_sha256",
        "producer_version",
        "config_sha256",
        "input_sha256",
        "trace_id",
        "dimension",
        "outcomes",
        "denominator",
        "case_total",
        "gate_results",
        "actual_cost_cny_micros",
        "logical_dispatches",
        "physical_dispatches",
        "report_sha256",
        "signature",
    }
)


class FormalEvidenceError(ValueError):
    """A controlled evidence input is missing, stale, malformed, or conflicting."""


def _run_qualifies_for_kind(
    run: FormalAcceptanceRun,
    *,
    run_kind: str | None = None,
) -> bool:
    """Keep a forged sealed row from becoming an administrative PASS."""

    kind = run_kind or run.run_kind
    expected = {
        "provider_diagnostic": ("real_provider", "generation"),
        "provider_acceptance": ("real_provider", "generation"),
        "v2_holdout": ("real_provider", "generation"),
        "local_tts": ("local_tts", "media"),
        "deployment": ("human_authored", "none"),
        "knowledge_release": ("human_authored", "none"),
    }.get(kind)
    reservation_bound = (
        run.provider_session_reservation_id is not None
        if kind in _PROVIDER_SESSION_RUN_KINDS
        else run.provider_session_reservation_id is None
    )
    return bool(
        expected is not None
        and run.run_kind == kind
        and run.execution_mode == expected[0]
        and run.provider_role == expected[1]
        and run.data_scope == "formal"
        and reservation_bound
    )


def _provider_run_has_completed_reservation(
    db: Session,
    run: FormalAcceptanceRun,
) -> bool:
    """Prove a Provider PASS was consumed from its pre-dispatch reservation.

    Merely setting ``provider_session_reservation_id`` on an otherwise valid
    formal row is insufficient.  The immutable terminal receipt must point
    back to this exact run and the reservation must repeat every candidate and
    session binding carried by the ticket.
    """

    if run.run_kind not in _PROVIDER_SESSION_RUN_KINDS:
        return run.provider_session_reservation_id is None
    if run.provider_session_reservation_id is None:
        return False
    row = db.execute(
        select(FormalSessionReservation, FormalSessionReservationTerminal)
        .join(
            FormalSessionReservationTerminal,
            FormalSessionReservationTerminal.reservation_id
            == FormalSessionReservation.id,
        )
        .where(
            FormalSessionReservation.id == run.provider_session_reservation_id,
            FormalSessionReservationTerminal.formal_acceptance_run_id == run.id,
            FormalSessionReservationTerminal.status == "COMPLETED",
            FormalSessionReservationTerminal.report_sha256 == run.report_sha256,
        )
    ).one_or_none()
    if row is None:
        return False
    reservation, terminal = row
    return bool(
        reservation.run_id == run.run_id
        and reservation.run_kind == run.run_kind
        and reservation.candidate_sha == run.candidate_sha
        and reservation.candidate_branch == run.candidate_branch
        and reservation.session_id == run.session_id
        and reservation.runner_sha256 == run.runner_sha256
        and reservation.contract_sha256 == run.contract_sha256
        and reservation.config_sha256 == run.config_sha256
        and reservation.budget_limit_cny_micros == run.budget_limit_cny_micros
        and terminal.actual_cost_cny_micros == run.actual_cost_cny_micros
        and terminal.logical_dispatches == run.logical_dispatches
        and terminal.physical_dispatches == run.physical_dispatches
    )
def current_candidate_sha() -> str | None:
    """Return the image-injected candidate SHA, never shelling out to Git at runtime."""

    value = os.getenv("EDUAGENT_BUILD_SHA", "").strip().lower()
    return value if _GIT_SHA_RE.fullmatch(value) else None


def _required_string(value: object, field: str, *, max_length: int = 255) -> str:
    normalized = str(value or "").strip()
    if not normalized or len(normalized) > max_length:
        raise FormalEvidenceError(f"{field} is required and must be <= {max_length} characters")
    return normalized


def _sha256(value: object, field: str) -> str:
    normalized = str(value or "").strip().lower()
    if not _SHA256_RE.fullmatch(normalized):
        raise FormalEvidenceError(f"{field} must be a lowercase SHA-256 digest")
    return normalized


def _candidate_sha(value: object, field: str = "candidate_sha") -> str:
    normalized = str(value or "").strip().lower()
    if not _GIT_SHA_RE.fullmatch(normalized):
        raise FormalEvidenceError(f"{field} must be a lowercase full Git SHA")
    return normalized


def _nonnegative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise FormalEvidenceError(f"{field} must be a non-negative integer")
    return value


def _require_current_candidate(candidate_sha: str) -> None:
    current = current_candidate_sha()
    if current is None:
        raise FormalEvidenceError("EDUAGENT_BUILD_SHA is missing or invalid")
    if current != candidate_sha:
        raise FormalEvidenceError("candidate_sha does not match EDUAGENT_BUILD_SHA")


def _normal_subject_identity(identity: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(identity, Mapping):
        raise FormalEvidenceError("subject_identity must be an object")
    return {str(key): value for key, value in identity.items()}


def _expected_subject_identity(
    *,
    subject_type: str,
    course_id: int | None,
    block_id: str | None,
    block_revision_hash: str | None,
    subject_identity: Mapping[str, object],
) -> dict[str, object]:
    actual = _normal_subject_identity(subject_identity)
    if subject_type == "typed_content_block":
        if (
            isinstance(course_id, bool)
            or not isinstance(course_id, int)
            or course_id < 1
            or not block_id
            or block_revision_hash is None
        ):
            raise FormalEvidenceError("typed_content_block requires course/block/revision binding")
        expected = {
            "course_id": course_id,
            "block_id": block_id,
            "block_revision_hash": _sha256(block_revision_hash, "block_revision_hash"),
        }
    elif subject_type == "learning_event_truth":
        if isinstance(course_id, bool) or not isinstance(course_id, int) or course_id < 1:
            raise FormalEvidenceError("learning_event_truth requires course binding")
        truth_id = actual.get("learning_event_truth_id")
        if isinstance(truth_id, bool) or not isinstance(truth_id, int) or truth_id < 1:
            raise FormalEvidenceError("learning_event_truth_id must be a positive integer")
        expected = {"course_id": course_id, "learning_event_truth_id": truth_id}
    elif subject_type == "knowledge_release":
        knowledge_base_id = _required_string(
            actual.get("knowledge_base_id"), "subject_identity.knowledge_base_id", max_length=128
        )
        knowledge_base_version = _required_string(
            actual.get("knowledge_base_version"), "subject_identity.knowledge_base_version", max_length=128
        )
        index_version_id = actual.get("index_version_id")
        if isinstance(index_version_id, bool) or not isinstance(index_version_id, int) or index_version_id < 1:
            raise FormalEvidenceError("subject_identity.index_version_id must be a positive integer")
        if course_id is not None and (
            isinstance(course_id, bool) or not isinstance(course_id, int) or course_id < 1
        ):
            raise FormalEvidenceError("course_id must be positive when present")
        expected = {
            "knowledge_base_id": knowledge_base_id,
            "knowledge_base_version": knowledge_base_version,
            "index_version_id": index_version_id,
            "course_id": course_id,
        }
    else:
        raise FormalEvidenceError("unsupported formal gate subject_type")
    if actual != expected:
        raise FormalEvidenceError("subject_identity does not exactly match its formal subject")
    return expected


def record_formal_acceptance_run(
    db: Session,
    *,
    run_id: str,
    run_kind: str,
    candidate_sha: str,
    candidate_branch: str,
    session_id: str,
    runner_sha256: str,
    contract_sha256: str,
    config_sha256: str,
    report_sha256: str,
    budget_limit_cny_micros: int,
    actual_cost_cny_micros: int,
    logical_dispatches: int,
    physical_dispatches: int,
    execution_mode: str,
    provider_role: str,
    status: str,
    _provider_session_reservation_id: int | None = None,
) -> FormalAcceptanceRun:
    """Create one terminal formal run through a controlled service boundary.

    Provider diagnostic/acceptance records are deliberately unavailable to
    ordinary callers: only :func:`complete_formal_provider_session` supplies
    the private reservation linkage after it has consumed the one-time ticket.
    """

    normalized_kind = _required_string(run_kind, "run_kind", max_length=64)
    if normalized_kind not in _RUN_KINDS:
        raise FormalEvidenceError(f"unsupported formal run_kind {normalized_kind!r}")
    normalized_status = _required_string(status, "status", max_length=32)
    if normalized_status not in _RUN_STATUSES:
        raise FormalEvidenceError(f"formal run is not terminal/sealed: {normalized_status!r}")
    normalized_candidate = _candidate_sha(candidate_sha)
    _require_current_candidate(normalized_candidate)
    budget = _nonnegative_int(budget_limit_cny_micros, "budget_limit_cny_micros")
    actual = _nonnegative_int(actual_cost_cny_micros, "actual_cost_cny_micros")
    logical = _nonnegative_int(logical_dispatches, "logical_dispatches")
    physical = _nonnegative_int(physical_dispatches, "physical_dispatches")
    if actual > budget:
        raise FormalEvidenceError("actual formal cost exceeds the reserved budget")
    if physical < logical:
        raise FormalEvidenceError("physical dispatches cannot be lower than logical dispatches")
    normalized_execution = _required_string(execution_mode, "execution_mode", max_length=32)
    normalized_provider_role = _required_string(provider_role, "provider_role", max_length=32)
    # A terminal status is not enough: the run kind has a non-forgeable truth
    # quadrant.  In particular, a mock/seed row must never project as formal
    # Provider or v2 success.
    expected_truth = {
        "provider_diagnostic": ("real_provider", "generation"),
        "provider_acceptance": ("real_provider", "generation"),
        "v2_holdout": ("real_provider", "generation"),
        "local_tts": ("local_tts", "media"),
        "deployment": ("human_authored", "none"),
        "knowledge_release": ("human_authored", "none"),
    }[normalized_kind]
    if (normalized_execution, normalized_provider_role) != expected_truth:
        raise FormalEvidenceError(
            f"{normalized_kind} requires execution_mode/provider_role {expected_truth!r}"
        )
    if normalized_kind in _PROVIDER_SESSION_RUN_KINDS:
        if (
            isinstance(_provider_session_reservation_id, bool)
            or not isinstance(_provider_session_reservation_id, int)
            or _provider_session_reservation_id < 1
        ):
            raise FormalEvidenceError(
                "provider formal runs require reservation-before-dispatch completion"
            )
    elif _provider_session_reservation_id is not None:
        raise FormalEvidenceError(
            "only provider diagnostic/acceptance runs may link a session reservation"
        )
    row = FormalAcceptanceRun(
        provider_session_reservation_id=_provider_session_reservation_id,
        run_id=_required_string(run_id, "run_id", max_length=128),
        run_kind=normalized_kind,
        candidate_sha=normalized_candidate,
        candidate_branch=_required_string(candidate_branch, "candidate_branch", max_length=255),
        session_id=_required_string(session_id, "session_id", max_length=128),
        runner_sha256=_sha256(runner_sha256, "runner_sha256"),
        contract_sha256=_sha256(contract_sha256, "contract_sha256"),
        config_sha256=_sha256(config_sha256, "config_sha256"),
        report_sha256=_sha256(report_sha256, "report_sha256"),
        budget_limit_cny_micros=budget,
        actual_cost_cny_micros=actual,
        logical_dispatches=logical,
        physical_dispatches=physical,
        execution_mode=normalized_execution,
        provider_role=normalized_provider_role,
        data_scope="formal",
        status=normalized_status,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as exc:
        raise FormalEvidenceError("formal run_id or session_id already exists") from exc
    return row


def _safe_reason_code(value: object, field: str = "reason_code") -> str:
    normalized = _required_string(value, field, max_length=128).lower()
    if not _SAFE_REASON_RE.fullmatch(normalized):
        raise FormalEvidenceError(f"{field} must be a safe opaque reason code")
    return normalized


def _begin_formal_provider_reservation_transaction(
    db: Session,
    *,
    lock_key: str,
) -> None:
    """Acquire the database arbitration boundary before a formal dispatch.

    SQLite uses ``BEGIN IMMEDIATE`` so competing processes cannot both observe
    an unreserved session.  PostgreSQL uses both a transaction-scoped advisory
    key and the later ``FOR UPDATE`` row read; the unique session/run indexes
    remain the final cross-process invariant on either backend.
    """

    # SQLAlchemy starts a new implicit read transaction when a caller merely
    # inspects an ORM row returned by the previous reservation/terminal call.
    # That read-only transaction is not a competing mutation and must not make
    # a valid one-shot capability unusable.  Roll it back before acquiring the
    # real arbitration lock.  Pending state, on the other hand, would make an
    # implicit rollback destructive, so fail closed and require the caller to
    # finish its own unit of work first.
    if db.in_transaction():
        if db.new or db.dirty or db.deleted:
            raise FormalEvidenceError(
                "formal provider reservation requires a clean database session"
            )
        db.rollback()
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    elif dialect == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": lock_key},
        )


def _provider_ticket_payload(
    *,
    reservation: FormalSessionReservation,
    issued_at_epoch: int,
) -> dict[str, object]:
    expires_at = reservation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return {
        "contract_version": FORMAL_PROVIDER_SESSION_CONTRACT,
        "reservation_id": reservation.reservation_id,
        "run_id": reservation.run_id,
        "run_kind": reservation.run_kind,
        "candidate_sha": reservation.candidate_sha,
        "candidate_branch": reservation.candidate_branch,
        "session_id": reservation.session_id,
        "runner_sha256": reservation.runner_sha256,
        "contract_sha256": reservation.contract_sha256,
        "config_sha256": reservation.config_sha256,
        "budget_limit_cny_micros": reservation.budget_limit_cny_micros,
        "logical_dispatch_limit": reservation.logical_dispatch_limit,
        "physical_dispatch_limit": reservation.physical_dispatch_limit,
        "issued_at_epoch": issued_at_epoch,
        "expires_at_epoch": int(expires_at.timestamp()),
    }


def _decode_provider_ticket(
    execution_ticket: str,
    ticket_secret: str | bytes,
) -> dict[str, object]:
    payload = _ticket_decode(execution_ticket, _ticket_secret_bytes(ticket_secret))
    required = {
        "contract_version",
        "reservation_id",
        "run_id",
        "run_kind",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "runner_sha256",
        "contract_sha256",
        "config_sha256",
        "budget_limit_cny_micros",
        "logical_dispatch_limit",
        "physical_dispatch_limit",
        "issued_at_epoch",
        "expires_at_epoch",
    }
    if set(payload) != required or payload.get("contract_version") != FORMAL_PROVIDER_SESSION_CONTRACT:
        raise FormalEvidenceError("formal provider execution ticket is malformed")
    run_kind = _required_string(payload["run_kind"], "ticket.run_kind", max_length=64)
    if run_kind not in _PROVIDER_SESSION_RUN_KINDS:
        raise FormalEvidenceError("formal provider execution ticket run_kind is invalid")
    _candidate_sha(payload["candidate_sha"])
    _required_string(payload["reservation_id"], "ticket.reservation_id", max_length=128)
    _required_string(payload["run_id"], "ticket.run_id", max_length=128)
    _required_string(payload["candidate_branch"], "ticket.candidate_branch", max_length=255)
    _required_string(payload["session_id"], "ticket.session_id", max_length=128)
    for field in ("runner_sha256", "contract_sha256", "config_sha256"):
        _sha256(payload[field], f"ticket.{field}")
    for field in (
        "budget_limit_cny_micros",
        "logical_dispatch_limit",
        "physical_dispatch_limit",
        "issued_at_epoch",
        "expires_at_epoch",
    ):
        _nonnegative_int(payload[field], f"ticket.{field}")
    if int(payload["physical_dispatch_limit"]) < int(payload["logical_dispatch_limit"]):
        raise FormalEvidenceError("formal provider execution ticket limits are invalid")
    return payload


def _derive_formal_preflight_target_facts(
    db: Session,
    *,
    targets: Sequence[Mapping[str, object]],
) -> dict[str, str]:
    """Re-derive the prepared target bundle without accepting caller authority.

    The formal-generation boundary owns shell preparation and has the full
    course/KB lifecycle verifier.  This evidence service intentionally sees
    only persona/task identities, delegates the server-side derivation, and
    retains its resulting opaque bundle hash rather than target contents.
    """

    try:
        from app.services.formal_generation_service import (
            assert_prepared_formal_generation_target_bundle,
        )
        from app.models.storm import CourseKnowledgeBinding
        from app.services.course_knowledge_binding_service import (
            assert_course_knowledge_authority,
        )

        derived = assert_prepared_formal_generation_target_bundle(db, targets=targets)
    except Exception as exc:
        raise FormalEvidenceError("prepared formal target bundle is not current") from exc
    if not isinstance(derived, Mapping):
        raise FormalEvidenceError("prepared formal target bundle verifier returned invalid data")
    candidate_authority = derived.get("candidate_authority")
    verified_targets = derived.get("targets")
    if not isinstance(candidate_authority, Mapping) or not isinstance(verified_targets, Sequence):
        raise FormalEvidenceError("prepared formal target bundle authority is malformed")
    authority_keys = {"knowledge_base_id", "knowledge_base_version", "index_version_id"}
    if set(candidate_authority) != authority_keys:
        raise FormalEvidenceError("prepared formal target bundle authority is malformed")
    knowledge_base_id = _required_string(
        candidate_authority.get("knowledge_base_id"),
        "prepared_target.knowledge_base_id",
        max_length=128,
    )
    knowledge_base_version = _required_string(
        candidate_authority.get("knowledge_base_version"),
        "prepared_target.knowledge_base_version",
        max_length=255,
    )
    index_version_id = candidate_authority.get("index_version_id")
    if (
        isinstance(index_version_id, bool)
        or not isinstance(index_version_id, int)
        or index_version_id < 1
    ):
        raise FormalEvidenceError("prepared formal target index authority is malformed")
    try:
        authority = assert_course_knowledge_authority(
            db,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            index_version_id=index_version_id,
            data_scope="formal",
        )
    except Exception as exc:
        raise FormalEvidenceError("prepared formal knowledge authority is not current") from exc

    expected_target_keys = {
        "persona",
        "generation_task_id",
        "course_id",
        "course_knowledge_binding_id",
        "knowledge_base_id",
        "knowledge_base_version",
        "index_version_id",
    }
    normalized_targets: list[dict[str, object]] = []
    seen_personas: set[str] = set()
    for target in verified_targets:
        if not isinstance(target, Mapping) or set(target) != expected_target_keys:
            raise FormalEvidenceError("prepared formal target bundle target is malformed")
        persona = _required_string(target.get("persona"), "prepared_target.persona", max_length=64)
        if persona not in _FORMAL_PERSONAS or persona in seen_personas:
            raise FormalEvidenceError("prepared formal target bundle persona is invalid")
        seen_personas.add(persona)
        numeric_fields: dict[str, int] = {}
        for field in ("generation_task_id", "course_id", "course_knowledge_binding_id", "index_version_id"):
            value = target.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise FormalEvidenceError(f"prepared target {field} is invalid")
            numeric_fields[field] = value
        if (
            target.get("knowledge_base_id") != knowledge_base_id
            or target.get("knowledge_base_version") != knowledge_base_version
            or numeric_fields["index_version_id"] != authority.index.id
        ):
            raise FormalEvidenceError("prepared target authority does not match current formal authority")
        binding = db.get(CourseKnowledgeBinding, numeric_fields["course_knowledge_binding_id"])
        if (
            binding is None
            or binding.course_id != numeric_fields["course_id"]
            or binding.data_scope != "formal"
            or binding.status != "active"
            or binding.knowledge_base_id != knowledge_base_id
            or binding.knowledge_base_version != knowledge_base_version
            or binding.index_version_id != authority.index.id
        ):
            raise FormalEvidenceError("prepared target binding is not current formal authority")
        normalized_targets.append(
            {
                "persona": persona,
                "generation_task_id": numeric_fields["generation_task_id"],
                "course_id": numeric_fields["course_id"],
                "course_knowledge_binding_id": numeric_fields["course_knowledge_binding_id"],
                "binding_version": binding.binding_version,
                "knowledge_base_id": knowledge_base_id,
                "knowledge_base_version": knowledge_base_version,
                "index_version_id": authority.index.id,
            }
        )
    if len(normalized_targets) != len(_FORMAL_PERSONAS) or seen_personas != _FORMAL_PERSONAS:
        raise FormalEvidenceError("prepared formal target bundle must contain exactly three personas")

    # Do not persist the release/binding payloads.  We retain only hashes,
    # while deriving them directly from the currently active, independently
    # verified release/index and all three live CourseKnowledgeBinding rows.
    # This prevents a coordinator's preflight plan from supplying either
    # authority hash by assertion alone.
    release_payload = {
        "contract_version": "eduagent.formal-preflight-release-authority.v1",
        "content_release": {
            "id": authority.release.id,
            "contract_version": authority.release.contract_version,
            "release_key": authority.release.release_key,
            "knowledge_base_id": authority.release.knowledge_base_id,
            "knowledge_base_version": authority.release.knowledge_base_version,
            "release_revision": authority.release.release_revision,
            "index_version_id": authority.release.index_version_id,
            "data_scope": authority.release.data_scope,
            "status": authority.release.status,
            "execution_mode": authority.release.execution_mode,
            "provider_role": authority.release.provider_role,
            "formal_gate_refs_sha256": canonical_sha256(authority.release.formal_gate_refs or {}),
        },
        "index_version": {
            "id": authority.index.id,
            "contract_version": authority.index.contract_version,
            "index_key": authority.index.index_key,
            "version_key": authority.index.version_key,
            "knowledge_base_id": authority.index.knowledge_base_id,
            "data_scope": authority.index.data_scope,
            "status": authority.index.status,
            "signature_complete": authority.index.signature_complete,
            "signature_sha256": authority.index.signature_sha256,
            "source_set_sha256": authority.index.source_set_sha256,
            "execution_mode": authority.index.execution_mode,
            "provider_role": authority.index.provider_role,
            "formal_gate_refs_sha256": canonical_sha256(authority.index.formal_gate_refs or {}),
        },
    }
    formal_release_sha256 = canonical_sha256(release_payload)
    formal_binding_sha256 = canonical_sha256(
        {
            "contract_version": "eduagent.formal-preflight-binding-authority.v1",
            "formal_release_sha256": formal_release_sha256,
            "targets": sorted(normalized_targets, key=lambda item: str(item["persona"])),
        }
    )
    return {
        "prepared_targets_sha256": _sha256(
            derived.get("bundle_sha256"), "prepared_targets_sha256"
        ),
        "formal_release_sha256": formal_release_sha256,
        "formal_binding_sha256": formal_binding_sha256,
    }


def derive_formal_preflight_authority_hashes(
    db: Session,
    *,
    targets: Sequence[Mapping[str, object]],
) -> dict[str, str]:
    """Read the three server-derived hashes needed by a zero-call preflight.

    This is a controlled, read-only coordinator helper, not an HTTP API and
    not a substitute for :func:`record_formal_preflight_authorization`.  The
    recorder repeats the derivation under its reservation arbitration
    transaction and rejects any value that drifted between preflight and
    sealing.
    """

    normalized_targets = [_normalized_formal_binding_target(item) for item in targets]
    if (
        len(normalized_targets) != len(_FORMAL_PERSONAS)
        or {str(item["persona"]) for item in normalized_targets} != _FORMAL_PERSONAS
    ):
        raise FormalEvidenceError("formal preflight requires exactly three persona targets")
    return _derive_formal_preflight_target_facts(db, targets=normalized_targets)


def _preflight_authorization_expired(authorization: FormalPreflightAuthorization) -> bool:
    expires_at = authorization.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at <= datetime.now(UTC)


def record_formal_preflight_authorization(
    db: Session,
    *,
    authorization_id: str,
    candidate_sha: str,
    candidate_branch: str,
    session_id: str,
    run_id: str,
    runner_sha256: str,
    contract_sha256: str,
    config_sha256: str,
    budget_limit_cny_micros: int,
    logical_dispatch_limit: int,
    physical_dispatch_limit: int,
    manifest_sha256: str,
    preflight_sha256: str,
    formal_release_sha256: str,
    formal_binding_sha256: str,
    clean_worktree_sha256: str,
    targets: Sequence[Mapping[str, object]],
    authorization_ttl_seconds: int = _PREFLIGHT_AUTHORIZATION_TTL_SECONDS,
) -> dict[str, object]:
    """Seal a hash-only, server-controlled zero-dispatch authorization.

    This function is deliberately not exposed through HTTP.  The formal
    coordinator calls it only after its provider-disabled preflight has
    checked the clean candidate.  ``targets`` may contain only persona/task
    identities.  The release and course-binding hashes supplied by the
    coordinator are treated as observations and must exactly equal values
    re-derived from the live formal authority; they can never establish
    authority themselves.
    """

    normalized_candidate = _candidate_sha(candidate_sha)
    _require_current_candidate(normalized_candidate)
    normalized_branch = _required_string(candidate_branch, "candidate_branch", max_length=255)
    normalized_session = _required_string(session_id, "session_id", max_length=128)
    normalized_run = _required_string(run_id, "run_id", max_length=128)
    normalized_authorization_id = _required_string(
        authorization_id, "authorization_id", max_length=128
    )
    normalized_runner = _sha256(runner_sha256, "runner_sha256")
    normalized_contract = _sha256(contract_sha256, "contract_sha256")
    normalized_config = _sha256(config_sha256, "config_sha256")
    normalized_budget = _nonnegative_int(budget_limit_cny_micros, "budget_limit_cny_micros")
    normalized_logical = _nonnegative_int(logical_dispatch_limit, "logical_dispatch_limit")
    normalized_physical = _nonnegative_int(physical_dispatch_limit, "physical_dispatch_limit")
    if normalized_physical < normalized_logical:
        raise FormalEvidenceError("physical_dispatch_limit cannot be lower than logical_dispatch_limit")
    normalized_ttl = _nonnegative_int(
        authorization_ttl_seconds, "authorization_ttl_seconds"
    )
    if normalized_ttl < 1 or normalized_ttl > _PREFLIGHT_AUTHORIZATION_TTL_SECONDS:
        raise FormalEvidenceError("authorization_ttl_seconds must be within the formal maximum")
    # Validate shape before calling the formal-generation boundary so a
    # coordinator cannot hide arbitrary IDs inside a custom mapping.
    normalized_targets = [_normalized_formal_binding_target(item) for item in targets]
    if (
        len(normalized_targets) != len(_FORMAL_PERSONAS)
        or {str(item["persona"]) for item in normalized_targets} != _FORMAL_PERSONAS
    ):
        raise FormalEvidenceError("formal preflight requires exactly three persona targets")
    supplied_release_sha = _sha256(formal_release_sha256, "formal_release_sha256")
    supplied_binding_sha = _sha256(formal_binding_sha256, "formal_binding_sha256")
    row: FormalPreflightAuthorization
    try:
        _begin_formal_provider_reservation_transaction(
            db,
            lock_key=f"{normalized_candidate}:{normalized_session}:provider_acceptance",
        )
        # Re-derive the current release/index pointer and all three active
        # bindings under the same reservation arbitration transaction.  This
        # leaves a narrow and auditable boundary: callers may compare their
        # zero-call observations, but no caller-supplied authority hash is
        # ever persisted as truth.
        derived_target_facts = _derive_formal_preflight_target_facts(
            db, targets=normalized_targets
        )
        if supplied_release_sha != derived_target_facts["formal_release_sha256"]:
            raise FormalEvidenceError(
                "formal_release_sha256 does not match current formal authority"
            )
        if supplied_binding_sha != derived_target_facts["formal_binding_sha256"]:
            raise FormalEvidenceError(
                "formal_binding_sha256 does not match current formal authority"
            )
        now = datetime.now(UTC)
        row = FormalPreflightAuthorization(
            authorization_id=normalized_authorization_id,
            candidate_sha=normalized_candidate,
            candidate_branch=normalized_branch,
            session_id=normalized_session,
            run_id=normalized_run,
            run_kind="provider_acceptance",
            runner_sha256=normalized_runner,
            contract_sha256=normalized_contract,
            config_sha256=normalized_config,
            budget_limit_cny_micros=normalized_budget,
            logical_dispatch_limit=normalized_logical,
            physical_dispatch_limit=normalized_physical,
            manifest_sha256=_sha256(manifest_sha256, "manifest_sha256"),
            preflight_sha256=_sha256(preflight_sha256, "preflight_sha256"),
            formal_release_sha256=derived_target_facts["formal_release_sha256"],
            formal_binding_sha256=derived_target_facts["formal_binding_sha256"],
            clean_worktree_sha256=_sha256(clean_worktree_sha256, "clean_worktree_sha256"),
            prepared_targets_sha256=derived_target_facts["prepared_targets_sha256"],
            data_scope="formal",
            status="AUTHORIZED",
            expires_at=datetime.fromtimestamp(int(now.timestamp()) + normalized_ttl, tz=UTC),
        )
        # An auth created after a pre-existing reservation/run would be a
        # retroactive claim.  Refuse it rather than relying only on uniqueness.
        if db.scalar(
            select(FormalSessionReservation.id).where(
                (FormalSessionReservation.session_id == normalized_session)
                | (FormalSessionReservation.run_id == normalized_run)
            )
        ) is not None or db.scalar(
            select(FormalAcceptanceRun.id).where(
                (FormalAcceptanceRun.session_id == normalized_session)
                | (FormalAcceptanceRun.run_id == normalized_run)
            )
        ) is not None:
            raise FormalEvidenceError("formal preflight session/run is already consumed")
        db.add(row)
        db.flush()
        db.commit()
    except FormalEvidenceError:
        if db.in_transaction():
            db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise FormalEvidenceError("formal preflight authorization already exists") from exc
    return {
        "authorization_id": row.authorization_id,
        "status": row.status,
        "candidate_sha": row.candidate_sha,
        "candidate_branch": row.candidate_branch,
        "session_id": row.session_id,
        "run_id": row.run_id,
        "runner_sha256": row.runner_sha256,
        "config_sha256": row.config_sha256,
        "prepared_targets_sha256": row.prepared_targets_sha256,
        "expires_at_epoch": int(row.expires_at.replace(tzinfo=UTC).timestamp())
        if row.expires_at.tzinfo is None
        else int(row.expires_at.timestamp()),
    }


def _load_preflight_authorization_for_reservation(
    db: Session,
    *,
    authorization_id: str,
    candidate_sha: str,
    candidate_branch: str,
    session_id: str,
    run_id: str,
    runner_sha256: str,
    contract_sha256: str,
    config_sha256: str,
    budget_limit_cny_micros: int,
    logical_dispatch_limit: int,
    physical_dispatch_limit: int,
) -> FormalPreflightAuthorization:
    query = select(FormalPreflightAuthorization).where(
        FormalPreflightAuthorization.authorization_id == authorization_id
    )
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update()
    authorization = db.scalar(query)
    if (
        authorization is None
        or authorization.status != "AUTHORIZED"
        or authorization.data_scope != "formal"
        or authorization.run_kind != "provider_acceptance"
        or _preflight_authorization_expired(authorization)
    ):
        raise FormalEvidenceError("formal preflight authorization is unavailable")
    expected = {
        "candidate_sha": candidate_sha,
        "candidate_branch": candidate_branch,
        "session_id": session_id,
        "run_id": run_id,
        "runner_sha256": runner_sha256,
        "contract_sha256": contract_sha256,
        "config_sha256": config_sha256,
        "budget_limit_cny_micros": budget_limit_cny_micros,
        "logical_dispatch_limit": logical_dispatch_limit,
        "physical_dispatch_limit": physical_dispatch_limit,
    }
    if any(getattr(authorization, field) != value for field, value in expected.items()):
        raise FormalEvidenceError("formal preflight authorization binding mismatch")
    if db.scalar(
        select(FormalSessionReservation.id).where(
            FormalSessionReservation.preflight_authorization_id == authorization.id
        )
    ) is not None:
        raise FormalEvidenceError("formal preflight authorization is already consumed")
    return authorization


def _reservation_has_matching_preflight_authorization(
    db: Session,
    reservation: FormalSessionReservation,
    *,
    require_unexpired: bool,
) -> bool:
    """Verify immutable authorization linkage without exposing its contents."""

    if reservation.run_kind != "provider_acceptance":
        return reservation.preflight_authorization_id is None
    if reservation.preflight_authorization_id is None:
        return False
    authorization = db.get(
        FormalPreflightAuthorization, reservation.preflight_authorization_id
    )
    if (
        authorization is None
        or authorization.status != "AUTHORIZED"
        or authorization.data_scope != "formal"
        or authorization.run_kind != "provider_acceptance"
        or (require_unexpired and _preflight_authorization_expired(authorization))
    ):
        return False
    expected = {
        "candidate_sha": reservation.candidate_sha,
        "candidate_branch": reservation.candidate_branch,
        "session_id": reservation.session_id,
        "run_id": reservation.run_id,
        "runner_sha256": reservation.runner_sha256,
        "contract_sha256": reservation.contract_sha256,
        "config_sha256": reservation.config_sha256,
        "budget_limit_cny_micros": reservation.budget_limit_cny_micros,
        "logical_dispatch_limit": reservation.logical_dispatch_limit,
        "physical_dispatch_limit": reservation.physical_dispatch_limit,
    }
    return all(getattr(authorization, field) == value for field, value in expected.items())


def reserve_formal_provider_session(
    db: Session,
    *,
    run_kind: str,
    run_id: str,
    candidate_sha: str,
    candidate_branch: str,
    session_id: str,
    runner_sha256: str,
    contract_sha256: str,
    config_sha256: str,
    budget_limit_cny_micros: int,
    logical_dispatch_limit: int,
    physical_dispatch_limit: int,
    ticket_secret: str | bytes,
    preflight_authorization_id: str | None = None,
    ticket_ttl_seconds: int = _PROVIDER_TICKET_TTL_SECONDS,
) -> dict[str, object]:
    """Durably reserve exactly one diagnostic/acceptance session before dispatch.

    The returned HMAC ticket is a server-to-server capability.  It contains
    no Provider credential and is intentionally not persisted; the durable
    reservation is committed before this function returns it.
    """

    normalized_kind = _required_string(run_kind, "run_kind", max_length=64)
    if normalized_kind not in _PROVIDER_SESSION_RUN_KINDS:
        raise FormalEvidenceError("only provider diagnostic/acceptance sessions may reserve")
    normalized_candidate = _candidate_sha(candidate_sha)
    _require_current_candidate(normalized_candidate)
    normalized_run_id = _required_string(run_id, "run_id", max_length=128)
    normalized_branch = _required_string(candidate_branch, "candidate_branch", max_length=255)
    normalized_session = _required_string(session_id, "session_id", max_length=128)
    normalized_runner = _sha256(runner_sha256, "runner_sha256")
    normalized_contract = _sha256(contract_sha256, "contract_sha256")
    normalized_config = _sha256(config_sha256, "config_sha256")
    normalized_budget = _nonnegative_int(budget_limit_cny_micros, "budget_limit_cny_micros")
    logical_limit = _nonnegative_int(logical_dispatch_limit, "logical_dispatch_limit")
    physical_limit = _nonnegative_int(physical_dispatch_limit, "physical_dispatch_limit")
    if physical_limit < logical_limit:
        raise FormalEvidenceError("physical_dispatch_limit cannot be lower than logical_dispatch_limit")
    normalized_preflight_authorization_id: str | None
    if normalized_kind == "provider_acceptance":
        normalized_preflight_authorization_id = _required_string(
            preflight_authorization_id,
            "preflight_authorization_id",
            max_length=128,
        )
    elif preflight_authorization_id is not None:
        raise FormalEvidenceError(
            "provider diagnostic sessions cannot consume a three-persona preflight authorization"
        )
    else:
        normalized_preflight_authorization_id = None
    ttl = _nonnegative_int(ticket_ttl_seconds, "ticket_ttl_seconds")
    if ttl < 1 or ttl > _PROVIDER_TICKET_TTL_SECONDS:
        raise FormalEvidenceError("ticket_ttl_seconds must be within the formal provider maximum")
    secret = _ticket_secret_bytes(ticket_secret)
    now = datetime.now(UTC)
    reservation = FormalSessionReservation(
        preflight_authorization_id=None,
        reservation_id="formal-provider-reservation-" + uuid4().hex,
        run_id=normalized_run_id,
        run_kind=normalized_kind,
        candidate_sha=normalized_candidate,
        candidate_branch=normalized_branch,
        session_id=normalized_session,
        runner_sha256=normalized_runner,
        contract_sha256=normalized_contract,
        config_sha256=normalized_config,
        budget_limit_cny_micros=normalized_budget,
        logical_dispatch_limit=logical_limit,
        physical_dispatch_limit=physical_limit,
        data_scope="formal",
        expires_at=datetime.fromtimestamp(int(now.timestamp()) + ttl, tz=UTC),
    )
    try:
        _begin_formal_provider_reservation_transaction(
            db,
            lock_key=f"{normalized_candidate}:{normalized_session}:{normalized_kind}",
        )
        if normalized_preflight_authorization_id is not None:
            authorization = _load_preflight_authorization_for_reservation(
                db,
                authorization_id=normalized_preflight_authorization_id,
                candidate_sha=normalized_candidate,
                candidate_branch=normalized_branch,
                session_id=normalized_session,
                run_id=normalized_run_id,
                runner_sha256=normalized_runner,
                contract_sha256=normalized_contract,
                config_sha256=normalized_config,
                budget_limit_cny_micros=normalized_budget,
                logical_dispatch_limit=logical_limit,
                physical_dispatch_limit=physical_limit,
            )
            reservation.preflight_authorization_id = authorization.id
        db.add(reservation)
        db.flush()
        # Build the capability while the ORM row is still live.  Building it
        # after commit would touch an expired row and reopen an implicit read
        # transaction before the caller can consume the ticket.
        payload = _provider_ticket_payload(
            reservation=reservation,
            issued_at_epoch=int(now.timestamp()),
        )
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise FormalEvidenceError(
            "formal provider session is already reserved or already consumed"
        ) from exc
    except Exception:
        db.rollback()
        raise
    return {
        "reservation_id": reservation.reservation_id,
        "execution_ticket": _ticket_encode(payload, secret),
        "reservation_sha256": canonical_sha256(payload),
        "expires_at_epoch": payload["expires_at_epoch"],
        "candidate_sha": reservation.candidate_sha,
        "session_id": reservation.session_id,
        "run_kind": reservation.run_kind,
        "preflight_authorization_id": normalized_preflight_authorization_id,
    }


def _locked_provider_reservation_from_ticket(
    db: Session,
    *,
    ticket: Mapping[str, object],
) -> FormalSessionReservation:
    candidate = _candidate_sha(ticket["candidate_sha"])
    _require_current_candidate(candidate)
    query = select(FormalSessionReservation).where(
        FormalSessionReservation.reservation_id == ticket["reservation_id"]
    )
    if db.get_bind().dialect.name == "postgresql":
        query = query.with_for_update()
    reservation = db.scalar(query)
    if reservation is None:
        raise FormalEvidenceError("formal provider reservation no longer resolves")
    expected = {
        "run_id": reservation.run_id,
        "run_kind": reservation.run_kind,
        "candidate_sha": reservation.candidate_sha,
        "candidate_branch": reservation.candidate_branch,
        "session_id": reservation.session_id,
        "runner_sha256": reservation.runner_sha256,
        "contract_sha256": reservation.contract_sha256,
        "config_sha256": reservation.config_sha256,
        "budget_limit_cny_micros": reservation.budget_limit_cny_micros,
        "logical_dispatch_limit": reservation.logical_dispatch_limit,
        "physical_dispatch_limit": reservation.physical_dispatch_limit,
    }
    if any(ticket.get(field) != value for field, value in expected.items()):
        raise FormalEvidenceError("formal provider execution ticket binding mismatch")
    if not _reservation_has_matching_preflight_authorization(
        db,
        reservation,
        # Completion may occur after the short pre-dispatch authorization TTL;
        # its immutable link was already checked before ticket issuance.
        require_unexpired=False,
    ):
        raise FormalEvidenceError("formal provider reservation preflight authorization mismatch")
    terminal_query = select(FormalSessionReservationTerminal).where(
        FormalSessionReservationTerminal.reservation_id == reservation.id
    )
    if db.get_bind().dialect.name == "postgresql":
        terminal_query = terminal_query.with_for_update()
    if db.scalar(terminal_query) is not None:
        raise FormalEvidenceError("formal provider reservation is already consumed")
    return reservation


def _reservation_expired(reservation: FormalSessionReservation) -> bool:
    expires_at = reservation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return expires_at <= datetime.now(UTC)


def _append_provider_terminal_receipt(
    db: Session,
    *,
    reservation: FormalSessionReservation,
    status: str,
    reason_code: str,
    formal_acceptance_run_id: int | None,
    actual_cost_cny_micros: int,
    logical_dispatches: int,
    physical_dispatches: int,
    report_sha256: str | None,
    trace_sha256: str | None,
) -> FormalSessionReservationTerminal:
    terminal = FormalSessionReservationTerminal(
        reservation_id=reservation.id,
        formal_acceptance_run_id=formal_acceptance_run_id,
        status=status,
        reason_code=reason_code,
        actual_cost_cny_micros=actual_cost_cny_micros,
        logical_dispatches=logical_dispatches,
        physical_dispatches=physical_dispatches,
        report_sha256=report_sha256,
        trace_sha256=trace_sha256,
    )
    db.add(terminal)
    db.flush()
    return terminal


def fail_formal_provider_session(
    db: Session,
    *,
    execution_ticket: str,
    ticket_secret: str | bytes,
    reason_code: str,
    actual_cost_cny_micros: int = 0,
    logical_dispatches: int = 0,
    physical_dispatches: int = 0,
    trace_sha256: str | None = None,
) -> dict[str, object]:
    """Permanently consume a valid provider ticket after a safe failure."""

    ticket = _decode_provider_ticket(execution_ticket, ticket_secret)
    reason = _safe_reason_code(reason_code)
    cost = _nonnegative_int(actual_cost_cny_micros, "actual_cost_cny_micros")
    logical = _nonnegative_int(logical_dispatches, "logical_dispatches")
    physical = _nonnegative_int(physical_dispatches, "physical_dispatches")
    if physical < logical:
        raise FormalEvidenceError("physical dispatches cannot be lower than logical dispatches")
    normalized_trace = _sha256(trace_sha256, "trace_sha256") if trace_sha256 is not None else None
    try:
        _begin_formal_provider_reservation_transaction(
            db,
            lock_key=f"{ticket['candidate_sha']}:{ticket['session_id']}:{ticket['run_kind']}",
        )
        reservation = _locked_provider_reservation_from_ticket(db, ticket=ticket)
        terminal_status = "EXPIRED" if _reservation_expired(reservation) else "FAILED"
        terminal_reason = "ticket_expired" if terminal_status == "EXPIRED" else reason
        terminal = _append_provider_terminal_receipt(
            db,
            reservation=reservation,
            status=terminal_status,
            reason_code=terminal_reason,
            formal_acceptance_run_id=None,
            actual_cost_cny_micros=cost,
            logical_dispatches=logical,
            physical_dispatches=physical,
            report_sha256=None,
            trace_sha256=normalized_trace,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "reservation_id": reservation.reservation_id,
        "terminal_status": terminal.status,
        "reason_code": terminal.reason_code,
    }


def complete_formal_provider_session(
    db: Session,
    *,
    execution_ticket: str,
    ticket_secret: str | bytes,
    status: str,
    report_sha256: str,
    actual_cost_cny_micros: int,
    logical_dispatches: int,
    physical_dispatches: int,
    trace_sha256: str | None = None,
    after_seal_hook: Callable[[Session, FormalAcceptanceRun], None] | None = None,
) -> FormalAcceptanceRun:
    """Consume one ticket and atomically seal its formal Provider outcome.

    ``after_seal_hook`` is for a controlled promotion that writes gate records
    and publishable data in this *same* transaction.  It must not call
    ``commit``.  A hook failure rolls the tentative PASS back and records only
    a permanent safe failure receipt, never a partial promotion.
    """

    ticket = _decode_provider_ticket(execution_ticket, ticket_secret)
    normalized_status = _required_string(status, "status", max_length=32)
    if normalized_status not in {"SEALED_PASS", "SEALED_FAIL"}:
        raise FormalEvidenceError("provider session status must be SEALED_PASS or SEALED_FAIL")
    report_hash = _sha256(report_sha256, "report_sha256")
    cost = _nonnegative_int(actual_cost_cny_micros, "actual_cost_cny_micros")
    logical = _nonnegative_int(logical_dispatches, "logical_dispatches")
    physical = _nonnegative_int(physical_dispatches, "physical_dispatches")
    if physical < logical:
        raise FormalEvidenceError("physical dispatches cannot be lower than logical dispatches")
    normalized_trace = _sha256(trace_sha256, "trace_sha256") if trace_sha256 is not None else None
    try:
        _begin_formal_provider_reservation_transaction(
            db,
            lock_key=f"{ticket['candidate_sha']}:{ticket['session_id']}:{ticket['run_kind']}",
        )
        reservation = _locked_provider_reservation_from_ticket(db, ticket=ticket)
        if _reservation_expired(reservation):
            _append_provider_terminal_receipt(
                db,
                reservation=reservation,
                status="EXPIRED",
                reason_code="ticket_expired",
                formal_acceptance_run_id=None,
                actual_cost_cny_micros=cost,
                logical_dispatches=logical,
                physical_dispatches=physical,
                report_sha256=None,
                trace_sha256=normalized_trace,
            )
            db.commit()
            raise FormalEvidenceError("formal provider execution ticket has expired")
        if (
            cost > reservation.budget_limit_cny_micros
            or logical > reservation.logical_dispatch_limit
            or physical > reservation.physical_dispatch_limit
        ):
            _append_provider_terminal_receipt(
                db,
                reservation=reservation,
                status="FAILED",
                reason_code="budget_or_dispatch_limit_exceeded",
                formal_acceptance_run_id=None,
                actual_cost_cny_micros=cost,
                logical_dispatches=logical,
                physical_dispatches=physical,
                report_sha256=None,
                trace_sha256=normalized_trace,
            )
            db.commit()
            raise FormalEvidenceError("formal provider terminal receipt exceeds its reservation")
        run = record_formal_acceptance_run(
            db,
            run_id=str(ticket["run_id"]),
            run_kind=str(ticket["run_kind"]),
            candidate_sha=str(ticket["candidate_sha"]),
            candidate_branch=str(ticket["candidate_branch"]),
            session_id=str(ticket["session_id"]),
            runner_sha256=str(ticket["runner_sha256"]),
            contract_sha256=str(ticket["contract_sha256"]),
            config_sha256=str(ticket["config_sha256"]),
            report_sha256=report_hash,
            budget_limit_cny_micros=int(ticket["budget_limit_cny_micros"]),
            actual_cost_cny_micros=cost,
            logical_dispatches=logical,
            physical_dispatches=physical,
            execution_mode="real_provider",
            provider_role="generation",
            status=normalized_status,
            _provider_session_reservation_id=reservation.id,
        )
        _append_provider_terminal_receipt(
            db,
            reservation=reservation,
            status="COMPLETED",
            reason_code="sealed_pass" if normalized_status == "SEALED_PASS" else "sealed_fail",
            formal_acceptance_run_id=run.id,
            actual_cost_cny_micros=cost,
            logical_dispatches=logical,
            physical_dispatches=physical,
            report_sha256=report_hash,
            trace_sha256=normalized_trace,
        )
        if normalized_status == "SEALED_PASS" and after_seal_hook is not None:
            try:
                after_seal_hook(db, run)
            except Exception as exc:
                db.rollback()
                try:
                    fail_formal_provider_session(
                        db,
                        execution_ticket=execution_ticket,
                        ticket_secret=ticket_secret,
                        reason_code="promotion_failed",
                        actual_cost_cny_micros=cost,
                        logical_dispatches=logical,
                        physical_dispatches=physical,
                        trace_sha256=normalized_trace,
                    )
                except Exception:
                    # Preserve the original promotion failure without leaking
                    # its detail.  A failing safe-receipt write is still a
                    # hard failure and cannot produce a PASS projection.
                    pass
                raise FormalEvidenceError("formal provider promotion failed") from exc
        db.commit()
    except FormalEvidenceError:
        if db.in_transaction():
            db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise FormalEvidenceError("formal provider terminal record already exists") from exc
    except Exception:
        db.rollback()
        raise
    return run


def resolve_formal_provider_session_terminal(
    db: Session,
    *,
    reservation_id: str,
) -> dict[str, object]:
    """Read one consumed Provider session without exposing its capability.

    Runners use this after a transaction-level promotion error instead of
    replaying a ticket.  It returns only terminal counters/hashes and opaque
    identifiers; it never returns the HMAC ticket, a provider secret, prompt,
    or generated content.
    """

    normalized_reservation_id = _required_string(
        reservation_id, "reservation_id", max_length=128
    )
    row = db.execute(
        select(
            FormalSessionReservation,
            FormalSessionReservationTerminal,
            FormalAcceptanceRun,
        )
        .join(
            FormalSessionReservationTerminal,
            FormalSessionReservationTerminal.reservation_id
            == FormalSessionReservation.id,
        )
        .outerjoin(
            FormalAcceptanceRun,
            FormalAcceptanceRun.id
            == FormalSessionReservationTerminal.formal_acceptance_run_id,
        )
        .where(FormalSessionReservation.reservation_id == normalized_reservation_id)
    ).one_or_none()
    if row is None:
        raise FormalEvidenceError("formal provider session terminal receipt is unavailable")
    reservation, terminal, formal_run = row
    _require_current_candidate(reservation.candidate_sha)
    if (
        terminal.status == "COMPLETED"
        and (
            formal_run is None
            or formal_run.provider_session_reservation_id != reservation.id
            or not _provider_run_has_completed_reservation(db, formal_run)
        )
    ):
        raise FormalEvidenceError("formal provider terminal receipt is inconsistent")
    if terminal.status in {"FAILED", "EXPIRED"} and formal_run is not None:
        raise FormalEvidenceError("formal provider failed terminal receipt is inconsistent")
    return {
        "reservation_id": reservation.reservation_id,
        "run_id": reservation.run_id,
        "run_kind": reservation.run_kind,
        "candidate_sha": reservation.candidate_sha,
        "session_id": reservation.session_id,
        "terminal_status": terminal.status,
        "reason_code": terminal.reason_code,
        "formal_acceptance_run_id": terminal.formal_acceptance_run_id,
        "formal_run_status": formal_run.status if formal_run is not None else None,
        "report_sha256": terminal.report_sha256,
        "actual_cost_cny_micros": terminal.actual_cost_cny_micros,
        "logical_dispatches": terminal.logical_dispatches,
        "physical_dispatches": terminal.physical_dispatches,
        "trace_sha256": terminal.trace_sha256,
    }


def _positive_identifier(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise FormalEvidenceError(f"{field} must be a positive integer")
    return value


def _formal_binding_payload(
    *,
    reservation: FormalSessionReservation,
    bundle_id: str,
    persona: str,
    generation_task_id: int,
    learner_profile_id: int,
    course_id: int,
    course_knowledge_binding: object,
    initial_task_status: str,
    initial_provider_request_count: int,
    initial_model_repair_count: int,
) -> dict[str, object]:
    return {
        "reservation_id": reservation.reservation_id,
        "bundle_id": bundle_id,
        "candidate_sha": reservation.candidate_sha,
        "persona": persona,
        "generation_task_id": generation_task_id,
        "learner_profile_id": learner_profile_id,
        "course_id": course_id,
        "course_knowledge_binding_id": int(getattr(course_knowledge_binding, "id")),
        "initial_task_status": initial_task_status,
        "initial_provider_request_count": initial_provider_request_count,
        "initial_model_repair_count": initial_model_repair_count,
        "knowledge_base_id": str(getattr(course_knowledge_binding, "knowledge_base_id")),
        "knowledge_base_version": str(
            getattr(course_knowledge_binding, "knowledge_base_version")
        ),
        "index_version_id": int(getattr(course_knowledge_binding, "index_version_id")),
        "binding_version": int(getattr(course_knowledge_binding, "binding_version")),
    }


def _load_and_verify_formal_task_binding(
    db: Session,
    *,
    binding: FormalSessionTaskBinding,
    reservation: FormalSessionReservation,
    allow_sealed: bool,
    claimed_task_id: int | None = None,
) -> FormalSessionTaskBinding:
    """Re-derive every binding edge from server-side rows, never task JSON."""

    from app.models.course import Course
    from app.models.generation import GenerationTask
    from app.models.profile import LearnerProfile
    from app.models.storm import CourseKnowledgeBinding
    from app.services.course_knowledge_binding_service import (
        assert_course_knowledge_authority,
    )

    candidate = current_candidate_sha()
    if candidate is None or candidate != reservation.candidate_sha:
        raise FormalEvidenceError("formal session task binding candidate is not current")
    if reservation.run_kind != "provider_acceptance" or reservation.data_scope != "formal":
        raise FormalEvidenceError("formal task binding requires a provider acceptance reservation")
    terminal = db.scalar(
        select(FormalSessionReservationTerminal).where(
            FormalSessionReservationTerminal.reservation_id == reservation.id
        )
    )
    if terminal is not None and not allow_sealed:
        raise FormalEvidenceError("formal session reservation is already terminal")
    if binding.reservation_id != reservation.id or binding.candidate_sha != candidate:
        raise FormalEvidenceError("formal session task binding reservation/candidate mismatch")
    if binding.data_scope != "formal" or binding.persona not in _FORMAL_PERSONAS:
        raise FormalEvidenceError("formal session task binding scope/persona is invalid")
    task = db.get(GenerationTask, binding.generation_task_id)
    profile = db.get(LearnerProfile, binding.learner_profile_id)
    course = db.get(Course, binding.course_id)
    knowledge_binding = db.get(CourseKnowledgeBinding, binding.course_knowledge_binding_id)
    if task is None or profile is None or course is None or knowledge_binding is None:
        raise FormalEvidenceError("formal session task binding target no longer resolves")
    if (
        course.generation_task_id != task.id
        or task.result_course_id != course.id
        or task.user_id != profile.user_id
        or task.user_id != course.user_id
    ):
        raise FormalEvidenceError("formal session task/profile/course ownership mismatch")
    if (
        binding.initial_task_status != "created"
        or binding.initial_provider_request_count != 0
        or binding.initial_model_repair_count != 0
    ):
        raise FormalEvidenceError("formal session task binding initial state is invalid")
    if not allow_sealed:
        if claimed_task_id is None:
            expected_status = binding.initial_task_status
        else:
            if task.id != claimed_task_id:
                raise FormalEvidenceError("formal runtime guard/task binding mismatch")
            expected_status = "running"
        if (
            task.status != expected_status
            or task.provider_request_count != binding.initial_provider_request_count
            or task.model_repair_count != binding.initial_model_repair_count
        ):
            raise FormalEvidenceError(
                "formal session task is no longer at its zero-dispatch initial state"
            )
    if (
        knowledge_binding.course_id != course.id
        or knowledge_binding.data_scope != "formal"
        or knowledge_binding.status != "active"
    ):
        raise FormalEvidenceError("formal session course knowledge binding is not active")
    try:
        assert_course_knowledge_authority(
            db,
            knowledge_base_id=knowledge_binding.knowledge_base_id,
            knowledge_base_version=knowledge_binding.knowledge_base_version,
            index_version_id=knowledge_binding.index_version_id,
            data_scope="formal",
        )
    except Exception as exc:
        raise FormalEvidenceError("formal session course knowledge authority is invalid") from exc
    expected_payload = _formal_binding_payload(
        reservation=reservation,
        bundle_id=binding.bundle_id,
        persona=binding.persona,
        generation_task_id=task.id,
        learner_profile_id=profile.id,
        course_id=course.id,
        course_knowledge_binding=knowledge_binding,
        initial_task_status=binding.initial_task_status,
        initial_provider_request_count=binding.initial_provider_request_count,
        initial_model_repair_count=binding.initial_model_repair_count,
    )
    if binding.binding_sha256 != canonical_sha256(expected_payload):
        raise FormalEvidenceError("formal session task binding hash mismatch")
    return binding


_FORMAL_BINDING_TARGET_FIELDS = frozenset(
    {
        "persona",
        "generation_task_id",
    }
)


def _normalized_formal_binding_target(
    raw: Mapping[str, object],
) -> dict[str, object]:
    if not isinstance(raw, Mapping) or set(raw) != _FORMAL_BINDING_TARGET_FIELDS:
        raise FormalEvidenceError("formal session binding target shape is invalid")
    persona = _required_string(raw["persona"], "persona", max_length=64)
    if persona not in _FORMAL_PERSONAS:
        raise FormalEvidenceError("formal session persona is not in the frozen three-profile set")
    return {
        "persona": persona,
        "generation_task_id": _positive_identifier(
            raw["generation_task_id"], "generation_task_id"
        ),
    }


def _prepare_formal_session_task_binding(
    db: Session,
    *,
    reservation: FormalSessionReservation,
    bundle_id: str,
    target: Mapping[str, object],
) -> FormalSessionTaskBinding:
    """Derive one binding from database identities inside the bundle transaction."""

    normalized = _normalized_formal_binding_target(target)
    # The runner supplies only its frozen persona label and a GenerationTask
    # identity.  Profile, course shell, and active formal KB binding are all
    # re-derived by the server; no task JSON or coordinator plan field can
    # nominate them.
    from app.models.course import Course
    from app.models.generation import GenerationTask
    from app.models.profile import LearnerProfile
    from app.models.storm import CourseKnowledgeBinding

    task = db.get(GenerationTask, int(normalized["generation_task_id"]))
    if task is None or task.result_course_id is None:
        raise FormalEvidenceError("formal session task requires a server-created course shell")
    course = db.get(Course, task.result_course_id)
    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == task.user_id)
    )
    knowledge_binding = db.scalar(
        select(CourseKnowledgeBinding).where(
            CourseKnowledgeBinding.course_id == task.result_course_id,
            CourseKnowledgeBinding.data_scope == "formal",
            CourseKnowledgeBinding.status == "active",
        )
    )
    if course is None or profile is None or knowledge_binding is None:
        raise FormalEvidenceError(
            "formal session task does not resolve a profile/course/formal knowledge binding"
        )
    provisional = FormalSessionTaskBinding(
        reservation_id=reservation.id,
        bundle_id=bundle_id,
        persona=str(normalized["persona"]),
        generation_task_id=int(normalized["generation_task_id"]),
        learner_profile_id=profile.id,
        course_id=course.id,
        course_knowledge_binding_id=knowledge_binding.id,
        candidate_sha=reservation.candidate_sha,
        initial_task_status="created",
        initial_provider_request_count=0,
        initial_model_repair_count=0,
        data_scope="formal",
        binding_sha256="0" * 64,
    )
    # Check all ownership, formal-authority, scope, and initial zero-dispatch
    # conditions before accepting any row.  The placeholder hash is the only
    # intentionally unresolved field at this point.
    try:
        _load_and_verify_formal_task_binding(
            db,
            binding=provisional,
            reservation=reservation,
            allow_sealed=False,
        )
    except FormalEvidenceError as exc:
        if str(exc) != "formal session task binding hash mismatch":
            raise
    provisional.binding_sha256 = canonical_sha256(
        _formal_binding_payload(
            reservation=reservation,
            bundle_id=bundle_id,
            persona=provisional.persona,
            generation_task_id=provisional.generation_task_id,
            learner_profile_id=provisional.learner_profile_id,
            course_id=provisional.course_id,
            course_knowledge_binding=knowledge_binding,
            initial_task_status=provisional.initial_task_status,
            initial_provider_request_count=provisional.initial_provider_request_count,
            initial_model_repair_count=provisional.initial_model_repair_count,
        )
    )
    _load_and_verify_formal_task_binding(
        db,
        binding=provisional,
        reservation=reservation,
        allow_sealed=False,
    )
    return provisional


def _assert_preflight_authorization_targets_for_bundle(
    db: Session,
    *,
    reservation: FormalSessionReservation,
    targets: Sequence[Mapping[str, object]],
) -> FormalPreflightAuthorization:
    """Bind the just-before-dispatch bundle to its zero-call authorization."""

    if reservation.preflight_authorization_id is None:
        raise FormalEvidenceError("formal provider acceptance requires a preflight authorization")
    authorization = db.get(
        FormalPreflightAuthorization, reservation.preflight_authorization_id
    )
    if (
        authorization is None
        or authorization.status != "AUTHORIZED"
        or authorization.data_scope != "formal"
        or authorization.run_kind != "provider_acceptance"
        or _preflight_authorization_expired(authorization)
    ):
        raise FormalEvidenceError("formal preflight authorization is unavailable")
    expected = {
        "candidate_sha": reservation.candidate_sha,
        "candidate_branch": reservation.candidate_branch,
        "session_id": reservation.session_id,
        "run_id": reservation.run_id,
        "runner_sha256": reservation.runner_sha256,
        "contract_sha256": reservation.contract_sha256,
        "config_sha256": reservation.config_sha256,
        "budget_limit_cny_micros": reservation.budget_limit_cny_micros,
        "logical_dispatch_limit": reservation.logical_dispatch_limit,
        "physical_dispatch_limit": reservation.physical_dispatch_limit,
    }
    if any(getattr(authorization, field) != value for field, value in expected.items()):
        raise FormalEvidenceError("formal preflight authorization binding mismatch")
    derived = _derive_formal_preflight_target_facts(db, targets=targets)
    if not hmac.compare_digest(
        authorization.prepared_targets_sha256,
        derived["prepared_targets_sha256"],
    ):
        raise FormalEvidenceError("formal preflight target bundle has changed")
    return authorization


def bind_formal_session_task_bundle(
    db: Session,
    *,
    reservation_id: str,
    targets: Sequence[Mapping[str, object]],
) -> dict[str, FormalSessionTaskBinding]:
    """Atomically bind the frozen three-persona plan before Provider dispatch.

    A reservation can have exactly one valid bundle.  All three rows share an
    opaque server-generated ``bundle_id`` and are committed as one database
    transaction; partial writes are rolled back, and independently committed
    compatibility rows cannot satisfy :func:`assert_formal_session_persona_bundle`.
    """

    normalized_reservation_id = _required_string(
        reservation_id, "reservation_id", max_length=128
    )
    if isinstance(targets, (str, bytes)) or not isinstance(targets, Sequence):
        raise FormalEvidenceError("formal session binding targets must be a sequence")
    normalized_targets = [_normalized_formal_binding_target(item) for item in targets]
    personas = [str(item["persona"]) for item in normalized_targets]
    if len(normalized_targets) != len(_FORMAL_PERSONAS) or set(personas) != _FORMAL_PERSONAS:
        raise FormalEvidenceError("formal provider acceptance requires exactly three persona targets")
    bundle_id = "formal-provider-bundle-" + uuid4().hex
    try:
        _begin_formal_provider_reservation_transaction(
            db, lock_key=f"formal-bundle:{normalized_reservation_id}"
        )
        query = select(FormalSessionReservation).where(
            FormalSessionReservation.reservation_id == normalized_reservation_id
        )
        if db.get_bind().dialect.name == "postgresql":
            query = query.with_for_update()
        reservation = db.scalar(query)
        if reservation is None:
            raise FormalEvidenceError("formal session reservation does not exist")
        _require_current_candidate(reservation.candidate_sha)
        if reservation.run_kind != "provider_acceptance" or reservation.data_scope != "formal":
            raise FormalEvidenceError("only provider acceptance reservations may bind personas")
        if _reservation_expired(reservation):
            raise FormalEvidenceError("formal session reservation has expired")
        if db.scalar(
            select(FormalSessionReservationTerminal).where(
                FormalSessionReservationTerminal.reservation_id == reservation.id
            )
        ) is not None:
            raise FormalEvidenceError("formal session reservation is already terminal")
        existing = list(
            db.scalars(
                select(FormalSessionTaskBinding).where(
                    FormalSessionTaskBinding.reservation_id == reservation.id
                )
            )
        )
        if existing:
            raise FormalEvidenceError("formal session persona bundle already exists")
        _assert_preflight_authorization_targets_for_bundle(
            db,
            reservation=reservation,
            targets=normalized_targets,
        )
        rows = [
            _prepare_formal_session_task_binding(
                db,
                reservation=reservation,
                bundle_id=bundle_id,
                target=target,
            )
            for target in normalized_targets
        ]
        db.add_all(rows)
        db.flush()
        db.commit()
    except FormalEvidenceError:
        if db.in_transaction():
            db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise FormalEvidenceError("formal session persona bundle already exists") from exc
    except Exception:
        db.rollback()
        raise
    return {row.persona: row for row in rows}


def bind_formal_session_task(
    db: Session,
    *,
    reservation_id: str,
    persona: str,
    generation_task_id: int,
) -> FormalSessionTaskBinding:
    """Retired unsafe single-row writer.

    Keeping a compatibility writer that commits one persona would let a stale
    caller poison an otherwise valid reservation with an incomplete plan.  The
    formal ledger now accepts task bindings only through the one-transaction,
    exact three-persona batch API.  Parameters remain in the signature only so
    legacy callers fail closed with a specific remediation path.
    """

    del db, reservation_id, persona, generation_task_id
    raise FormalEvidenceError(
        "formal session bindings require the atomic three-persona bundle API"
    )


def _formal_persona_bundle_shape(
    db: Session,
    *,
    reservation: FormalSessionReservation,
) -> dict[str, FormalSessionTaskBinding]:
    """Read the immutable bundle shape without assuming tasks are still created."""

    rows = list(
        db.scalars(
            select(FormalSessionTaskBinding).where(
                FormalSessionTaskBinding.reservation_id == reservation.id
            )
        )
    )
    by_persona = {row.persona: row for row in rows}
    if set(by_persona) != _FORMAL_PERSONAS or len(rows) != len(_FORMAL_PERSONAS):
        raise FormalEvidenceError("formal provider acceptance requires exactly three persona bindings")
    if len({row.bundle_id for row in rows}) != 1:
        raise FormalEvidenceError(
            "formal provider acceptance bindings were not atomically sealed as one bundle"
        )
    return by_persona


def resolve_formal_session_task_binding(
    db: Session,
    *,
    reservation_id: str,
    persona: str,
) -> FormalSessionTaskBinding:
    """Resolve exactly one nonterminal binding that authorizes dispatch."""

    normalized_reservation_id = _required_string(
        reservation_id, "reservation_id", max_length=128
    )
    normalized_persona = _required_string(persona, "persona", max_length=64)
    reservation = db.scalar(
        select(FormalSessionReservation).where(
            FormalSessionReservation.reservation_id == normalized_reservation_id
        )
    )
    if reservation is None:
        raise FormalEvidenceError("formal session reservation does not exist")
    binding = db.scalar(
        select(FormalSessionTaskBinding).where(
            FormalSessionTaskBinding.reservation_id == reservation.id,
            FormalSessionTaskBinding.persona == normalized_persona,
        )
    )
    if binding is None:
        raise FormalEvidenceError("formal session persona binding does not exist")
    return _load_and_verify_formal_task_binding(
        db, binding=binding, reservation=reservation, allow_sealed=False
    )


def resolve_formal_session_task_binding_for_dispatch(
    db: Session,
    *,
    reservation_id: str,
    persona: str,
    runtime_guard: object,
) -> FormalSessionTaskBinding:
    """Authorize one pre-dispatch task only while its Stage-4 fence is live.

    A normal resolver accepts only a never-claimed ``created`` task.  This
    variant is deliberately narrower: it first performs the runtime service's
    conditional fencing update, then permits the same bound task in ``running``
    state only if its provider/model counters remain the immutable zero values.
    It does not accept a caller-supplied task id or an unguarded running task.
    """

    if runtime_guard is None:
        raise FormalEvidenceError("formal dispatch requires a current runtime guard")
    try:
        from app.services.generation_runtime import assert_runtime_guard

        guarded_task = assert_runtime_guard(db, guard=runtime_guard)
    except Exception as exc:
        raise FormalEvidenceError("formal dispatch runtime guard is invalid") from exc
    normalized_reservation_id = _required_string(
        reservation_id, "reservation_id", max_length=128
    )
    normalized_persona = _required_string(persona, "persona", max_length=64)
    reservation = db.scalar(
        select(FormalSessionReservation).where(
            FormalSessionReservation.reservation_id == normalized_reservation_id
        )
    )
    if reservation is None:
        raise FormalEvidenceError("formal session reservation does not exist")
    if _reservation_expired(reservation):
        raise FormalEvidenceError("formal session reservation has expired")
    _formal_persona_bundle_shape(db, reservation=reservation)
    binding = db.scalar(
        select(FormalSessionTaskBinding).where(
            FormalSessionTaskBinding.reservation_id == reservation.id,
            FormalSessionTaskBinding.persona == normalized_persona,
        )
    )
    if binding is None:
        raise FormalEvidenceError("formal session persona binding does not exist")
    return _load_and_verify_formal_task_binding(
        db,
        binding=binding,
        reservation=reservation,
        allow_sealed=False,
        claimed_task_id=int(guarded_task.id),
    )


def resolve_formal_session_task_binding_for_task(
    db: Session,
    *,
    reservation_id: str,
    generation_task_id: int,
) -> FormalSessionTaskBinding:
    """Resolve one nonterminal binding and require its task identity exactly."""

    binding = db.scalar(
        select(FormalSessionTaskBinding, FormalSessionReservation)
        .join(
            FormalSessionReservation,
            FormalSessionReservation.id == FormalSessionTaskBinding.reservation_id,
        )
        .where(
            FormalSessionReservation.reservation_id
            == _required_string(reservation_id, "reservation_id", max_length=128),
            FormalSessionTaskBinding.generation_task_id
            == _positive_identifier(generation_task_id, "generation_task_id"),
        )
    )
    if binding is None:
        raise FormalEvidenceError("formal session task binding does not exist")
    return resolve_formal_session_task_binding(
        db,
        reservation_id=reservation_id,
        persona=binding.persona,
    )


def assert_formal_session_persona_bundle(
    db: Session,
    *,
    reservation_id: str,
) -> dict[str, FormalSessionTaskBinding]:
    """Require exactly the frozen three persona bindings before dispatch."""

    normalized_reservation_id = _required_string(
        reservation_id, "reservation_id", max_length=128
    )
    reservation = db.scalar(
        select(FormalSessionReservation).where(
            FormalSessionReservation.reservation_id == normalized_reservation_id
        )
    )
    if reservation is None:
        raise FormalEvidenceError("formal session reservation does not exist")
    rows = list(
        db.scalars(
            select(FormalSessionTaskBinding).where(
                FormalSessionTaskBinding.reservation_id == reservation.id
            )
        )
    )
    by_persona = {row.persona: row for row in rows}
    if set(by_persona) != _FORMAL_PERSONAS or len(rows) != len(_FORMAL_PERSONAS):
        raise FormalEvidenceError("formal provider acceptance requires exactly three persona bindings")
    if len({row.bundle_id for row in rows}) != 1:
        raise FormalEvidenceError(
            "formal provider acceptance bindings were not atomically sealed as one bundle"
        )
    return {
        persona: _load_and_verify_formal_task_binding(
            db, binding=by_persona[persona], reservation=reservation, allow_sealed=False
        )
        for persona in sorted(_FORMAL_PERSONAS)
    }


def resolve_sealed_formal_session_task_binding(
    db: Session,
    *,
    formal_acceptance_run_id: int,
    persona: str,
    generation_task_id: int,
) -> FormalSessionTaskBinding:
    """Resolve one current sealed Provider binding for post-seal promotion."""

    run_id = _positive_identifier(formal_acceptance_run_id, "formal_acceptance_run_id")
    task_id = _positive_identifier(generation_task_id, "generation_task_id")
    normalized_persona = _required_string(persona, "persona", max_length=64)
    run = db.get(FormalAcceptanceRun, run_id)
    if (
        run is None
        or run.status != "SEALED_PASS"
        or run.run_kind != "provider_acceptance"
        or not _run_qualifies_for_kind(run, run_kind="provider_acceptance")
        or run.candidate_sha != current_candidate_sha()
        or run.provider_session_reservation_id is None
    ):
        raise FormalEvidenceError("sealed formal provider acceptance run is not current")
    reservation = db.get(FormalSessionReservation, run.provider_session_reservation_id)
    terminal = db.scalar(
        select(FormalSessionReservationTerminal).where(
            FormalSessionReservationTerminal.reservation_id == run.provider_session_reservation_id,
            FormalSessionReservationTerminal.formal_acceptance_run_id == run.id,
            FormalSessionReservationTerminal.status == "COMPLETED",
        )
    )
    if (
        reservation is None
        or terminal is None
        or not _reservation_has_matching_preflight_authorization(
            db, reservation, require_unexpired=False
        )
    ):
        raise FormalEvidenceError("sealed formal provider reservation receipt is missing")
    # Promotion inherits the same all-three-persona contract as dispatch.  A
    # lone forged/stale binding cannot become a post-seal content authority.
    bindings = _formal_persona_bundle_shape(db, reservation=reservation)
    binding = bindings.get(normalized_persona)
    if binding is None or binding.generation_task_id != task_id:
        raise FormalEvidenceError("sealed formal provider task binding is missing")
    return _load_and_verify_formal_task_binding(
        db, binding=binding, reservation=reservation, allow_sealed=True
    )


def record_formal_gate_artifact(
    db: Session,
    *,
    formal_acceptance_run_id: int,
    gate: str,
    course_id: int | None,
    block_id: str | None,
    block_revision_hash: str | None,
    artifact_hash: str,
    session_id: str,
    subject_type: str,
    subject_identity: Mapping[str, object],
    execution_mode: str,
    provider_role: str,
) -> FormalGateArtifact:
    """Seal one exact subject to an existing sealed-PASS run.

    There is intentionally no equivalent HTTP endpoint.  The caller must be
    the formal runner/importer after it has performed its own server-side
    validation; this function rechecks all binding invariants before writing.
    """

    if (
        isinstance(formal_acceptance_run_id, bool)
        or not isinstance(formal_acceptance_run_id, int)
        or formal_acceptance_run_id < 1
    ):
        raise FormalEvidenceError("formal_acceptance_run_id must be positive")
    run = db.get(FormalAcceptanceRun, formal_acceptance_run_id)
    if run is None or run.status != "SEALED_PASS" or run.data_scope != "formal":
        raise FormalEvidenceError("formal gate artifact requires a sealed PASS run")
    # A historical sealed row remains immutable evidence, but it cannot be
    # extended after a new image has been frozen.  This prevents a later
    # artifact from lending current status to an old candidate SHA.
    _require_current_candidate(run.candidate_sha)
    normalized_subject_type = _required_string(subject_type, "subject_type", max_length=64)
    if normalized_subject_type not in _SUBJECT_TYPES:
        raise FormalEvidenceError("unsupported formal gate subject_type")
    normalized_session = _required_string(session_id, "session_id", max_length=128)
    if normalized_session != run.session_id:
        raise FormalEvidenceError("artifact session_id does not match sealed run")
    expected_identity = _expected_subject_identity(
        subject_type=normalized_subject_type,
        course_id=course_id,
        block_id=block_id,
        block_revision_hash=block_revision_hash,
        subject_identity=subject_identity,
    )
    normalized_execution = _required_string(execution_mode, "execution_mode", max_length=32)
    normalized_role = _required_string(provider_role, "provider_role", max_length=32)
    if normalized_subject_type in {"typed_content_block", "learning_event_truth"}:
        if not _run_qualifies_for_kind(run, run_kind="provider_acceptance"):
            raise FormalEvidenceError("formal content/truth gates require sealed real-provider acceptance")
        if not _provider_run_has_completed_reservation(db, run):
            raise FormalEvidenceError(
                "formal content/truth gates require a completed provider reservation receipt"
            )
        if not _provider_acceptance_run_has_current_persona_bundle(db, run):
            raise FormalEvidenceError(
                "formal content/truth gates require a verified three-persona bundle"
            )
        if (normalized_execution, normalized_role) != ("real_provider", "generation"):
            raise FormalEvidenceError("formal content/truth gate cannot use fallback or non-provider execution")
    else:
        if not _run_qualifies_for_kind(run, run_kind="knowledge_release"):
            raise FormalEvidenceError("knowledge-release receipt requires a sealed knowledge_release run")
        if (normalized_execution, normalized_role) != ("human_authored", "none"):
            raise FormalEvidenceError("knowledge-release gate requires controlled release truth")
    row = FormalGateArtifact(
        formal_acceptance_run_id=run.id,
        gate=_required_string(gate, "gate", max_length=64),
        status="PASS",
        course_id=course_id,
        block_id=block_id,
        block_revision_hash=(
            _sha256(block_revision_hash, "block_revision_hash")
            if block_revision_hash is not None
            else None
        ),
        artifact_hash=_sha256(artifact_hash, "artifact_hash"),
        session_id=normalized_session,
        candidate_sha=run.candidate_sha,
        data_scope="formal",
        execution_mode=normalized_execution,
        provider_role=normalized_role,
        subject_type=normalized_subject_type,
        subject_identity_json=expected_identity,
        subject_identity_sha256=canonical_sha256(expected_identity),
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as exc:
        raise FormalEvidenceError("formal gate artifact already exists or reuses an artifact hash") from exc
    return row


def _artifact_matches_sealed_run(
    db: Session,
    artifact: FormalGateArtifact,
    run: FormalAcceptanceRun,
    *,
    candidate_sha: str,
    required_run_kind: str,
) -> bool:
    return bool(
        artifact.status == "PASS"
        and artifact.data_scope == "formal"
        and artifact.candidate_sha == candidate_sha
        and run.status == "SEALED_PASS"
        and run.data_scope == "formal"
        and run.candidate_sha == candidate_sha
        and run.session_id == artifact.session_id
        and _run_qualifies_for_kind(run, run_kind=required_run_kind)
        and (
            required_run_kind not in _PROVIDER_SESSION_RUN_KINDS
            or _provider_run_has_completed_reservation(db, run)
        )
    )


def resolve_sealed_formal_gate_artifact(
    db: Session,
    *,
    gate: str,
    course_id: int,
    block_id: str,
    block_revision_hash: str,
    artifact_id: int,
    artifact_hash: str,
    session_id: str,
) -> bool:
    """Resolve exactly one current-candidate typed-block formal gate proof."""

    try:
        candidate = current_candidate_sha()
        if candidate is None:
            return False
        if course_id < 1 or artifact_id < 1:
            return False
        block_hash = _sha256(block_revision_hash, "block_revision_hash")
        supplied_artifact_hash = _sha256(artifact_hash, "artifact_hash")
        normalized_session = _required_string(session_id, "session_id", max_length=128)
    except FormalEvidenceError:
        return False
    row = db.execute(
        select(FormalGateArtifact, FormalAcceptanceRun)
        .join(
            FormalAcceptanceRun,
            FormalAcceptanceRun.id == FormalGateArtifact.formal_acceptance_run_id,
        )
        .where(
            FormalGateArtifact.id == artifact_id,
            FormalGateArtifact.gate == gate,
            FormalGateArtifact.course_id == course_id,
            FormalGateArtifact.block_id == block_id,
            FormalGateArtifact.block_revision_hash == block_hash,
            FormalGateArtifact.artifact_hash == supplied_artifact_hash,
            FormalGateArtifact.session_id == normalized_session,
            FormalGateArtifact.subject_type == "typed_content_block",
        )
    ).one_or_none()
    if row is None:
        return False
    artifact, run = row
    expected_identity = {
        "course_id": course_id,
        "block_id": block_id,
        "block_revision_hash": block_hash,
    }
    return bool(
        _artifact_matches_sealed_run(
            db,
            artifact,
            run,
            candidate_sha=candidate,
            required_run_kind="provider_acceptance",
        )
        and artifact.execution_mode == "real_provider"
        and run.execution_mode == "real_provider"
        and artifact.subject_identity_sha256 == canonical_sha256(expected_identity)
        and artifact.subject_identity_json == expected_identity
    )


def verify_formal_knowledge_release_receipt(
    db: Session,
    *,
    receipt: Mapping[str, object],
    knowledge_base_id: str,
    knowledge_base_version: str,
    index_version_id: int | None,
    course_id: int | None = None,
) -> dict[str, object]:
    """Verify a server-recorded knowledge-release receipt without trusting caller claims."""

    if not isinstance(receipt, Mapping):
        raise FormalEvidenceError("knowledge-release receipt must be an object")
    candidate = current_candidate_sha()
    if candidate is None:
        raise FormalEvidenceError("EDUAGENT_BUILD_SHA is missing or invalid")
    artifact_id = receipt.get("artifact_id")
    if isinstance(artifact_id, bool) or not isinstance(artifact_id, int) or artifact_id < 1:
        raise FormalEvidenceError("receipt.artifact_id must be positive")
    expected_identity = _expected_subject_identity(
        subject_type="knowledge_release",
        course_id=course_id,
        block_id=None,
        block_revision_hash=None,
        subject_identity={
            "knowledge_base_id": knowledge_base_id,
            "knowledge_base_version": knowledge_base_version,
            "index_version_id": index_version_id,
            "course_id": course_id,
        },
    )
    row = db.execute(
        select(FormalGateArtifact, FormalAcceptanceRun)
        .join(
            FormalAcceptanceRun,
            FormalAcceptanceRun.id == FormalGateArtifact.formal_acceptance_run_id,
        )
        .where(
            FormalGateArtifact.id == artifact_id,
            FormalGateArtifact.gate == "knowledge_release",
            FormalGateArtifact.subject_type == "knowledge_release",
        )
    ).one_or_none()
    if row is None:
        raise FormalEvidenceError("knowledge-release receipt does not resolve to a formal artifact")
    artifact, run = row
    required = {
        "artifact_hash": artifact.artifact_hash,
        "session_id": artifact.session_id,
        "candidate_sha": candidate,
        "run_id": run.run_id,
        "subject_sha256": canonical_sha256(expected_identity),
    }
    for field, expected in required.items():
        if receipt.get(field) != expected:
            raise FormalEvidenceError(f"knowledge-release receipt {field} mismatch")
    if not _artifact_matches_sealed_run(
        db,
        artifact,
        run,
        candidate_sha=candidate,
        required_run_kind="knowledge_release",
    ):
        raise FormalEvidenceError("knowledge-release receipt is not bound to a current sealed PASS run")
    if (
        artifact.subject_identity_sha256 != canonical_sha256(expected_identity)
        or artifact.subject_identity_json != expected_identity
    ):
        raise FormalEvidenceError("knowledge-release subject identity mismatch")
    return {
        "verified": True,
        "artifact_id": artifact.id,
        "run_id": run.run_id,
        "candidate_sha": candidate,
        "session_id": artifact.session_id,
        "subject_sha256": artifact.subject_identity_sha256,
    }


def verify_formal_learning_truth_gate(
    db: Session,
    *,
    formal_gate_refs: Sequence[Mapping[str, object]],
    course_id: int,
    learning_event_truth_id: int,
) -> bool:
    """Return true only for a current sealed evidence binding of one truth row."""

    candidate = current_candidate_sha()
    if candidate is None or course_id < 1 or learning_event_truth_id < 1:
        return False
    expected_identity = {
        "course_id": course_id,
        "learning_event_truth_id": learning_event_truth_id,
    }
    expected_hash = canonical_sha256(expected_identity)
    for ref in formal_gate_refs:
        if not isinstance(ref, Mapping) or ref.get("status") != "PASS":
            continue
        artifact_id = ref.get("artifact_id")
        if isinstance(artifact_id, bool) or not isinstance(artifact_id, int) or artifact_id < 1:
            continue
        row = db.execute(
            select(FormalGateArtifact, FormalAcceptanceRun)
            .join(
                FormalAcceptanceRun,
                FormalAcceptanceRun.id == FormalGateArtifact.formal_acceptance_run_id,
            )
            .where(
                FormalGateArtifact.id == artifact_id,
                FormalGateArtifact.gate == ref.get("gate"),
                FormalGateArtifact.course_id == course_id,
                FormalGateArtifact.subject_type == "learning_event_truth",
                FormalGateArtifact.artifact_hash == ref.get("artifact_hash"),
                FormalGateArtifact.session_id == ref.get("session_id"),
            )
        ).one_or_none()
        if row is None:
            continue
        artifact, run = row
        if (
            _artifact_matches_sealed_run(
                db,
                artifact,
                run,
                candidate_sha=candidate,
                required_run_kind="provider_acceptance",
            )
            and artifact.execution_mode == "real_provider"
            and artifact.subject_identity_sha256 == expected_hash
            and artifact.subject_identity_json == expected_identity
        ):
            return True
    return False


def _load_ed25519_public_key(value: str) -> Ed25519PublicKey:
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
        return Ed25519PublicKey.from_public_bytes(raw)
    except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
        raise FormalEvidenceError("custodian_public_key must be a base64 Ed25519 public key") from exc


def load_formal_v2_receipt_signing_key(
    *,
    signing_key_file: str | None = None,
    public_key_b64: str | None = None,
) -> Ed25519PrivateKey:
    """Load the server-only v2 receipt seed and verify its public-key pin.

    The secret file uses one deliberately narrow representation:
    ``base64:<32-byte Ed25519 raw private seed>``.  It is intended for the
    Docker secret at ``FORMAL_V2_RECEIPT_SIGNING_KEY_FILE``.  The public pin
    is non-secret deployment configuration in
    ``FORMAL_V2_RECEIPT_PUBLIC_KEY``.  This helper never returns a key when
    either half is absent or mismatched, so a coordinator cannot accidentally
    issue a receipt that the independent custodian cannot verify.
    """

    path_value = signing_key_file or os.getenv("FORMAL_V2_RECEIPT_SIGNING_KEY_FILE", "")
    pinned_value = public_key_b64 or os.getenv("FORMAL_V2_RECEIPT_PUBLIC_KEY", "")
    if not isinstance(path_value, str) or not path_value.strip():
        raise FormalEvidenceError("FORMAL_V2_RECEIPT_SIGNING_KEY_FILE is required")
    if not isinstance(pinned_value, str) or not pinned_value.strip():
        raise FormalEvidenceError("FORMAL_V2_RECEIPT_PUBLIC_KEY is required")
    try:
        encoded_seed = Path(path_value.strip()).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise FormalEvidenceError("formal v2 receipt signing key file cannot be read") from exc
    if not encoded_seed.startswith("base64:"):
        raise FormalEvidenceError("formal v2 receipt signing key file must use base64:<raw-seed>")
    try:
        raw_seed = base64.b64decode(encoded_seed.removeprefix("base64:"), validate=True)
        private_key = Ed25519PrivateKey.from_private_bytes(raw_seed)
    except (ValueError, binascii.Error) as exc:
        raise FormalEvidenceError("formal v2 receipt signing key file is invalid") from exc
    try:
        pinned_key = _load_ed25519_public_key(pinned_value.strip())
        derived_raw = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        pinned_raw = pinned_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    except (ValueError, TypeError) as exc:
        raise FormalEvidenceError("formal v2 receipt public key is invalid") from exc
    if not hmac.compare_digest(derived_raw, pinned_raw):
        raise FormalEvidenceError("formal v2 receipt signing key does not match pinned public key")
    return private_key


def load_formal_v2_execution_ticket_secret(
    *,
    secret_file: str | None = None,
) -> str:
    """Load the server-only HMAC capability secret for v2 report import.

    This is deliberately independent from the Ed25519 receipt key: a
    custodian receives only the signed public receipt, while the preproduction
    service retains the HMAC capability verifier.  The loader accepts only a
    mounted file, never a plaintext environment value, so the importer cannot
    accidentally expose a credential through configuration diagnostics.
    """

    path_value = secret_file or os.getenv("FORMAL_V2_EXECUTION_TICKET_SECRET_FILE", "")
    if not isinstance(path_value, str) or not path_value.strip():
        raise FormalEvidenceError("FORMAL_V2_EXECUTION_TICKET_SECRET_FILE is required")
    try:
        value = Path(path_value.strip()).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise FormalEvidenceError("formal v2 execution ticket secret file cannot be read") from exc
    _ticket_secret_bytes(value)
    return value


def _validate_v2_identifier(dataset_id: str, dataset_version: str) -> None:
    marker = f"{dataset_id} {dataset_version}".lower()
    if "v1" in marker or "v2" not in marker:
        raise FormalEvidenceError("only a separately authored v2 holdout may be registered")


def register_evaluation_trust_anchor(
    db: Session,
    *,
    anchor_id: str,
    dataset_id: str,
    dataset_version: str,
    dataset_manifest_sha256: str,
    threshold_contract_sha256: str,
    case_count: int,
    custodian_key_id: str,
    custodian_public_key: str,
    allowed_runner_sha256: str,
    allowed_producer_version: str,
    dimension: str = "content",
) -> EvaluationTrustAnchor:
    """Register metadata for a v2 holdout without storing any private case."""

    normalized_dataset_id = _required_string(dataset_id, "dataset_id", max_length=64)
    normalized_dataset_version = _required_string(dataset_version, "dataset_version", max_length=64)
    _validate_v2_identifier(normalized_dataset_id, normalized_dataset_version)
    public_key = _required_string(custodian_public_key, "custodian_public_key", max_length=4096)
    _load_ed25519_public_key(public_key)
    manifest_sha = _sha256(dataset_manifest_sha256, "dataset_manifest_sha256")
    normalized_dimension = _required_string(dimension, "dimension", max_length=32)
    if normalized_dimension not in DIMENSIONS:
        raise FormalEvidenceError("evaluation trust anchor dimension is not frozen")
    existing_anchor = db.scalar(
        select(EvaluationTrustAnchor).where(
            EvaluationTrustAnchor.anchor_id == _required_string(anchor_id, "anchor_id", max_length=128)
        )
    )
    if existing_anchor is not None:
        raise FormalEvidenceError("evaluation trust anchor already exists")
    dataset = db.scalar(
        select(EvalDatasetVersion).where(
            EvalDatasetVersion.dataset_id == normalized_dataset_id,
            EvalDatasetVersion.dataset_version == normalized_dataset_version,
        )
    )
    if dataset is not None and (
        dataset.source_sha256 != manifest_sha or dataset.data_scope != "formal"
    ):
        raise FormalEvidenceError("dataset id/version already names incompatible non-formal evidence")
    if dataset is None:
        dataset = EvalDatasetVersion(
            dataset_id=normalized_dataset_id,
            dataset_version=normalized_dataset_version,
            contract_version=FORMAL_V2_DATASET_CONTRACT,
            personas=[],
            case_counts={"holdout": _nonnegative_int(case_count, "case_count")},
            source_sha256=manifest_sha,
            data_scope="formal",
            human_authored=True,
        )
        db.add(dataset)
        db.flush()
    row = EvaluationTrustAnchor(
        anchor_id=_required_string(anchor_id, "anchor_id", max_length=128),
        dataset_version_id=dataset.id,
        dataset_id=normalized_dataset_id,
        dataset_version=normalized_dataset_version,
        dimension=normalized_dimension,
        holdout_generation="v2",
        dataset_manifest_sha256=manifest_sha,
        threshold_contract_sha256=_sha256(
            threshold_contract_sha256, "threshold_contract_sha256"
        ),
        case_count=_nonnegative_int(case_count, "case_count"),
        custodian_key_id=_required_string(custodian_key_id, "custodian_key_id", max_length=128),
        custodian_public_key=public_key,
        allowed_runner_sha256=_sha256(allowed_runner_sha256, "allowed_runner_sha256"),
        allowed_producer_version=_required_string(
            allowed_producer_version, "allowed_producer_version", max_length=128
        ),
        data_scope="formal",
        status="ACTIVE",
    )
    if row.case_count < 1:
        raise FormalEvidenceError("case_count must be at least one")
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError as exc:
        raise FormalEvidenceError("evaluation trust anchor dataset is already registered") from exc
    return row


def _ticket_secret_bytes(ticket_secret: str | bytes) -> bytes:
    value = ticket_secret.encode("utf-8") if isinstance(ticket_secret, str) else ticket_secret
    if not isinstance(value, bytes) or len(value) < 32:
        raise FormalEvidenceError("formal execution ticket secret must be at least 32 bytes")
    return value


def _ticket_encode(payload: Mapping[str, object], ticket_secret: bytes) -> str:
    raw = canonical_json_bytes(payload)
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    signature = hmac.new(ticket_secret, encoded.encode("ascii"), hashlib.sha256).digest()
    return encoded + "." + base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")


def _ticket_decode(ticket: str, ticket_secret: bytes) -> dict[str, object]:
    parts = ticket.split(".")
    if len(parts) != 2 or not all(parts):
        raise FormalEvidenceError("formal v2 execution ticket is malformed")
    encoded, encoded_signature = parts
    try:
        supplied = base64.urlsafe_b64decode(encoded_signature + "=" * (-len(encoded_signature) % 4))
    except binascii.Error as exc:
        raise FormalEvidenceError("formal v2 execution ticket signature is malformed") from exc
    expected = hmac.new(ticket_secret, encoded.encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(supplied, expected):
        raise FormalEvidenceError("formal v2 execution ticket signature mismatch")
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise FormalEvidenceError("formal v2 execution ticket payload is malformed") from exc
    if not isinstance(parsed, dict):
        raise FormalEvidenceError("formal v2 execution ticket payload is malformed")
    return {str(key): value for key, value in parsed.items()}


def _public_key_b64(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes_raw()
    return base64.b64encode(raw).decode("ascii")


def _signed_reservation_receipt(
    *,
    payload: Mapping[str, object],
    signing_private_key: Ed25519PrivateKey,
) -> dict[str, object]:
    """Create the custodian-visible, public-key-verifiable reservation receipt."""

    signature = signing_private_key.sign(canonical_json_bytes(payload))
    return {
        "receipt": dict(payload),
        "signature_algorithm": "ed25519",
        "signature": base64.b64encode(signature).decode("ascii"),
        "public_key": _public_key_b64(signing_private_key),
    }


def verify_v2_reservation_receipt(
    receipt: Mapping[str, object], server_public_key_b64: str | None = None
) -> dict[str, object]:
    """Verify the public receipt before a custodian reads any private v2 case.

    The caller may supply the pinned deployment public key.  The embedded key
    is retained for transparent offline fixture verification only; a real
    custodian should pin the configured ``FORMAL_V2_RECEIPT_PUBLIC_KEY``.
    """

    if not isinstance(receipt, Mapping):
        raise FormalEvidenceError("formal v2 reservation receipt must be an object")
    if receipt.get("signature_algorithm") != "ed25519":
        raise FormalEvidenceError("formal v2 reservation receipt algorithm mismatch")
    payload = receipt.get("receipt")
    signature = receipt.get("signature")
    if not isinstance(payload, Mapping) or not isinstance(signature, str):
        raise FormalEvidenceError("formal v2 reservation receipt is malformed")
    required = {
        "contract_version",
        "reservation_id",
        "anchor_id",
        "dataset_id",
        "dataset_version",
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "case_count",
        "dimension",
        "producer_version",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "runner_sha256",
        "config_sha256",
        "budget_limit_cny_micros",
        "logical_dispatch_limit",
        "physical_dispatch_limit",
        "issued_at_epoch",
        "expires_at_epoch",
    }
    if not required.issubset(payload):
        raise FormalEvidenceError("formal v2 reservation receipt is incomplete")
    _candidate_sha(payload["candidate_sha"])
    for field in (
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "runner_sha256",
        "config_sha256",
    ):
        _sha256(payload[field], field)
    if _required_string(payload["dimension"], "receipt.dimension", max_length=32) not in DIMENSIONS:
        raise FormalEvidenceError("formal v2 reservation receipt dimension is invalid")
    if _nonnegative_int(payload["case_count"], "receipt.case_count") < 1:
        raise FormalEvidenceError("formal v2 reservation receipt case_count is invalid")
    logical_limit = _nonnegative_int(
        payload["logical_dispatch_limit"], "receipt.logical_dispatch_limit"
    )
    physical_limit = _nonnegative_int(
        payload["physical_dispatch_limit"], "receipt.physical_dispatch_limit"
    )
    if physical_limit > _V2_MAX_PHYSICAL_DISPATCHES or logical_limit > physical_limit:
        raise FormalEvidenceError("formal v2 reservation receipt dispatch limits are invalid")
    _required_string(payload["dataset_id"], "receipt.dataset_id", max_length=64)
    _required_string(payload["dataset_version"], "receipt.dataset_version", max_length=64)
    _required_string(payload["producer_version"], "receipt.producer_version", max_length=128)
    public_key_value = server_public_key_b64 or receipt.get("public_key")
    if not isinstance(public_key_value, str):
        raise FormalEvidenceError("formal v2 receipt public key is required")
    try:
        signature_bytes = base64.b64decode(signature.encode("ascii"), validate=True)
        _load_ed25519_public_key(public_key_value).verify(
            signature_bytes,
            canonical_json_bytes({str(key): value for key, value in payload.items()}),
        )
    except (InvalidSignature, ValueError, binascii.Error) as exc:
        raise FormalEvidenceError("formal v2 reservation receipt signature mismatch") from exc
    if int(payload["expires_at_epoch"]) < int(datetime.now(UTC).timestamp()):
        raise FormalEvidenceError("formal v2 reservation receipt has expired")
    return {
        "verified": True,
        "reservation_id": payload["reservation_id"],
        "anchor_id": payload["anchor_id"],
        "candidate_sha": payload["candidate_sha"],
        "dataset_id": payload["dataset_id"],
        "dataset_version": payload["dataset_version"],
        "dataset_manifest_sha256": payload["dataset_manifest_sha256"],
        "case_count": payload["case_count"],
        "dimension": payload["dimension"],
        "producer_version": payload["producer_version"],
        "logical_dispatch_limit": logical_limit,
        "physical_dispatch_limit": physical_limit,
        "expires_at_epoch": payload["expires_at_epoch"],
    }


def reserve_v2_holdout(
    db: Session,
    *,
    anchor_id: str,
    candidate_sha: str,
    candidate_branch: str,
    session_id: str,
    runner_sha256: str,
    config_sha256: str,
    budget_limit_cny_micros: int,
    ticket_secret: str | bytes,
    receipt_signing_private_key: Ed25519PrivateKey,
    logical_dispatch_limit: int = _V2_MAX_PHYSICAL_DISPATCHES,
    physical_dispatch_limit: int = _V2_MAX_PHYSICAL_DISPATCHES,
    ticket_ttl_seconds: int = _V2_TICKET_TTL_SECONDS,
) -> dict[str, object]:
    """Durably reserve v2 *before* a custodian may read private data.

    The unique holdout reservation index is the cross-process arbitration
    point.  The transaction commits before this function returns the one-time
    ticket, so a caller can never read v2 after a rolled-back reservation.
    """

    normalized_candidate = _candidate_sha(candidate_sha)
    _require_current_candidate(normalized_candidate)
    normalized_runner = _sha256(runner_sha256, "runner_sha256")
    normalized_config = _sha256(config_sha256, "config_sha256")
    normalized_budget = _nonnegative_int(budget_limit_cny_micros, "budget_limit_cny_micros")
    normalized_logical_limit = _nonnegative_int(
        logical_dispatch_limit, "logical_dispatch_limit"
    )
    normalized_physical_limit = _nonnegative_int(
        physical_dispatch_limit, "physical_dispatch_limit"
    )
    if (
        normalized_physical_limit > _V2_MAX_PHYSICAL_DISPATCHES
        or normalized_logical_limit > normalized_physical_limit
    ):
        raise FormalEvidenceError(
            "formal v2 dispatch limits must be ordered and physical_dispatch_limit <= 200"
        )
    normalized_ttl = _nonnegative_int(ticket_ttl_seconds, "ticket_ttl_seconds")
    if normalized_ttl < 1 or normalized_ttl > _V2_TICKET_TTL_SECONDS:
        raise FormalEvidenceError("ticket_ttl_seconds must be within the formal v2 maximum")
    secret = _ticket_secret_bytes(ticket_secret)
    if not isinstance(receipt_signing_private_key, Ed25519PrivateKey):
        raise FormalEvidenceError("formal v2 receipt signing key is required")
    anchor = db.scalar(
        select(EvaluationTrustAnchor).where(
            EvaluationTrustAnchor.anchor_id == _required_string(anchor_id, "anchor_id", max_length=128)
        )
    )
    if anchor is None or anchor.status != "ACTIVE" or anchor.data_scope != "formal":
        raise FormalEvidenceError("active v2 evaluation trust anchor is required")
    if anchor.holdout_generation != "v2":
        raise FormalEvidenceError("v1 and non-v2 holdouts are permanently rejected")
    if normalized_runner != anchor.allowed_runner_sha256:
        raise FormalEvidenceError("runner hash is not allowed by the v2 trust anchor")
    reservation_id = "formal-v2-reservation-" + uuid4().hex
    now = datetime.now(UTC)
    ticket_payload = {
        "contract_version": FORMAL_V2_REPORT_CONTRACT,
        "reservation_id": reservation_id,
        "anchor_id": anchor.anchor_id,
        "dataset_id": anchor.dataset_id,
        "dataset_version": anchor.dataset_version,
        "dataset_manifest_sha256": anchor.dataset_manifest_sha256,
        "threshold_contract_sha256": anchor.threshold_contract_sha256,
        "case_count": anchor.case_count,
        "dimension": anchor.dimension,
        "producer_version": anchor.allowed_producer_version,
        "candidate_sha": normalized_candidate,
        "candidate_branch": _required_string(candidate_branch, "candidate_branch", max_length=255),
        "session_id": _required_string(session_id, "session_id", max_length=128),
        "runner_sha256": normalized_runner,
        "config_sha256": normalized_config,
        "budget_limit_cny_micros": normalized_budget,
        "logical_dispatch_limit": normalized_logical_limit,
        "physical_dispatch_limit": normalized_physical_limit,
        "issued_at_epoch": int(now.timestamp()),
        "expires_at_epoch": int(now.timestamp()) + normalized_ttl,
    }
    reservation = EvalSplitReservation(
        dataset_version_id=anchor.dataset_version_id,
        split="holdout",
        run_id=reservation_id,
        candidate_sha=normalized_candidate,
        budget_limit_cny_micros=normalized_budget,
        logical_dispatch_limit=normalized_logical_limit,
        physical_dispatch_limit=normalized_physical_limit,
        status="RESERVED",
        reason="formal_v2_holdout_reserved",
        reserved_at=now,
        completed_at=None,
    )
    try:
        with db.begin_nested():
            db.add(reservation)
            db.flush()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise FormalEvidenceError("v2 holdout is already reserved or already consumed") from exc
    # Commit *before* returning the ticket.  This durable single-winner record
    # is the authorization boundary preceding the private-data read.
    db.commit()
    signed_receipt = _signed_reservation_receipt(
        payload=ticket_payload,
        signing_private_key=receipt_signing_private_key,
    )
    return {
        "reservation_id": reservation_id,
        "execution_ticket": _ticket_encode(ticket_payload, secret),
        "receipt_sha256": canonical_sha256(ticket_payload),
        "receipt": signed_receipt,
        "dataset_manifest_sha256": anchor.dataset_manifest_sha256,
        "dataset_id": anchor.dataset_id,
        "dataset_version": anchor.dataset_version,
        "case_count": anchor.case_count,
        "dimension": anchor.dimension,
        "producer_version": anchor.allowed_producer_version,
        "expires_at_epoch": ticket_payload["expires_at_epoch"],
    }


def _canonical_v2_report(report: Mapping[str, object]) -> tuple[dict[str, object], str, str]:
    raw = {str(key): value for key, value in report.items()}
    unknown = sorted(set(raw) - _FORMAL_V2_REPORT_FIELDS)
    missing = sorted(_FORMAL_V2_REPORT_FIELDS - set(raw))
    if unknown or missing:
        # A signed payload is still unsafe if it carries case prompts, answers,
        # raw outputs, or any other non-contract field into the canonical DB
        # ledger.  Reject before hashing/persisting rather than redact later.
        details: list[str] = []
        if unknown:
            details.append(f"unknown/private fields: {', '.join(unknown)}")
        if missing:
            details.append(f"missing required fields: {', '.join(missing)}")
        raise FormalEvidenceError(
            "formal v2 report schema mismatch: " + "; ".join(details)
        )
    signature = raw.pop("signature", None)
    if not isinstance(signature, str) or not signature:
        raise FormalEvidenceError("formal v2 report signature is required")
    supplied_digest = _sha256(raw.pop("report_sha256"), "report_sha256")
    digest = canonical_sha256(raw)
    if supplied_digest != digest:
        raise FormalEvidenceError("formal v2 report_sha256 mismatch")
    canonical = dict(raw)
    canonical["report_sha256"] = digest
    return canonical, digest, signature


def build_formal_v2_report_signature(
    report: Mapping[str, object], private_key: Ed25519PrivateKey
) -> str:
    """Test/runner helper: sign the canonical report without exposing a key to DB code."""

    canonical, _digest, _signature = _canonical_v2_report(
        {**dict(report), "signature": "placeholder"}
    )
    return base64.b64encode(private_key.sign(canonical_json_bytes(canonical))).decode("ascii")


def _validate_v2_report(
    report: Mapping[str, object],
    *,
    ticket: Mapping[str, object],
    anchor: EvaluationTrustAnchor,
) -> tuple[dict[str, object], str, str, str]:
    if not isinstance(report, Mapping):
        raise FormalEvidenceError("formal v2 terminal report must be an object")
    canonical, report_sha, signature = _canonical_v2_report(report)
    if canonical.get("contract_version") != FORMAL_V2_REPORT_CONTRACT:
        raise FormalEvidenceError("formal v2 report contract mismatch")
    expected_values = {
        "reservation_id": ticket["reservation_id"],
        "candidate_sha": ticket["candidate_sha"],
        "candidate_branch": ticket["candidate_branch"],
        "session_id": ticket["session_id"],
        "dataset_manifest_sha256": anchor.dataset_manifest_sha256,
        "threshold_contract_sha256": anchor.threshold_contract_sha256,
        "runner_sha256": ticket["runner_sha256"],
        "config_sha256": ticket["config_sha256"],
        "dataset_id": anchor.dataset_id,
        "dataset_version": anchor.dataset_version,
        "producer_version": anchor.allowed_producer_version,
    }
    for field, expected in expected_values.items():
        if canonical.get(field) != expected:
            raise FormalEvidenceError(f"formal v2 report {field} mismatch")
    _candidate_sha(canonical.get("candidate_sha"))
    for field in (
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "runner_sha256",
        "config_sha256",
        "input_sha256",
    ):
        _sha256(canonical.get(field), field)
    run_id = _required_string(canonical.get("run_id"), "run_id", max_length=64)
    trace_id = _required_string(canonical.get("trace_id"), "trace_id", max_length=128)
    if not _SAFE_TRACE_RE.fullmatch(trace_id):
        raise FormalEvidenceError("trace_id must be a safe opaque identifier")
    dimension = _required_string(canonical.get("dimension"), "dimension", max_length=32)
    if dimension not in DIMENSIONS or dimension != anchor.dimension:
        raise FormalEvidenceError("formal v2 report dimension is not frozen")
    outcomes = canonical.get("outcomes")
    if not isinstance(outcomes, Mapping) or set(outcomes) != set(OUTCOME_BUCKETS):
        raise FormalEvidenceError("formal v2 report requires exactly six outcome buckets")
    normalized_outcomes = {
        bucket: _nonnegative_int(outcomes.get(bucket), f"outcomes.{bucket}")
        for bucket in OUTCOME_BUCKETS
    }
    denominator = _nonnegative_int(canonical.get("denominator"), "denominator")
    case_total = _nonnegative_int(canonical.get("case_total"), "case_total")
    if denominator != anchor.case_count or case_total != anchor.case_count:
        raise FormalEvidenceError("formal v2 denominator must equal the frozen manifest case count")
    if sum(normalized_outcomes.values()) != denominator:
        raise FormalEvidenceError("formal v2 six outcomes must equal the full denominator")
    results = canonical.get("gate_results")
    if not isinstance(results, list) or not results:
        raise FormalEvidenceError("formal v2 report requires gate_results")
    required_results: list[bool] = []
    for result in results:
        if not isinstance(result, Mapping):
            raise FormalEvidenceError("formal v2 gate result must be an object")
        if set(result) != {"name", "required", "passed"}:
            raise FormalEvidenceError("formal v2 gate result contains unknown/private fields")
        _required_string(result.get("name"), "gate_results.name", max_length=128)
        if not isinstance(result.get("required"), bool) or not isinstance(result.get("passed"), bool):
            raise FormalEvidenceError("formal v2 gate result required/passed must be booleans")
        if result["required"]:
            required_results.append(bool(result["passed"]))
    if not required_results:
        raise FormalEvidenceError("formal v2 report has no required gate")
    actual_cost = _nonnegative_int(canonical.get("actual_cost_cny_micros"), "actual_cost_cny_micros")
    logical = _nonnegative_int(canonical.get("logical_dispatches"), "logical_dispatches")
    physical = _nonnegative_int(canonical.get("physical_dispatches"), "physical_dispatches")
    if physical < logical:
        raise FormalEvidenceError("formal v2 physical dispatches cannot be lower than logical dispatches")
    reserved_budget = _nonnegative_int(
        ticket.get("budget_limit_cny_micros"), "ticket.budget_limit_cny_micros"
    )
    reserved_logical_limit = _nonnegative_int(
        ticket.get("logical_dispatch_limit"), "ticket.logical_dispatch_limit"
    )
    reserved_physical_limit = _nonnegative_int(
        ticket.get("physical_dispatch_limit"), "ticket.physical_dispatch_limit"
    )
    if (
        reserved_physical_limit > _V2_MAX_PHYSICAL_DISPATCHES
        or reserved_logical_limit > reserved_physical_limit
    ):
        raise FormalEvidenceError("formal v2 execution ticket dispatch limits are invalid")
    if logical > reserved_logical_limit:
        raise FormalEvidenceError("formal v2 logical dispatches exceed reserved limit")
    if physical > reserved_physical_limit:
        raise FormalEvidenceError("formal v2 physical dispatches exceed reserved limit")
    if actual_cost > reserved_budget:
        raise FormalEvidenceError("formal v2 report exceeds its reserved budget")
    try:
        signature_bytes = base64.b64decode(signature.encode("ascii"), validate=True)
        _load_ed25519_public_key(anchor.custodian_public_key).verify(
            signature_bytes, canonical_json_bytes(canonical)
        )
    except (InvalidSignature, ValueError, binascii.Error) as exc:
        raise FormalEvidenceError("formal v2 custodian signature verification failed") from exc
    derived_status = (
        "SEALED_PASS"
        if all(required_results)
        and normalized_outcomes["passed"] == denominator
        and all(normalized_outcomes[name] == 0 for name in OUTCOME_BUCKETS if name != "passed")
        else "SEALED_FAIL"
    )
    canonical["outcomes"] = normalized_outcomes
    canonical["report_sha256"] = report_sha
    canonical["signature"] = signature
    return canonical, derived_status, run_id, trace_id


def _mark_reservation_failed(db: Session, reservation: EvalSplitReservation) -> None:
    reservation.status = "FAILED"
    reservation.reason = "formal_v2_terminal_report_rejected"
    reservation.completed_at = datetime.now(UTC)
    db.commit()


def import_signed_v2_terminal_report(
    db: Session,
    *,
    report: Mapping[str, object],
    execution_ticket: str,
    ticket_secret: str | bytes,
) -> dict[str, object]:
    """Verify and atomically consume one signed v2 terminal report.

    The imported report contains only hashes, totals, and signed gate results;
    no private case, answer, negative truth, or custodian private key crosses
    this boundary.
    """

    ticket = _ticket_decode(execution_ticket, _ticket_secret_bytes(ticket_secret))
    required_ticket = {
        "contract_version",
        "reservation_id",
        "anchor_id",
        "dataset_id",
        "dataset_version",
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "case_count",
        "dimension",
        "producer_version",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "runner_sha256",
        "config_sha256",
        "budget_limit_cny_micros",
        "logical_dispatch_limit",
        "physical_dispatch_limit",
        "issued_at_epoch",
        "expires_at_epoch",
    }
    if set(ticket) != required_ticket or ticket.get("contract_version") != FORMAL_V2_REPORT_CONTRACT:
        raise FormalEvidenceError("formal v2 execution ticket schema is invalid")
    if int(ticket["expires_at_epoch"]) < int(datetime.now(UTC).timestamp()):
        raise FormalEvidenceError("formal v2 execution ticket has expired")
    candidate = _candidate_sha(ticket["candidate_sha"])
    _require_current_candidate(candidate)
    reservation_id = _required_string(ticket["reservation_id"], "reservation_id", max_length=64)
    reservation = db.scalar(
        select(EvalSplitReservation).where(EvalSplitReservation.run_id == reservation_id)
    )
    anchor = db.scalar(
        select(EvaluationTrustAnchor).where(
            EvaluationTrustAnchor.anchor_id == ticket["anchor_id"]
        )
    )
    if reservation is None or anchor is None:
        raise FormalEvidenceError("formal v2 reservation/anchor no longer resolves")
    if reservation.status != "RESERVED" or reservation.split != "holdout":
        raise FormalEvidenceError("formal v2 reservation is already consumed")
    if (
        reservation.dataset_version_id != anchor.dataset_version_id
        or reservation.candidate_sha != candidate
        or reservation.budget_limit_cny_micros != int(ticket["budget_limit_cny_micros"])
        or reservation.logical_dispatch_limit != int(ticket["logical_dispatch_limit"])
        or reservation.physical_dispatch_limit != int(ticket["physical_dispatch_limit"])
        or anchor.status != "ACTIVE"
        or anchor.holdout_generation != "v2"
    ):
        raise FormalEvidenceError("formal v2 reservation binding mismatch")
    try:
        canonical, sealed_status, report_run_id, trace_id = _validate_v2_report(
            report, ticket=ticket, anchor=anchor
        )
    except FormalEvidenceError:
        # The holder had a valid reservation/ticket and therefore may already
        # have read private data.  Consume it as failed rather than allowing a
        # force reproduction or a second signed import attempt.
        _mark_reservation_failed(db, reservation)
        raise
    outcomes = canonical["outcomes"]
    assert isinstance(outcomes, dict)  # narrowed by _validate_v2_report
    now = datetime.now(UTC)
    try:
        with db.begin_nested():
            eval_run = EvalRun(
                run_id=report_run_id,
                dataset_version_id=anchor.dataset_version_id,
                split="holdout",
                dimension=str(canonical["dimension"]),
                execution_mode="real_provider",
                provider_role="generation",
                participant_authenticity="fixed_sample",
                data_scope="formal",
                case_total=int(canonical["case_total"]),
                case_passed=int(outcomes["passed"]),
                case_failed=int(outcomes["failed"]),
                case_timeout=int(outcomes["timeout"]),
                case_fallback=int(outcomes["fallback"]),
                case_aborted=int(outcomes["aborted"]),
                case_skipped=int(outcomes["skipped"]),
                denominator=int(canonical["denominator"]),
                metrics_json={"gate_results": canonical["gate_results"]},
                report_path=None,
                trace_id=trace_id,
                status="completed" if sealed_status == "SEALED_PASS" else "gate_failed",
            )
            db.add(eval_run)
            db.flush()
            receipt_sha = canonical_sha256(ticket)
            db.add(
                EvalRunEvidence(
                    eval_run_id=eval_run.id,
                    evidence_kind="formal_v2_holdout",
                    evidence_version=FORMAL_V2_REPORT_CONTRACT,
                    canonical_report_json=canonical,
                    report_sha256=str(canonical["report_sha256"]),
                    provenance_json={
                        "anchor_id": anchor.anchor_id,
                        "custodian_key_id": anchor.custodian_key_id,
                        "producer_version": anchor.allowed_producer_version,
                    },
                    observation_receipt_sha256=receipt_sha,
                    candidate_sha=candidate,
                    dataset_sha256=anchor.dataset_manifest_sha256,
                    freeze_sha256=anchor.threshold_contract_sha256,
                    config_sha256=str(canonical["config_sha256"]),
                    input_sha256=str(canonical["input_sha256"]),
                    trace_id=trace_id,
                    reservation_run_id=reservation.run_id,
                )
            )
            formal_run = record_formal_acceptance_run(
                db,
                run_id="formal-v2:" + report_run_id,
                run_kind="v2_holdout",
                candidate_sha=candidate,
                candidate_branch=str(ticket["candidate_branch"]),
                session_id=str(ticket["session_id"]),
                runner_sha256=str(ticket["runner_sha256"]),
                contract_sha256=anchor.threshold_contract_sha256,
                config_sha256=str(ticket["config_sha256"]),
                report_sha256=str(canonical["report_sha256"]),
                budget_limit_cny_micros=int(ticket["budget_limit_cny_micros"]),
                actual_cost_cny_micros=int(canonical["actual_cost_cny_micros"]),
                logical_dispatches=int(canonical["logical_dispatches"]),
                physical_dispatches=int(canonical["physical_dispatches"]),
                execution_mode="real_provider",
                provider_role="generation",
                status=sealed_status,
            )
            reservation.status = "COMPLETED" if sealed_status == "SEALED_PASS" else "FAILED"
            reservation.reason = "formal_v2_holdout_pass" if sealed_status == "SEALED_PASS" else "formal_v2_holdout_gate_failed"
            reservation.completed_at = now
            db.flush()
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise FormalEvidenceError("formal v2 report/run/evidence already exists") from exc
    return {
        "formal_acceptance_run_id": formal_run.id,
        "eval_run_id": eval_run.id,
        "reservation_id": reservation_id,
        "reservation_status": reservation.status,
        "status": sealed_status,
        "outcomes_total": sum(int(value) for value in outcomes.values()),
        "report_sha256": canonical["report_sha256"],
    }


def _status_from_runs(
    db: Session, *, candidate_sha: str, run_kind: str
) -> tuple[str, FormalAcceptanceRun | None]:
    rows = db.scalars(
        select(FormalAcceptanceRun)
        .where(
            FormalAcceptanceRun.candidate_sha == candidate_sha,
            FormalAcceptanceRun.run_kind == run_kind,
            FormalAcceptanceRun.data_scope == "formal",
        )
        .order_by(desc(FormalAcceptanceRun.sealed_at), desc(FormalAcceptanceRun.id))
    ).all()
    qualified = [
        row
        for row in rows
        if _run_qualifies_for_kind(row, run_kind=run_kind)
        and (
            run_kind not in _PROVIDER_SESSION_RUN_KINDS
            or _provider_run_has_completed_reservation(db, row)
        )
        and (
            run_kind != "provider_acceptance"
            or _provider_acceptance_run_has_current_persona_bundle(db, row)
        )
    ]
    passed = next((row for row in qualified if row.status == "SEALED_PASS"), None)
    if passed is not None:
        return "PASS", passed
    failed = next((row for row in qualified if row.status == "SEALED_FAIL"), None)
    return ("FAIL", failed) if failed is not None else ("NOT_VERIFIED", None)


def _provider_acceptance_run_has_current_persona_bundle(
    db: Session,
    run: FormalAcceptanceRun,
) -> bool:
    """Require the live, server-derived three-persona contract for PASS.

    A terminal receipt proves a reserved Provider session was consumed, but it
    does not by itself prove that all three required server-derived learner
    targets were present.  Current status therefore rechecks the immutable
    bundle and every live course/KB authority before exposing Provider PASS.
    """

    if (
        run.run_kind != "provider_acceptance"
        or run.provider_session_reservation_id is None
        or not _provider_run_has_completed_reservation(db, run)
    ):
        return False
    reservation = db.get(FormalSessionReservation, run.provider_session_reservation_id)
    if reservation is None or not _reservation_has_matching_preflight_authorization(
        db, reservation, require_unexpired=False
    ):
        return False
    try:
        bindings = _formal_persona_bundle_shape(db, reservation=reservation)
        for binding in bindings.values():
            _load_and_verify_formal_task_binding(
                db,
                binding=binding,
                reservation=reservation,
                allow_sealed=True,
            )
    except Exception:
        return False
    return True


def _current_formal_knowledge_gate(
    db: Session,
    *,
    candidate_sha: str,
) -> dict[str, object] | None:
    """Recheck the live formal release and three exact active course bindings.

    A historical ``knowledge_release`` artifact is deliberately insufficient:
    the current active release pointer, index lineage, and one active formal
    CourseKnowledgeBinding for each frozen persona must all still resolve.
    The three bindings are tied to the same sealed Provider-acceptance bundle
    so stale rows from unrelated sessions cannot be assembled into a PASS.
    """

    rows = db.execute(
        select(
            FormalSessionTaskBinding,
            FormalSessionReservation,
            FormalAcceptanceRun,
        )
        .join(
            FormalSessionReservation,
            FormalSessionReservation.id == FormalSessionTaskBinding.reservation_id,
        )
        .join(
            FormalSessionReservationTerminal,
            FormalSessionReservationTerminal.reservation_id
            == FormalSessionReservation.id,
        )
        .join(
            FormalAcceptanceRun,
            FormalAcceptanceRun.id
            == FormalSessionReservationTerminal.formal_acceptance_run_id,
        )
        .where(
            FormalSessionTaskBinding.candidate_sha == candidate_sha,
            FormalSessionReservation.candidate_sha == candidate_sha,
            FormalSessionReservation.run_kind == "provider_acceptance",
            FormalSessionReservationTerminal.status == "COMPLETED",
            FormalAcceptanceRun.status == "SEALED_PASS",
            FormalAcceptanceRun.run_kind == "provider_acceptance",
        )
    ).all()
    grouped: dict[tuple[int, str], list[tuple[FormalSessionTaskBinding, FormalSessionReservation, FormalAcceptanceRun]]] = {}
    for binding, reservation, run in rows:
        grouped.setdefault((reservation.id, binding.bundle_id), []).append(
            (binding, reservation, run)
        )
    for group_rows in grouped.values():
        bindings = [item[0] for item in group_rows]
        reservation = group_rows[0][1]
        run = group_rows[0][2]
        by_persona = {binding.persona: binding for binding in bindings}
        if (
            len(bindings) != len(_FORMAL_PERSONAS)
            or set(by_persona) != _FORMAL_PERSONAS
            or len({binding.course_id for binding in bindings}) != len(_FORMAL_PERSONAS)
            or not _provider_run_has_completed_reservation(db, run)
        ):
            continue
        try:
            # This verifier re-derives every task/profile/course edge and,
            # crucially, calls assert_course_knowledge_authority for the live
            # formal release/index pointer instead of trusting old IDs.
            for binding in by_persona.values():
                _load_and_verify_formal_task_binding(
                    db,
                    binding=binding,
                    reservation=reservation,
                    allow_sealed=True,
                )
            from app.models.storm import CourseKnowledgeBinding
            from app.services.course_knowledge_binding_service import (
                assert_course_knowledge_authority,
            )

            first_binding = by_persona[sorted(_FORMAL_PERSONAS)[0]]
            course_binding = db.get(
                CourseKnowledgeBinding, first_binding.course_knowledge_binding_id
            )
            if course_binding is None:
                continue
            authority = assert_course_knowledge_authority(
                db,
                knowledge_base_id=course_binding.knowledge_base_id,
                knowledge_base_version=course_binding.knowledge_base_version,
                index_version_id=course_binding.index_version_id,
                data_scope="formal",
            )
            receipt = verify_formal_knowledge_release_receipt(
                db,
                receipt=authority.release.formal_gate_refs or {},
                knowledge_base_id=course_binding.knowledge_base_id,
                knowledge_base_version=course_binding.knowledge_base_version,
                index_version_id=course_binding.index_version_id,
            )
        except Exception:
            continue
        return {
            "status": "PASS",
            "run_id": run.run_id,
            "session_id": run.session_id,
            "report_sha256": run.report_sha256,
            "artifact_id": receipt.get("artifact_id"),
            "release_run_id": receipt.get("run_id"),
            "course_ids": sorted(binding.course_id for binding in bindings),
            "personas": sorted(by_persona),
        }
    return None


def get_current_formal_gate_projection(db: Session) -> dict[str, object]:
    """Return the candidate-bound, DB-backed current formal status projection."""

    candidate = current_candidate_sha()
    gate_names = ("provider", "v2_holdout", "tts", "deployment", "formal_knowledge_base")
    if candidate is None:
        return {
            "schema_version": "eduagent.formal-gates.current.v1",
            "candidate_sha": None,
            "gates": {
                name: {"status": "NOT_VERIFIED", "reason": "build_sha_unavailable"}
                for name in gate_names
            },
            "overall_delivery_gate": "NOT_VERIFIED",
        }
    mappings = {
        "provider": "provider_acceptance",
        "v2_holdout": "v2_holdout",
        "tts": "local_tts",
        "deployment": "deployment",
    }
    gates: dict[str, dict[str, object]] = {}
    for name, run_kind in mappings.items():
        status, run = _status_from_runs(db, candidate_sha=candidate, run_kind=run_kind)
        gates[name] = {
            "status": status,
            "run_id": run.run_id if run is not None else None,
            "session_id": run.session_id if run is not None else None,
            "report_sha256": run.report_sha256 if run is not None else None,
        }
    kb_gate = _current_formal_knowledge_gate(db, candidate_sha=candidate)
    if kb_gate is None:
        gates["formal_knowledge_base"] = {
            "status": "NOT_VERIFIED",
            "reason": "active_formal_release_or_three_course_bindings_unverified",
            "run_id": None,
            "session_id": None,
            "report_sha256": None,
        }
    else:
        gates["formal_knowledge_base"] = kb_gate
    statuses = {str(item["status"]) for item in gates.values()}
    overall = "PASS" if statuses == {"PASS"} else ("FAIL" if "FAIL" in statuses else "NOT_VERIFIED")
    return {
        "schema_version": "eduagent.formal-gates.current.v1",
        "candidate_sha": candidate,
        "gates": gates,
        "overall_delivery_gate": overall,
    }
