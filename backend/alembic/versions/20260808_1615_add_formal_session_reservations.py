"""add immutable pre-dispatch formal Provider session ledger

Revision ID: 20260808_1615
Revises: 20260808_1610
Create Date: 2026-08-08

Provider diagnostics and formal acceptance runs must reserve a durable,
candidate-bound session before any external dispatch.  The reservation, its
server-derived task binding, and its terminal cost/dispatch receipt are all
append-only.  No prompt, response, secret, or capability ticket is stored.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260808_1615"
down_revision: str | Sequence[str] | None = "20260808_1610"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_NEW_IMMUTABLE_TABLES = (
    "formal_session_reservation",
    "formal_session_reservation_terminal",
    "formal_session_task_binding",
)


def _trigger_name(table: str, action: str) -> str:
    return f"trg_{table}_immutable_{action.lower()}"


def _create_sqlite_immutability_triggers(*, tables: Sequence[str]) -> None:
    for table in tables:
        for action in ("UPDATE", "DELETE"):
            op.execute(
                sa.text(
                    f"""
                    CREATE TRIGGER {_trigger_name(table, action)}
                    BEFORE {action} ON {table}
                    BEGIN
                      SELECT RAISE(ABORT, 'formal evidence rows are append-only');
                    END
                    """
                )
            )


def _drop_sqlite_immutability_triggers(*, tables: Sequence[str]) -> None:
    for table in tables:
        for action in ("UPDATE", "DELETE"):
            op.execute(sa.text(f"DROP TRIGGER IF EXISTS {_trigger_name(table, action)}"))


def _create_immutability_triggers() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        _create_sqlite_immutability_triggers(tables=_NEW_IMMUTABLE_TABLES)
        return
    if bind.dialect.name == "postgresql":
        # The immutable trigger function is created by 1610 and remains until
        # that base evidence migration itself is downgraded.
        for table in _NEW_IMMUTABLE_TABLES:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f"""
                        CREATE TRIGGER {_trigger_name(table, action)}
                        BEFORE {action} ON {table}
                        FOR EACH ROW EXECUTE FUNCTION formal_evidence_reject_mutation()
                        """
                    )
                )


def _drop_immutability_triggers() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        _drop_sqlite_immutability_triggers(tables=_NEW_IMMUTABLE_TABLES)
        return
    if bind.dialect.name == "postgresql":
        for table in _NEW_IMMUTABLE_TABLES:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f"DROP TRIGGER IF EXISTS {_trigger_name(table, action)} ON {table}"
                    )
                )


def _require_empty(table: str) -> None:
    count = int(op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one())
    if count:
        raise RuntimeError(
            f"cannot downgrade: formal session evidence exists in {table} and must be retained"
        )


def _add_formal_run_reservation_fk() -> None:
    bind = op.get_bind()
    op.add_column(
        "formal_acceptance_run",
        sa.Column("provider_session_reservation_id", sa.Integer(), nullable=True),
    )
    if bind.dialect.name == "sqlite":
        # SQLite needs a batch table rebuild for a named FK.  Recreate the
        # 1610 immutability triggers afterwards because rebuild drops them.
        _drop_sqlite_immutability_triggers(tables=("formal_acceptance_run",))
        with op.batch_alter_table("formal_acceptance_run") as batch_op:
            batch_op.create_foreign_key(
                "fk_formal_acceptance_run_provider_session_reservation",
                "formal_session_reservation",
                ["provider_session_reservation_id"],
                ["id"],
                ondelete="RESTRICT",
            )
        _create_sqlite_immutability_triggers(tables=("formal_acceptance_run",))
    else:
        op.create_foreign_key(
            "fk_formal_acceptance_run_provider_session_reservation",
            "formal_acceptance_run",
            "formal_session_reservation",
            ["provider_session_reservation_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    op.create_index(
        "ix_formal_acceptance_run_provider_session_reservation_id",
        "formal_acceptance_run",
        ["provider_session_reservation_id"],
        unique=False,
    )


def _drop_formal_run_reservation_fk() -> None:
    bind = op.get_bind()
    op.drop_index(
        "ix_formal_acceptance_run_provider_session_reservation_id",
        table_name="formal_acceptance_run",
    )
    if bind.dialect.name == "sqlite":
        _drop_sqlite_immutability_triggers(tables=("formal_acceptance_run",))
        with op.batch_alter_table("formal_acceptance_run") as batch_op:
            batch_op.drop_constraint(
                "fk_formal_acceptance_run_provider_session_reservation", type_="foreignkey"
            )
            batch_op.drop_column("provider_session_reservation_id")
        _create_sqlite_immutability_triggers(tables=("formal_acceptance_run",))
    else:
        op.drop_constraint(
            "fk_formal_acceptance_run_provider_session_reservation",
            "formal_acceptance_run",
            type_="foreignkey",
        )
        op.drop_column("formal_acceptance_run", "provider_session_reservation_id")


def _add_v2_reservation_limits() -> None:
    """Persist the v2 budget/dispatch cap beside its one-time reservation."""

    bind = op.get_bind()
    columns = (
        sa.Column("budget_limit_cny_micros", sa.Integer(), nullable=True),
        sa.Column("logical_dispatch_limit", sa.Integer(), nullable=True),
        sa.Column("physical_dispatch_limit", sa.Integer(), nullable=True),
    )
    constraint = (
        "(budget_limit_cny_micros IS NULL AND logical_dispatch_limit IS NULL "
        "AND physical_dispatch_limit IS NULL) OR "
        "(budget_limit_cny_micros >= 0 AND logical_dispatch_limit >= 0 "
        "AND physical_dispatch_limit >= logical_dispatch_limit)"
    )
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("eval_split_reservation") as batch_op:
            for column in columns:
                batch_op.add_column(column)
            batch_op.create_check_constraint(
                "ck_eval_split_reservation_formal_limits", constraint
            )
        return
    for column in columns:
        op.add_column("eval_split_reservation", column)
    op.create_check_constraint(
        "ck_eval_split_reservation_formal_limits",
        "eval_split_reservation",
        constraint,
    )


def _drop_v2_reservation_limits() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("eval_split_reservation") as batch_op:
            batch_op.drop_constraint(
                "ck_eval_split_reservation_formal_limits", type_="check"
            )
            batch_op.drop_column("physical_dispatch_limit")
            batch_op.drop_column("logical_dispatch_limit")
            batch_op.drop_column("budget_limit_cny_micros")
        return
    op.drop_constraint(
        "ck_eval_split_reservation_formal_limits",
        "eval_split_reservation",
        type_="check",
    )
    op.drop_column("eval_split_reservation", "physical_dispatch_limit")
    op.drop_column("eval_split_reservation", "logical_dispatch_limit")
    op.drop_column("eval_split_reservation", "budget_limit_cny_micros")


def upgrade() -> None:
    # v2 runner needs this frozen, safe contract field in its signed
    # reservation receipt; older 1610 anchors are content-dimension anchors.
    op.add_column(
        "evaluation_trust_anchor",
        sa.Column(
            "dimension",
            sa.String(length=32),
            server_default="content",
            nullable=False,
        ),
    )
    _add_v2_reservation_limits()
    op.create_table(
        "formal_session_reservation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="eduagent.formal-evidence.v1",
            nullable=False,
        ),
        sa.Column("reservation_id", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("run_kind", sa.String(length=64), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("candidate_branch", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("runner_sha256", sa.String(length=64), nullable=False),
        sa.Column("contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("config_sha256", sa.String(length=64), nullable=False),
        sa.Column("budget_limit_cny_micros", sa.Integer(), nullable=False),
        sa.Column("logical_dispatch_limit", sa.Integer(), nullable=False),
        sa.Column("physical_dispatch_limit", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), server_default="formal", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(
            "run_kind IN ('provider_diagnostic', 'provider_acceptance')",
            name="ck_formal_session_reservation_run_kind",
        ),
        sa.CheckConstraint("data_scope = 'formal'", name="ck_formal_session_reservation_scope"),
        sa.CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_session_reservation_candidate_sha",
        ),
        sa.CheckConstraint(
            "length(runner_sha256) = 64 AND runner_sha256 = lower(runner_sha256)",
            name="ck_formal_session_reservation_runner_sha",
        ),
        sa.CheckConstraint(
            "length(contract_sha256) = 64 AND contract_sha256 = lower(contract_sha256)",
            name="ck_formal_session_reservation_contract_sha",
        ),
        sa.CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_formal_session_reservation_config_sha",
        ),
        sa.CheckConstraint(
            "length(trim(reservation_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_id",
        ),
        sa.CheckConstraint(
            "length(trim(run_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_run_id",
        ),
        sa.CheckConstraint(
            "length(trim(session_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_session_id",
        ),
        sa.CheckConstraint(
            "budget_limit_cny_micros >= 0",
            name="ck_formal_session_reservation_budget",
        ),
        sa.CheckConstraint(
            "logical_dispatch_limit >= 0 AND physical_dispatch_limit >= logical_dispatch_limit",
            name="ck_formal_session_reservation_dispatch_limits",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reservation_id", name="uq_formal_session_reservation_id"),
        sa.UniqueConstraint("session_id", name="uq_formal_session_reservation_session"),
        sa.UniqueConstraint("run_id", name="uq_formal_session_reservation_run"),
    )
    op.create_index(
        "ix_formal_session_reservation_candidate_session_kind",
        "formal_session_reservation",
        ["candidate_sha", "session_id", "run_kind"],
        unique=False,
    )
    _add_formal_run_reservation_fk()

    op.create_table(
        "formal_session_reservation_terminal",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("reservation_id", sa.Integer(), nullable=False),
        sa.Column("formal_acceptance_run_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason_code", sa.String(length=128), nullable=False),
        sa.Column("actual_cost_cny_micros", sa.Integer(), server_default="0", nullable=False),
        sa.Column("logical_dispatches", sa.Integer(), server_default="0", nullable=False),
        sa.Column("physical_dispatches", sa.Integer(), server_default="0", nullable=False),
        sa.Column("report_sha256", sa.String(length=64), nullable=True),
        sa.Column("trace_sha256", sa.String(length=64), nullable=True),
        sa.Column(
            "completed_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["reservation_id"], ["formal_session_reservation.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["formal_acceptance_run_id"], ["formal_acceptance_run.id"], ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "status IN ('COMPLETED', 'FAILED', 'EXPIRED')",
            name="ck_formal_session_reservation_terminal_status",
        ),
        sa.CheckConstraint(
            "length(trim(reason_code)) BETWEEN 1 AND 128",
            name="ck_formal_session_reservation_terminal_reason",
        ),
        sa.CheckConstraint(
            "(status = 'COMPLETED' AND formal_acceptance_run_id IS NOT NULL) "
            "OR (status IN ('FAILED', 'EXPIRED') AND formal_acceptance_run_id IS NULL)",
            name="ck_formal_session_reservation_terminal_run_shape",
        ),
        sa.CheckConstraint(
            "actual_cost_cny_micros >= 0",
            name="ck_formal_session_reservation_terminal_cost",
        ),
        sa.CheckConstraint(
            "logical_dispatches >= 0 AND physical_dispatches >= logical_dispatches",
            name="ck_formal_session_reservation_terminal_dispatches",
        ),
        sa.CheckConstraint(
            "report_sha256 IS NULL OR (length(report_sha256) = 64 AND report_sha256 = lower(report_sha256))",
            name="ck_formal_session_reservation_terminal_report_sha",
        ),
        sa.CheckConstraint(
            "trace_sha256 IS NULL OR (length(trace_sha256) = 64 AND trace_sha256 = lower(trace_sha256))",
            name="ck_formal_session_reservation_terminal_trace_sha",
        ),
        sa.CheckConstraint(
            "(status = 'COMPLETED' AND report_sha256 IS NOT NULL) "
            "OR (status IN ('FAILED', 'EXPIRED') AND report_sha256 IS NULL)",
            name="ck_formal_session_reservation_terminal_report_shape",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reservation_id", name="uq_formal_session_reservation_terminal_reservation"
        ),
        sa.UniqueConstraint(
            "formal_acceptance_run_id", name="uq_formal_session_reservation_terminal_run"
        ),
    )
    op.create_index(
        "ix_formal_session_reservation_terminal_reservation_id",
        "formal_session_reservation_terminal",
        ["reservation_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_reservation_terminal_formal_acceptance_run_id",
        "formal_session_reservation_terminal",
        ["formal_acceptance_run_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_reservation_terminal_status",
        "formal_session_reservation_terminal",
        ["status", "created_at"],
        unique=False,
    )

    op.create_table(
        "formal_session_task_binding",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("reservation_id", sa.Integer(), nullable=False),
        sa.Column("bundle_id", sa.String(length=128), nullable=False),
        sa.Column("persona", sa.String(length=64), nullable=False),
        sa.Column("generation_task_id", sa.Integer(), nullable=False),
        sa.Column("learner_profile_id", sa.Integer(), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("course_knowledge_binding_id", sa.Integer(), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("initial_task_status", sa.String(length=64), nullable=False),
        sa.Column("initial_provider_request_count", sa.Integer(), nullable=False),
        sa.Column("initial_model_repair_count", sa.Integer(), nullable=False),
        sa.Column("data_scope", sa.String(length=16), server_default="formal", nullable=False),
        sa.Column("binding_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["reservation_id"], ["formal_session_reservation.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["generation_task_id"], ["generation_task.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["learner_profile_id"], ["learner_profile.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["course_knowledge_binding_id"], ["course_knowledge_binding.id"], ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "data_scope = 'formal'", name="ck_formal_session_task_binding_scope"
        ),
        sa.CheckConstraint(
            "persona IN ('beginner', 'backend_developer', 'knowledge_operator')",
            name="ck_formal_session_task_binding_persona",
        ),
        sa.CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_session_task_binding_candidate_sha",
        ),
        sa.CheckConstraint(
            "length(trim(bundle_id)) BETWEEN 1 AND 128",
            name="ck_formal_session_task_binding_bundle_id",
        ),
        sa.CheckConstraint(
            "length(binding_sha256) = 64 AND binding_sha256 = lower(binding_sha256)",
            name="ck_formal_session_task_binding_hash",
        ),
        sa.CheckConstraint(
            "initial_task_status = 'created'",
            name="ck_formal_session_task_binding_initial_status",
        ),
        sa.CheckConstraint(
            "initial_provider_request_count = 0 AND initial_model_repair_count = 0",
            name="ck_formal_session_task_binding_initial_counters",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reservation_id",
            "persona",
            name="uq_formal_session_task_binding_reservation_persona",
        ),
        sa.UniqueConstraint(
            "reservation_id",
            "bundle_id",
            "persona",
            name="uq_formal_session_task_binding_bundle_persona",
        ),
        sa.UniqueConstraint(
            "reservation_id",
            "learner_profile_id",
            name="uq_formal_session_task_binding_reservation_profile",
        ),
        sa.UniqueConstraint(
            "reservation_id",
            "course_id",
            name="uq_formal_session_task_binding_reservation_course",
        ),
        sa.UniqueConstraint(
            "generation_task_id", name="uq_formal_session_task_binding_generation_task"
        ),
    )
    op.create_index(
        "ix_formal_session_task_binding_reservation_id",
        "formal_session_task_binding",
        ["reservation_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_task_binding_generation_task_id",
        "formal_session_task_binding",
        ["generation_task_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_task_binding_learner_profile_id",
        "formal_session_task_binding",
        ["learner_profile_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_task_binding_course_id",
        "formal_session_task_binding",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_task_binding_course_knowledge_binding_id",
        "formal_session_task_binding",
        ["course_knowledge_binding_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_session_task_binding_course_candidate",
        "formal_session_task_binding",
        ["course_id", "candidate_sha"],
        unique=False,
    )
    _create_immutability_triggers()


def downgrade() -> None:
    for table in (
        "formal_session_task_binding",
        "formal_session_reservation_terminal",
        "formal_session_reservation",
    ):
        _require_empty(table)
    linked = int(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM formal_acceptance_run "
                "WHERE provider_session_reservation_id IS NOT NULL"
            )
        )
        .scalar_one()
    )
    if linked:
        raise RuntimeError(
            "cannot downgrade: formal acceptance run is bound to a provider session reservation"
        )
    _drop_immutability_triggers()
    op.drop_index(
        "ix_formal_session_task_binding_course_candidate",
        table_name="formal_session_task_binding",
    )
    op.drop_index(
        "ix_formal_session_task_binding_course_knowledge_binding_id",
        table_name="formal_session_task_binding",
    )
    op.drop_index(
        "ix_formal_session_task_binding_course_id",
        table_name="formal_session_task_binding",
    )
    op.drop_index(
        "ix_formal_session_task_binding_learner_profile_id",
        table_name="formal_session_task_binding",
    )
    op.drop_index(
        "ix_formal_session_task_binding_generation_task_id",
        table_name="formal_session_task_binding",
    )
    op.drop_index(
        "ix_formal_session_task_binding_reservation_id",
        table_name="formal_session_task_binding",
    )
    op.drop_table("formal_session_task_binding")
    op.drop_index(
        "ix_formal_session_reservation_terminal_status",
        table_name="formal_session_reservation_terminal",
    )
    op.drop_index(
        "ix_formal_session_reservation_terminal_formal_acceptance_run_id",
        table_name="formal_session_reservation_terminal",
    )
    op.drop_index(
        "ix_formal_session_reservation_terminal_reservation_id",
        table_name="formal_session_reservation_terminal",
    )
    op.drop_table("formal_session_reservation_terminal")
    _drop_formal_run_reservation_fk()
    op.drop_index(
        "ix_formal_session_reservation_candidate_session_kind",
        table_name="formal_session_reservation",
    )
    op.drop_table("formal_session_reservation")
    op.drop_column("evaluation_trust_anchor", "dimension")
    _drop_v2_reservation_limits()
