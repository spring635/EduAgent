"""Stage 9 Typed Block persistence and formal-publication projection.

The stable row owns the immutable identity ``block_id/course_id/data_scope/legacy``.
Every revision and active pointer is re-checked against that identity on every
read and write.  SQLite additionally receives equivalent database triggers in
the 1710 migration, but this service remains fail-closed for every dialect.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.knowledge import DATA_SCOPES
from app.models.typed_content_block import (
    TYPED_CONTENT_BLOCK_IDENTITY_FIELDS,
    TypedContentBlock as TypedContentBlockRow,
    TypedContentBlockGateEvent,
    TypedContentBlockRevision,
)
from app.schemas.typed_block import (
    TypedContentBlock,
    can_publish_formal,
    check_course_goal_coverage,
)
from app.services.content_block_revision import compute_block_revision_hash
from app.services.content_block_resolvers import (
    resolve_block_sources,
    resolve_gate_artifact,
)


_GOVERNANCE_FIELDS = (
    "formal_gate_refs",
    "audit_status",
    "validator_version",
    "stale",
)
_GOVERNANCE_EVENT_TYPES = {
    "formal_gate_refs": "gate_refs_change",
    "audit_status": "audit_status_change",
    "stale": "stale_change",
}


def _normalize_scope(data_scope: str) -> str:
    if data_scope not in DATA_SCOPES:
        raise ValueError(f"unsupported data_scope {data_scope!r}")
    return data_scope


def _stable_identity_from_block(block: TypedContentBlock) -> tuple[Any, ...]:
    return tuple(getattr(block, field) for field in TYPED_CONTENT_BLOCK_IDENTITY_FIELDS)


def _stable_identity_from_row(row: TypedContentBlockRow) -> tuple[Any, ...]:
    return tuple(getattr(row, field) for field in TYPED_CONTENT_BLOCK_IDENTITY_FIELDS)


def _revision_matches_row(
    row: TypedContentBlockRow, revision: TypedContentBlockRevision
) -> bool:
    return (
        revision.block_id == row.block_id
        and revision.course_id == row.course_id
        and revision.data_scope == row.data_scope
        and bool(revision.legacy) is bool(row.legacy)
    )


def _assert_stable_identity(
    row: TypedContentBlockRow, block: TypedContentBlock
) -> None:
    if _stable_identity_from_row(row) != _stable_identity_from_block(block):
        raise ValueError(
            "stable identity mismatch for existing block_id "
            f"{block.block_id!r}: expected "
            f"(course_id={row.course_id}, data_scope={row.data_scope!r}, "
            f"legacy={bool(row.legacy)!r})"
        )


def _assert_supplied_revision_hash(
    block: TypedContentBlock, content_hash: str
) -> None:
    if block.revision_hash is None:
        return
    if block.revision_hash.lower() != content_hash:
        raise ValueError(
            f"revision_hash for block {block.block_id!r} does not match its content"
        )


def _revision_payload(block: TypedContentBlock, operator: str) -> dict[str, Any]:
    data = block.model_dump(mode="json")
    return {
        "contract_version": "typed.block.revision.persistence.v1",
        "block_id": data["block_id"],
        "course_id": data["course_id"],
        "revision_no": 0,  # assigned by materialize_blocks
        "revision_hash": compute_block_revision_hash(block),
        "schema_version": data["schema_version"],
        "block_type": data["block_type"],
        "block_category": data["block_category"],
        "position": data["position"],
        "title": data["title"],
        "body": data["body"],
        "difficulty": data["difficulty"],
        "display_hint": data.get("display_hint"),
        "knowledge_point_key": data.get("knowledge_point_key"),
        "knowledge_point_id": data.get("knowledge_point_id"),
        "knowledge_point_version": data.get("knowledge_point_version"),
        "canonical_source_anchor": data.get("canonical_source_anchor"),
        "inherits_from": data.get("inherits_from"),
        "knowledge_tags": data.get("knowledge_tags"),
        "execution_mode": data["execution_mode"],
        "provider_role": data["provider_role"],
        "data_scope": data["data_scope"],
        "formal_gate_refs": data.get("formal_gate_refs") or [],
        "audit_status": data["audit_status"],
        "validator_version": data["validator_version"],
        "stale": data["stale"],
        "governance_revision": data["governance_revision"],
        "legacy": data["legacy"],
        "legacy_from": data.get("legacy_from"),
        "legacy_production_mode": data.get("legacy_production_mode"),
        "operator": operator,
    }


def _revision_to_block(
    row: TypedContentBlockRow, revision: TypedContentBlockRevision
) -> tuple[TypedContentBlock | None, str | None]:
    """Rehydrate one revision only if it remains structurally and cryptographically valid."""
    if not _revision_matches_row(row, revision):
        return (
            None,
            "active revision identity mismatch "
            "(block_id/course_id/data_scope/legacy must equal stable row)",
        )
    payload: dict[str, Any] = {
        "schema_version": revision.schema_version,
        "block_id": revision.block_id,
        "block_type": revision.block_type,
        "block_category": revision.block_category,
        "course_id": revision.course_id,
        "position": revision.position,
        "title": revision.title,
        "body": revision.body,
        "difficulty": revision.difficulty,
        "display_hint": revision.display_hint,
        "knowledge_point_key": revision.knowledge_point_key,
        "knowledge_point_id": revision.knowledge_point_id,
        "knowledge_point_version": revision.knowledge_point_version,
        "canonical_source_anchor": revision.canonical_source_anchor,
        "inherits_from": revision.inherits_from,
        "knowledge_tags": revision.knowledge_tags or [],
        "execution_mode": revision.execution_mode,
        "provider_role": revision.provider_role,
        "data_scope": revision.data_scope,
        "formal_gate_refs": revision.formal_gate_refs or [],
        "audit_status": revision.audit_status,
        "validator_version": revision.validator_version,
        "stale": revision.stale,
        "governance_revision": revision.governance_revision,
        "revision_hash": revision.revision_hash,
        "legacy": revision.legacy,
        "legacy_from": revision.legacy_from,
        "legacy_production_mode": revision.legacy_production_mode,
    }
    try:
        block = TypedContentBlock.model_validate(payload)
    except ValidationError as exc:
        return None, f"active revision violates typed block contract: {exc.errors()[0]['msg']}"

    expected_hash = compute_block_revision_hash(block)
    if revision.revision_hash.lower() != expected_hash:
        return None, "active revision_hash does not match persisted content"
    return block, None


def _assert_existing_history_is_valid(db: Session, row: TypedContentBlockRow) -> None:
    revisions = db.scalars(
        select(TypedContentBlockRevision).where(
            TypedContentBlockRevision.block_id == row.block_id
        )
    ).all()
    for revision in revisions:
        if not _revision_matches_row(row, revision):
            raise ValueError(
                f"stable identity mismatch in existing revision for block {row.block_id!r}"
            )
    if row.active_revision_id is not None:
        active = db.get(TypedContentBlockRevision, row.active_revision_id)
        if active is None:
            raise ValueError(f"active revision missing for block {row.block_id!r}")
        _, reason = _revision_to_block(row, active)
        if reason is not None:
            raise ValueError(f"active revision invalid for block {row.block_id!r}: {reason}")


def _assert_active_position_available(
    db: Session,
    *,
    course_id: int,
    block_id: str,
    position: int,
) -> None:
    """Keep one deterministic active order for an entire course.

    ``data_scope`` is deliberately not part of this lookup. Stage 10 Scenes use
    a course-wide stable order, so an active demo/test/formal revision at the
    same position is ambiguous even if it would not be returned by a particular
    scope-filtered API read.
    """
    occupied_by = db.scalar(
        select(TypedContentBlockRow.block_id)
        .join(
            TypedContentBlockRevision,
            TypedContentBlockRow.active_revision_id == TypedContentBlockRevision.id,
        )
        .where(
            TypedContentBlockRow.course_id == course_id,
            TypedContentBlockRow.block_id != block_id,
            TypedContentBlockRevision.position == position,
        )
        .order_by(TypedContentBlockRow.block_id)
    )
    if occupied_by is not None:
        raise ValueError(
            f"active position {position} in course {course_id} is already occupied "
            f"by block {occupied_by!r}"
        )


def _course_active_position_conflicts(
    db: Session, course_id: int
) -> dict[int, list[str]]:
    """Return any pre-1710 historical collisions so readers can fail closed."""
    active_rows = db.execute(
        select(
            TypedContentBlockRow.block_id,
            TypedContentBlockRevision.position,
        )
        .join(
            TypedContentBlockRevision,
            TypedContentBlockRow.active_revision_id == TypedContentBlockRevision.id,
        )
        .where(TypedContentBlockRow.course_id == course_id)
        .order_by(TypedContentBlockRevision.position, TypedContentBlockRow.block_id)
    ).all()
    by_position: dict[int, list[str]] = {}
    for block_id, position in active_rows:
        by_position.setdefault(position, []).append(block_id)
    return {
        position: block_ids
        for position, block_ids in by_position.items()
        if len(block_ids) > 1
    }


def _assert_course_active_positions_unambiguous(db: Session, course_id: int) -> None:
    """Reject writes/rollbacks against a course with a historical collision.

    A normal write cannot repair a pre-1710 ambiguity safely: it may change a
    different block's active pointer while leaving an unrecoverable Scene order
    in place.  Forward migration owns deterministic repair; application flows
    must otherwise stop rather than add more evidence to a corrupt projection.
    """
    conflicts = _course_active_position_conflicts(db, course_id)
    if not conflicts:
        return
    detail = "; ".join(
        f"position {position}: {', '.join(sorted(block_ids))}"
        for position, block_ids in sorted(conflicts.items())
    )
    raise ValueError(
        f"course {course_id} has historical duplicate active positions ({detail})"
    )


def _apply_governance_snapshot(
    db: Session,
    revision: TypedContentBlockRevision,
    block: TypedContentBlock,
    *,
    operator: str,
) -> bool:
    """Persist audit/gate/stale state without creating a second content hash row.

    ``revision_hash`` intentionally excludes governance.  The content revision
    remains immutable while its governance projection advances monotonically and
    every field transition is recorded as an append-only event.
    """
    incoming = block.model_dump(mode="json")
    changes: dict[str, tuple[Any, Any]] = {}
    for field in _GOVERNANCE_FIELDS:
        old = getattr(revision, field)
        new = incoming[field]
        if field == "formal_gate_refs":
            old = old or []
            new = new or []
        if old != new:
            changes[field] = (old, new)

    requested_governance = int(incoming["governance_revision"])
    needs_bump = bool(changes) or requested_governance > revision.governance_revision
    if not needs_bump:
        return False

    previous_governance = revision.governance_revision
    for field, (_old, new) in changes.items():
        setattr(revision, field, new)
    revision.governance_revision = max(
        previous_governance + 1,
        requested_governance,
    )

    for field, (old, new) in changes.items():
        event_type = _GOVERNANCE_EVENT_TYPES.get(field, "governance_revision_bump")
        db.add(
            TypedContentBlockGateEvent(
                block_id=revision.block_id,
                revision_hash=revision.revision_hash,
                event_type=event_type,
                payload={"field": field, "old": old, "new": new, "operator": operator},
            )
        )
    db.add(
        TypedContentBlockGateEvent(
            block_id=revision.block_id,
            revision_hash=revision.revision_hash,
            event_type="governance_revision_bump",
            payload={
                "from": previous_governance,
                "to": revision.governance_revision,
                "operator": operator,
            },
        )
    )
    return True


def _validate_batch(
    blocks: list[TypedContentBlock],
) -> tuple[list[TypedContentBlock], dict[str, str]]:
    """Normalize input before it crosses the persistence boundary.

    Pydantic ``model_copy`` intentionally skips validators.  Re-validating the
    dumped payload here prevents an in-process caller from using it to persist
    an unknown required schema, malformed body, or invalid legacy identity.
    """
    content_hashes: dict[str, str] = {}
    identities: dict[str, tuple[Any, ...]] = {}
    normalized_blocks: list[TypedContentBlock] = []
    for supplied_block in blocks:
        try:
            block = TypedContentBlock.model_validate(
                supplied_block.model_dump(mode="json")
            )
        except ValidationError as exc:
            raise ValueError(
                "typed block input failed persistence-boundary validation: "
                f"{exc.errors()[0]['msg']}"
            ) from exc
        content_hash = compute_block_revision_hash(block)
        _assert_supplied_revision_hash(block, content_hash)
        identity = _stable_identity_from_block(block)
        if block.block_id in identities:
            if identities[block.block_id] != identity:
                raise ValueError(
                    f"stable identity mismatch for duplicate input block_id {block.block_id!r}"
                )
            if content_hashes[block.block_id] != content_hash:
                raise ValueError(
                    f"duplicate input block_id {block.block_id!r} has conflicting content"
                )
            raise ValueError(f"duplicate input block_id {block.block_id!r}")
        identities[block.block_id] = identity
        content_hashes[block.block_id] = content_hash
        normalized_blocks.append(block)
    return normalized_blocks, content_hashes


def materialize_blocks(
    db: Session,
    blocks: list[TypedContentBlock],
    *,
    operator: str,
) -> dict[str, Any]:
    """Materialize draft blocks with immutable content and mutable governance.

    A reused stable ``block_id`` is valid only when course, scope and legacy
    identity are exactly unchanged. Content changes append a new revision. A
    governance-only change updates the governance projection of the matching
    content revision and appends audit events; it must never disappear as
    ``unchanged`` merely because the content hash is identical.
    """
    blocks, content_hashes = _validate_batch(blocks)
    for course_id in sorted({block.course_id for block in blocks}):
        _assert_course_active_positions_unambiguous(db, course_id)
    stats = {
        "materialized": 0,
        "unchanged": 0,
        "updated": 0,
        "governance_updated": 0,
        "blocks": [],
    }
    for block in blocks:
        content_hash = content_hashes[block.block_id]
        row = db.scalar(
            select(TypedContentBlockRow).where(
                TypedContentBlockRow.block_id == block.block_id
            )
        )
        if row is None:
            _assert_active_position_available(
                db,
                course_id=block.course_id,
                block_id=block.block_id,
                position=block.position,
            )
            row = TypedContentBlockRow(
                contract_version="typed.block.persistence.v1",
                block_id=block.block_id,
                course_id=block.course_id,
                data_scope=block.data_scope,
                legacy=block.legacy,
            )
            db.add(row)
            db.flush()
            stats["materialized"] += 1
        else:
            _assert_stable_identity(row, block)
            _assert_existing_history_is_valid(db, row)
            existing = db.scalar(
                select(TypedContentBlockRevision).where(
                    TypedContentBlockRevision.block_id == block.block_id,
                    TypedContentBlockRevision.revision_hash == content_hash,
                )
            )
            if existing is not None:
                if not _revision_matches_row(row, existing):
                    raise ValueError(
                        f"stable identity mismatch in matching revision for block {block.block_id!r}"
                    )
                _, reason = _revision_to_block(row, existing)
                if reason is not None:
                    raise ValueError(
                        f"matching revision invalid for block {block.block_id!r}: {reason}"
                    )
                if _apply_governance_snapshot(
                    db, existing, block, operator=operator
                ):
                    stats["governance_updated"] += 1
                else:
                    stats["unchanged"] += 1
                stats["blocks"].append(block.block_id)
                continue
            stats["updated"] += 1
            _assert_active_position_available(
                db,
                course_id=block.course_id,
                block_id=block.block_id,
                position=block.position,
            )

        max_no = db.scalar(
            select(TypedContentBlockRevision.revision_no)
            .where(TypedContentBlockRevision.block_id == block.block_id)
            .order_by(TypedContentBlockRevision.revision_no.desc())
        )
        payload = _revision_payload(block, operator)
        payload["revision_no"] = (max_no or 0) + 1
        revision = TypedContentBlockRevision(**payload)
        db.add(revision)
        db.flush()
        # The 1710 database trigger protects this as well; write-side validation
        # has already established the matching stable identity above.
        row.active_revision_id = revision.id
        db.add(
            TypedContentBlockGateEvent(
                block_id=block.block_id,
                revision_hash=payload["revision_hash"],
                event_type="local_update",
                payload={"operator": operator, "materialize": True},
            )
        )
        stats["blocks"].append(block.block_id)
    # Caller owns commit/rollback so a course publication can remain atomic.
    db.flush()
    return stats


def rollback_active_revision(
    db: Session, block_id: str, revision_hash: str
) -> bool:
    """Atomically point a stable block back to a valid historical revision."""
    row = db.scalar(
        select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == block_id)
    )
    if row is None:
        return False
    target = db.scalar(
        select(TypedContentBlockRevision).where(
            TypedContentBlockRevision.block_id == block_id,
            TypedContentBlockRevision.revision_hash == revision_hash,
        )
    )
    if target is None:
        return False
    _, reason = _revision_to_block(row, target)
    if reason is not None:
        return False
    try:
        _assert_course_active_positions_unambiguous(db, row.course_id)
        _assert_active_position_available(
            db,
            course_id=row.course_id,
            block_id=row.block_id,
            position=target.position,
        )
    except ValueError:
        return False
    row.active_revision_id = target.id
    db.add(
        TypedContentBlockGateEvent(
            block_id=block_id,
            revision_hash=revision_hash,
            event_type="publish_attempt",
            payload={"action": "rollback_active_revision"},
        )
    )
    db.flush()
    return True


def _load_active_blocks_with_blockers(
    db: Session,
    course_id: int,
    *,
    data_scope: str,
) -> tuple[list[TypedContentBlock], list[str]]:
    scope = _normalize_scope(data_scope)
    rows = db.scalars(
        select(TypedContentBlockRow)
        .where(
            TypedContentBlockRow.course_id == course_id,
            TypedContentBlockRow.data_scope == scope,
        )
        .order_by(TypedContentBlockRow.block_id)
    ).all()
    blocks: list[TypedContentBlock] = []
    blockers: list[str] = []
    for row in rows:
        if row.active_revision_id is None:
            blockers.append(f"block {row.block_id!r} has no active revision")
            continue
        revision = db.get(TypedContentBlockRevision, row.active_revision_id)
        if revision is None:
            blockers.append(f"block {row.block_id!r} active revision is missing")
            continue
        block, reason = _revision_to_block(row, revision)
        if reason is not None:
            blockers.append(f"block {row.block_id!r} {reason}")
            continue
        blocks.append(block)

    conflicts = _course_active_position_conflicts(db, course_id)
    if conflicts:
        for position, block_ids in conflicts.items():
            blockers.append(
                f"course {course_id} has duplicate active position {position}: "
                + ", ".join(repr(block_id) for block_id in block_ids)
            )
        # A historical pre-trigger collision makes the whole course ordering
        # ambiguous. Do not provide a partial projection that Stage 10 could
        # accidentally turn into a seemingly stable Scene sequence.
        return [], blockers
    return sorted(blocks, key=lambda item: (item.position, item.block_id)), blockers


def load_active_blocks(
    db: Session,
    course_id: int,
    *,
    data_scope: str,
) -> list[TypedContentBlock]:
    """Load only active revisions in an explicitly selected data scope.

    The public projection deliberately omits malformed/cross-identity rows. The
    formal publication evaluator receives the same integrity blockers and fails
    closed instead of treating an omitted invalid revision as a successful read.
    """
    blocks, _blockers = _load_active_blocks_with_blockers(
        db, course_id, data_scope=data_scope
    )
    return blocks


def load_active_blocks_with_blockers(
    db: Session,
    course_id: int,
    *,
    data_scope: str,
) -> tuple[list[TypedContentBlock], list[str]]:
    """Return the scoped active projection together with integrity blockers.

    API callers that need to distinguish an empty scope from a corrupted active
    revision must use this explicit result instead of silently treating both
    cases as an empty list.  The underlying loader remains the single source of
    identity/hash/position validation for both the API and formal evaluation.
    """
    return _load_active_blocks_with_blockers(db, course_id, data_scope=data_scope)


def evaluate_course_publishability(
    db: Session, course_id: int, required_goals: list[str] | None = None
) -> dict[str, Any]:
    """Evaluate formal-only course publication with fail-closed identity checks."""
    blocks, integrity_blockers = _load_active_blocks_with_blockers(
        db, course_id, data_scope="formal"
    )
    goals = sorted(
        {
            str(goal).strip()
            for goal in (required_goals or [])
            if str(goal).strip()
        }
    )

    projections: list[dict[str, Any]] = []
    course_blockers: list[str] = [f"integrity: {item}" for item in integrity_blockers]
    degraded_blocks: list[str] = []
    goal_evidence_blocks: list[TypedContentBlock] = []
    required_publishable = True
    for block in blocks:
        # The resolver binds each reference to the exact typed block revision.
        def _gate_resolver(ref, *, _block=block) -> bool:
            return resolve_gate_artifact(
                db, ref, course_id=course_id, block=_block
            )

        publishable, reasons = can_publish_formal(
            block,
            gate_resolver=_gate_resolver,
            source_resolver=lambda item: resolve_block_sources(db, item),
        )
        projections.append(
            {
                "block_id": block.block_id,
                "publishable": publishable,
                "blockers": reasons,
            }
        )
        if publishable:
            if block.block_category in ("required_knowledge", "required_assessment"):
                goal_evidence_blocks.append(block)
            continue
        if block.block_category == "optional_presentation":
            degraded_blocks.append(block.block_id)
            continue
        required_publishable = False
        course_blockers.append(
            f"block {block.block_id!r} not publishable: "
            f"{reasons[0] if reasons else 'unknown'}"
        )

    if not goals:
        goals_covered = False
        goal_blockers = ["course has no required teaching goals"]
    else:
        # A stale, rejected, or otherwise non-publishable required block cannot
        # prove a formal teaching objective. Optional presentation blocks may
        # never establish coverage either.
        goals_covered, goal_blockers = check_course_goal_coverage(
            goal_evidence_blocks, goals
        )
    if not goals_covered:
        course_blockers.extend(goal_blockers)
    if not blocks:
        course_blockers.append("no persisted blocks in formal scope (empty formal target)")

    course_publishable = bool(blocks) and bool(goals) and not integrity_blockers and (
        goals_covered
    ) and required_publishable
    return {
        "course_publishable": course_publishable,
        "course_publish_blockers": course_blockers,
        "goals_covered": goals_covered,
        "goal_blockers": goal_blockers,
        "blocks": projections,
        "degraded_blocks": degraded_blocks,
    }


def serialize_json(value: Any) -> str:
    """Explicit JSON serializer retained for migration/test comparisons."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
