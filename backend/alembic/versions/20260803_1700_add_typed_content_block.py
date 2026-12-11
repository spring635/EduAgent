"""add typed content block persistence

Revision ID: 20260803_1700
Revises: 20260803_1650
Create Date: 2026-08-03

阶段 9 Typed Block 持久化（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01 授权）：
- typed_content_block：稳定 Block 身份（block_id 全局唯一）+ active revision 指针；
- typed_content_block_revision：append-only 内容 revision（内容快照 + 治理状态）；
- typed_content_block_gate_event：治理事件（append-only）；
- 幂等回填：将既有 course_slide / practice_guide / course_test_item 回填为
  legacy 块（demo scope、不可正式发布；旧测评保留 quiz/答案/解释语义）；
- 来源 lineage 复用既有 ArtifactSourceLineage，不另造弱化来源系统；
- 保留旧表作为兼容/回滚来源；active revision 指针支持 A→B→A 原子回滚。
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260803_1700"
down_revision: str | Sequence[str] | None = "20260803_1650"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"
GATE_EVENT_TYPE_CHECK = (
    "event_type IN ('audit_status_change', 'gate_refs_change', 'stale_change', "
    "'governance_revision_bump', 'publish_attempt', 'local_update', 'backfill')"
)


def upgrade() -> None:
    op.create_table(
        "typed_content_block",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="typed.block.persistence.v1",
            nullable=False,
        ),
        sa.Column("block_id", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("active_revision_id", sa.Integer(), nullable=True),
        sa.Column("legacy", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(DATA_SCOPE_CHECK, name="ck_typed_content_block_scope"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("block_id", name="uq_typed_content_block_id"),
    )
    op.create_index(
        "ix_typed_content_block_course_id",
        "typed_content_block",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_typed_content_block_active_revision_id",
        "typed_content_block",
        ["active_revision_id"],
        unique=False,
    )

    op.create_table(
        "typed_content_block_revision",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="typed.block.revision.persistence.v1",
            nullable=False,
        ),
        sa.Column("block_id", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("revision_hash", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("block_type", sa.String(length=64), nullable=False),
        sa.Column("block_category", sa.String(length=64), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.JSON(), nullable=False),
        sa.Column("difficulty", sa.String(length=32), nullable=False),
        sa.Column("display_hint", sa.String(length=240), nullable=True),
        sa.Column("knowledge_point_key", sa.String(length=128), nullable=True),
        sa.Column("knowledge_point_id", sa.Integer(), nullable=True),
        sa.Column("knowledge_point_version", sa.Integer(), nullable=True),
        sa.Column("canonical_source_anchor", sa.JSON(), nullable=True),
        sa.Column("inherits_from", sa.JSON(), nullable=True),
        sa.Column("knowledge_tags", sa.JSON(), nullable=True),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("formal_gate_refs", sa.JSON(), nullable=True),
        sa.Column("audit_status", sa.String(length=32), nullable=False),
        sa.Column("validator_version", sa.String(length=64), nullable=False),
        sa.Column("stale", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "governance_revision",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("legacy", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("legacy_from", sa.String(length=64), nullable=True),
        sa.Column("legacy_production_mode", sa.String(length=32), nullable=True),
        sa.Column("operator", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("revision_no >= 1", name="ck_typed_block_revision_no"),
        sa.ForeignKeyConstraint(
            ["block_id"], ["typed_content_block.block_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("block_id", "revision_no", name="uq_typed_block_revision_no"),
        sa.UniqueConstraint(
            "block_id", "revision_hash", name="uq_typed_block_revision_hash"
        ),
    )
    op.create_index(
        "ix_typed_content_block_revision_block_id",
        "typed_content_block_revision",
        ["block_id"],
        unique=False,
    )
    op.create_index(
        "ix_typed_content_block_revision_course_id",
        "typed_content_block_revision",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_typed_block_revision_hash",
        "typed_content_block_revision",
        ["revision_hash"],
        unique=False,
    )

    op.create_table(
        "typed_content_block_gate_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("block_id", sa.String(length=64), nullable=False),
        sa.Column("revision_hash", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(GATE_EVENT_TYPE_CHECK, name="ck_typed_block_gate_event_type"),
        sa.ForeignKeyConstraint(
            ["block_id"], ["typed_content_block.block_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_typed_content_block_gate_event_block_id",
        "typed_content_block_gate_event",
        ["block_id"],
        unique=False,
    )
    op.create_index(
        "ix_typed_block_gate_event_block",
        "typed_content_block_gate_event",
        ["block_id", "revision_hash"],
        unique=False,
    )

    _backfill_legacy_blocks(op.get_bind())


def downgrade() -> None:
    op.drop_index(
        "ix_typed_block_gate_event_block", table_name="typed_content_block_gate_event"
    )
    op.drop_index(
        "ix_typed_content_block_gate_event_block_id",
        table_name="typed_content_block_gate_event",
    )
    op.drop_table("typed_content_block_gate_event")
    op.drop_index(
        "ix_typed_block_revision_hash", table_name="typed_content_block_revision"
    )
    op.drop_index(
        "ix_typed_content_block_revision_course_id",
        table_name="typed_content_block_revision",
    )
    op.drop_index(
        "ix_typed_content_block_revision_block_id",
        table_name="typed_content_block_revision",
    )
    op.drop_table("typed_content_block_revision")
    op.drop_index(
        "ix_typed_content_block_active_revision_id", table_name="typed_content_block"
    )
    op.drop_index("ix_typed_content_block_course_id", table_name="typed_content_block")
    op.drop_table("typed_content_block")


def _materialize_legacy_block(conn, block: object) -> None:
    """幂等物化一个 legacy 块（block_id 已存在则跳过），并记录 backfill 治理事件。"""
    import json

    block_id = block.block_id
    existing = conn.execute(
        sa.text("SELECT block_id FROM typed_content_block WHERE block_id = :b"),
        {"b": block_id},
    ).fetchone()
    if existing is not None:
        return

    from app.services.content_block_revision import compute_block_revision_hash

    revision_hash = compute_block_revision_hash(block)
    data = block.model_dump(mode="json")

    def _json(value):
        return json.dumps(value, ensure_ascii=False) if value is not None else None

    conn.execute(
        sa.text(
            "INSERT INTO typed_content_block "
            "(contract_version, block_id, course_id, data_scope, legacy) "
            "VALUES ('typed.block.persistence.v1', :b, :c, :s, :l)"
        ),
        {
            "b": block_id,
            "c": data["course_id"],
            "s": data["data_scope"],
            "l": data["legacy"],
        },
    )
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
            "VALUES ('typed.block.revision.persistence.v1', :b, :c, 1, :h, "
            ":schema_version, :block_type, :block_category, :position, :title, :body, "
            ":difficulty, :display_hint, :kp_key, :kp_id, :kp_version, "
            ":anchor, :inherits_from, :tags, :execution_mode, :provider_role, :scope, "
            ":gate_refs, :audit_status, :validator_version, :stale, :governance_revision, "
            ":legacy, :legacy_from, :legacy_production_mode, 'migration-backfill')"
        ),
        {
            "b": block_id,
            "c": data["course_id"],
            "h": revision_hash,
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
    conn.execute(
        sa.text(
            "UPDATE typed_content_block SET active_revision_id = :r WHERE block_id = :b"
        ),
        {"r": revision_id, "b": block_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO typed_content_block_gate_event "
            "(block_id, revision_hash, event_type, payload) "
            "VALUES (:b, :h, 'backfill', :p)"
        ),
        {
            "b": block_id,
            "h": revision_hash,
            "p": _json({"source": "legacy-backfill"}),
        },
    )


def _backfill_legacy_blocks(conn) -> None:
    """幂等回填 course_slide / practice_guide / course_test_item 为 legacy Typed Block。"""
    from app.services.typed_block_adapter import (
        adapt_course_slide_to_legacy_block,
        adapt_practice_guide_to_legacy_blocks,
        adapt_test_item_to_legacy_block,
    )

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
            block = adapt_course_slide_to_legacy_block(
                course_id=course_id,
                slide_no=row.slide_no,
                title=row.title,
                layout_type=row.layout_type,
                content_md=row.content_md,
            )
            _materialize_legacy_block(conn, block)

        guides = conn.execute(
            sa.text(
                "SELECT id, title, objective, steps FROM practice_guide "
                "WHERE course_id = :cid ORDER BY id"
            ),
            {"cid": course_id},
        ).fetchall()
        for row in guides:
            guide = {
                "id": row.id,
                "title": row.title,
                "objective": row.objective,
                "steps": row.steps,
            }
            for block in adapt_practice_guide_to_legacy_blocks(
                course_id=course_id, guide=guide
            ):
                _materialize_legacy_block(conn, block)

        tests = conn.execute(
            sa.text(
                "SELECT id, question, options, answer, explanation, difficulty, "
                "knowledge_tags FROM course_test_item WHERE course_id = :cid ORDER BY id"
            ),
            {"cid": course_id},
        ).fetchall()
        for row in tests:
            item = {
                "id": row.id,
                "question": row.question,
                "options": row.options,
                "answer": row.answer,
                "explanation": row.explanation,
                "difficulty": row.difficulty,
                "knowledge_tags": row.knowledge_tags,
            }
            block = adapt_test_item_to_legacy_block(course_id=course_id, item=item)
            _materialize_legacy_block(conn, block)
