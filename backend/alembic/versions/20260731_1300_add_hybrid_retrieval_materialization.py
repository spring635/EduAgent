"""add hybrid retrieval materialization and immutable traces

Revision ID: 20260731_1300
Revises: 20260730_1200
Create Date: 2026-07-31
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260731_1300"
down_revision: str | Sequence[str] | None = "20260730_1200"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"
EXECUTION_MODE_CHECK = (
    "execution_mode IN ('real_provider', 'offline_rule', 'seed', 'mock', "
    "'fallback', 'human_authored')"
)
PROVIDER_ROLE_CHECK = (
    "provider_role IN ('generation', 'embedding', 'reranker', 'parser', "
    "'media', 'none')"
)
EMBEDDING_DIMENSIONS = 512
EMBEDDING_BYTES = EMBEDDING_DIMENSIONS * 4


def upgrade() -> None:
    op.create_table(
        "index_chunk_materialization",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=False),
        sa.Column("canonical_chunk_id", sa.Integer(), nullable=False),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("document_length", sa.Integer(), nullable=False),
        sa.Column("term_frequencies", sa.JSON(), nullable=False),
        sa.Column(
            "embedding_dimensions",
            sa.Integer(),
            server_default=str(EMBEDDING_DIMENSIONS),
            nullable=False,
        ),
        sa.Column(
            "embedding_vector",
            sa.LargeBinary(length=EMBEDDING_BYTES),
            nullable=False,
        ),
        sa.Column("embedding_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "materialization_sha256",
            sa.String(length=64),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_index_chunk_materialization_data_scope",
        ),
        sa.CheckConstraint(
            "document_length >= 1",
            name="ck_index_chunk_materialization_document_length",
        ),
        sa.CheckConstraint(
            f"embedding_dimensions = {EMBEDDING_DIMENSIONS}",
            name="ck_index_chunk_materialization_embedding_dimensions",
        ),
        sa.CheckConstraint(
            f"length(embedding_vector) = {EMBEDDING_BYTES}",
            name="ck_index_chunk_materialization_embedding_bytes",
        ),
        sa.CheckConstraint(
            "length(embedding_sha256) = 64 "
            "AND embedding_sha256 = lower(embedding_sha256)",
            name="ck_index_chunk_materialization_embedding_hash",
        ),
        sa.CheckConstraint(
            "length(materialization_sha256) = 64 "
            "AND materialization_sha256 = lower(materialization_sha256)",
            name="ck_index_chunk_materialization_payload_hash",
        ),
        sa.ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_index_chunk_materialization_index_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "canonical_chunk_id",
                "document_version_id",
                "knowledge_base_id",
                "data_scope",
            ],
            [
                "canonical_chunk.id",
                "canonical_chunk.document_version_id",
                "canonical_chunk.knowledge_base_id",
                "canonical_chunk.data_scope",
            ],
            name="fk_index_chunk_materialization_chunk_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["index_version_id", "document_version_id"],
            [
                "index_document_version.index_version_id",
                "index_document_version.document_version_id",
            ],
            name="fk_index_chunk_materialization_index_document",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "index_version_id",
            "canonical_chunk_id",
            name="uq_index_chunk_materialization_binding",
        ),
        sa.UniqueConstraint(
            "id",
            "index_version_id",
            "canonical_chunk_id",
            "knowledge_base_id",
            "data_scope",
            name="uq_index_chunk_materialization_identity",
        ),
    )
    op.create_index(
        "ix_index_chunk_materialization_index",
        "index_chunk_materialization",
        ["index_version_id", "canonical_chunk_id"],
        unique=False,
    )
    op.create_index(
        "ix_index_chunk_materialization_chunk",
        "index_chunk_materialization",
        ["canonical_chunk_id"],
        unique=False,
    )

    op.create_table(
        "retrieval_run",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="knowledge.retrieval.v1",
            nullable=False,
        ),
        sa.Column("run_key", sa.String(length=128), nullable=False),
        sa.Column("query_sha256", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=64), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=False),
        sa.Column("retrieval_config", sa.JSON(), nullable=False),
        sa.Column(
            "truth_dimensions",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "candidate_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column(
            "fallback_used",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "fallback_reason_code",
            sa.String(length=128),
            nullable=True,
        ),
        sa.Column(
            "safety_reason_code",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column(
            "physical_call_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "external_call_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "external_cost_usd",
            sa.Numeric(precision=18, scale=8),
            server_default="0",
            nullable=False,
        ),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_retrieval_run_data_scope",
        ),
        sa.CheckConstraint(
            EXECUTION_MODE_CHECK,
            name="ck_retrieval_run_execution_mode",
        ),
        sa.CheckConstraint(
            PROVIDER_ROLE_CHECK,
            name="ck_retrieval_run_provider_role",
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'failed')",
            name="ck_retrieval_run_status",
        ),
        sa.CheckConstraint(
            "length(trim(run_key)) BETWEEN 1 AND 128",
            name="ck_retrieval_run_key",
        ),
        sa.CheckConstraint(
            "length(trim(purpose)) BETWEEN 1 AND 64",
            name="ck_retrieval_run_purpose",
        ),
        sa.CheckConstraint(
            "length(query_sha256) = 64 "
            "AND query_sha256 = lower(query_sha256)",
            name="ck_retrieval_run_query_hash",
        ),
        sa.CheckConstraint(
            "top_k >= 1",
            name="ck_retrieval_run_top_k",
        ),
        sa.CheckConstraint(
            "candidate_count >= 0",
            name="ck_retrieval_run_candidate_count",
        ),
        sa.CheckConstraint(
            "latency_ms >= 0",
            name="ck_retrieval_run_latency",
        ),
        sa.CheckConstraint(
            "physical_call_count >= 0 "
            "AND external_call_count >= 0 "
            "AND external_call_count <= physical_call_count",
            name="ck_retrieval_run_call_counts",
        ),
        sa.CheckConstraint(
            "external_cost_usd >= 0",
            name="ck_retrieval_run_external_cost",
        ),
        sa.CheckConstraint(
            "(fallback_used = false AND fallback_reason_code IS NULL) "
            "OR (fallback_used = true "
            "AND fallback_reason_code IS NOT NULL "
            "AND length(trim(fallback_reason_code)) >= 1)",
            name="ck_retrieval_run_fallback",
        ),
        sa.CheckConstraint(
            "length(trim(safety_reason_code)) >= 1",
            name="ck_retrieval_run_safety_reason",
        ),
        sa.ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_retrieval_run_index_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key", name="uq_retrieval_run_key"),
        sa.UniqueConstraint(
            "id",
            "index_version_id",
            "knowledge_base_id",
            "data_scope",
            name="uq_retrieval_run_scope_identity",
        ),
    )
    op.create_index(
        "ix_retrieval_run_scope_created",
        "retrieval_run",
        ["knowledge_base_id", "data_scope", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_retrieval_run_index",
        "retrieval_run",
        ["index_version_id"],
        unique=False,
    )
    op.create_index(
        "ix_retrieval_run_query_hash",
        "retrieval_run",
        ["query_sha256"],
        unique=False,
    )

    op.create_table(
        "retrieval_run_hit",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("retrieval_run_id", sa.Integer(), nullable=False),
        sa.Column("materialization_id", sa.Integer(), nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=False),
        sa.Column("canonical_chunk_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("final_rank", sa.Integer(), nullable=False),
        sa.Column("final_score", sa.Float(), nullable=False),
        sa.Column("keyword_rank", sa.Integer(), nullable=True),
        sa.Column("keyword_score", sa.Float(), nullable=True),
        sa.Column("vector_rank", sa.Integer(), nullable=True),
        sa.Column("vector_score", sa.Float(), nullable=True),
        sa.Column("rrf_rank", sa.Integer(), nullable=False),
        sa.Column("rrf_score", sa.Float(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_retrieval_run_hit_data_scope",
        ),
        sa.CheckConstraint(
            "final_rank >= 1",
            name="ck_retrieval_run_hit_final_rank",
        ),
        sa.CheckConstraint(
            "final_score > 0 AND final_score <= 1",
            name="ck_retrieval_run_hit_final_score",
        ),
        sa.CheckConstraint(
            "(keyword_rank IS NULL AND keyword_score IS NULL) "
            "OR (keyword_rank IS NOT NULL AND keyword_score IS NOT NULL "
            "AND keyword_rank >= 1 AND keyword_score >= 0)",
            name="ck_retrieval_run_hit_keyword_pair",
        ),
        sa.CheckConstraint(
            "(vector_rank IS NULL AND vector_score IS NULL) "
            "OR (vector_rank IS NOT NULL AND vector_score IS NOT NULL "
            "AND vector_rank >= 1 "
            "AND vector_score >= -1 AND vector_score <= 1)",
            name="ck_retrieval_run_hit_vector_pair",
        ),
        sa.CheckConstraint(
            "rrf_rank >= 1 AND rrf_score > 0 AND rrf_score <= 1",
            name="ck_retrieval_run_hit_rrf_pair",
        ),
        sa.ForeignKeyConstraint(
            [
                "retrieval_run_id",
                "index_version_id",
                "knowledge_base_id",
                "data_scope",
            ],
            [
                "retrieval_run.id",
                "retrieval_run.index_version_id",
                "retrieval_run.knowledge_base_id",
                "retrieval_run.data_scope",
            ],
            name="fk_retrieval_run_hit_run_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["canonical_chunk_id", "knowledge_base_id", "data_scope"],
            [
                "canonical_chunk.id",
                "canonical_chunk.knowledge_base_id",
                "canonical_chunk.data_scope",
            ],
            name="fk_retrieval_run_hit_chunk_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "materialization_id",
                "index_version_id",
                "canonical_chunk_id",
                "knowledge_base_id",
                "data_scope",
            ],
            [
                "index_chunk_materialization.id",
                "index_chunk_materialization.index_version_id",
                "index_chunk_materialization.canonical_chunk_id",
                "index_chunk_materialization.knowledge_base_id",
                "index_chunk_materialization.data_scope",
            ],
            name="fk_retrieval_run_hit_materialization",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "retrieval_run_id",
            "final_rank",
            name="uq_retrieval_run_hit_final_rank",
        ),
        sa.UniqueConstraint(
            "retrieval_run_id",
            "canonical_chunk_id",
            name="uq_retrieval_run_hit_chunk",
        ),
        sa.UniqueConstraint(
            "retrieval_run_id",
            "keyword_rank",
            name="uq_retrieval_run_hit_keyword_rank",
        ),
        sa.UniqueConstraint(
            "retrieval_run_id",
            "vector_rank",
            name="uq_retrieval_run_hit_vector_rank",
        ),
        sa.UniqueConstraint(
            "retrieval_run_id",
            "rrf_rank",
            name="uq_retrieval_run_hit_rrf_rank",
        ),
    )
    op.create_index(
        "ix_retrieval_run_hit_run",
        "retrieval_run_hit",
        ["retrieval_run_id", "final_rank"],
        unique=False,
    )
    op.create_index(
        "ix_retrieval_run_hit_chunk",
        "retrieval_run_hit",
        ["canonical_chunk_id"],
        unique=False,
    )

    if op.get_bind().dialect.name == "sqlite":
        _create_sqlite_immutability_triggers()


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _drop_sqlite_immutability_triggers()

    op.drop_index(
        "ix_retrieval_run_hit_chunk",
        table_name="retrieval_run_hit",
    )
    op.drop_index(
        "ix_retrieval_run_hit_run",
        table_name="retrieval_run_hit",
    )
    op.drop_table("retrieval_run_hit")

    op.drop_index(
        "ix_retrieval_run_query_hash",
        table_name="retrieval_run",
    )
    op.drop_index(
        "ix_retrieval_run_index",
        table_name="retrieval_run",
    )
    op.drop_index(
        "ix_retrieval_run_scope_created",
        table_name="retrieval_run",
    )
    op.drop_table("retrieval_run")

    op.drop_index(
        "ix_index_chunk_materialization_chunk",
        table_name="index_chunk_materialization",
    )
    op.drop_index(
        "ix_index_chunk_materialization_index",
        table_name="index_chunk_materialization",
    )
    op.drop_table("index_chunk_materialization")


def _create_sqlite_immutability_triggers() -> None:
    for table_name in (
        "index_chunk_materialization",
        "retrieval_run",
        "retrieval_run_hit",
    ):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_update
            BEFORE UPDATE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are immutable');
            END
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_{table_name}_no_delete
            BEFORE DELETE ON {table_name}
            BEGIN
              SELECT RAISE(ABORT, '{table_name} rows are immutable');
            END
            """
        )


def _drop_sqlite_immutability_triggers() -> None:
    for table_name in (
        "retrieval_run_hit",
        "retrieval_run",
        "index_chunk_materialization",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_delete")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table_name}_no_update")
