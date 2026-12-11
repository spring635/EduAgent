"""Repair the Stage 9–14 identity and protocol contracts.

Revision ID: 20260808_1600
Revises: 20260807_1510
Create Date: 2026-08-08

This is the single linear reconciliation migration after the released 1510
head.  It intentionally does not rewrite the released 1100/1105 history.

The first part removes the unsafe global public Scene identity and binds
revision/action rows to an internal ``scene.id``.  The second scopes
multi-agent stable IDs to their owning task.  Later sections of this same
migration add the remaining Stage 12–14 evidence contracts; keeping them in
one revision prevents another branch-head collision.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260808_1600"
down_revision: str | Sequence[str] | None = "20260807_1510"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_NAMING = {
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


def _scalar(sql: str, **params: object) -> int:
    return int(op.get_bind().execute(sa.text(sql), params).scalar_one())


def _require_scene_backfillable(table: str) -> None:
    """Reject ambiguous or corrupt historical children before changing FKs."""
    unmatched = _scalar(
        f"""
        SELECT count(*)
        FROM {table} child
        LEFT JOIN scene parent
          ON parent.scene_id = child.scene_id
         AND parent.course_id = child.course_id
         AND parent.data_scope = child.data_scope
        WHERE parent.id IS NULL
        """
    )
    if unmatched:
        raise RuntimeError(
            f"cannot safely bind {unmatched} {table} rows to an exact scene identity"
        )
    ambiguous = _scalar(
        f"""
        SELECT count(*)
        FROM (
          SELECT child.id
          FROM {table} child
          JOIN scene parent
            ON parent.scene_id = child.scene_id
           AND parent.course_id = child.course_id
           AND parent.data_scope = child.data_scope
          GROUP BY child.id
          HAVING count(parent.id) <> 1
        ) invalid
        """
    )
    if ambiguous:
        raise RuntimeError(
            f"cannot safely bind {ambiguous} ambiguous {table} rows to a scene"
        )


def _backfill_scene_row_id(table: str) -> None:
    _require_scene_backfillable(table)
    bind = op.get_bind()
    bind.execute(
        sa.text(
            f"""
            UPDATE {table}
            SET scene_row_id = (
                SELECT parent.id
                FROM scene parent
                WHERE parent.scene_id = {table}.scene_id
                  AND parent.course_id = {table}.course_id
                  AND parent.data_scope = {table}.data_scope
            )
            WHERE scene_row_id IS NULL
            """
        )
    )
    nulls = _scalar(f"SELECT count(*) FROM {table} WHERE scene_row_id IS NULL")
    if nulls:
        raise RuntimeError(f"{table}.scene_row_id backfill left {nulls} NULL rows")


def _sqlite_upgrade_scene_contract() -> None:
    # Existing FKs in the 1800 schema were anonymous.  Naming conventions make
    # their reflected names deterministic so batch recreate can remove them.
    with op.batch_alter_table(
        "scene_revision", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint("fk_scene_revision_scene_id_scene", type_="foreignkey")
        batch.drop_constraint("uq_scene_revision_no", type_="unique")
        batch.drop_constraint("uq_scene_revision_hash", type_="unique")
        batch.create_unique_constraint(
            "uq_scene_revision_no", ["scene_row_id", "revision_no"]
        )
        batch.create_unique_constraint(
            "uq_scene_revision_hash", ["scene_row_id", "revision_hash"]
        )
        batch.alter_column("scene_row_id", existing_type=sa.Integer(), nullable=False)
        batch.create_index("ix_scene_revision_scene_row_id", ["scene_row_id"])

    with op.batch_alter_table(
        "scene_action", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint("fk_scene_action_scene_id_scene", type_="foreignkey")
        batch.drop_constraint("uq_scene_action_id_rev", type_="unique")
        batch.drop_index("ix_scene_action_rev_hash")
        batch.create_unique_constraint(
            "uq_scene_action_id_rev",
            ["scene_row_id", "action_id", "scene_revision_hash"],
        )
        batch.alter_column("scene_row_id", existing_type=sa.Integer(), nullable=False)
        batch.create_index(
            "ix_scene_action_rev_hash", ["scene_row_id", "scene_revision_hash"]
        )
        batch.create_index("ix_scene_action_scene_row_id", ["scene_row_id"])

    with op.batch_alter_table("scene", recreate="always", naming_convention=_NAMING) as batch:
        batch.drop_constraint("uq_scene_scene_id", type_="unique")
        batch.create_unique_constraint(
            "uq_scene_course_scope_id", ["course_id", "data_scope", "scene_id"]
        )
        # A parent-side unique over the complete denormalized identity makes
        # the child FK below enforce that ``scene_row_id`` and public fields
        # name the *same* Scene.  A bare FK to scene.id allowed forged child
        # rows to mix the row id of course A with the public id of course B.
        batch.create_unique_constraint(
            "uq_scene_row_identity", ["id", "scene_id", "course_id", "data_scope"]
        )

    # The parent unique must exist before SQLite can create a composite FK.
    # Use a second batch recreate rather than relying on an undocumented
    # ordering side-effect of a child table rebuild.
    with op.batch_alter_table("scene_revision", recreate="always") as batch:
        batch.create_foreign_key(
            "fk_scene_revision_scene_identity",
            "scene",
            ["scene_row_id", "scene_id", "course_id", "data_scope"],
            ["id", "scene_id", "course_id", "data_scope"],
            ondelete="CASCADE",
        )

    with op.batch_alter_table("scene_action", recreate="always") as batch:
        batch.create_foreign_key(
            "fk_scene_action_scene_identity",
            "scene",
            ["scene_row_id", "scene_id", "course_id", "data_scope"],
            ["id", "scene_id", "course_id", "data_scope"],
            ondelete="CASCADE",
        )

    with op.batch_alter_table(
        "scene_player_progress", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint("uq_scene_progress_idem", type_="unique")
        batch.drop_index("ix_scene_progress_user_scene")
        batch.create_unique_constraint(
            "uq_scene_progress_idem",
            [
                "user_id",
                "course_id",
                "data_scope",
                "scene_id",
                "scene_revision_hash",
                "generation",
                "idempotency_key",
            ],
        )
        batch.create_index(
            "ix_scene_progress_user_scene_revision",
            [
                "user_id",
                "course_id",
                "data_scope",
                "scene_id",
                "scene_revision_hash",
                "generation",
                "id",
            ],
        )


def _fk_name(table: str, columns: list[str], referred_table: str) -> str:
    inspector = sa.inspect(op.get_bind())
    for item in inspector.get_foreign_keys(table):
        if item.get("constrained_columns") == columns and item.get("referred_table") == referred_table:
            name = item.get("name")
            if name:
                return str(name)
    raise RuntimeError(f"expected foreign key {table}.{columns} -> {referred_table} not found")


def _unique_name(table: str, columns: list[str]) -> str:
    inspector = sa.inspect(op.get_bind())
    for item in inspector.get_unique_constraints(table):
        if item.get("column_names") == columns:
            name = item.get("name")
            if name:
                return str(name)
    raise RuntimeError(f"expected unique constraint {table}.{columns} not found")


def _generic_upgrade_scene_contract() -> None:
    op.drop_constraint(_fk_name("scene_revision", ["scene_id"], "scene"), "scene_revision", type_="foreignkey")
    op.drop_constraint(_unique_name("scene_revision", ["scene_id", "revision_no"]), "scene_revision", type_="unique")
    op.drop_constraint(_unique_name("scene_revision", ["scene_id", "revision_hash"]), "scene_revision", type_="unique")
    op.create_unique_constraint("uq_scene_revision_no", "scene_revision", ["scene_row_id", "revision_no"])
    op.create_unique_constraint("uq_scene_revision_hash", "scene_revision", ["scene_row_id", "revision_hash"])
    op.alter_column("scene_revision", "scene_row_id", existing_type=sa.Integer(), nullable=False)
    op.create_index("ix_scene_revision_scene_row_id", "scene_revision", ["scene_row_id"], unique=False)

    op.drop_constraint(_fk_name("scene_action", ["scene_id"], "scene"), "scene_action", type_="foreignkey")
    op.drop_constraint(_unique_name("scene_action", ["scene_id", "action_id", "scene_revision_hash"]), "scene_action", type_="unique")
    op.drop_index("ix_scene_action_rev_hash", table_name="scene_action")
    op.create_unique_constraint("uq_scene_action_id_rev", "scene_action", ["scene_row_id", "action_id", "scene_revision_hash"])
    op.alter_column("scene_action", "scene_row_id", existing_type=sa.Integer(), nullable=False)
    op.create_index("ix_scene_action_rev_hash", "scene_action", ["scene_row_id", "scene_revision_hash"], unique=False)
    op.create_index("ix_scene_action_scene_row_id", "scene_action", ["scene_row_id"], unique=False)

    op.drop_constraint(_unique_name("scene", ["scene_id"]), "scene", type_="unique")
    op.create_unique_constraint("uq_scene_course_scope_id", "scene", ["course_id", "data_scope", "scene_id"])
    op.create_unique_constraint(
        "uq_scene_row_identity",
        "scene",
        ["id", "scene_id", "course_id", "data_scope"],
    )
    op.create_foreign_key(
        "fk_scene_revision_scene_identity",
        "scene_revision",
        "scene",
        ["scene_row_id", "scene_id", "course_id", "data_scope"],
        ["id", "scene_id", "course_id", "data_scope"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_scene_action_scene_identity",
        "scene_action",
        "scene",
        ["scene_row_id", "scene_id", "course_id", "data_scope"],
        ["id", "scene_id", "course_id", "data_scope"],
        ondelete="CASCADE",
    )

    op.drop_constraint(_unique_name("scene_player_progress", ["user_id", "course_id", "scene_id", "idempotency_key"]), "scene_player_progress", type_="unique")
    op.drop_index("ix_scene_progress_user_scene", table_name="scene_player_progress")
    op.create_unique_constraint(
        "uq_scene_progress_idem",
        "scene_player_progress",
        [
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "idempotency_key",
        ],
    )
    op.create_index(
        "ix_scene_progress_user_scene_revision",
        "scene_player_progress",
        [
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "id",
        ],
        unique=False,
    )


def _upgrade_scene_contract() -> None:
    op.add_column("scene_revision", sa.Column("scene_row_id", sa.Integer(), nullable=True))
    op.add_column("scene_action", sa.Column("scene_row_id", sa.Integer(), nullable=True))
    _backfill_scene_row_id("scene_revision")
    _backfill_scene_row_id("scene_action")
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_upgrade_scene_contract()
    else:
        _generic_upgrade_scene_contract()


def _upgrade_scene_player_outbox_contract() -> None:
    """Persist Scene player intents before any LearningEvent dispatch.

    The outbox is deliberately a separate append-only table rather than a JSON
    field on progress: a failed interaction must remain retryable and auditable
    even when its synchronous dispatcher cannot write a LearningEvent.
    """
    op.create_table(
        "scene_player_event_outbox",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'scene.player.outbox.v1'"),
        ),
        sa.Column("progress_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("scene_id", sa.String(length=64), nullable=False),
        sa.Column("scene_revision_hash", sa.String(length=64), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("client_idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("idempotency_key", sa.String(length=512), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column(
            "delivery_status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column(
            "delivery_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_error", sa.String(length=1024), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_event_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("generation >= 0", name="ck_scene_player_outbox_generation"),
        sa.CheckConstraint("attempt_no >= 1", name="ck_scene_player_outbox_attempt"),
        sa.CheckConstraint(
            "delivery_attempts >= 0",
            name="ck_scene_player_outbox_delivery_attempts",
        ),
        sa.CheckConstraint(
            "data_scope IN ('test', 'demo', 'formal')",
            name="ck_scene_player_outbox_scope",
        ),
        sa.CheckConstraint(
            "delivery_status IN ('pending', 'delivering', 'delivered', 'failed')",
            name="ck_scene_player_outbox_status",
        ),
        sa.ForeignKeyConstraint(
            ["progress_id"], ["scene_player_progress.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["delivered_event_id"], ["learning_event.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("progress_id", name="uq_scene_player_outbox_progress"),
        sa.UniqueConstraint(
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "event_type",
            "client_idempotency_key",
            name="uq_scene_player_outbox_client_idem",
        ),
        sa.UniqueConstraint(
            "user_id",
            "course_id",
            "data_scope",
            "scene_id",
            "scene_revision_hash",
            "generation",
            "event_type",
            "attempt_no",
            name="uq_scene_player_outbox_attempt",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_scene_player_outbox_idem"),
    )
    op.create_index(
        "ix_scene_player_outbox_delivery",
        "scene_player_event_outbox",
        ["delivery_status", "next_attempt_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_player_event_outbox_user_id",
        "scene_player_event_outbox",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_player_event_outbox_course_id",
        "scene_player_event_outbox",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_scene_player_event_outbox_delivered_event_id",
        "scene_player_event_outbox",
        ["delivered_event_id"],
        unique=False,
    )


def _sqlite_scope_multi_agent_ids() -> None:
    changes = (
        ("multi_agent_task", "uq_multi_agent_task_idempotency", ["generation_task_id", "idempotency_key"]),
        ("multi_agent_proposal", "uq_multi_agent_proposal_id", ["task_id", "proposal_id"]),
        ("multi_agent_critique", "uq_multi_agent_critique_id", ["task_id", "critique_id"]),
        ("multi_agent_vote", "uq_multi_agent_vote_id", ["task_id", "vote_id"]),
        ("multi_agent_dispute", "uq_multi_agent_dispute_id", ["task_id", "dispute_id"]),
        ("multi_agent_arbitration", "uq_multi_agent_arbitration_id", ["task_id", "arbitration_id"]),
        ("multi_agent_revision", "uq_multi_agent_revision_id", ["task_id", "revision_id"]),
    )
    for table, constraint, columns in changes:
        with op.batch_alter_table(table, recreate="always", naming_convention=_NAMING) as batch:
            batch.drop_constraint(constraint, type_="unique")
            batch.create_unique_constraint(constraint if table != "multi_agent_task" else "uq_multi_agent_task_generation_idempotency", columns)


def _generic_scope_multi_agent_ids() -> None:
    changes = (
        ("multi_agent_task", "uq_multi_agent_task_idempotency", "uq_multi_agent_task_generation_idempotency", ["generation_task_id", "idempotency_key"]),
        ("multi_agent_proposal", "uq_multi_agent_proposal_id", "uq_multi_agent_proposal_id", ["task_id", "proposal_id"]),
        ("multi_agent_critique", "uq_multi_agent_critique_id", "uq_multi_agent_critique_id", ["task_id", "critique_id"]),
        ("multi_agent_vote", "uq_multi_agent_vote_id", "uq_multi_agent_vote_id", ["task_id", "vote_id"]),
        ("multi_agent_dispute", "uq_multi_agent_dispute_id", "uq_multi_agent_dispute_id", ["task_id", "dispute_id"]),
        ("multi_agent_arbitration", "uq_multi_agent_arbitration_id", "uq_multi_agent_arbitration_id", ["task_id", "arbitration_id"]),
        ("multi_agent_revision", "uq_multi_agent_revision_id", "uq_multi_agent_revision_id", ["task_id", "revision_id"]),
    )
    for table, old_name, new_name, columns in changes:
        op.drop_constraint(old_name, table, type_="unique")
        op.create_unique_constraint(new_name, table, columns)


def _upgrade_multi_agent_contract() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_scope_multi_agent_ids()
    else:
        _generic_scope_multi_agent_ids()


def _upgrade_multi_agent_runtime_contract() -> None:
    """Persist the Stage 4-fenced multi-agent execution bridge.

    The Stage 4 GenerationTask remains the sole holder of the lease token.
    These rows intentionally retain only the observed epoch, checkpoint
    sequence, and append-only trace hashes so recovery must acquire a fresh
    server-owned guard instead of replaying a secret.
    """
    op.create_table(
        "multi_agent_runtime_execution",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("multi_agent_task_id", sa.Integer(), nullable=False),
        sa.Column("generation_task_id", sa.Integer(), nullable=False),
        sa.Column("checkpoint_stage_code", sa.String(length=64), nullable=False),
        sa.Column("checkpoint_sequence", sa.Integer(), nullable=False),
        sa.Column("lease_epoch", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column(
            "last_checkpoint_sequence",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("checkpoint_hash", sa.String(length=64), nullable=True),
        sa.Column("resume_cursor", sa.JSON(), nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_reason", sa.String(length=128), nullable=True),
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "state IN ('running', 'checkpointed', 'cancel_requested', 'cancelled', 'failed')",
            name="ck_multi_agent_runtime_execution_state",
        ),
        sa.CheckConstraint(
            "checkpoint_sequence >= 1",
            name="ck_multi_agent_runtime_execution_stage_sequence",
        ),
        sa.CheckConstraint(
            "lease_epoch >= 1",
            name="ck_multi_agent_runtime_execution_lease_epoch",
        ),
        sa.CheckConstraint(
            "last_checkpoint_sequence >= 0",
            name="ck_multi_agent_runtime_execution_last_checkpoint_sequence",
        ),
        sa.ForeignKeyConstraint(
            ["multi_agent_task_id"], ["multi_agent_task.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["generation_task_id"], ["generation_task.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "multi_agent_task_id", name="uq_multi_agent_runtime_execution_task"
        ),
        sa.UniqueConstraint(
            "generation_task_id",
            "checkpoint_stage_code",
            "checkpoint_sequence",
            name="uq_multi_agent_runtime_execution_generation_checkpoint",
        ),
    )
    op.create_index(
        "ix_multi_agent_runtime_execution_generation_state",
        "multi_agent_runtime_execution",
        ["generation_task_id", "state"],
        unique=False,
    )
    op.create_table(
        "multi_agent_runtime_checkpoint",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("execution_id", sa.Integer(), nullable=False),
        sa.Column("generation_task_id", sa.Integer(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("lease_epoch", sa.Integer(), nullable=False),
        sa.Column("protocol_state", sa.String(length=32), nullable=False),
        sa.Column("current_round", sa.Integer(), nullable=False),
        sa.Column("budget_used", sa.Integer(), nullable=False),
        sa.Column("budget_limit", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "sequence >= 1", name="ck_multi_agent_runtime_checkpoint_sequence"
        ),
        sa.CheckConstraint(
            "lease_epoch >= 1", name="ck_multi_agent_runtime_checkpoint_lease_epoch"
        ),
        sa.CheckConstraint(
            "current_round >= 0", name="ck_multi_agent_runtime_checkpoint_round"
        ),
        sa.CheckConstraint(
            "budget_used >= 0 AND budget_limit >= 0 AND budget_used <= budget_limit",
            name="ck_multi_agent_runtime_checkpoint_budget",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["multi_agent_runtime_execution.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["generation_task_id"], ["generation_task.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "execution_id",
            "sequence",
            name="uq_multi_agent_runtime_checkpoint_sequence",
        ),
    )
    op.create_index(
        "ix_multi_agent_runtime_checkpoint_generation_execution",
        "multi_agent_runtime_checkpoint",
        ["generation_task_id", "execution_id"],
        unique=False,
    )


def _backfill_content_release_revisions() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, knowledge_base_id, data_scope FROM content_release "
            "ORDER BY knowledge_base_id, data_scope, published_at, id"
        )
    ).fetchall()
    current_scope: tuple[str, str] | None = None
    revision_no = 0
    for row in rows:
        scope = (str(row.knowledge_base_id), str(row.data_scope))
        if scope != current_scope:
            current_scope = scope
            revision_no = 0
        revision_no += 1
        bind.execute(
            sa.text("UPDATE content_release SET release_revision = :revision WHERE id = :id"),
            {"revision": revision_no, "id": row.id},
        )


def _upgrade_content_release_contract() -> None:
    op.add_column(
        "content_release", sa.Column("release_revision", sa.Integer(), nullable=True)
    )
    _backfill_content_release_revisions()
    if op.get_bind().dialect.name == "sqlite":
        # 1100 gave every release constraint an explicit canonical name.  Do
        # not apply our generic naming convention while rebuilding this
        # historical table: Alembic would turn e.g.
        # ``ck_content_release_status`` into
        # ``ck_content_release_ck_content_release_status``.  That physical
        # shape is not the released 1100 contract and would make the strict
        # 1105 reconciliation reject a legitimate head -> 1100 -> head
        # roundtrip.
        with op.batch_alter_table(
            "content_release", recreate="always"
        ) as batch:
            batch.alter_column(
                "release_revision", existing_type=sa.Integer(), nullable=False
            )
            batch.create_unique_constraint(
                "uq_content_release_scope_identity",
                ["id", "knowledge_base_id", "data_scope"],
            )
            batch.create_unique_constraint(
                "uq_content_release_scope_revision",
                ["knowledge_base_id", "data_scope", "release_revision"],
            )
            batch.create_check_constraint(
                "ck_content_release_revision", "release_revision >= 1"
            )
    else:
        op.alter_column(
            "content_release", "release_revision", existing_type=sa.Integer(), nullable=False
        )
        op.create_unique_constraint(
            "uq_content_release_scope_identity",
            "content_release",
            ["id", "knowledge_base_id", "data_scope"],
        )
        op.create_unique_constraint(
            "uq_content_release_scope_revision",
            "content_release",
            ["knowledge_base_id", "data_scope", "release_revision"],
        )
        op.create_check_constraint(
            "ck_content_release_revision", "content_release", "release_revision >= 1"
        )

    op.create_table(
        "content_release_pointer",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("active_release_id", sa.Integer(), nullable=True),
        sa.Column("revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("data_scope IN ('test', 'demo', 'formal')", name="ck_content_release_pointer_scope"),
        sa.CheckConstraint("revision >= 0", name="ck_content_release_pointer_revision"),
        sa.ForeignKeyConstraint(
            ["active_release_id", "knowledge_base_id", "data_scope"],
            [
                "content_release.id",
                "content_release.knowledge_base_id",
                "content_release.data_scope",
            ],
            name="fk_content_release_pointer_active_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("knowledge_base_id", "data_scope", name="uq_content_release_pointer_scope"),
    )
    op.create_index(
        "ix_content_release_pointer_active",
        "content_release_pointer",
        ["active_release_id"],
        unique=False,
    )

    # A historical status row is not sufficient to make data current.  If old
    # code left more than one `published` row, retain every row but expose no
    # active pointer until an administrator creates a new CAS release.
    bind = op.get_bind()
    scopes = bind.execute(
        sa.text(
            "SELECT DISTINCT knowledge_base_id, data_scope FROM content_release "
            "ORDER BY knowledge_base_id, data_scope"
        )
    ).fetchall()
    for row in scopes:
        active_ids = [
            int(value)
            for value in bind.execute(
                sa.text(
                    "SELECT id FROM content_release WHERE knowledge_base_id = :kb "
                    "AND data_scope = :scope AND status = 'published' ORDER BY release_revision"
                ),
                {"kb": row.knowledge_base_id, "scope": row.data_scope},
            ).scalars()
        ]
        active_release_id = active_ids[0] if len(active_ids) == 1 else None
        bind.execute(
            sa.text(
                "INSERT INTO content_release_pointer "
                "(knowledge_base_id, data_scope, active_release_id, revision) "
                "VALUES (:kb, :scope, :active_id, 0)"
            ),
            {"kb": row.knowledge_base_id, "scope": row.data_scope, "active_id": active_release_id},
        )


def _upgrade_eval_evidence_contract() -> None:
    op.create_table(
        "eval_split_reservation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dataset_version_id", sa.Integer(), nullable=False),
        sa.Column("split", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("reserved_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("split IN ('development', 'holdout')", name="ck_eval_split_reservation_split"),
        sa.CheckConstraint("status IN ('RESERVED', 'COMPLETED', 'FAILED', 'TAINTED')", name="ck_eval_split_reservation_status"),
        sa.CheckConstraint("length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)", name="ck_eval_split_reservation_candidate_sha"),
        sa.ForeignKeyConstraint(["dataset_version_id"], ["eval_dataset_version.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_eval_split_reservation_run_id"),
    )
    op.create_index("ix_eval_split_reservation_dataset_version_id", "eval_split_reservation", ["dataset_version_id"], unique=False)
    op.create_index(
        "uq_eval_split_reservation_holdout_once",
        "eval_split_reservation",
        ["dataset_version_id", "split"],
        unique=True,
        sqlite_where=sa.text("split = 'holdout'"),
        postgresql_where=sa.text("split = 'holdout'"),
    )
    op.create_table(
        "eval_run_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("eval_run_id", sa.Integer(), nullable=False),
        sa.Column("evidence_kind", sa.String(length=64), nullable=False),
        sa.Column("evidence_version", sa.String(length=64), nullable=False),
        sa.Column("canonical_report_json", sa.JSON(), nullable=False),
        sa.Column("report_sha256", sa.String(length=64), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("observation_receipt_sha256", sa.String(length=64), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("freeze_sha256", sa.String(length=64), nullable=False),
        sa.Column("config_sha256", sa.String(length=64), nullable=False),
        sa.Column("input_sha256", sa.String(length=64), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("reservation_run_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(report_sha256) = 64 AND report_sha256 = lower(report_sha256)", name="ck_eval_run_evidence_report_sha"),
        sa.CheckConstraint("length(observation_receipt_sha256) = 64 AND observation_receipt_sha256 = lower(observation_receipt_sha256)", name="ck_eval_run_evidence_observation_receipt_sha"),
        sa.CheckConstraint("length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)", name="ck_eval_run_evidence_candidate_sha"),
        sa.CheckConstraint("length(dataset_sha256) = 64 AND dataset_sha256 = lower(dataset_sha256)", name="ck_eval_run_evidence_dataset_sha"),
        sa.CheckConstraint("length(freeze_sha256) = 64 AND freeze_sha256 = lower(freeze_sha256)", name="ck_eval_run_evidence_freeze_sha"),
        sa.CheckConstraint("length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)", name="ck_eval_run_evidence_config_sha"),
        sa.CheckConstraint("length(input_sha256) = 64 AND input_sha256 = lower(input_sha256)", name="ck_eval_run_evidence_input_sha"),
        sa.ForeignKeyConstraint(["eval_run_id"], ["eval_run.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reservation_run_id"], ["eval_split_reservation.run_id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("eval_run_id", name="uq_eval_run_evidence_run"),
        sa.UniqueConstraint("report_sha256", name="uq_eval_run_evidence_report_sha"),
    )
    op.create_index("ix_eval_run_evidence_eval_run_id", "eval_run_evidence", ["eval_run_id"], unique=False)
    op.create_index("ix_eval_run_evidence_reservation_run_id", "eval_run_evidence", ["reservation_run_id"], unique=False)


def _upgrade_export_artifact_contract() -> None:
    additions = (
        ("storage_key", sa.String(length=512), True),
        ("data_scope", sa.String(length=16), True),
        ("consent_event_id", sa.Integer(), True),
        ("revoked_by_consent_event_id", sa.Integer(), True),
        ("revoked_at", sa.DateTime(timezone=True), True),
        ("integrity_checked_at", sa.DateTime(timezone=True), True),
        ("lifecycle_status", sa.String(length=32), True),
        ("deletion_attempts", sa.Integer(), False),
        ("last_deletion_attempt_at", sa.DateTime(timezone=True), True),
        ("deletion_failure_code", sa.String(length=64), True),
    )
    for name, column_type, nullable in additions:
        kwargs: dict[str, object] = {"nullable": nullable}
        if name == "deletion_attempts":
            kwargs["server_default"] = sa.text("0")
        op.add_column("export_artifact", sa.Column(name, column_type, **kwargs))
    if op.get_bind().dialect.name == "sqlite":
        # All existing export checks are explicitly named.  Supplying the
        # generic naming convention here would rename them during reflection
        # (and make a legitimate 1105 table look as if it had no status check).
        with op.batch_alter_table("export_artifact", recreate="always") as batch:
            batch.drop_constraint("ck_export_artifact_status", type_="check")
            batch.create_check_constraint(
                "ck_export_artifact_status",
                "status IN ('generated', 'failed', 'deleted', 'deletion_failed')",
            )
            batch.create_check_constraint(
                "ck_export_artifact_scope",
                "data_scope IS NULL OR data_scope IN ('formal', 'demo', 'test')",
            )
            batch.create_check_constraint(
                "ck_export_artifact_lifecycle",
                "lifecycle_status IS NULL OR lifecycle_status IN "
                "('active', 'generation_failed', 'expired', 'consent_revoked', 'deleted', 'deletion_failed')",
            )
            batch.create_check_constraint(
                "ck_export_artifact_deletion_attempts", "deletion_attempts >= 0"
            )
            batch.create_unique_constraint(
                "uq_export_artifact_storage_key", ["storage_key"]
            )
            batch.create_foreign_key(
                "fk_export_artifact_consent_event_id_tts_consent",
                "tts_consent",
                ["consent_event_id"],
                ["id"],
                ondelete="SET NULL",
            )
            batch.create_foreign_key(
                "fk_export_artifact_revoked_by_consent_event_id_tts_consent",
                "tts_consent",
                ["revoked_by_consent_event_id"],
                ["id"],
                ondelete="SET NULL",
            )
    else:
        op.drop_constraint("ck_export_artifact_status", "export_artifact", type_="check")
        op.create_check_constraint(
            "ck_export_artifact_status",
            "export_artifact",
            "status IN ('generated', 'failed', 'deleted', 'deletion_failed')",
        )
        op.create_check_constraint(
            "ck_export_artifact_scope",
            "export_artifact",
            "data_scope IS NULL OR data_scope IN ('formal', 'demo', 'test')",
        )
        op.create_check_constraint(
            "ck_export_artifact_lifecycle",
            "export_artifact",
            "lifecycle_status IS NULL OR lifecycle_status IN "
            "('active', 'generation_failed', 'expired', 'consent_revoked', 'deleted', 'deletion_failed')",
        )
        op.create_check_constraint(
            "ck_export_artifact_deletion_attempts", "export_artifact", "deletion_attempts >= 0"
        )
        op.create_unique_constraint(
            "uq_export_artifact_storage_key", "export_artifact", ["storage_key"]
        )
        op.create_foreign_key(
            "fk_export_artifact_consent_event_id_tts_consent",
            "export_artifact",
            "tts_consent",
            ["consent_event_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_foreign_key(
            "fk_export_artifact_revoked_by_consent_event_id_tts_consent",
            "export_artifact",
            "tts_consent",
            ["revoked_by_consent_event_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_export_artifact_data_scope", "export_artifact", ["data_scope"], unique=False)
    op.create_index("ix_export_artifact_consent_event_id", "export_artifact", ["consent_event_id"], unique=False)
    op.create_index("ix_export_artifact_revoked_by_consent_event_id", "export_artifact", ["revoked_by_consent_event_id"], unique=False)
    op.create_index("ix_export_artifact_lifecycle_status", "export_artifact", ["lifecycle_status"], unique=False)
    op.create_index("ix_export_artifact_course_scope", "export_artifact", ["course_id", "data_scope"], unique=False)

    op.create_table(
        "artifact_deletion_attempt",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("artifact_id", sa.Integer(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("requested_by_consent_event_id", sa.Integer(), nullable=True),
        sa.Column("reason_code", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("attempt_no >= 1", name="ck_artifact_deletion_attempt_no"),
        sa.CheckConstraint("status IN ('requested', 'completed', 'failed')", name="ck_artifact_deletion_attempt_status"),
        sa.ForeignKeyConstraint(["artifact_id"], ["export_artifact.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by_consent_event_id"], ["tts_consent.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artifact_id", "attempt_no", name="uq_artifact_deletion_attempt_number"),
    )
    op.create_index("ix_artifact_deletion_attempt_artifact_id", "artifact_deletion_attempt", ["artifact_id"], unique=False)
    op.create_index("ix_artifact_deletion_attempt_requested_by_consent_event_id", "artifact_deletion_attempt", ["requested_by_consent_event_id"], unique=False)
    op.create_index("ix_artifact_deletion_attempt_artifact", "artifact_deletion_attempt", ["artifact_id", "attempted_at"], unique=False)


def _upgrade_pbl_contract() -> None:
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("pbl_template", recreate="always", naming_convention=_NAMING) as batch:
            batch.drop_constraint("uq_pbl_template_id", type_="unique")
            batch.create_unique_constraint(
                "uq_pbl_template_course_id_version",
                ["course_id", "template_id", "ruleset_version"],
            )
    else:
        op.drop_constraint("uq_pbl_template_id", "pbl_template", type_="unique")
        op.create_unique_constraint(
            "uq_pbl_template_course_id_version",
            "pbl_template",
            ["course_id", "template_id", "ruleset_version"],
        )

    op.create_table(
        "pbl_evidence_decision",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("decision_key", sa.String(length=128), nullable=False),
        sa.Column("decision_revision", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decision_sha256", sa.String(length=64), nullable=False),
        sa.Column("decided_by_user_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('approved', 'revoked')", name="ck_pbl_evidence_decision_status"),
        sa.CheckConstraint("decision_revision >= 1", name="ck_pbl_evidence_decision_revision"),
        sa.CheckConstraint("data_scope IN ('formal', 'demo', 'test')", name="ck_pbl_evidence_decision_scope"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["decided_by_user_id"], ["user_account.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("decision_key", "decision_revision", name="uq_pbl_evidence_decision_revision"),
    )
    op.create_index("ix_pbl_evidence_decision_course_id", "pbl_evidence_decision", ["course_id"], unique=False)
    op.create_index("ix_pbl_evidence_decision_decided_by_user_id", "pbl_evidence_decision", ["decided_by_user_id"], unique=False)
    op.create_index("ix_pbl_evidence_decision_course_scope", "pbl_evidence_decision", ["course_id", "data_scope"], unique=False)
    op.create_table(
        "pbl_evaluation_evidence_binding",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pbl_evaluation_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("approved_mapping_id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("source_lineage_id", sa.Integer(), nullable=True),
        sa.Column("mapping_version", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("bound_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('approved', 'revoked')", name="ck_pbl_evaluation_evidence_binding_status"),
        sa.CheckConstraint("mapping_version >= 1", name="ck_pbl_evaluation_evidence_binding_mapping_version"),
        sa.CheckConstraint("data_scope IN ('formal', 'demo', 'test')", name="ck_pbl_evaluation_evidence_binding_scope"),
        sa.ForeignKeyConstraint(["pbl_evaluation_id"], ["pbl_evaluation.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_mapping_id"], ["course_knowledge_point_mapping.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["decision_id"], ["pbl_evidence_decision.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_lineage_id"], ["artifact_source_lineage.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("pbl_evaluation_id", name="uq_pbl_evaluation_evidence_binding_eval"),
    )
    for name, columns in (
        ("ix_pbl_evaluation_evidence_binding_pbl_evaluation_id", ["pbl_evaluation_id"]),
        ("ix_pbl_evaluation_evidence_binding_course_id", ["course_id"]),
        ("ix_pbl_evaluation_evidence_binding_approved_mapping_id", ["approved_mapping_id"]),
        ("ix_pbl_evaluation_evidence_binding_decision_id", ["decision_id"]),
        ("ix_pbl_evaluation_evidence_binding_source_lineage_id", ["source_lineage_id"]),
        ("ix_pbl_evaluation_evidence_binding_course_scope", ["course_id", "data_scope"]),
    ):
        op.create_index(name, "pbl_evaluation_evidence_binding", columns, unique=False)


def _upgrade_storm_contract() -> None:
    op.create_table(
        "course_knowledge_binding",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("knowledge_base_version", sa.String(length=255), nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=False),
        sa.Column("binding_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("bound_by_user_id", sa.Integer(), nullable=True),
        sa.Column("bound_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("data_scope IN ('formal', 'demo', 'test')", name="ck_course_knowledge_binding_scope"),
        sa.CheckConstraint("status IN ('active', 'retired')", name="ck_course_knowledge_binding_status"),
        sa.CheckConstraint("binding_version >= 1", name="ck_course_knowledge_binding_version"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_version.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["bound_by_user_id"], ["user_account.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("course_id", "data_scope", "binding_version", name="uq_course_knowledge_binding_version"),
    )
    op.create_index("ix_course_knowledge_binding_course_id", "course_knowledge_binding", ["course_id"], unique=False)
    op.create_index("ix_course_knowledge_binding_index_version_id", "course_knowledge_binding", ["index_version_id"], unique=False)
    op.create_index("ix_course_knowledge_binding_bound_by_user_id", "course_knowledge_binding", ["bound_by_user_id"], unique=False)
    op.create_index(
        "uq_course_knowledge_binding_active_scope",
        "course_knowledge_binding",
        ["course_id", "data_scope"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "storm_research_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_uuid", sa.String(length=64), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("course_knowledge_binding_id", sa.Integer(), nullable=True),
        sa.Column("topic", sa.String(length=200), nullable=False),
        sa.Column("topic_sha256", sa.String(length=64), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("provider_calls", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("estimated_cost_micros", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("fallback_used", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("fallback_reason", sa.String(length=128), nullable=True),
        sa.Column("knowledge_insufficient", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("artifact_id", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("data_scope IN ('formal', 'demo', 'test')", name="ck_storm_research_run_scope"),
        sa.CheckConstraint("execution_mode IN ('offline_rule', 'local_llm')", name="ck_storm_research_run_execution_mode"),
        sa.CheckConstraint("provider_role IN ('none', 'generation')", name="ck_storm_research_run_provider_role"),
        sa.CheckConstraint("status IN ('completed', 'failed', 'knowledge_insufficient')", name="ck_storm_research_run_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_storm_research_run_attempts"),
        sa.CheckConstraint("provider_calls >= 0", name="ck_storm_research_run_calls"),
        sa.CheckConstraint("estimated_cost_micros >= 0", name="ck_storm_research_run_cost"),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["course_knowledge_binding_id"], ["course_knowledge_binding.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["artifact_id"], ["export_artifact.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_uuid", name="uq_storm_research_run_uuid"),
    )
    for name, columns in (
        ("ix_storm_research_run_course_id", ["course_id"]),
        ("ix_storm_research_run_course_knowledge_binding_id", ["course_knowledge_binding_id"]),
        ("ix_storm_research_run_artifact_id", ["artifact_id"]),
        ("ix_storm_research_run_course_scope", ["course_id", "data_scope", "started_at"]),
    ):
        op.create_index(name, "storm_research_run", columns, unique=False)
    op.create_table(
        "storm_claim_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("storm_run_id", sa.Integer(), nullable=False),
        sa.Column("section_index", sa.Integer(), nullable=False),
        sa.Column("claim_index", sa.Integer(), nullable=False),
        sa.Column("claim_text_sha256", sa.String(length=64), nullable=False),
        sa.Column("canonical_chunk_id", sa.Integer(), nullable=False),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=False),
        sa.Column("verification_status", sa.String(length=16), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("section_index >= 0", name="ck_storm_claim_evidence_section"),
        sa.CheckConstraint("claim_index >= 0", name="ck_storm_claim_evidence_claim"),
        sa.CheckConstraint("verification_status IN ('verified', 'unverified')", name="ck_storm_claim_evidence_status"),
        sa.ForeignKeyConstraint(["storm_run_id"], ["storm_research_run.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["canonical_chunk_id"], ["canonical_chunk.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_version.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_version.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storm_run_id", "section_index", "claim_index", "canonical_chunk_id", name="uq_storm_claim_evidence_claim_chunk"),
    )
    for name, columns in (
        ("ix_storm_claim_evidence_storm_run_id", ["storm_run_id"]),
        ("ix_storm_claim_evidence_canonical_chunk_id", ["canonical_chunk_id"]),
        ("ix_storm_claim_evidence_document_version_id", ["document_version_id"]),
        ("ix_storm_claim_evidence_index_version_id", ["index_version_id"]),
        ("ix_storm_claim_evidence_run", ["storm_run_id", "section_index", "claim_index"]),
    ):
        op.create_index(name, "storm_claim_evidence", columns, unique=False)


def upgrade() -> None:
    _upgrade_scene_contract()
    _upgrade_scene_player_outbox_contract()
    _upgrade_multi_agent_contract()
    _upgrade_multi_agent_runtime_contract()
    _upgrade_content_release_contract()
    _upgrade_eval_evidence_contract()
    _upgrade_export_artifact_contract()
    _upgrade_pbl_contract()
    _upgrade_storm_contract()


def _require_empty(table: str, *, reason: str) -> None:
    """Refuse a downgrade that would silently delete append-only evidence."""
    count = _scalar(f"SELECT count(*) FROM {table}")
    if count:
        raise RuntimeError(
            f"cannot downgrade: {table} contains {count} rows ({reason})"
        )


def _downgrade_storm_contract() -> None:
    # These tables have no representation in 1510.  Losing research lineage
    # on a downgrade would be worse than stopping an operator with a precise
    # recovery instruction, so only an empty ledger may be removed.
    _require_empty("storm_claim_evidence", reason="append-only STORM claim evidence")
    _require_empty("storm_research_run", reason="STORM research runs")
    _require_empty("course_knowledge_binding", reason="course knowledge bindings")
    for name in (
        "ix_storm_claim_evidence_run",
        "ix_storm_claim_evidence_index_version_id",
        "ix_storm_claim_evidence_document_version_id",
        "ix_storm_claim_evidence_canonical_chunk_id",
        "ix_storm_claim_evidence_storm_run_id",
    ):
        op.drop_index(name, table_name="storm_claim_evidence")
    op.drop_table("storm_claim_evidence")
    for name in (
        "ix_storm_research_run_course_scope",
        "ix_storm_research_run_artifact_id",
        "ix_storm_research_run_course_knowledge_binding_id",
        "ix_storm_research_run_course_id",
    ):
        op.drop_index(name, table_name="storm_research_run")
    op.drop_table("storm_research_run")
    for name in (
        "uq_course_knowledge_binding_active_scope",
        "ix_course_knowledge_binding_bound_by_user_id",
        "ix_course_knowledge_binding_index_version_id",
        "ix_course_knowledge_binding_course_id",
    ):
        op.drop_index(name, table_name="course_knowledge_binding")
    op.drop_table("course_knowledge_binding")


def _downgrade_pbl_contract() -> None:
    _require_empty(
        "pbl_evaluation_evidence_binding",
        reason="approved PBL evaluation evidence bindings",
    )
    _require_empty("pbl_evidence_decision", reason="append-only PBL decisions")
    for name in (
        "ix_pbl_evaluation_evidence_binding_course_scope",
        "ix_pbl_evaluation_evidence_binding_source_lineage_id",
        "ix_pbl_evaluation_evidence_binding_decision_id",
        "ix_pbl_evaluation_evidence_binding_approved_mapping_id",
        "ix_pbl_evaluation_evidence_binding_course_id",
        "ix_pbl_evaluation_evidence_binding_pbl_evaluation_id",
    ):
        op.drop_index(name, table_name="pbl_evaluation_evidence_binding")
    op.drop_table("pbl_evaluation_evidence_binding")
    for name in (
        "ix_pbl_evidence_decision_course_scope",
        "ix_pbl_evidence_decision_decided_by_user_id",
        "ix_pbl_evidence_decision_course_id",
    ):
        op.drop_index(name, table_name="pbl_evidence_decision")
    op.drop_table("pbl_evidence_decision")

    duplicates = _scalar(
        "SELECT count(*) FROM ("
        "SELECT template_id FROM pbl_template GROUP BY template_id HAVING count(*) > 1"
        ") duplicate_template"
    )
    if duplicates:
        raise RuntimeError(
            "cannot downgrade: pbl_template.template_id is no longer globally unique"
        )
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("pbl_template", recreate="always") as batch:
            batch.drop_constraint(
                "uq_pbl_template_course_id_version", type_="unique"
            )
            batch.create_unique_constraint("uq_pbl_template_id", ["template_id"])
    else:
        op.drop_constraint(
            "uq_pbl_template_course_id_version", "pbl_template", type_="unique"
        )
        op.create_unique_constraint(
            "uq_pbl_template_id", "pbl_template", ["template_id"]
        )


def _downgrade_export_artifact_contract() -> None:
    _require_empty(
        "artifact_deletion_attempt",
        reason="append-only artifact deletion attempts",
    )
    unsupported = _scalar(
        "SELECT count(*) FROM export_artifact WHERE status = 'deletion_failed'"
    )
    if unsupported:
        raise RuntimeError(
            "cannot downgrade: export_artifact status deletion_failed is not representable in 1510"
        )
    for name in (
        "ix_artifact_deletion_attempt_artifact",
        "ix_artifact_deletion_attempt_requested_by_consent_event_id",
        "ix_artifact_deletion_attempt_artifact_id",
    ):
        op.drop_index(name, table_name="artifact_deletion_attempt")
    op.drop_table("artifact_deletion_attempt")
    for name in (
        "ix_export_artifact_course_scope",
        "ix_export_artifact_lifecycle_status",
        "ix_export_artifact_revoked_by_consent_event_id",
        "ix_export_artifact_consent_event_id",
        "ix_export_artifact_data_scope",
    ):
        op.drop_index(name, table_name="export_artifact")
    columns = (
        "storage_key",
        "data_scope",
        "consent_event_id",
        "revoked_by_consent_event_id",
        "revoked_at",
        "integrity_checked_at",
        "lifecycle_status",
        "deletion_attempts",
        "last_deletion_attempt_at",
        "deletion_failure_code",
    )
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("export_artifact", recreate="always") as batch:
            batch.drop_constraint(
                "fk_export_artifact_revoked_by_consent_event_id_tts_consent",
                type_="foreignkey",
            )
            batch.drop_constraint(
                "fk_export_artifact_consent_event_id_tts_consent",
                type_="foreignkey",
            )
            batch.drop_constraint(
                "uq_export_artifact_storage_key", type_="unique"
            )
            batch.drop_constraint("ck_export_artifact_deletion_attempts", type_="check")
            batch.drop_constraint("ck_export_artifact_lifecycle", type_="check")
            batch.drop_constraint("ck_export_artifact_scope", type_="check")
            batch.drop_constraint("ck_export_artifact_status", type_="check")
            batch.create_check_constraint(
                "ck_export_artifact_status",
                "status IN ('generated', 'failed', 'deleted')",
            )
            for column in columns:
                batch.drop_column(column)
    else:
        op.drop_constraint(
            "fk_export_artifact_revoked_by_consent_event_id_tts_consent",
            "export_artifact",
            type_="foreignkey",
        )
        op.drop_constraint(
            "fk_export_artifact_consent_event_id_tts_consent",
            "export_artifact",
            type_="foreignkey",
        )
        op.drop_constraint(
            "uq_export_artifact_storage_key", "export_artifact", type_="unique"
        )
        op.drop_constraint(
            "ck_export_artifact_deletion_attempts", "export_artifact", type_="check"
        )
        op.drop_constraint(
            "ck_export_artifact_lifecycle", "export_artifact", type_="check"
        )
        op.drop_constraint("ck_export_artifact_scope", "export_artifact", type_="check")
        op.drop_constraint("ck_export_artifact_status", "export_artifact", type_="check")
        op.create_check_constraint(
            "ck_export_artifact_status",
            "export_artifact",
            "status IN ('generated', 'failed', 'deleted')",
        )
        for column in columns:
            op.drop_column("export_artifact", column)


def _downgrade_eval_evidence_contract() -> None:
    _require_empty("eval_run_evidence", reason="canonical eval evidence ledger")
    _require_empty("eval_split_reservation", reason="eval split reservations")
    op.drop_index("ix_eval_run_evidence_reservation_run_id", table_name="eval_run_evidence")
    op.drop_index("ix_eval_run_evidence_eval_run_id", table_name="eval_run_evidence")
    op.drop_table("eval_run_evidence")
    op.drop_index(
        "uq_eval_split_reservation_holdout_once",
        table_name="eval_split_reservation",
    )
    op.drop_index(
        "ix_eval_split_reservation_dataset_version_id",
        table_name="eval_split_reservation",
    )
    op.drop_table("eval_split_reservation")


def _downgrade_content_release_contract() -> None:
    # The pointer is derived state but cannot be faithfully represented by the
    # 1510 release rows when it names an active immutable revision.  Do not
    # silently publish a different historical row on an old binary.
    active_pointers = _scalar(
        "SELECT count(*) FROM content_release_pointer "
        "WHERE active_release_id IS NOT NULL"
    )
    if active_pointers:
        raise RuntimeError(
            "cannot downgrade: active content release pointers are not representable in 1510"
        )
    op.drop_index(
        "ix_content_release_pointer_active", table_name="content_release_pointer"
    )
    op.drop_table("content_release_pointer")
    if op.get_bind().dialect.name == "sqlite":
        # Normalize the exact five released 1100 names on the way out.  This
        # also repairs databases that were upgraded by an early 1600 draft
        # which accidentally applied the generic naming convention to this
        # table.  Only the known double-prefix is accepted; arbitrary shapes
        # remain fail-closed when 1105 later validates the table.
        table_sql = op.get_bind().execute(
            sa.text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'table' AND name = 'content_release'"
            )
        ).scalar_one_or_none() or ""
        canonical_checks = {
            "ck_content_release_status": "status IN ('published', 'revoked')",
            "ck_content_release_scope": "data_scope IN ('test', 'demo', 'formal')",
            "ck_content_release_key": "length(trim(release_key)) BETWEEN 1 AND 160",
            "ck_content_release_kb": "length(trim(knowledge_base_id)) BETWEEN 1 AND 128",
            "ck_content_release_revoke_state": (
                "(status = 'published' AND revoked_at IS NULL) "
                "OR (status = 'revoked' AND revoked_at IS NOT NULL)"
            ),
        }
        actual_checks: dict[str, str] = {}
        lowered_sql = str(table_sql).lower()
        for canonical in canonical_checks:
            if f"constraint {canonical.lower()}" in lowered_sql:
                actual_checks[canonical] = canonical
                continue
            doubled = f"ck_content_release_{canonical}"
            if f"constraint {doubled.lower()}" in lowered_sql:
                actual_checks[canonical] = doubled
                continue
            raise RuntimeError(
                f"cannot downgrade: content_release is missing canonical check {canonical}"
            )
        with op.batch_alter_table("content_release", recreate="always") as batch:
            for actual_name in actual_checks.values():
                batch.drop_constraint(actual_name, type_="check")
            batch.drop_constraint(
                "ck_content_release_revision", type_="check"
            )
            batch.drop_constraint(
                "uq_content_release_scope_revision", type_="unique"
            )
            batch.drop_constraint(
                "uq_content_release_scope_identity", type_="unique"
            )
            batch.drop_column("release_revision")
            for name, expression in canonical_checks.items():
                batch.create_check_constraint(name, expression)
    else:
        op.drop_constraint(
            "ck_content_release_revision", "content_release", type_="check"
        )
        op.drop_constraint(
            "uq_content_release_scope_revision", "content_release", type_="unique"
        )
        op.drop_constraint(
            "uq_content_release_scope_identity", "content_release", type_="unique"
        )
        op.drop_column("content_release", "release_revision")


def _sqlite_downgrade_scene_contract() -> None:
    # Remove the composite children first so the parent identity uniques can
    # be changed.  Both legacy public identities are already checked unique
    # by ``downgrade`` before this routine runs.
    with op.batch_alter_table("scene_revision", recreate="always") as batch:
        batch.drop_constraint(
            "fk_scene_revision_scene_identity", type_="foreignkey"
        )
        batch.drop_constraint("uq_scene_revision_no", type_="unique")
        batch.drop_constraint("uq_scene_revision_hash", type_="unique")
        batch.drop_index("ix_scene_revision_scene_row_id")
        batch.create_unique_constraint(
            "uq_scene_revision_no", ["scene_id", "revision_no"]
        )
        batch.create_unique_constraint(
            "uq_scene_revision_hash", ["scene_id", "revision_hash"]
        )
        batch.drop_column("scene_row_id")
    with op.batch_alter_table("scene_action", recreate="always") as batch:
        batch.drop_constraint("fk_scene_action_scene_identity", type_="foreignkey")
        batch.drop_constraint("uq_scene_action_id_rev", type_="unique")
        batch.drop_index("ix_scene_action_scene_row_id")
        batch.drop_index("ix_scene_action_rev_hash")
        batch.create_unique_constraint(
            "uq_scene_action_id_rev",
            ["scene_id", "action_id", "scene_revision_hash"],
        )
        batch.create_index(
            "ix_scene_action_rev_hash", ["scene_id", "scene_revision_hash"]
        )
        batch.drop_column("scene_row_id")
    with op.batch_alter_table("scene", recreate="always") as batch:
        batch.drop_constraint("uq_scene_row_identity", type_="unique")
        batch.drop_constraint("uq_scene_course_scope_id", type_="unique")
        batch.create_unique_constraint("uq_scene_scene_id", ["scene_id"])
    with op.batch_alter_table("scene_revision", recreate="always") as batch:
        batch.create_foreign_key(
            "fk_scene_revision_scene_id_scene",
            "scene",
            ["scene_id"],
            ["scene_id"],
            ondelete="CASCADE",
        )
    with op.batch_alter_table("scene_action", recreate="always") as batch:
        batch.create_foreign_key(
            "fk_scene_action_scene_id_scene",
            "scene",
            ["scene_id"],
            ["scene_id"],
            ondelete="CASCADE",
        )
    with op.batch_alter_table("scene_player_progress", recreate="always") as batch:
        batch.drop_constraint("uq_scene_progress_idem", type_="unique")
        batch.drop_index("ix_scene_progress_user_scene_revision")
        batch.create_unique_constraint(
            "uq_scene_progress_idem",
            ["user_id", "course_id", "scene_id", "idempotency_key"],
        )
        batch.create_index(
            "ix_scene_progress_user_scene",
            ["user_id", "course_id", "scene_id"],
        )


def _generic_downgrade_scene_contract() -> None:
    op.drop_constraint(
        "fk_scene_revision_scene_identity", "scene_revision", type_="foreignkey"
    )
    op.drop_constraint("uq_scene_revision_no", "scene_revision", type_="unique")
    op.drop_constraint("uq_scene_revision_hash", "scene_revision", type_="unique")
    op.drop_index("ix_scene_revision_scene_row_id", table_name="scene_revision")
    op.create_unique_constraint(
        "uq_scene_revision_no", "scene_revision", ["scene_id", "revision_no"]
    )
    op.create_unique_constraint(
        "uq_scene_revision_hash", "scene_revision", ["scene_id", "revision_hash"]
    )
    op.drop_column("scene_revision", "scene_row_id")
    op.drop_constraint(
        "fk_scene_action_scene_identity", "scene_action", type_="foreignkey"
    )
    op.drop_constraint("uq_scene_action_id_rev", "scene_action", type_="unique")
    op.drop_index("ix_scene_action_scene_row_id", table_name="scene_action")
    op.drop_index("ix_scene_action_rev_hash", table_name="scene_action")
    op.create_unique_constraint(
        "uq_scene_action_id_rev",
        "scene_action",
        ["scene_id", "action_id", "scene_revision_hash"],
    )
    op.create_index(
        "ix_scene_action_rev_hash",
        "scene_action",
        ["scene_id", "scene_revision_hash"],
        unique=False,
    )
    op.drop_column("scene_action", "scene_row_id")
    op.drop_constraint("uq_scene_row_identity", "scene", type_="unique")
    op.drop_constraint("uq_scene_course_scope_id", "scene", type_="unique")
    op.create_unique_constraint("uq_scene_scene_id", "scene", ["scene_id"])
    op.create_foreign_key(
        "fk_scene_revision_scene_id_scene",
        "scene_revision",
        "scene",
        ["scene_id"],
        ["scene_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_scene_action_scene_id_scene",
        "scene_action",
        "scene",
        ["scene_id"],
        ["scene_id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(
        "uq_scene_progress_idem", "scene_player_progress", type_="unique"
    )
    op.drop_index(
        "ix_scene_progress_user_scene_revision",
        table_name="scene_player_progress",
    )
    op.create_unique_constraint(
        "uq_scene_progress_idem",
        "scene_player_progress",
        ["user_id", "course_id", "scene_id", "idempotency_key"],
    )
    op.create_index(
        "ix_scene_progress_user_scene",
        "scene_player_progress",
        ["user_id", "course_id", "scene_id"],
        unique=False,
    )


def _downgrade_scene_contract() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _sqlite_downgrade_scene_contract()
    else:
        _generic_downgrade_scene_contract()


def _downgrade_scene_player_outbox_contract() -> None:
    """Do not silently erase durable player delivery evidence on downgrade."""
    _require_empty(
        "scene_player_event_outbox",
        reason="durable Scene player delivery intents",
    )
    for name in (
        "ix_scene_player_event_outbox_delivered_event_id",
        "ix_scene_player_event_outbox_course_id",
        "ix_scene_player_event_outbox_user_id",
        "ix_scene_player_outbox_delivery",
    ):
        op.drop_index(name, table_name="scene_player_event_outbox")
    op.drop_table("scene_player_event_outbox")


def _downgrade_multi_agent_contract() -> None:
    changes = (
        ("multi_agent_task", "uq_multi_agent_task_generation_idempotency", "uq_multi_agent_task_idempotency", ["idempotency_key"]),
        ("multi_agent_proposal", "uq_multi_agent_proposal_id", "uq_multi_agent_proposal_id", ["proposal_id"]),
        ("multi_agent_critique", "uq_multi_agent_critique_id", "uq_multi_agent_critique_id", ["critique_id"]),
        ("multi_agent_vote", "uq_multi_agent_vote_id", "uq_multi_agent_vote_id", ["vote_id"]),
        ("multi_agent_dispute", "uq_multi_agent_dispute_id", "uq_multi_agent_dispute_id", ["dispute_id"]),
        ("multi_agent_arbitration", "uq_multi_agent_arbitration_id", "uq_multi_agent_arbitration_id", ["arbitration_id"]),
        ("multi_agent_revision", "uq_multi_agent_revision_id", "uq_multi_agent_revision_id", ["revision_id"]),
    )
    if op.get_bind().dialect.name == "sqlite":
        for table, current, old, columns in changes:
            with op.batch_alter_table(table, recreate="always") as batch:
                batch.drop_constraint(current, type_="unique")
                batch.create_unique_constraint(old, columns)
    else:
        for table, current, old, columns in changes:
            op.drop_constraint(current, table, type_="unique")
            op.create_unique_constraint(old, table, columns)


def _downgrade_multi_agent_runtime_contract() -> None:
    """The pre-1600 schema cannot represent fenced runtime audit state."""
    _require_empty(
        "multi_agent_runtime_checkpoint",
        reason="append-only multi-agent runtime checkpoints",
    )
    _require_empty(
        "multi_agent_runtime_execution",
        reason="multi-agent runtime execution state",
    )
    op.drop_index(
        "ix_multi_agent_runtime_checkpoint_generation_execution",
        table_name="multi_agent_runtime_checkpoint",
    )
    op.drop_table("multi_agent_runtime_checkpoint")
    op.drop_index(
        "ix_multi_agent_runtime_execution_generation_state",
        table_name="multi_agent_runtime_execution",
    )
    op.drop_table("multi_agent_runtime_execution")


def downgrade() -> None:
    # Downgrade is intentionally fail-closed.  The former global identifiers
    # cannot represent valid scoped rows with duplicate public IDs.
    duplicate_scenes = _scalar(
        "SELECT count(*) FROM (SELECT scene_id FROM scene GROUP BY scene_id HAVING count(*) > 1) duplicate_scene"
    )
    if duplicate_scenes:
        raise RuntimeError("cannot downgrade: scoped scene IDs would collide in the old global schema")
    for table, id_column in (
        ("multi_agent_proposal", "proposal_id"),
        ("multi_agent_critique", "critique_id"),
        ("multi_agent_vote", "vote_id"),
        ("multi_agent_dispute", "dispute_id"),
        ("multi_agent_arbitration", "arbitration_id"),
        ("multi_agent_revision", "revision_id"),
    ):
        duplicates = _scalar(
            f"SELECT count(*) FROM (SELECT {id_column} FROM {table} GROUP BY {id_column} HAVING count(*) > 1) duplicate_id"
        )
        if duplicates:
            raise RuntimeError(f"cannot downgrade: {table}.{id_column} is no longer globally unique")
    task_duplicates = _scalar(
        "SELECT count(*) FROM (SELECT idempotency_key FROM multi_agent_task WHERE idempotency_key IS NOT NULL GROUP BY idempotency_key HAVING count(*) > 1) duplicate_key"
    )
    if task_duplicates:
        raise RuntimeError("cannot downgrade: multi-agent idempotency keys are no longer global")
    _downgrade_storm_contract()
    _downgrade_pbl_contract()
    _downgrade_export_artifact_contract()
    _downgrade_eval_evidence_contract()
    _downgrade_content_release_contract()
    _downgrade_multi_agent_runtime_contract()
    _downgrade_multi_agent_contract()
    _downgrade_scene_player_outbox_contract()
    _downgrade_scene_contract()
