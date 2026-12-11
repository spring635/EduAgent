"""add immutable formal acceptance evidence ledger

Revision ID: 20260808_1610
Revises: 20260808_1600
Create Date: 2026-08-08

The 1600 repair is the released Stage 9-14 reconciliation point.  This linear
successor adds only new evidence tables; it neither rewrites historical Run53
snapshot files nor alters released data.  Evidence rows are terminal and the
downgrade deliberately refuses to erase them.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260808_1610"
down_revision: str | Sequence[str] | None = "20260808_1600"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _immutable_trigger_name(table: str, action: str) -> str:
    return f"trg_{table}_immutable_{action.lower()}"


def _create_immutability_triggers() -> None:
    bind = op.get_bind()
    tables = (
        "formal_acceptance_run",
        "formal_gate_artifact",
        "evaluation_trust_anchor",
    )
    if bind.dialect.name == "sqlite":
        for table in tables:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f"""
                        CREATE TRIGGER {_immutable_trigger_name(table, action)}
                        BEFORE {action} ON {table}
                        BEGIN
                          SELECT RAISE(ABORT, 'formal evidence rows are append-only');
                        END
                        """
                    )
                )
        return
    if bind.dialect.name == "postgresql":
        op.execute(
            sa.text(
                """
                CREATE FUNCTION formal_evidence_reject_mutation()
                RETURNS trigger AS $$
                BEGIN
                  RAISE EXCEPTION 'formal evidence rows are append-only';
                END;
                $$ LANGUAGE plpgsql
                """
            )
        )
        for table in tables:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f"""
                        CREATE TRIGGER {_immutable_trigger_name(table, action)}
                        BEFORE {action} ON {table}
                        FOR EACH ROW EXECUTE FUNCTION formal_evidence_reject_mutation()
                        """
                    )
                )


def _drop_immutability_triggers() -> None:
    bind = op.get_bind()
    tables = (
        "formal_acceptance_run",
        "formal_gate_artifact",
        "evaluation_trust_anchor",
    )
    if bind.dialect.name == "sqlite":
        for table in tables:
            for action in ("UPDATE", "DELETE"):
                op.execute(sa.text(f"DROP TRIGGER IF EXISTS {_immutable_trigger_name(table, action)}"))
        return
    if bind.dialect.name == "postgresql":
        for table in tables:
            for action in ("UPDATE", "DELETE"):
                op.execute(
                    sa.text(
                        f"DROP TRIGGER IF EXISTS {_immutable_trigger_name(table, action)} ON {table}"
                    )
                )
        op.execute(sa.text("DROP FUNCTION IF EXISTS formal_evidence_reject_mutation()"))


def _require_empty(table: str) -> None:
    count = int(op.get_bind().execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one())
    if count:
        raise RuntimeError(
            f"cannot downgrade: formal evidence exists in {table} and must be retained"
        )


def upgrade() -> None:
    op.create_table(
        "formal_acceptance_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="eduagent.formal-evidence.v1",
            nullable=False,
        ),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("run_kind", sa.String(length=64), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("candidate_branch", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("runner_sha256", sa.String(length=64), nullable=False),
        sa.Column("contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("config_sha256", sa.String(length=64), nullable=False),
        sa.Column("report_sha256", sa.String(length=64), nullable=False),
        sa.Column("budget_limit_cny_micros", sa.Integer(), nullable=False),
        sa.Column("actual_cost_cny_micros", sa.Integer(), nullable=False),
        sa.Column("logical_dispatches", sa.Integer(), nullable=False),
        sa.Column("physical_dispatches", sa.Integer(), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), server_default="formal", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "sealed_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(
            "run_kind IN ('provider_diagnostic', 'provider_acceptance', 'v2_holdout', "
            "'local_tts', 'deployment', 'knowledge_release')",
            name="ck_formal_acceptance_run_kind",
        ),
        sa.CheckConstraint(
            "status IN ('SEALED_PASS', 'SEALED_FAIL', 'INVALIDATED')",
            name="ck_formal_acceptance_run_status",
        ),
        sa.CheckConstraint("data_scope = 'formal'", name="ck_formal_acceptance_run_scope"),
        sa.CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_acceptance_run_candidate_sha",
        ),
        sa.CheckConstraint(
            "length(runner_sha256) = 64 AND runner_sha256 = lower(runner_sha256)",
            name="ck_formal_acceptance_run_runner_sha",
        ),
        sa.CheckConstraint(
            "length(contract_sha256) = 64 AND contract_sha256 = lower(contract_sha256)",
            name="ck_formal_acceptance_run_contract_sha",
        ),
        sa.CheckConstraint(
            "length(config_sha256) = 64 AND config_sha256 = lower(config_sha256)",
            name="ck_formal_acceptance_run_config_sha",
        ),
        sa.CheckConstraint(
            "length(report_sha256) = 64 AND report_sha256 = lower(report_sha256)",
            name="ck_formal_acceptance_run_report_sha",
        ),
        sa.CheckConstraint("length(trim(run_id)) BETWEEN 1 AND 128", name="ck_formal_acceptance_run_id"),
        sa.CheckConstraint(
            "length(trim(candidate_branch)) BETWEEN 1 AND 255", name="ck_formal_acceptance_run_branch"
        ),
        sa.CheckConstraint(
            "length(trim(session_id)) BETWEEN 1 AND 128", name="ck_formal_acceptance_run_session"
        ),
        sa.CheckConstraint(
            "budget_limit_cny_micros >= 0 AND actual_cost_cny_micros >= 0 "
            "AND actual_cost_cny_micros <= budget_limit_cny_micros",
            name="ck_formal_acceptance_run_budget",
        ),
        sa.CheckConstraint(
            "logical_dispatches >= 0 AND physical_dispatches >= logical_dispatches",
            name="ck_formal_acceptance_run_dispatches",
        ),
        sa.CheckConstraint(
            "(run_kind IN ('provider_diagnostic', 'provider_acceptance', 'v2_holdout') "
            "AND execution_mode = 'real_provider' AND provider_role = 'generation') "
            "OR (run_kind = 'local_tts' AND execution_mode = 'local_tts' "
            "AND provider_role = 'media') "
            "OR (run_kind IN ('deployment', 'knowledge_release') "
            "AND execution_mode = 'human_authored' AND provider_role = 'none')",
            name="ck_formal_acceptance_run_truth_quadrant",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_formal_acceptance_run_run_id"),
        sa.UniqueConstraint("session_id", name="uq_formal_acceptance_run_session_id"),
    )
    op.create_index(
        "ix_formal_acceptance_run_candidate_kind",
        "formal_acceptance_run",
        ["candidate_sha", "run_kind", "status"],
        unique=False,
    )

    op.create_table(
        "formal_gate_artifact",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("formal_acceptance_run_id", sa.Integer(), nullable=False),
        sa.Column("gate", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="PASS", nullable=False),
        sa.Column("course_id", sa.Integer(), nullable=True),
        sa.Column("block_id", sa.String(length=128), nullable=True),
        sa.Column("block_revision_hash", sa.String(length=64), nullable=True),
        sa.Column("artifact_hash", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=False),
        sa.Column("candidate_sha", sa.String(length=40), nullable=False),
        sa.Column("data_scope", sa.String(length=16), server_default="formal", nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("subject_identity_json", sa.JSON(), nullable=False),
        sa.Column("subject_identity_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "sealed_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["formal_acceptance_run_id"], ["formal_acceptance_run.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["course_id"], ["course.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("status = 'PASS'", name="ck_formal_gate_artifact_status"),
        sa.CheckConstraint("data_scope = 'formal'", name="ck_formal_gate_artifact_scope"),
        sa.CheckConstraint(
            "length(candidate_sha) = 40 AND candidate_sha = lower(candidate_sha)",
            name="ck_formal_gate_artifact_candidate_sha",
        ),
        sa.CheckConstraint(
            "length(artifact_hash) = 64 AND artifact_hash = lower(artifact_hash)",
            name="ck_formal_gate_artifact_hash",
        ),
        sa.CheckConstraint(
            "length(subject_identity_sha256) = 64 AND subject_identity_sha256 = lower(subject_identity_sha256)",
            name="ck_formal_gate_artifact_subject_sha",
        ),
        sa.CheckConstraint(
            "subject_type IN ('typed_content_block', 'knowledge_release', 'learning_event_truth')",
            name="ck_formal_gate_artifact_subject_type",
        ),
        sa.CheckConstraint(
            "(subject_type = 'typed_content_block' AND course_id IS NOT NULL "
            "AND block_id IS NOT NULL AND block_revision_hash IS NOT NULL) "
            "OR (subject_type = 'knowledge_release' "
            "AND block_id IS NULL AND block_revision_hash IS NULL) "
            "OR (subject_type = 'learning_event_truth' AND course_id IS NOT NULL "
            "AND block_id IS NULL AND block_revision_hash IS NULL)",
            name="ck_formal_gate_artifact_subject_shape",
        ),
        sa.CheckConstraint(
            "block_revision_hash IS NULL OR (length(block_revision_hash) = 64 "
            "AND block_revision_hash = lower(block_revision_hash))",
            name="ck_formal_gate_artifact_block_sha",
        ),
        sa.CheckConstraint(
            "(subject_type IN ('typed_content_block', 'learning_event_truth') "
            "AND execution_mode = 'real_provider' AND provider_role = 'generation') "
            "OR (subject_type = 'knowledge_release' "
            "AND execution_mode = 'human_authored' AND provider_role = 'none')",
            name="ck_formal_gate_artifact_truth_quadrant",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artifact_hash", name="uq_formal_gate_artifact_hash"),
        sa.UniqueConstraint(
            "formal_acceptance_run_id", "gate", "subject_identity_sha256",
            name="uq_formal_gate_artifact_subject_gate",
        ),
    )
    op.create_index(
        "ix_formal_gate_artifact_block",
        "formal_gate_artifact",
        ["course_id", "block_id", "block_revision_hash", "gate"],
        unique=False,
    )
    op.create_index(
        "ix_formal_gate_artifact_candidate_subject",
        "formal_gate_artifact",
        ["candidate_sha", "subject_type"],
        unique=False,
    )
    op.create_index(
        "ix_formal_gate_artifact_formal_acceptance_run_id",
        "formal_gate_artifact",
        ["formal_acceptance_run_id"],
        unique=False,
    )
    op.create_index(
        "ix_formal_gate_artifact_course_id",
        "formal_gate_artifact",
        ["course_id"],
        unique=False,
    )

    op.create_table(
        "evaluation_trust_anchor",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="eduagent.formal-evidence.v1",
            nullable=False,
        ),
        sa.Column("anchor_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_version_id", sa.Integer(), nullable=False),
        sa.Column("dataset_id", sa.String(length=64), nullable=False),
        sa.Column("dataset_version", sa.String(length=64), nullable=False),
        sa.Column("holdout_generation", sa.String(length=16), server_default="v2", nullable=False),
        sa.Column("dataset_manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("threshold_contract_sha256", sa.String(length=64), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("custodian_key_id", sa.String(length=128), nullable=False),
        sa.Column("custodian_public_key", sa.Text(), nullable=False),
        sa.Column("allowed_runner_sha256", sa.String(length=64), nullable=False),
        sa.Column("allowed_producer_version", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), server_default="formal", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="ACTIVE", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"], ["eval_dataset_version.id"], ondelete="RESTRICT"
        ),
        sa.CheckConstraint("holdout_generation = 'v2'", name="ck_evaluation_trust_anchor_generation"),
        sa.CheckConstraint("data_scope = 'formal'", name="ck_evaluation_trust_anchor_scope"),
        sa.CheckConstraint("status = 'ACTIVE'", name="ck_evaluation_trust_anchor_status"),
        sa.CheckConstraint(
            "length(dataset_manifest_sha256) = 64 "
            "AND dataset_manifest_sha256 = lower(dataset_manifest_sha256)",
            name="ck_evaluation_trust_anchor_manifest_sha",
        ),
        sa.CheckConstraint(
            "length(threshold_contract_sha256) = 64 "
            "AND threshold_contract_sha256 = lower(threshold_contract_sha256)",
            name="ck_evaluation_trust_anchor_contract_sha",
        ),
        sa.CheckConstraint(
            "length(allowed_runner_sha256) = 64 "
            "AND allowed_runner_sha256 = lower(allowed_runner_sha256)",
            name="ck_evaluation_trust_anchor_runner_sha",
        ),
        sa.CheckConstraint("case_count >= 1", name="ck_evaluation_trust_anchor_case_count"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("anchor_id", name="uq_evaluation_trust_anchor_id"),
        sa.UniqueConstraint(
            "dataset_version_id", name="uq_evaluation_trust_anchor_dataset_version"
        ),
    )
    op.create_index(
        "ix_evaluation_trust_anchor_dataset",
        "evaluation_trust_anchor",
        ["dataset_id", "dataset_version"],
        unique=False,
    )
    _create_immutability_triggers()


def downgrade() -> None:
    # A prior binary cannot safely represent a sealed run/gate/anchor.  Empty
    # development databases round-trip; any evidence-bearing database refuses
    # downgrade rather than deleting formal proof.
    for table in (
        "formal_gate_artifact",
        "evaluation_trust_anchor",
        "formal_acceptance_run",
    ):
        _require_empty(table)
    _drop_immutability_triggers()
    op.drop_index("ix_evaluation_trust_anchor_dataset", table_name="evaluation_trust_anchor")
    op.drop_table("evaluation_trust_anchor")
    op.drop_index("ix_formal_gate_artifact_course_id", table_name="formal_gate_artifact")
    op.drop_index("ix_formal_gate_artifact_formal_acceptance_run_id", table_name="formal_gate_artifact")
    op.drop_index("ix_formal_gate_artifact_candidate_subject", table_name="formal_gate_artifact")
    op.drop_index("ix_formal_gate_artifact_block", table_name="formal_gate_artifact")
    op.drop_table("formal_gate_artifact")
    op.drop_index("ix_formal_acceptance_run_candidate_kind", table_name="formal_acceptance_run")
    op.drop_table("formal_acceptance_run")
