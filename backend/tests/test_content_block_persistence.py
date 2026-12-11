"""Stage 9 Typed Block 持久化服务测试（content_block_persistence_service，20260803_1700）。

覆盖（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
- materialize_blocks 幂等：相同内容不重复、内容变化 append 新 revision 并更新 active；
- rollback_active_revision：A→B→A 原子回滚（指针回滚，revision 行保留）；
- evaluate_course_publishability：legacy/无证据块不可发布（fail closed）、空正式目标阻断；
- load_active_blocks 重建合同对象与物化内容一致。

运行：python -m pytest tests/test_content_block_persistence.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course
from app.models.typed_content_block import (
    TypedContentBlock as TypedContentBlockRow,
)
from app.models.typed_content_block import (
    TypedContentBlockGateEvent,
    TypedContentBlockRevision,
)
from app.models.user import UserAccount
from app.schemas.typed_block import TypedContentBlock
from app.services.content_block_revision import compute_block_revision_hash
from app.services.content_block_persistence_service import (
    evaluate_course_publishability,
    load_active_blocks,
    load_active_blocks_with_blockers,
    materialize_blocks,
    rollback_active_revision,
)
from app.services.typed_block_adapter import adapt_course_slide_to_legacy_block

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, class_=Session, future=True
)


@pytest.fixture(autouse=True)
def _db():
    Base.metadata.create_all(bind=engine)
    with TestingSessionLocal() as db:
        db.add(UserAccount(id=1, username="p", password_hash="x", role="user", status="active"))
        db.add(Course(id=1, user_id=1, title="c", domain="rag", status="draft"))
        db.commit()
    yield
    Base.metadata.drop_all(bind=engine)


def _legacy_blocks(course_id: int = 1) -> list[TypedContentBlock]:
    return [
        adapt_course_slide_to_legacy_block(
            course_id=course_id, slide_no=1, title="RAG 概览", layout_type="concept"
        )
    ]


def test_materialize_idempotent_and_append_revision() -> None:
    with TestingSessionLocal() as db:
        blocks = _legacy_blocks()
        first = materialize_blocks(db, blocks, operator="tester")
        assert first["materialized"] == 1
        block_id = blocks[0].block_id

        # 相同内容：幂等跳过（unchanged）
        again = materialize_blocks(db, blocks, operator="tester")
        assert again["unchanged"] == 1
        assert again["materialized"] == 0

        revisions = db.scalars(
            select(TypedContentBlockRevision).where(
                TypedContentBlockRevision.block_id == block_id
            )
        ).all()
        assert len(revisions) == 1  # append-only：不重复

        # 内容变化：append 新 revision 并更新 active 指针
        changed = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=1, title="RAG 概览（更新）", layout_type="concept"
        )
        updated = materialize_blocks(db, [changed], operator="tester")
        assert updated["updated"] == 1
        revisions = db.scalars(
            select(TypedContentBlockRevision)
            .where(TypedContentBlockRevision.block_id == block_id)
            .order_by(TypedContentBlockRevision.revision_no)
        ).all()
        assert len(revisions) == 2
        assert revisions[0].revision_no == 1
        assert revisions[1].revision_no == 2
        row = db.scalar(
            select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == block_id)
        )
        assert row.active_revision_id == revisions[1].id
        # active revision 内容为新标题
        active = db.get(TypedContentBlockRevision, row.active_revision_id)
        assert active.title == "RAG 概览（更新）"

        # Contract/schema evolution changes the content identity used by Stage 10
        # Scene/Action binding. An unknown version is allowed only for an explicit
        # optional presentation block, where rendering may degrade safely.
        optional_v1 = TypedContentBlock.model_validate(
            {
                "block_id": "optional-schema-1",
                "block_type": "diagram",
                "block_category": "optional_presentation",
                "course_id": 1,
                "position": 2,
                "title": "Optional schema transition",
                "body": {"block_type": "diagram", "description": "diagram"},
                "difficulty": "foundational",
                "canonical_source_anchor": {
                    "document_version_id": 1,
                    "canonical_chunk_id": 1,
                },
                "execution_mode": "real_provider",
                "provider_role": "generation",
                "data_scope": "demo",
                "audit_status": "pending",
            }
        )
        materialize_blocks(db, [optional_v1], operator="tester")
        schema_transition = optional_v1.model_copy(
            update={"schema_version": "typed.block.v2"}
        )
        schema_updated = materialize_blocks(db, [schema_transition], operator="tester")
        assert schema_updated["updated"] == 1
        revisions = db.scalars(
            select(TypedContentBlockRevision)
            .where(TypedContentBlockRevision.block_id == optional_v1.block_id)
            .order_by(TypedContentBlockRevision.revision_no)
        ).all()
        assert len(revisions) == 2
        assert revisions[-1].schema_version == "typed.block.v2"
        assert revisions[-1].revision_hash != revisions[-2].revision_hash

        required_unknown = changed.model_copy(update={"schema_version": "typed.block.v2"})
        with pytest.raises(ValueError, match="persistence-boundary validation"):
            materialize_blocks(db, [required_unknown], operator="tester")


def test_rollback_active_revision_atomic() -> None:
    with TestingSessionLocal() as db:
        block = _legacy_blocks()[0]
        materialize_blocks(db, [block], operator="tester")
        block_id = block.block_id
        rev1 = db.scalar(
            select(TypedContentBlockRevision).where(
                TypedContentBlockRevision.block_id == block_id,
                TypedContentBlockRevision.revision_no == 1,
            )
        )
        # B 版本
        changed = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=1, title="B 版", layout_type="concept"
        )
        materialize_blocks(db, [changed], operator="tester")
        rev2 = db.scalar(
            select(TypedContentBlockRevision).where(
                TypedContentBlockRevision.block_id == block_id,
                TypedContentBlockRevision.revision_no == 2,
            )
        )
        row = db.scalar(
            select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == block_id)
        )
        assert row.active_revision_id == rev2.id

        # A→B→A：回滚到 revision 1
        assert rollback_active_revision(db, block_id, rev1.revision_hash) is True
        row = db.scalar(
            select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == block_id)
        )
        assert row.active_revision_id == rev1.id
        # append-only：两行 revision 都保留
        count = len(
            db.scalars(
                select(TypedContentBlockRevision).where(
                    TypedContentBlockRevision.block_id == block_id
                )
            ).all()
        )
        assert count == 2

        # 不存在的 revision hash：fail closed，不改变指针
        assert rollback_active_revision(db, block_id, "f" * 64) is False
        row = db.scalar(
            select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == block_id)
        )
        assert row.active_revision_id == rev1.id


def test_active_positions_are_unique_per_course_across_scopes() -> None:
    """Scene order requires one active position per course, not per scope."""
    with TestingSessionLocal() as db:
        first = _legacy_blocks()[0]
        materialize_blocks(db, [first], operator="tester")
        revision_one = db.scalar(
            select(TypedContentBlockRevision).where(
                TypedContentBlockRevision.block_id == first.block_id,
                TypedContentBlockRevision.revision_no == 1,
            )
        )

        other = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=2, title="Other", layout_type="concept"
        ).model_copy(update={"data_scope": "test", "position": 1})
        with pytest.raises(ValueError, match="active position"):
            materialize_blocks(db, [other], operator="tester")

        # Make a historical position-1 revision while no other block occupies it,
        # then let a different-scope active block take that position. Rolling back
        # to the historical revision must fail closed rather than make Scene order
        # ambiguous.
        moved = first.model_copy(update={"position": 2})
        materialize_blocks(db, [moved], operator="tester")
        materialize_blocks(db, [other], operator="tester")
        assert rollback_active_revision(db, first.block_id, revision_one.revision_hash) is False


def test_historical_position_conflict_fails_closed_for_read_and_write() -> None:
    """Pre-trigger collisions cannot yield a partial Scene ordering or new writes."""
    with TestingSessionLocal() as db:
        first = _legacy_blocks()[0]
        second = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=2, title="Second", layout_type="concept"
        ).model_copy(update={"data_scope": "test", "position": 2})
        materialize_blocks(db, [first, second], operator="tester")
        second_revision = db.scalar(
            select(TypedContentBlockRevision).where(
                TypedContentBlockRevision.block_id == second.block_id
            )
        )
        # Simulate a pre-1710 database whose active rows already collide. Base
        # metadata intentionally has no SQLite trigger in this unit-test path.
        second_revision.position = 1
        db.flush()

        blocks, blockers = load_active_blocks_with_blockers(
            db, course_id=1, data_scope="demo"
        )
        assert blocks == []
        assert any("duplicate active position 1" in blocker for blocker in blockers)
        with pytest.raises(ValueError, match="historical duplicate active positions"):
            materialize_blocks(
                db,
                [
                    adapt_course_slide_to_legacy_block(
                        course_id=1, slide_no=3, title="Third", layout_type="concept"
                    )
                ],
                operator="tester",
            )
        assert rollback_active_revision(
            db, first.block_id, compute_block_revision_hash(first)
        ) is False


def test_load_active_blocks_roundtrip() -> None:
    with TestingSessionLocal() as db:
        block = _legacy_blocks()[0]
        materialize_blocks(db, [block], operator="tester")
        loaded = load_active_blocks(db, course_id=1, data_scope="demo")
        assert len(loaded) == 1
        assert loaded[0].block_id == block.block_id
        assert loaded[0].block_type == block.block_type
        assert loaded[0].body.block_type == "concept"
        assert loaded[0].legacy is True
        assert loaded[0].legacy_production_mode == "legacy_unknown"
        assert loaded[0].revision_hash is not None
        assert loaded[0].execution_mode == "unknown"


def test_evaluate_course_publishability_fail_closed() -> None:
    with TestingSessionLocal() as db:
        # 无任何持久化块：空正式目标阻断（fail closed）
        verdict = evaluate_course_publishability(db, course_id=1)
        assert verdict["course_publishable"] is False
        assert any("no persisted blocks" in b for b in verdict["course_publish_blockers"])

        # 物化 legacy 块（不可正式发布）：课程级门禁仍为 False
        materialize_blocks(db, _legacy_blocks(), operator="tester")
        verdict = evaluate_course_publishability(db, course_id=1)
        assert verdict["course_publishable"] is False
        assert any("no persisted blocks" in b for b in verdict["course_publish_blockers"])


def test_evaluate_course_publishability_goal_blocked() -> None:
    with TestingSessionLocal() as db:
        materialize_blocks(db, _legacy_blocks(), operator="tester")
        verdict = evaluate_course_publishability(
            db, course_id=1, required_goals=["rag:rag_concept"]
        )
        assert verdict["goals_covered"] is False
        assert any("rag:rag_concept" in b for b in verdict["goal_blockers"])
        assert verdict["course_publishable"] is False


def test_load_active_blocks_requires_explicit_scope_and_filters_it() -> None:
    """读取投影必须由调用方显式声明 scope，不能让 formal 读到 demo。"""
    with TestingSessionLocal() as db:
        block = _legacy_blocks()[0]
        materialize_blocks(db, [block], operator="tester")

        assert load_active_blocks(db, course_id=1, data_scope="formal") == []
        loaded = load_active_blocks(db, course_id=1, data_scope="demo")
        assert [item.block_id for item in loaded] == [block.block_id]


def test_materialize_rejects_cross_course_scope_or_legacy_identity_reuse() -> None:
    """全局稳定 block_id 只能属于首次物化的 course/scope/legacy 身份。"""
    with TestingSessionLocal() as db:
        db.add(Course(id=2, user_id=1, title="c2", domain="rag", status="draft"))
        db.flush()
        original = _legacy_blocks()[0]
        materialize_blocks(db, [original], operator="tester")

        for conflicting in (
            original.model_copy(update={"course_id": 2}),
            original.model_copy(update={"data_scope": "test"}),
            TypedContentBlock.model_validate(
                {
                    "block_id": original.block_id,
                    "block_type": "concept",
                    "block_category": "required_knowledge",
                    "course_id": 1,
                    "position": 1,
                    "title": "Non legacy conflict",
                    "body": {"block_type": "concept", "text": "text", "key_terms": []},
                    "difficulty": "foundational",
                    "knowledge_point_key": "rag:concept",
                    "knowledge_point_id": 1,
                    "knowledge_point_version": 1,
                    "canonical_source_anchor": {
                        "document_version_id": 1,
                        "canonical_chunk_id": 1,
                    },
                    "execution_mode": "real_provider",
                    "provider_role": "generation",
                    "data_scope": "demo",
                    "audit_status": "pending",
                    "legacy": False,
                }
            ),
        ):
            with pytest.raises(ValueError, match="stable identity"):
                materialize_blocks(db, [conflicting], operator="tester")


def test_load_active_blocks_rejects_cross_identity_or_tampered_hash() -> None:
    """active 指针与 revision 必须同属 block/course/scope/legacy，且 hash 要实时复算。"""
    with TestingSessionLocal() as db:
        db.add(Course(id=2, user_id=1, title="c2", domain="rag", status="draft"))
        db.flush()
        first = _legacy_blocks(course_id=1)[0]
        second = _legacy_blocks(course_id=2)[0]
        materialize_blocks(db, [first, second], operator="tester")
        first_row = db.scalar(
            select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == first.block_id)
        )
        second_row = db.scalar(
            select(TypedContentBlockRow).where(TypedContentBlockRow.block_id == second.block_id)
        )

        first_row.active_revision_id = second_row.active_revision_id
        db.flush()
        assert load_active_blocks(db, course_id=1, data_scope="demo") == []

        first_row.active_revision_id = db.scalar(
            select(TypedContentBlockRevision.id).where(
                TypedContentBlockRevision.block_id == first.block_id
            )
        )
        revision = db.get(TypedContentBlockRevision, first_row.active_revision_id)
        revision.revision_hash = "f" * 64
        db.flush()
        assert load_active_blocks(db, course_id=1, data_scope="demo") == []


def test_materialize_persists_governance_changes_without_new_content_hash() -> None:
    """audit/gate/stale 的治理变化不能被相同内容 hash 当作 unchanged 丢弃。"""
    with TestingSessionLocal() as db:
        block = _legacy_blocks()[0]
        materialize_blocks(db, [block], operator="tester")
        changed_governance = block.model_copy(
            update={
                "audit_status": "passed",
                "stale": True,
                "governance_revision": 1,
            }
        )

        result = materialize_blocks(db, [changed_governance], operator="auditor")
        assert result["governance_updated"] == 1
        revision = db.scalar(
            select(TypedContentBlockRevision).where(
                TypedContentBlockRevision.block_id == block.block_id
            )
        )
        assert revision.audit_status == "passed"
        assert revision.stale is True
        assert revision.governance_revision == 1
        events = db.scalars(
            select(TypedContentBlockGateEvent).where(
                TypedContentBlockGateEvent.block_id == block.block_id
            )
        ).all()
        assert {event.event_type for event in events} >= {
            "audit_status_change",
            "stale_change",
            "governance_revision_bump",
        }


def test_materialize_rejects_supplied_revision_hash_that_does_not_match_content() -> None:
    with TestingSessionLocal() as db:
        invalid = _legacy_blocks()[0].model_copy(update={"revision_hash": "f" * 64})
        with pytest.raises(ValueError, match="revision_hash"):
            materialize_blocks(db, [invalid], operator="tester")


def test_empty_required_goals_fail_closed_and_optional_block_degrades(monkeypatch) -> None:
    """正式课程必须声明教学目标；可选表现块失败只降级，不阻断已合格必需块。"""
    from app.services import content_block_persistence_service as persistence

    required = TypedContentBlock.model_validate(
        {
            "block_id": "formal-concept-1",
            "block_type": "concept",
            "block_category": "required_knowledge",
            "course_id": 1,
            "position": 1,
            "title": "Formal concept",
            "body": {"block_type": "concept", "text": "text", "key_terms": []},
            "difficulty": "foundational",
            "knowledge_point_key": "rag:concept",
            "knowledge_point_id": 1,
            "knowledge_point_version": 1,
            "canonical_source_anchor": {"document_version_id": 1, "canonical_chunk_id": 1},
            "execution_mode": "real_provider",
            "provider_role": "generation",
            "data_scope": "formal",
            "audit_status": "passed",
        }
    )
    optional = TypedContentBlock.model_validate(
        {
            "block_id": "formal-diagram-1",
            "block_type": "diagram",
            "block_category": "optional_presentation",
            "course_id": 1,
            "position": 2,
            "title": "Optional diagram",
            "body": {"block_type": "diagram", "description": "diagram"},
            "difficulty": "foundational",
            "canonical_source_anchor": {"document_version_id": 1, "canonical_chunk_id": 1},
            "execution_mode": "real_provider",
            "provider_role": "generation",
            "data_scope": "formal",
            "audit_status": "passed",
        }
    )

    def _publish_for_test(block, **_kwargs):
        return (block.block_category != "optional_presentation", ["optional unavailable"])

    with TestingSessionLocal() as db:
        materialize_blocks(db, [required, optional], operator="tester")
        monkeypatch.setattr(persistence, "can_publish_formal", _publish_for_test)

        empty_goals = evaluate_course_publishability(db, course_id=1, required_goals=[])
        assert empty_goals["course_publishable"] is False
        assert any("no required teaching goals" in item for item in empty_goals["goal_blockers"])

        verdict = evaluate_course_publishability(
            db, course_id=1, required_goals=["rag:concept"]
        )
        assert verdict["course_publishable"] is True
        assert verdict["degraded_blocks"] == ["formal-diagram-1"]

        monkeypatch.setattr(
            persistence,
            "can_publish_formal",
            lambda _block, **_kwargs: (False, ["required evidence unavailable"]),
        )
        blocked_goal = evaluate_course_publishability(
            db, course_id=1, required_goals=["rag:concept"]
        )
        assert blocked_goal["goals_covered"] is False
        assert any(
            "rag:concept" in item for item in blocked_goal["goal_blockers"]
        )
        assert blocked_goal["course_publishable"] is False
