"""extend export_artifact provider whitelist with siliconflow (decision G)

Revision ID: 20260822_1800
Revises: 20260822_1700
Create Date: 2026-08-22

Cloud TTS audio (Phase 3.3, SiliconFlow MiMo-V2.5-TTS) persists with
provider='siliconflow'; recreate the provider CHECK constraint accordingly.
The constraint text stays a quoted-in-list so SQLite batch rebuild and
PostgreSQL DDL remain equivalent.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260822_1800"
down_revision: str | Sequence[str] | None = "20260822_1700"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDERS_OLD = (
    "offline_rule",
    "mock",
    "seed",
    "fallback",
    "local_tts",
    "local_llm",
    "human_authored",
    "none",
)
_PROVIDERS_NEW = (
    "offline_rule",
    "mock",
    "seed",
    "fallback",
    "local_tts",
    "siliconflow",
    "local_llm",
    "human_authored",
    "none",
)


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _check_sql(providers: Sequence[str]) -> str:
    return f"provider IN ({_quoted(providers)})"


def _recreate_provider_check(providers: Sequence[str]) -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        with op.batch_alter_table("export_artifact") as batch_op:
            batch_op.drop_constraint(
                "ck_export_artifact_provider", type_="check"
            )
            batch_op.create_check_constraint(
                "ck_export_artifact_provider", _check_sql(providers)
            )
    else:
        op.drop_constraint("ck_export_artifact_provider", "export_artifact", type_="check")
        op.create_check_constraint(
            "ck_export_artifact_provider",
            "export_artifact",
            _check_sql(providers),
        )


def upgrade() -> None:
    _recreate_provider_check(_PROVIDERS_NEW)


def downgrade() -> None:
    bind = op.get_bind()
    stale = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM export_artifact "
            "WHERE provider NOT IN (" + _quoted(_PROVIDERS_OLD) + ")"
        )
    ).scalar_one()
    if int(stale or 0) > 0:
        raise RuntimeError(
            "cannot downgrade: siliconflow artifacts exist; revoke/delete them first"
        )
    _recreate_provider_check(_PROVIDERS_OLD)
