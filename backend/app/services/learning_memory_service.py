"""Deterministic, privacy-minimised Stage 8 evidence learning memory.

This module is deliberately independent from Provider clients.  It derives
small semantic facts from already-audited learning evidence, gates them with
two explicit consents, and exposes a replayable active view.  It never copies
answers, question text, tutor messages, prompts, or chat bodies into memory.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import UserCourse
from app.models.learning_memory import (
    LEARNING_MEMORY_CONTRACT_VERSION,
    MEMORY_CONSENT_CONTRACT_VERSION,
    MEMORY_CONSENT_DECISIONS,
    MEMORY_CONSENT_PURPOSES,
    MEMORY_FACT_LAYERS,
    MEMORY_PROJECTION_CONTRACT_VERSION,
    MEMORY_PROVENANCE_TYPES,
    MEMORY_TOMBSTONE_REASONS,
    MemoryConsentEvent,
    MemoryFact,
    MemoryFactConflict,
    MemoryFactEvidence,
    MemoryFactTombstone,
    MemoryProjectionRun,
)
from app.models.mastery import LearningEventTruth
from app.models.task7 import LearningEvent
from app.schemas.learning_memory import (
    MEMORY_ALGORITHM_VERSION,
    MEMORY_READ_CONTRACT_VERSION,
    validate_memory_semantic_code,
)


_ALL_SCOPES = {"formal", "demo", "test"}
_PUBLIC_SCOPES = {"formal", "demo"}
_SCENE_PURPOSE = "scene_learning_memory"
_CROSS_SCENE_PURPOSE = "cross_scene_personalization"
_L2_RETENTION = timedelta(days=180)
_L3_RETENTION = timedelta(days=90)
_USER_CONFIRMED_RETENTION = timedelta(days=365)
_PRIORITY = {
    "user_confirmed": 4,
    "observed": 3,
    "rule_derived": 2,
    "llm_inferred": 1,
}


def record_memory_consent(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    purpose: str,
    decision: str,
    stable_event_key: str,
    occurred_at: datetime | None = None,
) -> dict[str, Any]:
    """Append one explicit consent decision and deterministically rebuild.

    A withdrawal appends tombstones for the facts it makes ineligible; it does
    not mutate or delete the original learning evidence.  Repeating the same
    stable event key is idempotent.
    """

    _require_scope(data_scope)
    _require_purpose(purpose)
    if decision not in MEMORY_CONSENT_DECISIONS:
        raise AppException(code=400, message="invalid memory consent decision")
    _require_stable_key(stable_event_key)
    when = _aware_datetime(occurred_at)
    existing = db.scalar(
        select(MemoryConsentEvent).where(
            MemoryConsentEvent.user_id == user_id,
            MemoryConsentEvent.data_scope == data_scope,
            MemoryConsentEvent.purpose == purpose,
            MemoryConsentEvent.stable_event_key == stable_event_key,
        )
    )
    if existing is None:
        existing = MemoryConsentEvent(
            user_id=user_id,
            data_scope=data_scope,
            purpose=purpose,
            decision=decision,
            stable_event_key=stable_event_key,
            occurred_at=when,
        )
        db.add(existing)
        db.flush()
        if decision == "withdrawn":
            _tombstone_for_consent_withdrawal(
                db,
                user_id=user_id,
                data_scope=data_scope,
                purpose=purpose,
                stable_event_key=stable_event_key,
                occurred_at=when,
            )
    elif existing.decision != decision:
        raise AppException(code=409, message="memory consent idempotency key conflict")

    # A newly granted cross-scene consent can make existing L2 evidence
    # eligible for an L3 projection.  Conversely, withdrawal must immediately
    # remove the derived view.  Keep both paths replayable through the same
    # recomposition routine.
    rebuild = rebuild_cross_scene_memory(
        db,
        user_id=user_id,
        data_scope=data_scope,
        as_of=when,
    )
    active = _current_consents(
        db, user_id=user_id, data_scope=data_scope, as_of=when
    ).get(purpose)
    return {
        "contract_version": MEMORY_CONSENT_CONTRACT_VERSION,
        "purpose": purpose,
        "decision": existing.decision,
        "data_scope": data_scope,
        "occurred_at": existing.occurred_at,
        "active": active is not None and active.decision == "granted",
        "rebuild": rebuild,
    }


def materialize_memory_fact_from_truth(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
    learning_event_truth_id: int,
    fact_key: str,
    value_code: str,
    provenance_type: str = "observed",
    stable_fact_key: str | None = None,
    occurred_at: datetime | None = None,
) -> dict[str, Any] | None:
    """Create an L2 fact from audited L1 evidence, subject to scene consent.

    ``None`` means the explicit scene consent is absent.  This is intentional:
    no derived learning memory is created before consent is granted.
    """

    _require_scope(data_scope)
    _require_course_owned(db, user_id=user_id, course_id=course_id)
    _require_provenance(data_scope=data_scope, provenance_type=provenance_type)
    safe_fact_key = _safe_code(fact_key, field_name="fact_key", max_length=128)
    safe_value = _safe_code(value_code, field_name="value_code", max_length=160)
    truth = db.scalar(
        select(LearningEventTruth).where(
            LearningEventTruth.id == learning_event_truth_id,
            LearningEventTruth.user_id == user_id,
            LearningEventTruth.course_id == course_id,
            LearningEventTruth.data_scope == data_scope,
        )
    )
    if truth is None:
        raise AppException(code=404, message="learning evidence not found")
    learning_event = db.get(LearningEvent, truth.learning_event_id)
    if learning_event is None or learning_event.user_id != user_id:
        raise AppException(code=409, message="learning evidence linkage is invalid")
    if learning_event.course_id != course_id:
        raise AppException(code=409, message="learning evidence scope mismatch")

    when = _aware_datetime(occurred_at or truth.occurred_at)
    consent = _require_active_consent_or_none(
        db,
        user_id=user_id,
        data_scope=data_scope,
        purpose=_SCENE_PURPOSE,
        as_of=when,
    )
    if consent is None:
        return None

    safe_input = {
        "consent_event_key": consent.stable_event_key,
        "course_id": course_id,
        "data_scope": data_scope,
        "fact_key": safe_fact_key,
        "provenance_type": provenance_type,
        "truth_event_kind": truth.event_kind,
        "truth_key": truth.stable_event_key,
        "truth_qualification": truth.qualification_status,
        "truth_result": truth.is_correct,
        "value_code": safe_value,
    }
    input_sha256 = _canonical_hash(safe_input)
    key = stable_fact_key or _stable_key("l2", safe_input)
    _require_stable_key(key)
    existing = db.scalar(
        select(MemoryFact).where(
            MemoryFact.user_id == user_id,
            MemoryFact.stable_fact_key == key,
        )
    )
    if existing is not None:
        return _fact_action_payload(existing, action="materialized")

    fact = MemoryFact(
        stable_fact_key=key,
        user_id=user_id,
        course_id=course_id,
        data_scope=data_scope,
        layer="L2",
        scene_kind=_safe_scene_kind(truth.event_kind),
        fact_key=safe_fact_key,
        value_code=safe_value,
        provenance_type=provenance_type,
        consent_event_id=consent.id,
        input_sha256=input_sha256,
        observed_at=when,
        expires_at=when + _retention_for(layer="L2", provenance_type=provenance_type),
    )
    db.add(fact)
    db.flush()
    # Two L1 edges make the provenance chain explicit without copying either
    # event payload into Stage 8 memory.
    db.add_all(
        (
            MemoryFactEvidence(
                memory_fact_id=fact.id,
                source_kind="learning_event",
                evidence_role="l1_event",
                learning_event_id=learning_event.id,
            ),
            MemoryFactEvidence(
                memory_fact_id=fact.id,
                source_kind="learning_event_truth",
                evidence_role="l1_truth",
                learning_event_truth_id=truth.id,
            ),
        )
    )
    db.flush()
    _record_conflicts_for_fact(db, fact=fact, as_of=when)
    # Every new L2 input gets one deterministic opportunity to compose an L3
    # fact.  If cross-scene consent is absent, this safely records only the
    # current projection and creates no L3 fact.
    rebuild_cross_scene_memory(
        db,
        user_id=user_id,
        data_scope=data_scope,
        as_of=when,
    )
    return _fact_action_payload(fact, action="materialized")


def rebuild_cross_scene_memory(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Materialise L3 only from two independent, active, non-conflicted L2s."""

    _require_scope(data_scope)
    when = _aware_datetime(as_of)
    scene_consent = _require_active_consent_or_none(
        db,
        user_id=user_id,
        data_scope=data_scope,
        purpose=_SCENE_PURPOSE,
        as_of=when,
    )
    cross_consent = _require_active_consent_or_none(
        db,
        user_id=user_id,
        data_scope=data_scope,
        purpose=_CROSS_SCENE_PURPOSE,
        as_of=when,
    )
    if scene_consent is None or cross_consent is None:
        return rebuild_memory_projection(
            db, user_id=user_id, data_scope=data_scope, as_of=when
        )

    active_l2, _expired, _invalidated, conflicts = _active_facts(
        db,
        user_id=user_id,
        data_scope=data_scope,
        as_of=when,
        layer="L2",
    )
    grouped: dict[tuple[str, str], list[MemoryFact]] = defaultdict(list)
    for fact in _effective_visible_facts(active_l2, conflicts):
        grouped[(fact.fact_key, fact.value_code)].append(fact)

    materialized = 0
    for (fact_key, value_code), inputs in grouped.items():
        independent_scenes = {
            (input_fact.course_id, input_fact.scene_kind) for input_fact in inputs
        }
        if len(independent_scenes) < 2:
            continue
        source_ids = sorted(input_fact.id for input_fact in inputs)
        safe_input = {
            "consent_event_key": cross_consent.stable_event_key,
            "data_scope": data_scope,
            "fact_key": fact_key,
            "input_fact_ids": source_ids,
            "value_code": value_code,
        }
        stable_fact_key = _stable_key("l3", safe_input)
        existing = db.scalar(
            select(MemoryFact).where(
                MemoryFact.user_id == user_id,
                MemoryFact.stable_fact_key == stable_fact_key,
            )
        )
        if existing is not None:
            continue
        fact = MemoryFact(
            stable_fact_key=stable_fact_key,
            user_id=user_id,
            course_id=None,
            data_scope=data_scope,
            layer="L3",
            scene_kind="cross_scene",
            fact_key=fact_key,
            value_code=value_code,
            provenance_type="rule_derived",
            consent_event_id=cross_consent.id,
            input_sha256=_canonical_hash(safe_input),
            observed_at=when,
            expires_at=when + _L3_RETENTION,
        )
        db.add(fact)
        db.flush()
        for input_fact in inputs:
            db.add(
                MemoryFactEvidence(
                    memory_fact_id=fact.id,
                    source_kind="memory_fact",
                    evidence_role="l2_source",
                    parent_memory_fact_id=input_fact.id,
                )
            )
        db.flush()
        _record_conflicts_for_fact(db, fact=fact, as_of=when)
        materialized += 1

    rebuild = rebuild_memory_projection(
        db, user_id=user_id, data_scope=data_scope, as_of=when
    )
    rebuild["l3_materialized"] = materialized
    return rebuild


def correct_memory_fact(
    db: Session,
    *,
    user_id: int,
    fact_id: int,
    value_code: str,
    stable_event_key: str,
    occurred_at: datetime | None = None,
    allow_test_scope: bool = False,
) -> dict[str, Any]:
    """Append a user-confirmed correction and tombstone the superseded fact."""

    _require_stable_key(stable_event_key)
    safe_value = _safe_code(value_code, field_name="value_code", max_length=160)
    target = _require_actionable_fact_owned(
        db,
        user_id=user_id,
        fact_id=fact_id,
        allow_test_scope=allow_test_scope,
    )
    when = _aware_datetime(occurred_at)
    purpose = _SCENE_PURPOSE if target.layer == "L2" else _CROSS_SCENE_PURPOSE
    consent = _require_active_consent(
        db,
        user_id=user_id,
        data_scope=target.data_scope,
        purpose=purpose,
        as_of=when,
    )
    # L3 corrections retain the original direct L2 provenance edges.  The
    # user-confirmed value is allowed to differ from the rule-derived value,
    # but it never becomes a self-sufficient cross-scene assertion.
    l3_source_fact_ids = (
        _l3_direct_l2_source_ids(db, fact=target)
        if target.layer == "L3"
        else []
    )
    # The correction request identity deliberately excludes ``value_code``.
    # Reusing an idempotency-derived key with a different payload must be a
    # conflict, not a second user-confirmed replacement for the same fact.
    key = _stable_key(
        "user-confirmed",
        {
            "fact_id": target.id,
            "stable_event_key": stable_event_key,
        },
    )
    replacement = db.scalar(
        select(MemoryFact).where(
            MemoryFact.user_id == user_id,
            MemoryFact.stable_fact_key == key,
        )
    )
    if replacement is not None and replacement.value_code != safe_value:
        raise AppException(
            code=409,
            message="memory correction idempotency key conflict",
        )
    if replacement is None:
        safe_input = {
            "consent_event_key": consent.stable_event_key,
            "fact_key": target.fact_key,
            "layer": target.layer,
            "l3_source_fact_ids": l3_source_fact_ids,
            "request_event_key": stable_event_key,
            "supersedes_fact_id": target.id,
            "value_code": safe_value,
        }
        replacement = MemoryFact(
            stable_fact_key=key,
            user_id=user_id,
            course_id=target.course_id,
            data_scope=target.data_scope,
            layer=target.layer,
            scene_kind=target.scene_kind,
            fact_key=target.fact_key,
            value_code=safe_value,
            provenance_type="user_confirmed",
            consent_event_id=consent.id,
            input_sha256=_canonical_hash(safe_input),
            observed_at=when,
            expires_at=when + _USER_CONFIRMED_RETENTION,
            supersedes_fact_id=target.id,
        )
        db.add(replacement)
        db.flush()
        if target.layer == "L3":
            db.add_all(
                MemoryFactEvidence(
                    memory_fact_id=replacement.id,
                    source_kind="memory_fact",
                    evidence_role="l2_source",
                    parent_memory_fact_id=source_fact_id,
                )
                for source_fact_id in l3_source_fact_ids
            )
        db.add(
            MemoryFactEvidence(
                memory_fact_id=replacement.id,
                source_kind="memory_fact",
                evidence_role="supersedes",
                parent_memory_fact_id=target.id,
            )
        )
        _append_tombstone(
            db,
            user_id=user_id,
            data_scope=target.data_scope,
            target_fact_id=target.id,
            reason_code="superseded_by_user",
            stable_event_key=f"{stable_event_key}:superseded:{target.id}",
            occurred_at=when,
        )
        db.flush()
        _record_conflicts_for_fact(db, fact=replacement, as_of=when)
    # A user-confirmed L2 replacement can form a different cross-scene fact.
    # Do not merely hide an obsolete L3 projection: recompute candidates from
    # the active, non-conflicted L2 set at the same authoritative timestamp.
    rebuild = rebuild_cross_scene_memory(
        db,
        user_id=user_id,
        data_scope=target.data_scope,
        as_of=when,
    )
    return {
        "contract_version": "memory.action.v1",
        "action": "correct",
        "fact_id": replacement.id,
        "original_learning_records_deleted": False,
        "rebuild": rebuild,
    }


def withdraw_memory_fact(
    db: Session,
    *,
    user_id: int,
    fact_id: int,
    stable_event_key: str,
    occurred_at: datetime | None = None,
    allow_test_scope: bool = False,
) -> dict[str, Any]:
    """Hide one derived fact without deleting the L1 learning record."""

    _require_stable_key(stable_event_key)
    target = _require_actionable_fact_owned(
        db,
        user_id=user_id,
        fact_id=fact_id,
        allow_test_scope=allow_test_scope,
    )
    when = _aware_datetime(occurred_at)
    _append_tombstone(
        db,
        user_id=user_id,
        data_scope=target.data_scope,
        target_fact_id=target.id,
        reason_code="withdrawn_by_user",
        stable_event_key=stable_event_key,
        occurred_at=when,
    )
    # Withdrawal can resolve a same-priority conflict among the remaining L2
    # facts, so recomposition is required even though the withdrawn fact itself
    # cannot contribute to a new L3 fact.
    rebuild = rebuild_cross_scene_memory(
        db,
        user_id=user_id,
        data_scope=target.data_scope,
        as_of=when,
    )
    return {
        "contract_version": "memory.action.v1",
        "action": "withdraw",
        "fact_id": target.id,
        "original_learning_records_deleted": False,
        "rebuild": rebuild,
    }


def forget_all_learning_memory(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    stable_event_key: str,
    occurred_at: datetime | None = None,
) -> dict[str, Any]:
    """Clear only derived L2/L3 memory and withdraw both consents."""

    _require_scope(data_scope)
    _require_stable_key(stable_event_key)
    when = _aware_datetime(occurred_at)
    consent_markers: dict[str, MemoryConsentEvent] = {}
    for purpose in MEMORY_CONSENT_PURPOSES:
        consent_key = f"{stable_event_key}:consent:{purpose}"
        existing = db.scalar(
            select(MemoryConsentEvent).where(
                MemoryConsentEvent.user_id == user_id,
                MemoryConsentEvent.data_scope == data_scope,
                MemoryConsentEvent.purpose == purpose,
                MemoryConsentEvent.stable_event_key == consent_key,
            )
        )
        if existing is not None:
            consent_markers[purpose] = existing

    # The two withdrawal consent events are the durable completion markers for
    # one forget request.  A replay must not sweep facts created after a user
    # later re-grants consent; project exactly at the original request time.
    if len(consent_markers) == len(MEMORY_CONSENT_PURPOSES):
        first_when = min(
            _aware_datetime(marker.occurred_at)
            for marker in consent_markers.values()
        )
        rebuild = rebuild_memory_projection(
            db,
            user_id=user_id,
            data_scope=data_scope,
            as_of=first_when,
        )
        return {
            "contract_version": "memory.action.v1",
            "action": "forget_all",
            "fact_id": None,
            "original_learning_records_deleted": False,
            "rebuild": rebuild,
        }

    for purpose in MEMORY_CONSENT_PURPOSES:
        consent_key = f"{stable_event_key}:consent:{purpose}"
        existing = consent_markers.get(purpose)
        if existing is None:
            db.add(
                MemoryConsentEvent(
                    user_id=user_id,
                    data_scope=data_scope,
                    purpose=purpose,
                    decision="withdrawn",
                    stable_event_key=consent_key,
                    occurred_at=when,
                )
            )
    db.flush()
    all_facts = db.scalars(
        select(MemoryFact).where(
            MemoryFact.user_id == user_id,
            MemoryFact.data_scope == data_scope,
        )
    ).all()
    for fact in all_facts:
        _append_tombstone(
            db,
            user_id=user_id,
            data_scope=data_scope,
            target_fact_id=fact.id,
            reason_code="forget_all",
            stable_event_key=f"{stable_event_key}:fact:{fact.id}",
            occurred_at=when,
        )
    rebuild = rebuild_memory_projection(
        db, user_id=user_id, data_scope=data_scope, as_of=when
    )
    return {
        "contract_version": "memory.action.v1",
        "action": "forget_all",
        "fact_id": None,
        "original_learning_records_deleted": False,
        "rebuild": rebuild,
    }


def invalidate_memory_for_source_truth(
    db: Session,
    *,
    user_id: int,
    learning_event_truth_id: int,
    reason_code: str,
    stable_event_key: str,
    occurred_at: datetime | None = None,
) -> dict[str, Any]:
    """Append source-invalidated tombstones for a deleted/anonymised L1 fact."""

    if reason_code not in {"source_deleted", "source_anonymized", "source_invalidated"}:
        raise AppException(code=400, message="invalid source invalidation reason")
    _require_stable_key(stable_event_key)
    truth = db.scalar(
        select(LearningEventTruth).where(
            LearningEventTruth.id == learning_event_truth_id,
            LearningEventTruth.user_id == user_id,
        )
    )
    if truth is None:
        raise AppException(code=404, message="learning evidence not found")
    when = _aware_datetime(occurred_at)
    direct_fact_ids = db.scalars(
        select(MemoryFactEvidence.memory_fact_id).where(
            MemoryFactEvidence.learning_event_truth_id == truth.id
        )
    ).all()
    fact_ids = _fact_descendants(db, seed_fact_ids=direct_fact_ids)
    for fact_id in fact_ids:
        _append_tombstone(
            db,
            user_id=user_id,
            data_scope=truth.data_scope,
            target_fact_id=fact_id,
            source_learning_event_truth_id=truth.id,
            reason_code=reason_code,
            stable_event_key=f"{stable_event_key}:fact:{fact_id}",
            occurred_at=when,
        )
    # Source invalidation may make a previously conflicted L2 input eligible;
    # rebuild from surviving evidence instead of retaining a stale L3 view.
    rebuild = rebuild_cross_scene_memory(
        db, user_id=user_id, data_scope=truth.data_scope, as_of=when
    )
    return {
        "invalidated_fact_count": len(fact_ids),
        "rebuild": rebuild,
    }


def get_memory_read(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    course_id: int | None = None,
    layer: str | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Return the active, privacy-safe L2/L3 projection at an explicit time."""

    _require_scope(data_scope)
    if layer is not None and layer not in MEMORY_FACT_LAYERS:
        raise AppException(code=400, message="invalid memory layer")
    if course_id is not None:
        _require_course_owned(db, user_id=user_id, course_id=course_id)
    when = _aware_datetime(as_of)
    active, expired_count, invalidated_count, conflicts = _active_facts(
        db,
        user_id=user_id,
        data_scope=data_scope,
        as_of=when,
        course_id=course_id,
        layer=layer,
    )
    visible = _effective_visible_facts(active, conflicts)
    states = _current_consents(db, user_id=user_id, data_scope=data_scope, as_of=when)
    response_conflicts = [
        {
            "id": conflict.id,
            "layer": conflict.layer,
            "fact_key": conflict.fact_key,
            "priority": conflict.priority,
            "left_fact_id": conflict.left_fact_id,
            "right_fact_id": conflict.right_fact_id,
            "detected_at": _aware_datetime(conflict.detected_at),
        }
        for conflict in conflicts
    ]
    return {
        "contract_version": MEMORY_READ_CONTRACT_VERSION,
        "model_contract_version": LEARNING_MEMORY_CONTRACT_VERSION,
        "projection_contract_version": MEMORY_PROJECTION_CONTRACT_VERSION,
        "data_scope": data_scope,
        "as_of": when,
        "algorithm_version": MEMORY_ALGORITHM_VERSION,
        "consents": [
            {
                "purpose": purpose,
                "decision": states[purpose].decision if purpose in states else "withdrawn",
                "occurred_at": (
                    _aware_datetime(states[purpose].occurred_at)
                    if purpose in states
                    else None
                ),
                "active": purpose in states and states[purpose].decision == "granted",
            }
            for purpose in MEMORY_CONSENT_PURPOSES
        ],
        "facts": [_serialize_fact(db, fact) for fact in visible],
        "conflicts": response_conflicts,
        "expired_fact_count": expired_count,
        "invalidated_fact_count": invalidated_count,
    }


def rebuild_memory_projection(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    course_id: int | None = None,
    as_of: datetime | None = None,
) -> dict[str, int | str]:
    """Record one immutable projection run for the current derived view."""

    _require_scope(data_scope)
    if course_id is not None:
        _require_course_owned(db, user_id=user_id, course_id=course_id)
    when = _aware_datetime(as_of)
    read = get_memory_read(
        db,
        user_id=user_id,
        data_scope=data_scope,
        course_id=course_id,
        as_of=when,
    )
    safe_input = {
        "as_of": when.isoformat(),
        "consents": [
            {"purpose": item["purpose"], "decision": item["decision"]}
            for item in read["consents"]
        ],
        "course_id": course_id,
        "data_scope": data_scope,
        "fact_ids": [item["id"] for item in read["facts"]],
        "conflict_ids": [item["id"] for item in read["conflicts"]],
        "invalidated_fact_count": read["invalidated_fact_count"],
    }
    input_sha256 = _canonical_hash(safe_input)
    run_key = _stable_key(
        "memory-projection",
        {"course_id": course_id, "input_sha256": input_sha256, "user_id": user_id},
    )
    run = db.scalar(select(MemoryProjectionRun).where(MemoryProjectionRun.run_key == run_key))
    if run is None:
        summary = {
            "active_fact_count": len(read["facts"]),
            "conflict_count": len(read["conflicts"]),
            "expired_fact_count": read["expired_fact_count"],
            "invalidated_fact_count": read["invalidated_fact_count"],
        }
        run = MemoryProjectionRun(
            run_key=run_key,
            user_id=user_id,
            data_scope=data_scope,
            course_id=course_id,
            algorithm_version=MEMORY_ALGORITHM_VERSION,
            input_sha256=input_sha256,
            as_of=when,
            status="completed",
            output_summary=summary,
            completed_at=when,
        )
        db.add(run)
        db.flush()
    return {
        "run_id": run.id,
        "status": run.status,
        "active_fact_count": int(run.output_summary.get("active_fact_count", 0)),
        "conflict_count": int(run.output_summary.get("conflict_count", 0)),
    }


def _active_facts(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    as_of: datetime,
    course_id: int | None = None,
    layer: str | None = None,
) -> tuple[list[MemoryFact], int, int, list[MemoryFactConflict]]:
    facts_query = select(MemoryFact).where(
        MemoryFact.user_id == user_id,
        MemoryFact.data_scope == data_scope,
        MemoryFact.observed_at <= as_of,
    )
    if course_id is not None:
        facts_query = facts_query.where(
            (MemoryFact.course_id == course_id) | (MemoryFact.course_id.is_(None))
        )
    if layer is not None:
        facts_query = facts_query.where(MemoryFact.layer == layer)
    facts = db.scalars(facts_query.order_by(MemoryFact.observed_at, MemoryFact.id)).all()
    states = _current_consents(db, user_id=user_id, data_scope=data_scope, as_of=as_of)
    tombstoned = {
        tombstone.target_fact_id
        for tombstone in db.scalars(
            select(MemoryFactTombstone).where(
                MemoryFactTombstone.user_id == user_id,
                MemoryFactTombstone.data_scope == data_scope,
                MemoryFactTombstone.occurred_at <= as_of,
                MemoryFactTombstone.target_fact_id.is_not(None),
            )
        ).all()
        if tombstone.target_fact_id is not None
    }
    superseded = set(
        db.scalars(
            select(MemoryFact.supersedes_fact_id).where(
                MemoryFact.user_id == user_id,
                MemoryFact.data_scope == data_scope,
                MemoryFact.supersedes_fact_id.is_not(None),
                MemoryFact.observed_at <= as_of,
            )
        ).all()
    )
    active: list[MemoryFact] = []
    expired_count = 0
    invalidated_count = 0
    for fact in facts:
        if _aware_datetime(fact.expires_at) <= as_of:
            expired_count += 1
            continue
        if fact.id in tombstoned or fact.id in superseded:
            invalidated_count += 1
            continue
        required = (_SCENE_PURPOSE,) if fact.layer == "L2" else (_SCENE_PURPOSE, _CROSS_SCENE_PURPOSE)
        if any(states.get(purpose) is None or states[purpose].decision != "granted" for purpose in required):
            invalidated_count += 1
            continue
        active.append(fact)

    # L3 is never self-sufficient.  Its parent L2 facts must still be active,
    # non-conflicted and independently observed at the requested ``as_of``.
    # This is a derived validity rule, not a mutation: expiry, withdrawal and
    # supersession simply remove an L3 fact from the active projection.
    if layer != "L2":
        active_l2, _l2_expired, _l2_invalidated, l2_conflicts = _active_facts(
            db,
            user_id=user_id,
            data_scope=data_scope,
            as_of=as_of,
            layer="L2",
        )
        valid_l2_by_id = {
            fact.id: fact
            for fact in _effective_visible_facts(active_l2, l2_conflicts)
        }
        l3_checked: list[MemoryFact] = []
        for fact in active:
            if fact.layer != "L3" or _l3_has_required_active_l2_sources(
                db,
                fact=fact,
                valid_l2_by_id=valid_l2_by_id,
            ):
                l3_checked.append(fact)
            else:
                invalidated_count += 1
        active = l3_checked
    active_ids = {fact.id for fact in active}
    conflicts = db.scalars(
        select(MemoryFactConflict)
        .where(
            MemoryFactConflict.user_id == user_id,
            MemoryFactConflict.data_scope == data_scope,
            MemoryFactConflict.detected_at <= as_of,
        )
        .order_by(MemoryFactConflict.detected_at, MemoryFactConflict.id)
    ).all()
    active_conflicts = [
        conflict
        for conflict in conflicts
        if conflict.left_fact_id in active_ids and conflict.right_fact_id in active_ids
    ]
    return active, expired_count, invalidated_count, active_conflicts


def _record_conflicts_for_fact(
    db: Session,
    *,
    fact: MemoryFact,
    as_of: datetime,
) -> None:
    candidates = db.scalars(
        select(MemoryFact).where(
            MemoryFact.user_id == fact.user_id,
            MemoryFact.data_scope == fact.data_scope,
            MemoryFact.layer == fact.layer,
            MemoryFact.fact_key == fact.fact_key,
            MemoryFact.id != fact.id,
        )
    ).all()
    if fact.course_id is None:
        candidates = [candidate for candidate in candidates if candidate.course_id is None]
    else:
        candidates = [candidate for candidate in candidates if candidate.course_id == fact.course_id]
    active, _expired, _invalidated, _conflicts = _active_facts(
        db,
        user_id=fact.user_id,
        data_scope=fact.data_scope,
        as_of=as_of,
        course_id=fact.course_id,
        layer=fact.layer,
    )
    active_ids = {candidate.id for candidate in active}
    if fact.id not in active_ids:
        return
    for candidate in candidates:
        if candidate.id not in active_ids:
            continue
        if candidate.value_code == fact.value_code:
            continue
        if _PRIORITY[candidate.provenance_type] != _PRIORITY[fact.provenance_type]:
            continue
        left_id, right_id = sorted((candidate.id, fact.id))
        existing = db.scalar(
            select(MemoryFactConflict).where(
                MemoryFactConflict.left_fact_id == left_id,
                MemoryFactConflict.right_fact_id == right_id,
            )
        )
        if existing is None:
            db.add(
                MemoryFactConflict(
                    user_id=fact.user_id,
                    course_id=fact.course_id,
                    data_scope=fact.data_scope,
                    layer=fact.layer,
                    fact_key=fact.fact_key,
                    priority=_PRIORITY[fact.provenance_type],
                    left_fact_id=left_id,
                    right_fact_id=right_id,
                    stable_event_key=_stable_key(
                        "memory-conflict", {"left": left_id, "right": right_id}
                    ),
                    detected_at=as_of,
                )
            )
    db.flush()


def _tombstone_for_consent_withdrawal(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    purpose: str,
    stable_event_key: str,
    occurred_at: datetime,
) -> None:
    layers = ("L2", "L3") if purpose == _SCENE_PURPOSE else ("L3",)
    facts = db.scalars(
        select(MemoryFact).where(
            MemoryFact.user_id == user_id,
            MemoryFact.data_scope == data_scope,
            MemoryFact.layer.in_(layers),
        )
    ).all()
    for fact in facts:
        _append_tombstone(
            db,
            user_id=user_id,
            data_scope=data_scope,
            target_fact_id=fact.id,
            reason_code="consent_withdrawn",
            stable_event_key=f"{stable_event_key}:fact:{fact.id}",
            occurred_at=occurred_at,
        )


def _append_tombstone(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    target_fact_id: int | None,
    reason_code: str,
    stable_event_key: str,
    occurred_at: datetime,
    source_learning_event_truth_id: int | None = None,
) -> MemoryFactTombstone:
    if reason_code not in MEMORY_TOMBSTONE_REASONS:
        raise AppException(code=400, message="invalid memory tombstone reason")
    _require_stable_key(stable_event_key)
    existing = db.scalar(
        select(MemoryFactTombstone).where(
            MemoryFactTombstone.user_id == user_id,
            MemoryFactTombstone.stable_event_key == stable_event_key,
        )
    )
    if existing is not None:
        return existing
    tombstone = MemoryFactTombstone(
        user_id=user_id,
        data_scope=data_scope,
        target_fact_id=target_fact_id,
        source_learning_event_truth_id=source_learning_event_truth_id,
        reason_code=reason_code,
        stable_event_key=stable_event_key,
        occurred_at=occurred_at,
    )
    db.add(tombstone)
    db.flush()
    return tombstone


def _fact_descendants(db: Session, *, seed_fact_ids: list[int]) -> list[int]:
    """Follow memory-fact provenance edges without mutating historical rows."""

    seen = {int(fact_id) for fact_id in seed_fact_ids}
    frontier = set(seen)
    while frontier:
        children = set(
            db.scalars(
                select(MemoryFactEvidence.memory_fact_id).where(
                    MemoryFactEvidence.parent_memory_fact_id.in_(frontier)
                )
            ).all()
        )
        frontier = children - seen
        seen.update(frontier)
    return sorted(seen)


def _serialize_fact(db: Session, fact: MemoryFact) -> dict[str, Any]:
    evidence_rows = db.scalars(
        select(MemoryFactEvidence)
        .where(MemoryFactEvidence.memory_fact_id == fact.id)
        .order_by(MemoryFactEvidence.id)
    ).all()
    evidence: list[dict[str, Any]] = []
    for row in evidence_rows:
        source_id, stable_event_key, event_kind, layer = _safe_evidence_reference(db, row)
        evidence.append(
            {
                "role": row.evidence_role,
                "source_kind": row.source_kind,
                "source_id": source_id,
                "stable_event_key": stable_event_key,
                "event_kind": event_kind,
                "layer": layer,
            }
        )
    return {
        "id": fact.id,
        "layer": fact.layer,
        "course_id": fact.course_id,
        "scene_kind": fact.scene_kind,
        "fact_key": fact.fact_key,
        "value_code": fact.value_code,
        "provenance_type": fact.provenance_type,
        "observed_at": _aware_datetime(fact.observed_at),
        "expires_at": _aware_datetime(fact.expires_at),
        "supersedes_fact_id": fact.supersedes_fact_id,
        "evidence": evidence,
    }


def _safe_evidence_reference(
    db: Session, row: MemoryFactEvidence
) -> tuple[int, str | None, str | None, str | None]:
    if row.source_kind == "learning_event" and row.learning_event_id is not None:
        event = db.get(LearningEvent, row.learning_event_id)
        return (
            row.learning_event_id,
            _stable_learning_event_key(event) if event is not None else None,
            event.event_type if event is not None else None,
            None,
        )
    if row.source_kind == "learning_event_truth" and row.learning_event_truth_id is not None:
        truth = db.get(LearningEventTruth, row.learning_event_truth_id)
        return (
            row.learning_event_truth_id,
            truth.stable_event_key if truth is not None else None,
            truth.event_kind if truth is not None else None,
            None,
        )
    if row.source_kind == "memory_fact" and row.parent_memory_fact_id is not None:
        parent = db.get(MemoryFact, row.parent_memory_fact_id)
        return (
            row.parent_memory_fact_id,
            parent.stable_fact_key if parent is not None else None,
            None,
            parent.layer if parent is not None else None,
        )
    raise AppException(code=409, message="memory evidence linkage is invalid")


def _current_consents(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    as_of: datetime,
) -> dict[str, MemoryConsentEvent]:
    events = db.scalars(
        select(MemoryConsentEvent)
        .where(
            MemoryConsentEvent.user_id == user_id,
            MemoryConsentEvent.data_scope == data_scope,
            MemoryConsentEvent.occurred_at <= as_of,
        )
        .order_by(
            MemoryConsentEvent.purpose,
            MemoryConsentEvent.occurred_at,
            MemoryConsentEvent.stable_event_key,
        )
    ).all()
    state: dict[str, MemoryConsentEvent] = {}
    for item in events:
        state[item.purpose] = item
    return state


def _require_active_consent_or_none(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    purpose: str,
    as_of: datetime,
) -> MemoryConsentEvent | None:
    consent = _current_consents(
        db, user_id=user_id, data_scope=data_scope, as_of=as_of
    ).get(purpose)
    if consent is None or consent.decision != "granted":
        return None
    return consent


def _require_active_consent(
    db: Session,
    *,
    user_id: int,
    data_scope: str,
    purpose: str,
    as_of: datetime,
) -> MemoryConsentEvent:
    consent = _require_active_consent_or_none(
        db,
        user_id=user_id,
        data_scope=data_scope,
        purpose=purpose,
        as_of=as_of,
    )
    if consent is None:
        raise AppException(code=403, message="explicit learning-memory consent is required")
    return consent


def _active_conflicted_fact_ids(conflicts: list[MemoryFactConflict]) -> set[int]:
    return {
        fact_id
        for conflict in conflicts
        for fact_id in (conflict.left_fact_id, conflict.right_fact_id)
    }


def _effective_visible_facts(
    active: list[MemoryFact], conflicts: list[MemoryFactConflict]
) -> list[MemoryFact]:
    """Apply explicit provenance priority without silently resolving ties.

    A user-confirmed correction is stronger than an observed or rule-derived
    value, so lower-priority facts stay in the audit ledger but do not feed the
    active memory view.  Equal-priority disagreements are represented by a
    conflict record and suppress the whole semantic key from personalization.
    """

    conflicted_ids = _active_conflicted_fact_ids(conflicts)
    groups: dict[tuple[str, int | None, str], list[MemoryFact]] = defaultdict(list)
    for fact in active:
        groups[(fact.layer, fact.course_id, fact.fact_key)].append(fact)
    visible: list[MemoryFact] = []
    for facts in groups.values():
        priority = max(_PRIORITY[fact.provenance_type] for fact in facts)
        strongest = [
            fact for fact in facts if _PRIORITY[fact.provenance_type] == priority
        ]
        if any(fact.id in conflicted_ids for fact in strongest):
            continue
        visible.extend(strongest)
    return sorted(visible, key=lambda fact: (_aware_datetime(fact.observed_at), fact.id))


def _l3_has_required_active_l2_sources(
    db: Session,
    *,
    fact: MemoryFact,
    valid_l2_by_id: dict[int, MemoryFact],
) -> bool:
    """Verify an L3 fact still has two independent current L2 sources."""

    parent_ids = db.scalars(
        select(MemoryFactEvidence.parent_memory_fact_id).where(
            MemoryFactEvidence.memory_fact_id == fact.id,
            MemoryFactEvidence.source_kind == "memory_fact",
            MemoryFactEvidence.parent_memory_fact_id.is_not(None),
        )
    ).all()
    parents = [
        valid_l2_by_id[parent_id]
        for parent_id in parent_ids
        if parent_id in valid_l2_by_id
        and valid_l2_by_id[parent_id].fact_key == fact.fact_key
        # A user may explicitly correct the cross-scene conclusion while the
        # underlying L2 facts remain valid context.  Rule-derived L3 values,
        # by contrast, must still agree exactly with their L2 inputs.
        and (
            fact.provenance_type == "user_confirmed"
            or valid_l2_by_id[parent_id].value_code == fact.value_code
        )
    ]
    return len({(parent.course_id, parent.scene_kind) for parent in parents}) >= 2


def _l3_direct_l2_source_ids(db: Session, *, fact: MemoryFact) -> list[int]:
    """Return the direct L2 provenance edges carried by an L3 fact.

    The helper deliberately follows only L2 parents, not an L3 supersession
    edge.  It lets a later user correction preserve the original L1→L2→L3
    evidence chain without duplicating source bodies or trusting a historical
    L3 conclusion as its own evidence.
    """

    if fact.layer != "L3":
        return []
    source_ids = db.scalars(
        select(MemoryFactEvidence.parent_memory_fact_id)
        .join(
            MemoryFact,
            MemoryFact.id == MemoryFactEvidence.parent_memory_fact_id,
        )
        .where(
            MemoryFactEvidence.memory_fact_id == fact.id,
            MemoryFactEvidence.source_kind == "memory_fact",
            MemoryFactEvidence.parent_memory_fact_id.is_not(None),
            MemoryFact.id != fact.id,
            MemoryFact.user_id == fact.user_id,
            MemoryFact.data_scope == fact.data_scope,
            MemoryFact.layer == "L2",
        )
        .order_by(MemoryFactEvidence.id)
    ).all()
    return sorted({int(source_id) for source_id in source_ids})


def _require_actionable_fact_owned(
    db: Session,
    *,
    user_id: int,
    fact_id: int,
    allow_test_scope: bool,
) -> MemoryFact:
    """Resolve a public fact action without leaking test or stale L2 rows."""

    fact = db.scalar(
        select(MemoryFact).where(MemoryFact.id == fact_id, MemoryFact.user_id == user_id)
    )
    if fact is None or (fact.data_scope == "test" and not allow_test_scope):
        raise AppException(code=404, message="learning memory fact not found")
    # L2 remains course-scoped even when the fact ID is known.  L3 intentionally
    # has no course_id and is only user/scope scoped by contract.
    if fact.course_id is not None:
        _require_course_owned(db, user_id=user_id, course_id=fact.course_id)
    return fact


def _require_course_owned(db: Session, *, user_id: int, course_id: int) -> None:
    membership = db.scalar(
        select(UserCourse.id).where(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
        )
    )
    if membership is None:
        raise AppException(code=404, message="course not found")


def _require_scope(data_scope: str) -> None:
    if data_scope not in _ALL_SCOPES:
        raise AppException(code=400, message="invalid learning memory data scope")


def _require_purpose(purpose: str) -> None:
    if purpose not in MEMORY_CONSENT_PURPOSES:
        raise AppException(code=400, message="invalid learning memory consent purpose")


def _require_provenance(*, data_scope: str, provenance_type: str) -> None:
    if provenance_type not in MEMORY_PROVENANCE_TYPES:
        raise AppException(code=400, message="invalid memory provenance type")
    if provenance_type == "llm_inferred" and data_scope == "formal":
        raise AppException(code=403, message="llm inferred memory is disabled for formal scope")
    # Stage 8 intentionally has no LLM consolidator.  The schema reserves the
    # type, but no public writer may create it in any active domain.
    if provenance_type == "llm_inferred":
        raise AppException(code=403, message="llm inferred memory is not enabled")


def _safe_code(value: str, *, field_name: str, max_length: int) -> str:
    normalized = str(value).strip()
    if len(normalized) > max_length:
        raise AppException(code=400, message=f"{field_name} is too long")
    try:
        return validate_memory_semantic_code(normalized, field_name=field_name)
    except ValueError as exc:
        raise AppException(code=400, message=str(exc)) from exc


def _safe_scene_kind(value: str) -> str:
    return _safe_code(value, field_name="scene_kind", max_length=64)


def _require_stable_key(value: str) -> None:
    normalized = str(value).strip()
    if not normalized or len(normalized) > 160:
        raise AppException(code=400, message="invalid stable event key")


def _retention_for(*, layer: str, provenance_type: str) -> timedelta:
    if provenance_type == "user_confirmed":
        return _USER_CONFIRMED_RETENTION
    if layer == "L3":
        return _L3_RETENTION
    return _L2_RETENTION


def _aware_datetime(value: datetime | None) -> datetime:
    """Normalize persisted and inbound timestamps to the authoritative UTC clock.

    SQLite deliberately round-trips ``DateTime(timezone=True)`` as a naive
    value.  Existing Stage 7 rows were written as UTC, so a naive database
    value is interpreted as UTC here rather than rejected.  HTTP handlers
    still validate public ``as_of`` values before passing them to this service.
    """

    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _canonical_hash(value: dict[str, Any]) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _stable_key(prefix: str, value: dict[str, Any]) -> str:
    return f"{prefix}:{_canonical_hash(value)}"


def _stable_learning_event_key(event: LearningEvent | None) -> str | None:
    if event is None:
        return None
    # Event idempotency keys are protected request metadata.  A stable truth
    # key already binds the L1 event into the fact input, so the read model
    # exposes only an opaque event reference rather than that metadata.
    return f"learning-event:{event.id}"


def _fact_action_payload(fact: MemoryFact, *, action: str) -> dict[str, Any]:
    return {
        "contract_version": LEARNING_MEMORY_CONTRACT_VERSION,
        "action": action,
        "fact_id": fact.id,
        "layer": fact.layer,
        "data_scope": fact.data_scope,
        "expires_at": _aware_datetime(fact.expires_at),
    }
