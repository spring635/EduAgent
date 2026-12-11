"""add immutable zero-dispatch formal preflight authorizations

Revision ID: 20260809_1620
Revises: 20260808_1615
Create Date: 2026-08-09

A Provider-acceptance reservation may be issued only from an immutable,
server-controlled preflight authorization.  The receipt holds safe hashes and
execution metadata, never content, credentials, or a capability ticket.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260809_1620"
down_revision: str | Sequence[str] | None = "20260808_1615"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_PREFLIGHT_TABLE = "formal_preflight_authorization"
_RESERVATION_TABLE = "formal_session_reservation"


def _trigger_name(table: str, action: str) -> str:
    return f"trg_{table}_immutable_{action.lower()}"


def _create_sqlite_triggers(*, table: str) -> None:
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


def _drop_sqlite_triggers(*, table: str) -> None:
    for action in ("UPDATE", "DELETE"):
        op.execute(sa.text(f"DROP TRIGGER IF EXISTS {_trigger_name(table, action)}"))


def _create_immutability_triggers(*, table: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        _create_sqlite_triggers(table=table)
    elif bind.dialect.name == "postgresql":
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


def _drop_immutability_triggers(*, table: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        _drop_sqlite_triggers(table=table)
    elif bind.dialect.name == "postgresql":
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
            f"cannot downgrade: formal preflight evidence exists in {table} and must be retained"
        )


def _create_preflight_table() -> None:
    op.create_table(
        _PREFLIGHT_TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="eduagent.formal-evidence.v1",
            nullable=False,
        ),
        sa.Column("authorization_id", sa.String(length=128), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("candidate_branch", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("run_kind", sa.String(length=64), nullable=False),
        sa.Column("runner_sha256", sa.String(length=64), nullable=False),
        sa.Column("contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("config_sha256", sa.String(length=64), nullable=False),
        sa.Column("budget_limit_cny_micros", sa.Integer(), nullable=False),
        sa.Column("logical_dispatch_limit", sa.Integer(), nullable=False),
        sa.Column("physical_dispatch_limit", sa.Integer(), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("preflight_sha256", sa.String(length=64), nullable=False),
        sa.Column("formal_release_sha256", sa.String(length=64), nullable=False),
        sa.Column("formal_binding_sha256", sa.String(length=64), nullable=False),
        sa.Column("clean_worktree_sha256", sa.String(length=64), nullable=False),
        sa.Column("prepared_targets_sha256", sa.String(length=64), nullable=False),
        sa.Column("data_scope", sa.String(length=16), server_default="formal", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="AUTHORIZED", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "run_kind = 'provider_acceptance'",
            name="ck_formal_preflight_authorization_run_kind",
        ),
        sa.CheckConstraint(
            "status IN ('AUTHORIZED')",
            name="ck_formal_preflight_authorization_status",
        ),
        sa.CheckConstraint(
            "data_scope = 'formal'",
            name="ck_formal_preflight_authorization_scope",
        ),
        sa.CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_preflight_authorization_candidate_sha",
        ),
        sa.CheckConstraint(
            "length(runner_sha256) = 64 AND runner_sha256 = lower(runner_sha256)",
            name="ck_formal_preflight_authorization_runner_sha",
        ),
        sa.CheckConstraint(
            "length(contract_sha256) = 64 AND contract_sha256 = lower(contract_sha256)",
            name="ck_formal_preflight_authorization_contract_sha",
        ),
        sa.CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_formal_preflight_authorization_config_sha",
        ),
        sa.CheckConstraint(
            "length(manifest_sha256) = 64 AND manifest_sha256 = lower(manifest_sha256)",
            name="ck_formal_preflight_authorization_manifest_sha",
        ),
        sa.CheckConstraint(
            "length(preflight_sha256) = 64 AND preflight_sha256 = lower(preflight_sha256)",
            name="ck_formal_preflight_authorization_preflight_sha",
        ),
        sa.CheckConstraint(
            "length(formal_release_sha256) = 64 AND formal_release_sha256 = lower(formal_release_sha256)",
            name="ck_formal_preflight_authorization_release_sha",
        ),
        sa.CheckConstraint(
            "length(formal_binding_sha256) = 64 AND formal_binding_sha256 = lower(formal_binding_sha256)",
            name="ck_formal_preflight_authorization_binding_sha",
        ),
        sa.CheckConstraint(
            "length(clean_worktree_sha256) = 64 AND clean_worktree_sha256 = lower(clean_worktree_sha256)",
            name="ck_formal_preflight_authorization_clean_sha",
        ),
        sa.CheckConstraint(
            "length(prepared_targets_sha256) = 64 AND prepared_targets_sha256 = lower(prepared_targets_sha256)",
            name="ck_formal_preflight_authorization_targets_sha",
        ),
        sa.CheckConstraint(
            "length(trim(authorization_id)) BETWEEN 1 AND 128",
            name="ck_formal_preflight_authorization_id",
        ),
        sa.CheckConstraint(
            "length(trim(run_id)) BETWEEN 1 AND 128",
            name="ck_formal_preflight_authorization_run_id",
        ),
        sa.CheckConstraint(
            "length(trim(session_id)) BETWEEN 1 AND 128",
            name="ck_formal_preflight_authorization_session_id",
        ),
        sa.CheckConstraint(
            "budget_limit_cny_micros >= 0",
            name="ck_formal_preflight_authorization_budget",
        ),
        sa.CheckConstraint(
            "logical_dispatch_limit >= 0 AND physical_dispatch_limit >= logical_dispatch_limit",
            name="ck_formal_preflight_authorization_dispatch_limits",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("authorization_id", name="uq_formal_preflight_authorization_id"),
        sa.UniqueConstraint("session_id", name="uq_formal_preflight_authorization_session"),
        sa.UniqueConstraint("run_id", name="uq_formal_preflight_authorization_run"),
    )
    op.create_index(
        "ix_formal_preflight_authorization_candidate_session",
        _PREFLIGHT_TABLE,
        ["candidate_sha", "session_id"],
        unique=False,
    )


def _add_reservation_authorization_fk() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        _drop_immutability_triggers(table=_RESERVATION_TABLE)
        with op.batch_alter_table(_RESERVATION_TABLE) as batch_op:
            batch_op.add_column(
                sa.Column("preflight_authorization_id", sa.Integer(), nullable=True)
            )
            batch_op.create_foreign_key(
                "fk_formal_session_reservation_preflight_authorization",
                _PREFLIGHT_TABLE,
                ["preflight_authorization_id"],
                ["id"],
                ondelete="RESTRICT",
            )
            batch_op.create_unique_constraint(
                "uq_formal_session_reservation_preflight_authorization",
                ["preflight_authorization_id"],
            )
        _create_immutability_triggers(table=_RESERVATION_TABLE)
    else:
        op.add_column(
            _RESERVATION_TABLE,
            sa.Column("preflight_authorization_id", sa.Integer(), nullable=True),
        )
        op.create_foreign_key(
            "fk_formal_session_reservation_preflight_authorization",
            _RESERVATION_TABLE,
            _PREFLIGHT_TABLE,
            ["preflight_authorization_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_unique_constraint(
            "uq_formal_session_reservation_preflight_authorization",
            _RESERVATION_TABLE,
            ["preflight_authorization_id"],
        )
    op.create_index(
        "ix_formal_session_reservation_preflight_authorization_id",
        _RESERVATION_TABLE,
        ["preflight_authorization_id"],
        unique=False,
    )


def _drop_reservation_authorization_fk() -> None:
    bind = op.get_bind()
    op.drop_index(
        "ix_formal_session_reservation_preflight_authorization_id",
        table_name=_RESERVATION_TABLE,
    )
    if bind.dialect.name == "sqlite":
        _drop_immutability_triggers(table=_RESERVATION_TABLE)
        with op.batch_alter_table(_RESERVATION_TABLE) as batch_op:
            batch_op.drop_constraint(
                "uq_formal_session_reservation_preflight_authorization",
                type_="unique",
            )
            batch_op.drop_constraint(
                "fk_formal_session_reservation_preflight_authorization",
                type_="foreignkey",
            )
            batch_op.drop_column("preflight_authorization_id")
        _create_immutability_triggers(table=_RESERVATION_TABLE)
    else:
        op.drop_constraint(
            "uq_formal_session_reservation_preflight_authorization",
            _RESERVATION_TABLE,
            type_="unique",
        )
        op.drop_constraint(
            "fk_formal_session_reservation_preflight_authorization",
            _RESERVATION_TABLE,
            type_="foreignkey",
        )
        op.drop_column(_RESERVATION_TABLE, "preflight_authorization_id")


def upgrade() -> None:
    _create_preflight_table()
    _create_immutability_triggers(table=_PREFLIGHT_TABLE)
    _add_reservation_authorization_fk()


def downgrade() -> None:
    _require_empty(_PREFLIGHT_TABLE)
    linked = int(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM formal_session_reservation "
                "WHERE preflight_authorization_id IS NOT NULL"
            )
        )
        .scalar_one()
    )
    if linked:
        raise RuntimeError(
            "cannot downgrade: formal session reservation is bound to preflight authorization"
        )
    _drop_reservation_authorization_fk()
    _drop_immutability_triggers(table=_PREFLIGHT_TABLE)
    op.drop_index(
        "ix_formal_preflight_authorization_candidate_session",
        table_name=_PREFLIGHT_TABLE,
    )
    op.drop_table(_PREFLIGHT_TABLE)
