"""add document and index lifecycle

Revision ID: 20260730_1200
Revises: 20260730_1100
Create Date: 2026-07-30
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260730_1200"
down_revision: str | Sequence[str] | None = "20260730_1100"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


EXECUTION_MODE_CHECK = (
    "execution_mode IN ('real_provider', 'offline_rule', 'seed', 'mock', "
    "'fallback', 'human_authored')"
)
PROVIDER_ROLE_CHECK = (
    "provider_role IN ('generation', 'embedding', 'reranker', 'parser', "
    "'media', 'none')"
)
DATA_SCOPE_CHECK = "data_scope IN ('formal', 'demo', 'test')"


def upgrade() -> None:
    op.create_table(
        "knowledge_document",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="knowledge.lifecycle.v1",
            nullable=False,
        ),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("document_key", sa.String(length=255), nullable=False),
        sa.Column("source_path", sa.String(length=1024), nullable=False),
        sa.Column("source_format", sa.String(length=16), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="active",
            nullable=False,
        ),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_format IN ('markdown', 'pdf', 'docx', 'pptx', 'html')",
            name="ck_knowledge_document_source_format",
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_knowledge_document_data_scope",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'missing', 'retired')",
            name="ck_knowledge_document_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "document_key",
            name="uq_knowledge_document_logical_key",
        ),
        sa.UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "source_path",
            name="uq_knowledge_document_source_path",
        ),
        sa.UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_knowledge_document_scope_identity",
        ),
    )
    op.create_index(
        "ix_knowledge_document_scope_status",
        "knowledge_document",
        ["knowledge_base_id", "data_scope", "status"],
        unique=False,
    )

    op.create_table(
        "document_version",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("version_key", sa.String(length=255), nullable=False),
        sa.Column("source_version", sa.String(length=255), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_snapshot", sa.LargeBinary(), nullable=False),
        sa.Column("source_size_bytes", sa.Integer(), nullable=False),
        sa.Column("media_type", sa.String(length=128), nullable=False),
        sa.Column(
            "parser_contract_version",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column("parser_name", sa.String(length=128), nullable=False),
        sa.Column("parser_version", sa.String(length=128), nullable=False),
        sa.Column(
            "chunk_contract_version",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column("parse_status", sa.String(length=16), nullable=False),
        sa.Column("parse_error_code", sa.String(length=128), nullable=True),
        sa.Column(
            "parse_metadata",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column(
            "formal_gate_refs",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_document_version_data_scope",
        ),
        sa.CheckConstraint(
            EXECUTION_MODE_CHECK,
            name="ck_document_version_execution_mode",
        ),
        sa.CheckConstraint(
            PROVIDER_ROLE_CHECK,
            name="ck_document_version_provider_role",
        ),
        sa.CheckConstraint(
            "parse_status IN ('parsed', 'failed')",
            name="ck_document_version_parse_status",
        ),
        sa.CheckConstraint(
            "(parse_status = 'parsed' AND parse_error_code IS NULL) "
            "OR (parse_status = 'failed' AND parse_error_code IS NOT NULL)",
            name="ck_document_version_parse_outcome",
        ),
        sa.CheckConstraint(
            "source_size_bytes >= 0",
            name="ck_document_version_source_size",
        ),
        sa.CheckConstraint(
            "length(source_sha256) = 64 "
            "AND source_sha256 = lower(source_sha256)",
            name="ck_document_version_source_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "knowledge_base_id", "data_scope"],
            [
                "knowledge_document.id",
                "knowledge_document.knowledge_base_id",
                "knowledge_document.data_scope",
            ],
            name="fk_document_version_document_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_id",
            "version_key",
            name="uq_document_version_key",
        ),
        sa.UniqueConstraint(
            "document_id",
            "source_version",
            name="uq_document_version_source_version",
        ),
        sa.UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_document_version_scope_identity",
        ),
    )
    op.create_index(
        "ix_document_version_source_hash",
        "document_version",
        ["knowledge_base_id", "data_scope", "source_sha256"],
        unique=False,
    )
    op.create_index(
        "ix_document_version_parse_status",
        "document_version",
        ["parse_status"],
        unique=False,
    )

    op.create_table(
        "canonical_chunk",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column(
            "knowledge_base_version",
            sa.String(length=255),
            nullable=False,
        ),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("chunk_id", sa.String(length=512), nullable=False),
        sa.Column("chunk_version", sa.String(length=64), nullable=False),
        sa.Column("identity_version", sa.String(length=128), nullable=False),
        sa.Column("source_path", sa.String(length=1024), nullable=False),
        sa.Column("source_version", sa.String(length=255), nullable=False),
        sa.Column("parser_version", sa.String(length=128), nullable=False),
        sa.Column(
            "chunk_contract_version",
            sa.String(length=128),
            nullable=False,
        ),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("heading_path", sa.JSON(), nullable=False),
        sa.Column("occurrence_index", sa.Integer(), nullable=False),
        sa.Column("source_locator", sa.JSON(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "metadata_payload",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "verification_status",
            sa.String(length=16),
            server_default="verified",
            nullable=False,
        ),
        sa.Column(
            "verification_reasons",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_canonical_chunk_data_scope",
        ),
        sa.CheckConstraint(
            "sequence_no >= 1",
            name="ck_canonical_chunk_sequence",
        ),
        sa.CheckConstraint(
            "occurrence_index >= 1",
            name="ck_canonical_chunk_occurrence",
        ),
        sa.CheckConstraint(
            "verification_status IN ('verified', 'unverified')",
            name="ck_canonical_chunk_verification_status",
        ),
        sa.CheckConstraint(
            "length(chunk_version) = 64 "
            "AND chunk_version = lower(chunk_version)",
            name="ck_canonical_chunk_version_hash",
        ),
        sa.CheckConstraint(
            "length(content_sha256) = 64 "
            "AND content_sha256 = lower(content_sha256)",
            name="ck_canonical_chunk_content_hash",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id", "knowledge_base_id", "data_scope"],
            [
                "document_version.id",
                "document_version.knowledge_base_id",
                "document_version.data_scope",
            ],
            name="fk_canonical_chunk_document_version_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_version_id",
            "chunk_id",
            name="uq_canonical_chunk_document_chunk",
        ),
        sa.UniqueConstraint(
            "document_version_id",
            "sequence_no",
            name="uq_canonical_chunk_document_sequence",
        ),
        sa.UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "knowledge_base_version",
            "chunk_id",
            "chunk_version",
            name="uq_canonical_chunk_exact_identity",
        ),
        sa.UniqueConstraint(
            "id",
            "document_version_id",
            "knowledge_base_id",
            "data_scope",
            name="uq_canonical_chunk_document_scope_identity",
        ),
        sa.UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_canonical_chunk_scope_identity",
        ),
    )
    op.create_index(
        "ix_canonical_chunk_locator",
        "canonical_chunk",
        ["knowledge_base_id", "knowledge_base_version", "source_path"],
        unique=False,
    )
    op.create_index(
        "ix_canonical_chunk_document_version",
        "canonical_chunk",
        ["document_version_id"],
        unique=False,
    )

    op.create_table(
        "index_version",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="knowledge.lifecycle.v1",
            nullable=False,
        ),
        sa.Column("index_key", sa.String(length=255), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("version_key", sa.String(length=255), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="building",
            nullable=False,
        ),
        sa.Column("signature_payload", sa.JSON(), nullable=False),
        sa.Column("signature_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "signature_complete",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("source_set_sha256", sa.String(length=64), nullable=False),
        sa.Column("parser_signature", sa.JSON(), nullable=False),
        sa.Column("chunker_signature", sa.JSON(), nullable=False),
        sa.Column("embedding_signature", sa.JSON(), nullable=False),
        sa.Column("retrieval_config", sa.JSON(), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column(
            "formal_gate_refs",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column("failure_code", sa.String(length=128), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_index_version_data_scope",
        ),
        sa.CheckConstraint(
            EXECUTION_MODE_CHECK,
            name="ck_index_version_execution_mode",
        ),
        sa.CheckConstraint(
            PROVIDER_ROLE_CHECK,
            name="ck_index_version_provider_role",
        ),
        sa.CheckConstraint(
            "status IN ('building', 'built', 'validated', 'failed', "
            "'needs_reindex', 'retired')",
            name="ck_index_version_status",
        ),
        sa.CheckConstraint(
            "length(signature_sha256) = 64 "
            "AND signature_sha256 = lower(signature_sha256)",
            name="ck_index_version_signature_hash",
        ),
        sa.CheckConstraint(
            "length(source_set_sha256) = 64 "
            "AND source_set_sha256 = lower(source_set_sha256)",
            name="ck_index_version_source_set_hash",
        ),
        sa.CheckConstraint(
            "status != 'validated' OR "
            "(signature_complete = true AND validated_at IS NOT NULL)",
            name="ck_index_version_validated_state",
        ),
        sa.CheckConstraint(
            "status != 'failed' OR failure_code IS NOT NULL",
            name="ck_index_version_failure_code",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "index_key",
            "knowledge_base_id",
            "data_scope",
            "version_key",
            name="uq_index_version_key",
        ),
        sa.UniqueConstraint(
            "id",
            "index_key",
            "knowledge_base_id",
            "data_scope",
            name="uq_index_version_pointer_identity",
        ),
        sa.UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_index_version_scope_identity",
        ),
    )
    op.create_index(
        "ix_index_version_signature",
        "index_version",
        [
            "index_key",
            "knowledge_base_id",
            "data_scope",
            "signature_sha256",
        ],
        unique=False,
    )
    op.create_index(
        "ix_index_version_scope_status",
        "index_version",
        ["knowledge_base_id", "data_scope", "status"],
        unique=False,
    )

    op.create_table(
        "index_document_version",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("index_version_id", sa.Integer(), nullable=False),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("document_order", sa.Integer(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_index_document_version_data_scope",
        ),
        sa.CheckConstraint(
            "document_order >= 1",
            name="ck_index_document_version_order",
        ),
        sa.CheckConstraint(
            "length(source_sha256) = 64 "
            "AND source_sha256 = lower(source_sha256)",
            name="ck_index_document_version_source_hash",
        ),
        sa.ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_index_document_index_scope",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id", "knowledge_base_id", "data_scope"],
            [
                "document_version.id",
                "document_version.knowledge_base_id",
                "document_version.data_scope",
            ],
            name="fk_index_document_version_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "index_version_id",
            "document_version_id",
            name="uq_index_document_version_pair",
        ),
        sa.UniqueConstraint(
            "index_version_id",
            "document_order",
            name="uq_index_document_version_order",
        ),
    )
    op.create_index(
        "ix_index_document_document_version",
        "index_document_version",
        ["document_version_id"],
        unique=False,
    )

    op.create_table(
        "knowledge_index_pointer",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("index_key", sa.String(length=255), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("active_index_version_id", sa.Integer(), nullable=True),
        sa.Column(
            "revision",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_knowledge_index_pointer_data_scope",
        ),
        sa.CheckConstraint(
            "revision >= 0",
            name="ck_knowledge_index_pointer_revision",
        ),
        sa.ForeignKeyConstraint(
            [
                "active_index_version_id",
                "index_key",
                "knowledge_base_id",
                "data_scope",
            ],
            [
                "index_version.id",
                "index_version.index_key",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_knowledge_index_pointer_active_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "index_key",
            "knowledge_base_id",
            "data_scope",
            name="uq_knowledge_index_pointer_scope",
        ),
        sa.UniqueConstraint(
            "id",
            "index_key",
            "knowledge_base_id",
            "data_scope",
            name="uq_knowledge_index_pointer_identity",
        ),
    )
    op.create_index(
        "ix_knowledge_index_pointer_active",
        "knowledge_index_pointer",
        ["active_index_version_id"],
        unique=False,
    )

    op.create_table(
        "knowledge_index_event",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pointer_id", sa.Integer(), nullable=False),
        sa.Column("index_key", sa.String(length=255), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_index_version_id", sa.Integer(), nullable=True),
        sa.Column("to_index_version_id", sa.Integer(), nullable=True),
        sa.Column("from_revision", sa.Integer(), nullable=False),
        sa.Column("to_revision", sa.Integer(), nullable=False),
        sa.Column("reason_code", sa.String(length=128), nullable=True),
        sa.Column(
            "event_metadata",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_knowledge_index_event_data_scope",
        ),
        sa.CheckConstraint(
            "event_type IN ('activated', 'rolled_back', 'deactivated')",
            name="ck_knowledge_index_event_type",
        ),
        sa.CheckConstraint(
            "from_revision >= 0 AND to_revision = from_revision + 1",
            name="ck_knowledge_index_event_revision",
        ),
        sa.CheckConstraint(
            "(event_type = 'deactivated' AND to_index_version_id IS NULL) "
            "OR (event_type IN ('activated', 'rolled_back') "
            "AND to_index_version_id IS NOT NULL)",
            name="ck_knowledge_index_event_target",
        ),
        sa.ForeignKeyConstraint(
            [
                "from_index_version_id",
                "index_key",
                "knowledge_base_id",
                "data_scope",
            ],
            [
                "index_version.id",
                "index_version.index_key",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_knowledge_index_event_from_index_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["pointer_id", "index_key", "knowledge_base_id", "data_scope"],
            [
                "knowledge_index_pointer.id",
                "knowledge_index_pointer.index_key",
                "knowledge_index_pointer.knowledge_base_id",
                "knowledge_index_pointer.data_scope",
            ],
            name="fk_knowledge_index_event_pointer_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "to_index_version_id",
                "index_key",
                "knowledge_base_id",
                "data_scope",
            ],
            [
                "index_version.id",
                "index_version.index_key",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_knowledge_index_event_to_index_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "pointer_id",
            "to_revision",
            name="uq_knowledge_index_event_revision",
        ),
    )
    op.create_index(
        "ix_knowledge_index_event_pointer_created",
        "knowledge_index_event",
        ["pointer_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "artifact_source_lineage",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "contract_version",
            sa.String(length=64),
            server_default="knowledge.lifecycle.v1",
            nullable=False,
        ),
        sa.Column("artifact_type", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", sa.String(length=255), nullable=False),
        sa.Column("artifact_version", sa.String(length=255), nullable=False),
        sa.Column("knowledge_base_id", sa.String(length=128), nullable=False),
        sa.Column("canonical_ref_hash", sa.String(length=64), nullable=False),
        sa.Column("canonical_ref", sa.JSON(), nullable=False),
        sa.Column("document_version_id", sa.Integer(), nullable=True),
        sa.Column("canonical_chunk_id", sa.Integer(), nullable=True),
        sa.Column("index_version_id", sa.Integer(), nullable=True),
        sa.Column("resolution_status", sa.String(length=16), nullable=False),
        sa.Column(
            "freshness_status",
            sa.String(length=16),
            server_default="fresh",
            nullable=False,
        ),
        sa.Column(
            "review_status",
            sa.String(length=16),
            server_default="not_required",
            nullable=False,
        ),
        sa.Column("unresolved_reason_code", sa.String(length=128), nullable=True),
        sa.Column("stale_reason_code", sa.String(length=128), nullable=True),
        sa.Column("data_scope", sa.String(length=16), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("provider_role", sa.String(length=32), nullable=False),
        sa.Column(
            "formal_gate_refs",
            sa.JSON(none_as_null=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            DATA_SCOPE_CHECK,
            name="ck_artifact_lineage_data_scope",
        ),
        sa.CheckConstraint(
            EXECUTION_MODE_CHECK,
            name="ck_artifact_lineage_execution_mode",
        ),
        sa.CheckConstraint(
            PROVIDER_ROLE_CHECK,
            name="ck_artifact_lineage_provider_role",
        ),
        sa.CheckConstraint(
            "resolution_status IN ('resolved', 'unresolved')",
            name="ck_artifact_lineage_resolution_status",
        ),
        sa.CheckConstraint(
            "freshness_status IN ('fresh', 'stale')",
            name="ck_artifact_lineage_freshness_status",
        ),
        sa.CheckConstraint(
            "review_status IN ('not_required', 'needs_review', 'reviewed')",
            name="ck_artifact_lineage_review_status",
        ),
        sa.CheckConstraint(
            "(resolution_status = 'resolved' "
            "AND document_version_id IS NOT NULL "
            "AND canonical_chunk_id IS NOT NULL "
            "AND unresolved_reason_code IS NULL) "
            "OR (resolution_status = 'unresolved' "
            "AND document_version_id IS NULL "
            "AND canonical_chunk_id IS NULL "
            "AND unresolved_reason_code IS NOT NULL)",
            name="ck_artifact_lineage_resolution",
        ),
        sa.CheckConstraint(
            "freshness_status != 'stale' OR review_status = 'needs_review'",
            name="ck_artifact_lineage_stale_review",
        ),
        sa.CheckConstraint(
            "length(canonical_ref_hash) = 64 "
            "AND canonical_ref_hash = lower(canonical_ref_hash)",
            name="ck_artifact_lineage_ref_hash",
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
            name="fk_artifact_lineage_chunk_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id", "knowledge_base_id", "data_scope"],
            [
                "document_version.id",
                "document_version.knowledge_base_id",
                "document_version.data_scope",
            ],
            name="fk_artifact_lineage_document_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_artifact_lineage_index_scope",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "artifact_type",
            "artifact_id",
            "artifact_version",
            "knowledge_base_id",
            "data_scope",
            "canonical_ref_hash",
            name="uq_artifact_source_lineage_binding",
        ),
    )
    op.create_index(
        "ix_artifact_lineage_artifact",
        "artifact_source_lineage",
        ["artifact_type", "artifact_id", "artifact_version"],
        unique=False,
    )
    op.create_index(
        "ix_artifact_lineage_document_freshness",
        "artifact_source_lineage",
        ["document_version_id", "freshness_status"],
        unique=False,
    )
    op.create_index(
        "ix_artifact_lineage_chunk",
        "artifact_source_lineage",
        ["canonical_chunk_id"],
        unique=False,
    )
    op.create_index(
        "ix_artifact_lineage_index",
        "artifact_source_lineage",
        ["index_version_id"],
        unique=False,
    )

    if op.get_bind().dialect.name == "sqlite":
        _create_sqlite_immutability_triggers()


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        _drop_sqlite_immutability_triggers()

    op.drop_index(
        "ix_artifact_lineage_index",
        table_name="artifact_source_lineage",
    )
    op.drop_index(
        "ix_artifact_lineage_chunk",
        table_name="artifact_source_lineage",
    )
    op.drop_index(
        "ix_artifact_lineage_document_freshness",
        table_name="artifact_source_lineage",
    )
    op.drop_index(
        "ix_artifact_lineage_artifact",
        table_name="artifact_source_lineage",
    )
    op.drop_table("artifact_source_lineage")

    op.drop_index(
        "ix_knowledge_index_event_pointer_created",
        table_name="knowledge_index_event",
    )
    op.drop_table("knowledge_index_event")

    op.drop_index(
        "ix_knowledge_index_pointer_active",
        table_name="knowledge_index_pointer",
    )
    op.drop_table("knowledge_index_pointer")

    op.drop_index(
        "ix_index_document_document_version",
        table_name="index_document_version",
    )
    op.drop_table("index_document_version")

    op.drop_index(
        "ix_index_version_signature",
        table_name="index_version",
    )
    op.drop_index(
        "ix_index_version_scope_status",
        table_name="index_version",
    )
    op.drop_table("index_version")

    op.drop_index(
        "ix_canonical_chunk_document_version",
        table_name="canonical_chunk",
    )
    op.drop_index(
        "ix_canonical_chunk_locator",
        table_name="canonical_chunk",
    )
    op.drop_table("canonical_chunk")

    op.drop_index(
        "ix_document_version_parse_status",
        table_name="document_version",
    )
    op.drop_index(
        "ix_document_version_source_hash",
        table_name="document_version",
    )
    op.drop_table("document_version")

    op.drop_index(
        "ix_knowledge_document_scope_status",
        table_name="knowledge_document",
    )
    op.drop_table("knowledge_document")


def _create_sqlite_immutability_triggers() -> None:
    op.execute(
        """
        CREATE TRIGGER trg_document_version_no_update
        BEFORE UPDATE ON document_version
        BEGIN
          SELECT RAISE(ABORT, 'document_version rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_document_version_no_delete
        BEFORE DELETE ON document_version
        BEGIN
          SELECT RAISE(ABORT, 'document_version rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_canonical_chunk_no_update
        BEFORE UPDATE ON canonical_chunk
        BEGIN
          SELECT RAISE(ABORT, 'canonical_chunk rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_canonical_chunk_no_delete
        BEFORE DELETE ON canonical_chunk
        BEGIN
          SELECT RAISE(ABORT, 'canonical_chunk rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_index_document_version_no_update
        BEFORE UPDATE ON index_document_version
        BEGIN
          SELECT RAISE(ABORT, 'index_document_version rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_index_document_version_no_delete
        BEFORE DELETE ON index_document_version
        BEGIN
          SELECT RAISE(ABORT, 'index_document_version rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_index_version_provenance_no_update
        BEFORE UPDATE ON index_version
        WHEN NEW.id IS NOT OLD.id
          OR NEW.contract_version IS NOT OLD.contract_version
          OR NEW.index_key IS NOT OLD.index_key
          OR NEW.knowledge_base_id IS NOT OLD.knowledge_base_id
          OR NEW.version_key IS NOT OLD.version_key
          OR NEW.data_scope IS NOT OLD.data_scope
          OR NEW.signature_payload IS NOT OLD.signature_payload
          OR NEW.signature_sha256 IS NOT OLD.signature_sha256
          OR NEW.source_set_sha256 IS NOT OLD.source_set_sha256
          OR NEW.parser_signature IS NOT OLD.parser_signature
          OR NEW.chunker_signature IS NOT OLD.chunker_signature
          OR NEW.embedding_signature IS NOT OLD.embedding_signature
          OR NEW.retrieval_config IS NOT OLD.retrieval_config
          OR NEW.execution_mode IS NOT OLD.execution_mode
          OR NEW.provider_role IS NOT OLD.provider_role
          OR NEW.formal_gate_refs IS NOT OLD.formal_gate_refs
          OR NEW.created_at IS NOT OLD.created_at
        BEGIN
          SELECT RAISE(ABORT, 'index_version provenance is immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_index_version_no_delete
        BEFORE DELETE ON index_version
        BEGIN
          SELECT RAISE(ABORT, 'index_version rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_artifact_source_lineage_provenance_no_update
        BEFORE UPDATE ON artifact_source_lineage
        WHEN NEW.id IS NOT OLD.id
          OR NEW.contract_version IS NOT OLD.contract_version
          OR NEW.artifact_type IS NOT OLD.artifact_type
          OR NEW.artifact_id IS NOT OLD.artifact_id
          OR NEW.artifact_version IS NOT OLD.artifact_version
          OR NEW.knowledge_base_id IS NOT OLD.knowledge_base_id
          OR NEW.canonical_ref_hash IS NOT OLD.canonical_ref_hash
          OR NEW.canonical_ref IS NOT OLD.canonical_ref
          OR NEW.document_version_id IS NOT OLD.document_version_id
          OR NEW.canonical_chunk_id IS NOT OLD.canonical_chunk_id
          OR NEW.index_version_id IS NOT OLD.index_version_id
          OR NEW.resolution_status IS NOT OLD.resolution_status
          OR NEW.unresolved_reason_code IS NOT OLD.unresolved_reason_code
          OR NEW.data_scope IS NOT OLD.data_scope
          OR NEW.execution_mode IS NOT OLD.execution_mode
          OR NEW.provider_role IS NOT OLD.provider_role
          OR NEW.formal_gate_refs IS NOT OLD.formal_gate_refs
          OR NEW.created_at IS NOT OLD.created_at
          OR (
            OLD.freshness_status = 'stale'
            AND NEW.freshness_status IS NOT 'stale'
          )
          OR (
            OLD.stale_reason_code IS NOT NULL
            AND NEW.stale_reason_code IS NOT OLD.stale_reason_code
          )
        BEGIN
          SELECT RAISE(ABORT, 'artifact_source_lineage provenance is immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_artifact_source_lineage_no_delete
        BEFORE DELETE ON artifact_source_lineage
        BEGIN
          SELECT RAISE(ABORT, 'artifact_source_lineage rows are immutable');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_index_event_no_update
        BEFORE UPDATE ON knowledge_index_event
        BEGIN
          SELECT RAISE(ABORT, 'knowledge_index_event rows are append-only');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_knowledge_index_event_no_delete
        BEFORE DELETE ON knowledge_index_event
        BEGIN
          SELECT RAISE(ABORT, 'knowledge_index_event rows are append-only');
        END
        """
    )


def _drop_sqlite_immutability_triggers() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_artifact_source_lineage_no_delete")
    op.execute(
        "DROP TRIGGER IF EXISTS "
        "trg_artifact_source_lineage_provenance_no_update"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_index_version_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_index_version_provenance_no_update")
    op.execute("DROP TRIGGER IF EXISTS trg_index_document_version_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_index_document_version_no_update")
    op.execute("DROP TRIGGER IF EXISTS trg_canonical_chunk_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_canonical_chunk_no_update")
    op.execute("DROP TRIGGER IF EXISTS trg_knowledge_index_event_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_knowledge_index_event_no_update")
    op.execute("DROP TRIGGER IF EXISTS trg_document_version_no_delete")
    op.execute("DROP TRIGGER IF EXISTS trg_document_version_no_update")
