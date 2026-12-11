"""read-aloud audio: nullable export_artifact.course_id + provider whitelist gains mimo

Revision ID: 20260904_0900
Revises: 20260827_0900
Create Date: 2026-09-04

通用内容朗读（POST /tts/read-aloud）允许在课程上下文之外朗读（如学情报告），
其音频产物 course_id 为空，下载/删除按属主鉴权。本迁移：
- export_artifact.course_id 改为可空（存量行不受影响）；
- provider CHECK 约束补充 "mimo"（MiMo 云 TTS 与 slide 端点此前会写出
  provider='mimo'，但约束未放行，属潜在违规）。

downgrade 先删除无课程的朗读音频（同意可撤回、带 TTL），再恢复 NOT NULL。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260904_0900"
down_revision: str | Sequence[str] | None = "20260827_0900"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_PROVIDERS_WITHOUT_MIMO = (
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
_PROVIDERS_WITH_MIMO = (
    "offline_rule",
    "mock",
    "seed",
    "fallback",
    "local_tts",
    "siliconflow",
    "mimo",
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
            batch_op.drop_constraint("ck_export_artifact_provider", type_="check")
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


def _alter_course_id_nullable(nullable: bool) -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "sqlite":
        with op.batch_alter_table("export_artifact", recreate="always") as batch_op:
            batch_op.alter_column(
                "course_id",
                existing_type=sa.Integer(),
                nullable=nullable,
            )
    else:
        op.alter_column(
            "export_artifact",
            "course_id",
            existing_type=sa.Integer(),
            nullable=nullable,
        )


def upgrade() -> None:
    _alter_course_id_nullable(nullable=True)
    _recreate_provider_check(_PROVIDERS_WITH_MIMO)


def downgrade() -> None:
    bind = op.get_bind()
    stale = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM export_artifact "
            "WHERE provider NOT IN (" + _quoted(_PROVIDERS_WITHOUT_MIMO) + ")"
        )
    ).scalar_one()
    if int(stale or 0) > 0:
        raise RuntimeError(
            "cannot downgrade: mimo-provider artifacts exist; revoke/delete them first"
        )
    # 无课程上下文的朗读音频无法回填 course_id，先删除再恢复 NOT NULL。
    bind.execute(sa.text("DELETE FROM export_artifact WHERE course_id IS NULL"))
    _recreate_provider_check(_PROVIDERS_WITHOUT_MIMO)
    _alter_course_id_nullable(nullable=False)
