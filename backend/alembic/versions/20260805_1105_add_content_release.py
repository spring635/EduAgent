"""Reconcile the released 1100 revision collision and add export artifacts.

Revision ID: 20260805_1105
Revises: 20260805_1100
Create Date: 2026-08-05

The released Stage 12B database used ``20260805_1100`` for
``content_release``.  A later Stage 14 branch reused that revision id for
``export_artifact``.  Alembic only stores the revision id, so this migration
must inspect the physical database before filling in the missing sibling.

The migration deliberately accepts exactly these compatible states at 1100:

* content_release only (released Stage 12B),
* export_artifact only (the superseded Stage 14 interpretation),
* both tables, or
* neither table where the revision receipt was recorded prematurely.

Existing tables are validated before any DDL is emitted.  A malformed table
raises instead of guessing, replacing data, or silently creating an
incompatible hybrid schema.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op


revision: str = "20260805_1105"
down_revision: str | None = "20260805_1100"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_CONTENT_RELEASE_COLUMNS: dict[str, bool] = {
    "id": False,
    "contract_version": False,
    "release_key": False,
    "knowledge_base_id": False,
    "knowledge_base_version": False,
    "index_version_id": True,
    "data_scope": False,
    "status": False,
    "published_by": True,
    "published_at": False,
    "revoked_by": True,
    "revoked_at": True,
    "revoke_reason_code": True,
    "execution_mode": False,
    "provider_role": False,
    "formal_gate_refs": True,
    "note": True,
}
_CONTENT_RELEASE_INDEXES: dict[str, tuple[str, ...]] = {
    "ix_content_release_kb_scope_status": (
        "knowledge_base_id",
        "data_scope",
        "status",
    ),
    "ix_content_release_index_version_id": ("index_version_id",),
}
_CONTENT_RELEASE_UNIQUES = {("release_key",)}
_CONTENT_RELEASE_CHECKS = {
    "ck_content_release_status",
    "ck_content_release_scope",
    "ck_content_release_key",
    "ck_content_release_kb",
    "ck_content_release_revoke_state",
}
_CONTENT_RELEASE_FKS = {
    (("index_version_id",), "index_version", ("id",), None),
    (("published_by",), "user_account", ("id",), None),
    (("revoked_by",), "user_account", ("id",), None),
}

_EXPORT_ARTIFACT_COLUMNS: dict[str, bool] = {
    "id": False,
    "contract_version": False,
    "artifact_uuid": False,
    "artifact_kind": False,
    "course_id": False,
    "content_revision_hash": True,
    "file_path": True,
    "checksum_sha256": True,
    "provider": False,
    "status": False,
    "meta_json": True,
    "created_at": False,
    "expires_at": True,
}
_EXPORT_ARTIFACT_INDEXES: dict[str, tuple[str, ...]] = {
    "ix_export_artifact_course_kind": ("course_id", "artifact_kind"),
    "ix_export_artifact_course_id": ("course_id",),
    "ix_export_artifact_created": ("created_at",),
}
_EXPORT_ARTIFACT_UNIQUES = {("artifact_uuid",)}
_EXPORT_ARTIFACT_CHECKS = {
    "ck_export_artifact_kind",
    "ck_export_artifact_status",
    "ck_export_artifact_provider",
}
_EXPORT_ARTIFACT_FKS = {
    (("course_id",), "course", ("id",), "RESTRICT"),
}


def _fk_signature(foreign_key: Mapping[str, Any]) -> tuple[
    tuple[str, ...], str, tuple[str, ...], str | None
]:
    options = foreign_key.get("options") or {}
    ondelete = options.get("ondelete")
    return (
        tuple(foreign_key.get("constrained_columns") or ()),
        str(foreign_key.get("referred_table")),
        tuple(foreign_key.get("referred_columns") or ()),
        str(ondelete).upper() if ondelete else None,
    )


def _validate_existing_table(
    inspector: sa.Inspector,
    table_name: str,
    *,
    expected_columns: Mapping[str, bool],
    expected_indexes: Mapping[str, tuple[str, ...]],
    expected_uniques: set[tuple[str, ...]],
    expected_checks: set[str],
    expected_fks: set[tuple[tuple[str, ...], str, tuple[str, ...], str | None]],
) -> None:
    """Reject a physical table that cannot safely serve this revision contract."""
    errors: list[str] = []
    columns = {column["name"]: column for column in inspector.get_columns(table_name)}
    if set(columns) != set(expected_columns):
        missing = sorted(set(expected_columns) - set(columns))
        unexpected = sorted(set(columns) - set(expected_columns))
        errors.append(f"columns missing={missing!r} unexpected={unexpected!r}")
    else:
        wrong_nullability = [
            name
            for name, nullable in expected_columns.items()
            if bool(columns[name].get("nullable")) is not nullable
        ]
        if wrong_nullability:
            errors.append(f"nullable mismatch={wrong_nullability!r}")

    primary_key = tuple(inspector.get_pk_constraint(table_name).get("constrained_columns") or ())
    if primary_key != ("id",):
        errors.append(f"primary key={primary_key!r}")

    indexes = {
        index.get("name"): tuple(index.get("column_names") or ())
        for index in inspector.get_indexes(table_name)
    }
    missing_indexes = {
        name: columns
        for name, columns in expected_indexes.items()
        if indexes.get(name) != columns
    }
    if missing_indexes:
        errors.append(f"indexes={missing_indexes!r}")

    unique_columns = {
        tuple(constraint.get("column_names") or ())
        for constraint in inspector.get_unique_constraints(table_name)
    }
    if not expected_uniques <= unique_columns:
        errors.append(f"unique constraints missing={expected_uniques - unique_columns!r}")

    if inspector.bind.dialect.name == "sqlite":
        # SQLite reflection loses a named CHECK when its expression spans
        # lines (notably the release revoke-state invariant).  Read its
        # authoritative DDL rather than treating a reflection limitation as
        # a schema mismatch.
        table_sql = inspector.bind.execute(
            sa.text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'table' AND name = :table_name"
            ),
            {"table_name": table_name},
        ).scalar_one_or_none() or ""
        normalized_sql = table_sql.lower()
        check_names = {
            check_name
            for check_name in expected_checks
            if f"constraint {check_name.lower()}" in normalized_sql
        }
    else:
        check_names = {
            constraint.get("name")
            for constraint in inspector.get_check_constraints(table_name)
            if constraint.get("name")
        }
    if not expected_checks <= check_names:
        errors.append(f"check constraints missing={expected_checks - check_names!r}")

    actual_fks = {
        _fk_signature(foreign_key)
        for foreign_key in inspector.get_foreign_keys(table_name)
    }
    if not expected_fks <= actual_fks:
        errors.append(f"foreign keys missing={expected_fks - actual_fks!r}")

    if errors:
        raise RuntimeError(
            f"Incompatible existing {table_name} table at revision {revision}: "
            f"{'; '.join(errors)}. Refusing to reconcile unknown data."
        )


def _validate_content_release(inspector: sa.Inspector) -> None:
    _validate_existing_table(
        inspector,
        "content_release",
        expected_columns=_CONTENT_RELEASE_COLUMNS,
        expected_indexes=_CONTENT_RELEASE_INDEXES,
        expected_uniques=_CONTENT_RELEASE_UNIQUES,
        expected_checks=_CONTENT_RELEASE_CHECKS,
        expected_fks=_CONTENT_RELEASE_FKS,
    )


def _validate_export_artifact(inspector: sa.Inspector) -> None:
    _validate_existing_table(
        inspector,
        "export_artifact",
        expected_columns=_EXPORT_ARTIFACT_COLUMNS,
        expected_indexes=_EXPORT_ARTIFACT_INDEXES,
        expected_uniques=_EXPORT_ARTIFACT_UNIQUES,
        expected_checks=_EXPORT_ARTIFACT_CHECKS,
        expected_fks=_EXPORT_ARTIFACT_FKS,
    )


def _create_content_release() -> None:
    op.create_table(
        "content_release",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("release_key", sa.String(length=160), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("knowledge_base_version", sa.String(length=255), nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=True),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("published_by", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason_code", sa.String(length=128), nullable=True),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("formal_gate_refs", sa.JSON(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_version.id"]),
        sa.ForeignKeyConstraint(["published_by"], ["user_account.id"]),
        sa.ForeignKeyConstraint(["revoked_by"], ["user_account.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("release_key", name="uq_content_release_key"),
        sa.CheckConstraint(
            "status IN ('published', 'revoked')",
            name="ck_content_release_status",
        ),
        sa.CheckConstraint(
            "data_scope IN ('test', 'demo', 'formal')",
            name="ck_content_release_scope",
        ),
        sa.CheckConstraint(
            "length(trim(release_key)) BETWEEN 1 AND 160",
            name="ck_content_release_key",
        ),
        sa.CheckConstraint(
            "length(trim(knowledge_base_id)) BETWEEN 1 AND 128",
            name="ck_content_release_kb",
        ),
        sa.CheckConstraint(
            "(status = 'published' AND revoked_at IS NULL) "
            "OR (status = 'revoked' AND revoked_at IS NOT NULL)",
            name="ck_content_release_revoke_state",
        ),
    )
    op.create_index(
        "ix_content_release_kb_scope_status",
        "content_release",
        ["knowledge_base_id", "data_scope", "status"],
    )
    op.create_index(
        "ix_content_release_index_version_id",
        "content_release",
        ["index_version_id"],
    )


def _create_export_artifact() -> None:
    op.create_table(
        "export_artifact",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("contract_version", sa.String(length=64), nullable=False),
        sa.Column("artifact_uuid", sa.String(length=64), nullable=False, unique=True),
        sa.Column("artifact_kind", sa.String(length=32), nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=False),
        sa.Column("content_revision_hash", sa.String(length=64), nullable=True),
        sa.Column("file_path", sa.String(length=512), nullable=True),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("meta_json", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "artifact_kind IN ('pptx', 'offline_html', 'audio', "
            "'graph_index', 'research_note')",
            name="ck_export_artifact_kind",
        ),
        sa.CheckConstraint(
            "status IN ('generated', 'failed', 'deleted')",
            name="ck_export_artifact_status",
        ),
        sa.CheckConstraint(
            "provider IN ('offline_rule', 'mock', 'seed', 'fallback', "
            "'local_tts', 'local_llm', 'human_authored', 'none')",
            name="ck_export_artifact_provider",
        ),
    )
    op.create_index(
        "ix_export_artifact_course_kind",
        "export_artifact",
        ["course_id", "artifact_kind"],
        unique=False,
    )
    op.create_index(
        "ix_export_artifact_course_id",
        "export_artifact",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        "ix_export_artifact_created",
        "export_artifact",
        ["created_at"],
        unique=False,
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    has_content_release = inspector.has_table("content_release")
    has_export_artifact = inspector.has_table("export_artifact")

    # Validate every pre-existing artifact before creating either missing
    # sibling.  This keeps a malformed 1100 receipt from receiving partial DDL.
    if has_content_release:
        _validate_content_release(inspector)
    if has_export_artifact:
        _validate_export_artifact(inspector)

    if not has_content_release:
        _create_content_release()
    if not has_export_artifact:
        _create_export_artifact()


def downgrade() -> None:
    """Return to canonical 1100: keep content releases, remove exports."""
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("export_artifact"):
        return
    _validate_export_artifact(inspector)
    op.drop_index("ix_export_artifact_created", table_name="export_artifact")
    op.drop_index("ix_export_artifact_course_id", table_name="export_artifact")
    op.drop_index("ix_export_artifact_course_kind", table_name="export_artifact")
    op.drop_table("export_artifact")
