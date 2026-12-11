"""repair typed block identity and SQLite JSON backfill semantics

Revision ID: 20260803_1710
Revises: 20260803_1700
Create Date: 2026-08-03

1700 intentionally remains immutable because it has already been pushed.  This
forward migration repairs its SQLite raw-JSON backfill path by decoding JSON
text before invoking the legacy adapter.  Historical buggy revisions remain
append-only; the corrected semantic revision becomes active.

It also installs SQLite guards for the stable Block identity and active pointer.
The application service repeats the same checks for every dialect.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any

from alembic import op
import sqlalchemy as sa


revision: str = "20260803_1710"
down_revision: str | Sequence[str] | None = "20260803_1700"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json(value: Any) -> str | None:
    return json.dumps(value, ensure_ascii=False) if value is not None else None


def _decode_sqlite_json(value: Any, *, fallback: Any) -> Any:
    """Decode JSON text returned by a raw SQLite ``sa.text`` query.

    JSON columns queried through an ORM model deserialize automatically, whereas
    the 1700 raw query receives strings.  Treat invalid or null legacy payloads
    as unavailable data; never iterate their characters as steps/options/tags.
    """
    if value is None:
        return fallback
    decoded = value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return fallback
    return fallback if decoded is None else decoded


def _iter_correct_legacy_blocks(conn) -> Iterator[object]:
    """Yield the deterministic legacy projection using decoded JSON values.

    Where a Phase 4 marker/storage contract proves a resource source, preserve
    that source in the repaired active revision. Arbitrary historical values
    remain the adapter's explicit unknown default.
    """
    from pydantic import ValidationError  # noqa: PLC0415

    from app.schemas.personalized_rag import (  # noqa: PLC0415
        RagAssessmentItemStorage,
        RagPracticeStepsStorage,
    )
    from app.services.personalized_rag_storage_service import (  # noqa: PLC0415
        parse_handout_layout_marker,
    )
    from app.services.typed_block_adapter import (  # noqa: PLC0415
        adapt_course_slide_to_legacy_block,
        adapt_practice_guide_to_legacy_blocks,
        adapt_test_item_to_legacy_block,
    )
    from app.services.typed_block_source_truth import (  # noqa: PLC0415
        typed_block_truth_for_resource_source,
    )

    def _truth_kwargs(resource_source: str | None) -> dict[str, str]:
        truth = typed_block_truth_for_resource_source(resource_source)
        if truth is None:
            return {}
        execution_mode, provider_role = truth
        return {
            "generation_source": execution_mode,
            "provider_role": provider_role,
        }

    def _handout_truth(layout_type: str | None) -> dict[str, str]:
        try:
            _, resource_source = parse_handout_layout_marker(layout_type)
        except ValueError:
            return {}
        return _truth_kwargs(resource_source)

    def _practice_truth(steps: Any) -> dict[str, str]:
        try:
            storage = RagPracticeStepsStorage.model_validate(steps)
        except ValidationError:
            return {}
        return _truth_kwargs(storage.resource_source)

    def _assessment_truth(knowledge_tags: Any) -> dict[str, str]:
        try:
            storage = RagAssessmentItemStorage.model_validate(knowledge_tags)
        except ValidationError:
            return {}
        return _truth_kwargs(storage.resource_source)

    courses = conn.execute(sa.text("SELECT id FROM course ORDER BY id")).fetchall()
    for (course_id,) in courses:
        slides = conn.execute(
            sa.text(
                "SELECT slide_no, title, layout_type, content_md FROM course_slide "
                "WHERE course_id = :cid ORDER BY slide_no"
            ),
            {"cid": course_id},
        ).fetchall()
        for row in slides:
            yield adapt_course_slide_to_legacy_block(
                course_id=course_id,
                slide_no=row.slide_no,
                title=row.title,
                layout_type=row.layout_type,
                content_md=row.content_md,
                **_handout_truth(row.layout_type),
            )

        guides = conn.execute(
            sa.text(
                "SELECT id, title, objective, steps FROM practice_guide "
                "WHERE course_id = :cid ORDER BY id"
            ),
            {"cid": course_id},
        ).fetchall()
        for row in guides:
            steps = _decode_sqlite_json(row.steps, fallback=[])
            guide = {
                "id": row.id,
                "title": row.title,
                "objective": row.objective,
                "steps": steps,
            }
            yield from adapt_practice_guide_to_legacy_blocks(
                course_id=course_id,
                guide=guide,
                **_practice_truth(steps),
            )

        tests = conn.execute(
            sa.text(
                "SELECT id, question, options, answer, explanation, difficulty, "
                "knowledge_tags FROM course_test_item WHERE course_id = :cid ORDER BY id"
            ),
            {"cid": course_id},
        ).fetchall()
        for row in tests:
            knowledge_tags = _decode_sqlite_json(row.knowledge_tags, fallback=[])
            item = {
                "id": row.id,
                "question": row.question,
                "options": _decode_sqlite_json(row.options, fallback=[]),
                "answer": row.answer,
                "explanation": row.explanation,
                "difficulty": row.difficulty,
                "knowledge_tags": knowledge_tags,
            }
            yield adapt_test_item_to_legacy_block(
                course_id=course_id,
                item=item,
                **_assessment_truth(knowledge_tags),
            )


def _append_repaired_revision(conn, block: object) -> None:
    """Append a corrected active revision only for an untouched 1700 backfill."""
    from app.services.content_block_revision import compute_block_revision_hash  # noqa: PLC0415

    data = block.model_dump(mode="json")
    current = conn.execute(
        sa.text(
            "SELECT b.block_id, b.course_id AS stable_course_id, "
            "b.data_scope AS stable_scope, b.legacy AS stable_legacy, "
            "r.id AS revision_id, r.revision_hash, r.operator "
            "FROM typed_content_block b "
            "LEFT JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
            "WHERE b.block_id = :b"
        ),
        {"b": data["block_id"]},
    ).mappings().first()
    if current is None:
        # 1700 creates every deterministic legacy identity first. Missing data is
        # an integrity fault, not a reason to synthesize a new identity here.
        raise RuntimeError(
            f"1700 legacy block {data['block_id']!r} is missing during 1710 repair"
        )
    if (
        current["stable_course_id"] != data["course_id"]
        or current["stable_scope"] != data["data_scope"]
        or bool(current["stable_legacy"]) is not bool(data["legacy"])
    ):
        raise RuntimeError(
            f"stable identity mismatch for legacy block {data['block_id']!r}; repair aborted"
        )
    if current["revision_id"] is None:
        raise RuntimeError(
            f"legacy block {data['block_id']!r} has no active revision; repair aborted"
        )

    expected_hash = compute_block_revision_hash(block)
    if str(current["revision_hash"]).lower() == expected_hash:
        return
    # Do not overwrite a human/local post-backfill revision. A later state is
    # evidence that 1710 cannot safely infer intent from the legacy source.
    if current["operator"] != "migration-backfill":
        return

    already_fixed = conn.execute(
        sa.text(
            "SELECT id FROM typed_content_block_revision "
            "WHERE block_id = :b AND revision_hash = :h"
        ),
        {"b": data["block_id"], "h": expected_hash},
    ).scalar_one_or_none()
    if already_fixed is not None:
        conn.execute(
            sa.text(
                "UPDATE typed_content_block SET active_revision_id = :rid "
                "WHERE block_id = :b"
            ),
            {"rid": already_fixed, "b": data["block_id"]},
        )
        return

    max_revision_no = conn.execute(
        sa.text(
            "SELECT COALESCE(MAX(revision_no), 0) FROM typed_content_block_revision "
            "WHERE block_id = :b"
        ),
        {"b": data["block_id"]},
    ).scalar_one()
    result = conn.execute(
        sa.text(
            "INSERT INTO typed_content_block_revision "
            "(contract_version, block_id, course_id, revision_no, revision_hash, "
            "schema_version, block_type, block_category, position, title, body, "
            "difficulty, display_hint, knowledge_point_key, knowledge_point_id, "
            "knowledge_point_version, canonical_source_anchor, inherits_from, "
            "knowledge_tags, execution_mode, provider_role, data_scope, "
            "formal_gate_refs, audit_status, validator_version, stale, "
            "governance_revision, legacy, legacy_from, legacy_production_mode, operator) "
            "VALUES ('typed.block.revision.persistence.v1', :b, :c, :revision_no, :h, "
            ":schema_version, :block_type, :block_category, :position, :title, :body, "
            ":difficulty, :display_hint, :kp_key, :kp_id, :kp_version, "
            ":anchor, :inherits_from, :tags, :execution_mode, :provider_role, :scope, "
            ":gate_refs, :audit_status, :validator_version, :stale, "
            ":governance_revision, :legacy, :legacy_from, :legacy_production_mode, "
            "'migration-1710-json-repair')"
        ),
        {
            "b": data["block_id"],
            "c": data["course_id"],
            "revision_no": int(max_revision_no) + 1,
            "h": expected_hash,
            "schema_version": data["schema_version"],
            "block_type": data["block_type"],
            "block_category": data["block_category"],
            "position": data["position"],
            "title": data["title"],
            "body": _json(data["body"]),
            "difficulty": data["difficulty"],
            "display_hint": data.get("display_hint"),
            "kp_key": data.get("knowledge_point_key"),
            "kp_id": data.get("knowledge_point_id"),
            "kp_version": data.get("knowledge_point_version"),
            "anchor": _json(data.get("canonical_source_anchor")),
            "inherits_from": _json(data.get("inherits_from")),
            "tags": _json(data.get("knowledge_tags")),
            "execution_mode": data["execution_mode"],
            "provider_role": data["provider_role"],
            "scope": data["data_scope"],
            "gate_refs": _json(data.get("formal_gate_refs") or []),
            "audit_status": data["audit_status"],
            "validator_version": data["validator_version"],
            "stale": data["stale"],
            "governance_revision": data["governance_revision"],
            "legacy": data["legacy"],
            "legacy_from": data.get("legacy_from"),
            "legacy_production_mode": data.get("legacy_production_mode"),
        },
    )
    revision_id = result.lastrowid
    if revision_id is None:
        revision_id = conn.execute(
            sa.text(
                "SELECT id FROM typed_content_block_revision "
                "WHERE block_id = :b AND revision_hash = :h"
            ),
            {"b": data["block_id"], "h": expected_hash},
        ).scalar_one()
    conn.execute(
        sa.text(
            "UPDATE typed_content_block SET active_revision_id = :rid "
            "WHERE block_id = :b"
        ),
        {"rid": revision_id, "b": data["block_id"]},
    )
    conn.execute(
        sa.text(
            "INSERT INTO typed_content_block_gate_event "
            "(block_id, revision_hash, event_type, payload) "
            "VALUES (:b, :h, 'backfill', :payload)"
        ),
        {
            "b": data["block_id"],
            "h": expected_hash,
            "payload": _json(
                {
                    "source": "1700-sqlite-json-forward-repair",
                    "repaired_from_revision_id": current["revision_id"],
                }
            ),
        },
    )


def _repair_1700_sqlite_json_backfill(conn) -> None:
    for block in _iter_correct_legacy_blocks(conn):
        _append_repaired_revision(conn, block)


def _active_revision_payloads(conn) -> Iterator[dict[str, Any]]:
    """Yield active revision snapshots with unambiguous stable-row aliases."""
    rows = conn.execute(
        sa.text(
            "SELECT b.block_id AS stable_block_id, b.course_id AS stable_course_id, "
            "b.data_scope AS stable_scope, b.legacy AS stable_legacy, "
            "r.id AS revision_id, r.block_id AS revision_block_id, "
            "r.course_id AS revision_course_id, r.data_scope AS revision_scope, "
            "r.legacy AS revision_legacy, r.revision_hash, r.schema_version, "
            "r.block_type, r.block_category, r.position, r.title, r.body, "
            "r.difficulty, r.display_hint, r.knowledge_point_key, "
            "r.knowledge_point_id, r.knowledge_point_version, "
            "r.canonical_source_anchor, r.inherits_from, r.knowledge_tags, "
            "r.execution_mode, r.provider_role, r.formal_gate_refs, "
            "r.audit_status, r.validator_version, r.stale, r.governance_revision, "
            "r.legacy_from, r.legacy_production_mode "
            "FROM typed_content_block AS b "
            "JOIN typed_content_block_revision AS r ON r.id = b.active_revision_id "
            "ORDER BY b.block_id"
        )
    ).mappings()
    for row in rows:
        if (
            row["stable_block_id"] != row["revision_block_id"]
            or row["stable_course_id"] != row["revision_course_id"]
            or row["stable_scope"] != row["revision_scope"]
            or bool(row["stable_legacy"]) is not bool(row["revision_legacy"])
        ):
            raise RuntimeError(
                "cannot repair hash algorithm for active revision with stable identity mismatch: "
                f"{row['stable_block_id']!r}"
            )
        yield dict(row)


def _append_hash_algorithm_repair(conn, current: dict[str, Any], block: object) -> None:
    """Append a new hash-algorithm revision and reset unverifiable formal gates."""
    from app.services.content_block_revision import compute_block_revision_hash  # noqa: PLC0415

    data = block.model_dump(mode="json")
    expected_hash = compute_block_revision_hash(block)
    if str(current["revision_hash"]).lower() == expected_hash:
        return

    existing = conn.execute(
        sa.text(
            "SELECT id FROM typed_content_block_revision "
            "WHERE block_id = :b AND revision_hash = :h"
        ),
        {"b": data["block_id"], "h": expected_hash},
    ).scalar_one_or_none()
    if existing is not None:
        conn.execute(
            sa.text(
                "UPDATE typed_content_block SET active_revision_id = :rid "
                "WHERE block_id = :b"
            ),
            {"rid": existing, "b": data["block_id"]},
        )
        return

    max_revision_no = conn.execute(
        sa.text(
            "SELECT COALESCE(MAX(revision_no), 0) FROM typed_content_block_revision "
            "WHERE block_id = :b"
        ),
        {"b": data["block_id"]},
    ).scalar_one()
    preserve_legacy = bool(data["legacy"])
    result = conn.execute(
        sa.text(
            "INSERT INTO typed_content_block_revision "
            "(contract_version, block_id, course_id, revision_no, revision_hash, "
            "schema_version, block_type, block_category, position, title, body, "
            "difficulty, display_hint, knowledge_point_key, knowledge_point_id, "
            "knowledge_point_version, canonical_source_anchor, inherits_from, "
            "knowledge_tags, execution_mode, provider_role, data_scope, "
            "formal_gate_refs, audit_status, validator_version, stale, "
            "governance_revision, legacy, legacy_from, legacy_production_mode, operator) "
            "VALUES ('typed.block.revision.persistence.v1', :b, :c, :revision_no, :h, "
            ":schema_version, :block_type, :block_category, :position, :title, :body, "
            ":difficulty, :display_hint, :kp_key, :kp_id, :kp_version, "
            ":anchor, :inherits_from, :tags, :execution_mode, :provider_role, :scope, "
            ":gate_refs, :audit_status, :validator_version, :stale, "
            ":governance_revision, :legacy, :legacy_from, :legacy_production_mode, "
            "'migration-1710-hash-algorithm-repair')"
        ),
        {
            "b": data["block_id"],
            "c": data["course_id"],
            "revision_no": int(max_revision_no) + 1,
            "h": expected_hash,
            "schema_version": data["schema_version"],
            "block_type": data["block_type"],
            "block_category": data["block_category"],
            "position": data["position"],
            "title": data["title"],
            "body": _json(data["body"]),
            "difficulty": data["difficulty"],
            "display_hint": data.get("display_hint"),
            "kp_key": data.get("knowledge_point_key"),
            "kp_id": data.get("knowledge_point_id"),
            "kp_version": data.get("knowledge_point_version"),
            "anchor": _json(data.get("canonical_source_anchor")),
            "inherits_from": _json(data.get("inherits_from")),
            "tags": _json(data.get("knowledge_tags")),
            "execution_mode": data["execution_mode"],
            "provider_role": data["provider_role"],
            "scope": data["data_scope"],
            "gate_refs": _json(data.get("formal_gate_refs") if preserve_legacy else []),
            "audit_status": data["audit_status"] if preserve_legacy else "pending",
            "validator_version": data["validator_version"],
            "stale": data["stale"],
            "governance_revision": int(data["governance_revision"]) + 1,
            "legacy": data["legacy"],
            "legacy_from": data.get("legacy_from"),
            "legacy_production_mode": data.get("legacy_production_mode"),
        },
    )
    revision_id = result.lastrowid
    if revision_id is None:
        revision_id = conn.execute(
            sa.text(
                "SELECT id FROM typed_content_block_revision "
                "WHERE block_id = :b AND revision_hash = :h"
            ),
            {"b": data["block_id"], "h": expected_hash},
        ).scalar_one()
    conn.execute(
        sa.text(
            "UPDATE typed_content_block SET active_revision_id = :rid "
            "WHERE block_id = :b"
        ),
        {"rid": revision_id, "b": data["block_id"]},
    )
    conn.execute(
        sa.text(
            "INSERT INTO typed_content_block_gate_event "
            "(block_id, revision_hash, event_type, payload) "
            "VALUES (:b, :h, 'governance_revision_bump', :payload)"
        ),
        {
            "b": data["block_id"],
            "h": expected_hash,
            "payload": _json(
                {
                    "source": "1710-schema-version-hash-repair",
                    "repaired_from_revision_id": current["revision_id"],
                    "formal_gate_refs_reset": not preserve_legacy,
                }
            ),
        },
    )


def _repair_schema_version_hashes(conn) -> None:
    """Advance active revisions made by the pre-schema-version hash algorithm."""
    from pydantic import ValidationError  # noqa: PLC0415

    from app.schemas.typed_block import TypedContentBlock  # noqa: PLC0415

    for current in _active_revision_payloads(conn):
        payload = {
            "schema_version": current["schema_version"],
            "block_id": current["revision_block_id"],
            "block_type": current["block_type"],
            "block_category": current["block_category"],
            "course_id": current["revision_course_id"],
            "position": current["position"],
            "title": current["title"],
            "body": _decode_sqlite_json(current["body"], fallback=None),
            "difficulty": current["difficulty"],
            "display_hint": current["display_hint"],
            "knowledge_point_key": current["knowledge_point_key"],
            "knowledge_point_id": current["knowledge_point_id"],
            "knowledge_point_version": current["knowledge_point_version"],
            "canonical_source_anchor": _decode_sqlite_json(
                current["canonical_source_anchor"], fallback=None
            ),
            "inherits_from": _decode_sqlite_json(current["inherits_from"], fallback=None),
            "knowledge_tags": _decode_sqlite_json(current["knowledge_tags"], fallback=[]),
            "execution_mode": current["execution_mode"],
            "provider_role": current["provider_role"],
            "data_scope": current["revision_scope"],
            "formal_gate_refs": _decode_sqlite_json(
                current["formal_gate_refs"], fallback=[]
            ),
            "audit_status": current["audit_status"],
            "validator_version": current["validator_version"],
            "stale": bool(current["stale"]),
            "governance_revision": current["governance_revision"],
            "revision_hash": current["revision_hash"],
            "legacy": bool(current["revision_legacy"]),
            "legacy_from": current["legacy_from"],
            "legacy_production_mode": current["legacy_production_mode"],
        }
        try:
            block = TypedContentBlock.model_validate(payload)
        except ValidationError as exc:
            raise RuntimeError(
                "cannot repair schema-version hash for invalid active revision "
                f"{current['stable_block_id']!r}: {exc.errors()[0]['msg']}"
            ) from exc
        _append_hash_algorithm_repair(conn, current, block)


_SQLITE_TRIGGERS: dict[str, str] = {
    "trg_typed_block_revision_identity_insert": """
        CREATE TRIGGER trg_typed_block_revision_identity_insert
        BEFORE INSERT ON typed_content_block_revision
        FOR EACH ROW
        WHEN NOT EXISTS (
            SELECT 1 FROM typed_content_block AS b
            WHERE b.block_id = NEW.block_id
              AND b.course_id = NEW.course_id
              AND b.data_scope = NEW.data_scope
              AND b.legacy = NEW.legacy
        )
        BEGIN
            SELECT RAISE(ABORT, 'typed block revision stable identity mismatch');
        END
    """,
    "trg_typed_block_revision_identity_update": """
        CREATE TRIGGER trg_typed_block_revision_identity_update
        BEFORE UPDATE OF block_id, course_id, data_scope, legacy ON typed_content_block_revision
        FOR EACH ROW
        WHEN NOT EXISTS (
            SELECT 1 FROM typed_content_block AS b
            WHERE b.block_id = NEW.block_id
              AND b.course_id = NEW.course_id
              AND b.data_scope = NEW.data_scope
              AND b.legacy = NEW.legacy
        )
        BEGIN
            SELECT RAISE(ABORT, 'typed block revision stable identity mismatch');
        END
    """,
    "trg_typed_block_active_revision_identity": """
        CREATE TRIGGER trg_typed_block_active_revision_identity
        BEFORE UPDATE OF active_revision_id ON typed_content_block
        FOR EACH ROW
        WHEN NEW.active_revision_id IS NOT NULL
         AND NOT EXISTS (
            SELECT 1 FROM typed_content_block_revision AS r
            WHERE r.id = NEW.active_revision_id
              AND r.block_id = NEW.block_id
              AND r.course_id = NEW.course_id
              AND r.data_scope = NEW.data_scope
              AND r.legacy = NEW.legacy
        )
        BEGIN
            SELECT RAISE(ABORT, 'typed block active revision identity mismatch');
        END
    """,
    "trg_typed_block_active_position_unique": """
        CREATE TRIGGER trg_typed_block_active_position_unique
        BEFORE UPDATE OF active_revision_id ON typed_content_block
        FOR EACH ROW
        WHEN NEW.active_revision_id IS NOT NULL
         AND EXISTS (
            SELECT 1
            FROM typed_content_block AS other
            JOIN typed_content_block_revision AS other_active
              ON other_active.id = other.active_revision_id
            JOIN typed_content_block_revision AS candidate
              ON candidate.id = NEW.active_revision_id
            WHERE other.course_id = NEW.course_id
              AND other.block_id != NEW.block_id
              AND other_active.position = candidate.position
        )
        BEGIN
            SELECT RAISE(ABORT, 'typed block active position already occupied in course');
        END
    """,
    "trg_typed_block_stable_identity_immutable": """
        CREATE TRIGGER trg_typed_block_stable_identity_immutable
        BEFORE UPDATE OF block_id, course_id, data_scope, legacy ON typed_content_block
        FOR EACH ROW
        WHEN NEW.block_id != OLD.block_id
          OR NEW.course_id != OLD.course_id
          OR NEW.data_scope != OLD.data_scope
          OR NEW.legacy != OLD.legacy
        BEGIN
            SELECT RAISE(ABORT, 'typed block stable identity is immutable');
        END
    """,
}


def _install_sqlite_identity_triggers(conn) -> None:
    if conn.dialect.name != "sqlite":
        return
    for statement in _SQLITE_TRIGGERS.values():
        conn.execute(sa.text(statement))


def _drop_sqlite_identity_triggers(conn) -> None:
    if conn.dialect.name != "sqlite":
        return
    for name in _SQLITE_TRIGGERS:
        conn.execute(sa.text(f"DROP TRIGGER IF EXISTS {name}"))


def _assert_no_active_position_conflicts(conn) -> None:
    """Do not hide a pre-trigger ambiguous course order behind a new trigger."""
    # SQLite exposes GROUP_CONCAT; PostgreSQL uses string_agg. The aggregate
    # shape is identical for this conflict assertion.
    if conn.dialect.name == "postgresql":
        aggregate = "string_agg(b.block_id, ',')"
    else:
        aggregate = "GROUP_CONCAT(b.block_id, ',')"
    conflicts = conn.execute(
        sa.text(
            "SELECT b.course_id, r.position, "
            f"{aggregate} AS block_ids "
            "FROM typed_content_block AS b "
            "JOIN typed_content_block_revision AS r ON r.id = b.active_revision_id "
            "GROUP BY b.course_id, r.position "
            "HAVING COUNT(*) > 1 "
            "ORDER BY b.course_id, r.position"
        )
    ).fetchall()
    if conflicts:
        detail = "; ".join(
            f"course_id={row.course_id}, position={row.position}, blocks={row.block_ids}"
            for row in conflicts
        )
        raise RuntimeError(
            "typed block active position conflicts remain after 1710 repair: " + detail
        )


def upgrade() -> None:
    conn = op.get_bind()
    _repair_1700_sqlite_json_backfill(conn)
    _repair_schema_version_hashes(conn)
    _assert_no_active_position_conflicts(conn)
    _install_sqlite_identity_triggers(conn)


def downgrade() -> None:
    # Corrected revisions remain append-only evidence. Downgrading only removes
    # the new guards; deleting repaired rows would reactivate known-corrupt 1700
    # projections and lose the audit trail.
    _drop_sqlite_identity_triggers(op.get_bind())
