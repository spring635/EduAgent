from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import hashlib
import json
import math
import struct
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Float,
    Index,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    inspect,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION = "knowledge.lifecycle.v1"
KNOWLEDGE_RETRIEVAL_CONTRACT_VERSION = "knowledge.retrieval.v1"
RETRIEVAL_EMBEDDING_DIMENSIONS = 512
RETRIEVAL_EMBEDDING_BYTES = RETRIEVAL_EMBEDDING_DIMENSIONS * 4

EXECUTION_MODES = (
    "real_provider",
    "offline_rule",
    "seed",
    "mock",
    "fallback",
    "human_authored",
)
PROVIDER_ROLES = (
    "generation",
    "embedding",
    "reranker",
    "parser",
    "media",
    "none",
)
DATA_SCOPES = ("formal", "demo", "test")
SOURCE_FORMATS = ("markdown", "pdf", "docx", "pptx", "html")


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_document"
    __table_args__ = (
        UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "document_key",
            name="uq_knowledge_document_logical_key",
        ),
        UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "source_path",
            name="uq_knowledge_document_source_path",
        ),
        UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_knowledge_document_scope_identity",
        ),
        CheckConstraint(
            f"source_format IN ({_quoted(SOURCE_FORMATS)})",
            name="ck_knowledge_document_source_format",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_knowledge_document_data_scope",
        ),
        CheckConstraint(
            "status IN ('active', 'missing', 'retired')",
            name="ck_knowledge_document_status",
        ),
        Index(
            "ix_knowledge_document_scope_status",
            "knowledge_base_id",
            "data_scope",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
        server_default=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
    )
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    document_key: Mapped[str] = mapped_column(String(255), nullable=False)
    source_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_format: Mapped[str] = mapped_column(String(16), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="active",
        server_default="active",
    )
    title: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class DocumentVersion(Base):
    __tablename__ = "document_version"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "knowledge_base_id", "data_scope"],
            [
                "knowledge_document.id",
                "knowledge_document.knowledge_base_id",
                "knowledge_document.data_scope",
            ],
            name="fk_document_version_document_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "document_id",
            "version_key",
            name="uq_document_version_key",
        ),
        UniqueConstraint(
            "document_id",
            "source_version",
            name="uq_document_version_source_version",
        ),
        UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_document_version_scope_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_document_version_data_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_document_version_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_document_version_provider_role",
        ),
        CheckConstraint(
            "parse_status IN ('parsed', 'failed')",
            name="ck_document_version_parse_status",
        ),
        CheckConstraint(
            "(parse_status = 'parsed' AND parse_error_code IS NULL) "
            "OR (parse_status = 'failed' AND parse_error_code IS NOT NULL)",
            name="ck_document_version_parse_outcome",
        ),
        CheckConstraint(
            "source_size_bytes >= 0",
            name="ck_document_version_source_size",
        ),
        CheckConstraint(
            "length(source_sha256) = 64 AND source_sha256 = lower(source_sha256)",
            name="ck_document_version_source_sha256",
        ),
        Index(
            "ix_document_version_source_hash",
            "knowledge_base_id",
            "data_scope",
            "source_sha256",
        ),
        Index(
            "ix_document_version_parse_status",
            "parse_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    version_key: Mapped[str] = mapped_column(String(255), nullable=False)
    source_version: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_snapshot: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    source_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    media_type: Mapped[str] = mapped_column(String(128), nullable=False)
    parser_contract_version: Mapped[str] = mapped_column(String(128), nullable=False)
    parser_name: Mapped[str] = mapped_column(String(128), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(128), nullable=False)
    chunk_contract_version: Mapped[str] = mapped_column(String(128), nullable=False)
    parse_status: Mapped[str] = mapped_column(String(16), nullable=False)
    parse_error_code: Mapped[str | None] = mapped_column(String(128))
    parse_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class CanonicalChunk(Base):
    __tablename__ = "canonical_chunk"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "knowledge_base_id", "data_scope"],
            [
                "document_version.id",
                "document_version.knowledge_base_id",
                "document_version.data_scope",
            ],
            name="fk_canonical_chunk_document_version_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "document_version_id",
            "chunk_id",
            name="uq_canonical_chunk_document_chunk",
        ),
        UniqueConstraint(
            "document_version_id",
            "sequence_no",
            name="uq_canonical_chunk_document_sequence",
        ),
        UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "knowledge_base_version",
            "chunk_id",
            "chunk_version",
            name="uq_canonical_chunk_exact_identity",
        ),
        UniqueConstraint(
            "id",
            "document_version_id",
            "knowledge_base_id",
            "data_scope",
            name="uq_canonical_chunk_document_scope_identity",
        ),
        UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_canonical_chunk_scope_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_canonical_chunk_data_scope",
        ),
        CheckConstraint(
            "sequence_no >= 1",
            name="ck_canonical_chunk_sequence",
        ),
        CheckConstraint(
            "occurrence_index >= 1",
            name="ck_canonical_chunk_occurrence",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'unverified')",
            name="ck_canonical_chunk_verification_status",
        ),
        CheckConstraint(
            "length(chunk_version) = 64 AND chunk_version = lower(chunk_version)",
            name="ck_canonical_chunk_version_hash",
        ),
        CheckConstraint(
            "length(content_sha256) = 64 "
            "AND content_sha256 = lower(content_sha256)",
            name="ck_canonical_chunk_content_hash",
        ),
        Index(
            "ix_canonical_chunk_locator",
            "knowledge_base_id",
            "knowledge_base_version",
            "source_path",
        ),
        Index(
            "ix_canonical_chunk_document_version",
            "document_version_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    document_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    knowledge_base_version: Mapped[str] = mapped_column(String(255), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    chunk_id: Mapped[str] = mapped_column(String(512), nullable=False)
    chunk_version: Mapped[str] = mapped_column(String(64), nullable=False)
    identity_version: Mapped[str] = mapped_column(String(128), nullable=False)
    source_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_version: Mapped[str] = mapped_column(String(255), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(128), nullable=False)
    chunk_contract_version: Mapped[str] = mapped_column(String(128), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_path: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    occurrence_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_locator: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    verification_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="verified",
        server_default="verified",
    )
    verification_reasons: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class IndexVersion(Base):
    __tablename__ = "index_version"
    __table_args__ = (
        UniqueConstraint(
            "index_key",
            "knowledge_base_id",
            "data_scope",
            "version_key",
            name="uq_index_version_key",
        ),
        Index(
            "ix_index_version_signature",
            "index_key",
            "knowledge_base_id",
            "data_scope",
            "signature_sha256",
        ),
        UniqueConstraint(
            "id",
            "index_key",
            "knowledge_base_id",
            "data_scope",
            name="uq_index_version_pointer_identity",
        ),
        UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_index_version_scope_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_index_version_data_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_index_version_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_index_version_provider_role",
        ),
        CheckConstraint(
            "status IN ('building', 'built', 'validated', 'failed', "
            "'needs_reindex', 'retired')",
            name="ck_index_version_status",
        ),
        CheckConstraint(
            "length(signature_sha256) = 64 "
            "AND signature_sha256 = lower(signature_sha256)",
            name="ck_index_version_signature_hash",
        ),
        CheckConstraint(
            "length(source_set_sha256) = 64 "
            "AND source_set_sha256 = lower(source_set_sha256)",
            name="ck_index_version_source_set_hash",
        ),
        CheckConstraint(
            "status != 'validated' OR "
            "(signature_complete = true AND validated_at IS NOT NULL)",
            name="ck_index_version_validated_state",
        ),
        CheckConstraint(
            "status != 'failed' OR failure_code IS NOT NULL",
            name="ck_index_version_failure_code",
        ),
        Index(
            "ix_index_version_scope_status",
            "knowledge_base_id",
            "data_scope",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
        server_default=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
    )
    index_key: Mapped[str] = mapped_column(String(255), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    version_key: Mapped[str] = mapped_column(String(255), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="building",
        server_default="building",
    )
    signature_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    signature_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signature_complete: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    source_set_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_signature: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    chunker_signature: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    embedding_signature: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    failure_code: Mapped[str | None] = mapped_column(String(128))
    built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class IndexDocumentVersion(Base):
    __tablename__ = "index_document_version"
    __table_args__ = (
        ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_index_document_index_scope",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["document_version_id", "knowledge_base_id", "data_scope"],
            [
                "document_version.id",
                "document_version.knowledge_base_id",
                "document_version.data_scope",
            ],
            name="fk_index_document_version_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "index_version_id",
            "document_version_id",
            name="uq_index_document_version_pair",
        ),
        UniqueConstraint(
            "index_version_id",
            "document_order",
            name="uq_index_document_version_order",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_index_document_version_data_scope",
        ),
        CheckConstraint(
            "document_order >= 1",
            name="ck_index_document_version_order",
        ),
        CheckConstraint(
            "length(source_sha256) = 64 AND source_sha256 = lower(source_sha256)",
            name="ck_index_document_version_source_hash",
        ),
        Index(
            "ix_index_document_document_version",
            "document_version_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    index_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    document_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    document_order: Mapped[int] = mapped_column(Integer, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class KnowledgeIndexPointer(Base):
    __tablename__ = "knowledge_index_pointer"
    __table_args__ = (
        ForeignKeyConstraint(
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
        UniqueConstraint(
            "index_key",
            "knowledge_base_id",
            "data_scope",
            name="uq_knowledge_index_pointer_scope",
        ),
        UniqueConstraint(
            "id",
            "index_key",
            "knowledge_base_id",
            "data_scope",
            name="uq_knowledge_index_pointer_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_knowledge_index_pointer_data_scope",
        ),
        CheckConstraint(
            "revision >= 0",
            name="ck_knowledge_index_pointer_revision",
        ),
        Index(
            "ix_knowledge_index_pointer_active",
            "active_index_version_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    index_key: Mapped[str] = mapped_column(String(255), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    active_index_version_id: Mapped[int | None] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class KnowledgeIndexEvent(Base):
    __tablename__ = "knowledge_index_event"
    __table_args__ = (
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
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
        UniqueConstraint(
            "pointer_id",
            "to_revision",
            name="uq_knowledge_index_event_revision",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_knowledge_index_event_data_scope",
        ),
        CheckConstraint(
            "event_type IN ('activated', 'rolled_back', 'deactivated')",
            name="ck_knowledge_index_event_type",
        ),
        CheckConstraint(
            "from_revision >= 0 AND to_revision = from_revision + 1",
            name="ck_knowledge_index_event_revision",
        ),
        CheckConstraint(
            "(event_type = 'deactivated' AND to_index_version_id IS NULL) "
            "OR (event_type IN ('activated', 'rolled_back') "
            "AND to_index_version_id IS NOT NULL)",
            name="ck_knowledge_index_event_target",
        ),
        Index(
            "ix_knowledge_index_event_pointer_created",
            "pointer_id",
            "created_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    pointer_id: Mapped[int] = mapped_column(Integer, nullable=False)
    index_key: Mapped[str] = mapped_column(String(255), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_index_version_id: Mapped[int | None] = mapped_column(Integer)
    to_index_version_id: Mapped[int | None] = mapped_column(Integer)
    from_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    to_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(128))
    event_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ArtifactSourceLineage(Base):
    __tablename__ = "artifact_source_lineage"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_version_id", "knowledge_base_id", "data_scope"],
            [
                "document_version.id",
                "document_version.knowledge_base_id",
                "document_version.data_scope",
            ],
            name="fk_artifact_lineage_document_scope",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_artifact_lineage_index_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "artifact_type",
            "artifact_id",
            "artifact_version",
            "knowledge_base_id",
            "data_scope",
            "canonical_ref_hash",
            name="uq_artifact_source_lineage_binding",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_artifact_lineage_data_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_artifact_lineage_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_artifact_lineage_provider_role",
        ),
        CheckConstraint(
            "resolution_status IN ('resolved', 'unresolved')",
            name="ck_artifact_lineage_resolution_status",
        ),
        CheckConstraint(
            "freshness_status IN ('fresh', 'stale')",
            name="ck_artifact_lineage_freshness_status",
        ),
        CheckConstraint(
            "review_status IN ('not_required', 'needs_review', 'reviewed')",
            name="ck_artifact_lineage_review_status",
        ),
        CheckConstraint(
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
        CheckConstraint(
            "freshness_status != 'stale' OR review_status = 'needs_review'",
            name="ck_artifact_lineage_stale_review",
        ),
        CheckConstraint(
            "length(canonical_ref_hash) = 64 "
            "AND canonical_ref_hash = lower(canonical_ref_hash)",
            name="ck_artifact_lineage_ref_hash",
        ),
        Index(
            "ix_artifact_lineage_artifact",
            "artifact_type",
            "artifact_id",
            "artifact_version",
        ),
        Index(
            "ix_artifact_lineage_document_freshness",
            "document_version_id",
            "freshness_status",
        ),
        Index(
            "ix_artifact_lineage_chunk",
            "canonical_chunk_id",
        ),
        Index(
            "ix_artifact_lineage_index",
            "index_version_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
        server_default=KNOWLEDGE_LIFECYCLE_CONTRACT_VERSION,
    )
    artifact_type: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_id: Mapped[str] = mapped_column(String(255), nullable=False)
    artifact_version: Mapped[str] = mapped_column(String(255), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    canonical_ref_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_ref: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    document_version_id: Mapped[int | None] = mapped_column(Integer)
    canonical_chunk_id: Mapped[int | None] = mapped_column(Integer)
    index_version_id: Mapped[int | None] = mapped_column(Integer)
    resolution_status: Mapped[str] = mapped_column(String(16), nullable=False)
    freshness_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="fresh",
        server_default="fresh",
    )
    review_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="not_required",
        server_default="not_required",
    )
    unresolved_reason_code: Mapped[str | None] = mapped_column(String(128))
    stale_reason_code: Mapped[str | None] = mapped_column(String(128))
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class IndexChunkMaterialization(Base):
    __tablename__ = "index_chunk_materialization"
    __table_args__ = (
        ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_index_chunk_materialization_index_scope",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
            ["index_version_id", "document_version_id"],
            [
                "index_document_version.index_version_id",
                "index_document_version.document_version_id",
            ],
            name="fk_index_chunk_materialization_index_document",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "index_version_id",
            "canonical_chunk_id",
            name="uq_index_chunk_materialization_binding",
        ),
        UniqueConstraint(
            "id",
            "index_version_id",
            "canonical_chunk_id",
            "knowledge_base_id",
            "data_scope",
            name="uq_index_chunk_materialization_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_index_chunk_materialization_data_scope",
        ),
        CheckConstraint(
            "document_length >= 1",
            name="ck_index_chunk_materialization_document_length",
        ),
        CheckConstraint(
            f"embedding_dimensions = {RETRIEVAL_EMBEDDING_DIMENSIONS}",
            name="ck_index_chunk_materialization_embedding_dimensions",
        ),
        CheckConstraint(
            f"length(embedding_vector) = {RETRIEVAL_EMBEDDING_BYTES}",
            name="ck_index_chunk_materialization_embedding_bytes",
        ),
        CheckConstraint(
            "length(embedding_sha256) = 64 "
            "AND embedding_sha256 = lower(embedding_sha256)",
            name="ck_index_chunk_materialization_embedding_hash",
        ),
        CheckConstraint(
            "length(materialization_sha256) = 64 "
            "AND materialization_sha256 = lower(materialization_sha256)",
            name="ck_index_chunk_materialization_payload_hash",
        ),
        Index(
            "ix_index_chunk_materialization_index",
            "index_version_id",
            "canonical_chunk_id",
        ),
        Index(
            "ix_index_chunk_materialization_chunk",
            "canonical_chunk_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    index_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    canonical_chunk_id: Mapped[int] = mapped_column(Integer, nullable=False)
    document_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    document_length: Mapped[int] = mapped_column(Integer, nullable=False)
    term_frequencies: Mapped[dict[str, int]] = mapped_column(
        JSON,
        nullable=False,
    )
    embedding_dimensions: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=RETRIEVAL_EMBEDDING_DIMENSIONS,
        server_default=str(RETRIEVAL_EMBEDDING_DIMENSIONS),
    )
    embedding_vector: Mapped[bytes] = mapped_column(
        LargeBinary(length=RETRIEVAL_EMBEDDING_BYTES),
        nullable=False,
    )
    embedding_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    materialization_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class RetrievalRun(Base):
    __tablename__ = "retrieval_run"
    __table_args__ = (
        ForeignKeyConstraint(
            ["index_version_id", "knowledge_base_id", "data_scope"],
            [
                "index_version.id",
                "index_version.knowledge_base_id",
                "index_version.data_scope",
            ],
            name="fk_retrieval_run_index_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "run_key",
            name="uq_retrieval_run_key",
        ),
        UniqueConstraint(
            "id",
            "index_version_id",
            "knowledge_base_id",
            "data_scope",
            name="uq_retrieval_run_scope_identity",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_retrieval_run_data_scope",
        ),
        CheckConstraint(
            f"execution_mode IN ({_quoted(EXECUTION_MODES)})",
            name="ck_retrieval_run_execution_mode",
        ),
        CheckConstraint(
            f"provider_role IN ({_quoted(PROVIDER_ROLES)})",
            name="ck_retrieval_run_provider_role",
        ),
        CheckConstraint(
            "status IN ('completed', 'failed')",
            name="ck_retrieval_run_status",
        ),
        CheckConstraint(
            "length(trim(run_key)) BETWEEN 1 AND 128",
            name="ck_retrieval_run_key",
        ),
        CheckConstraint(
            "length(trim(purpose)) BETWEEN 1 AND 64",
            name="ck_retrieval_run_purpose",
        ),
        CheckConstraint(
            "length(query_sha256) = 64 AND query_sha256 = lower(query_sha256)",
            name="ck_retrieval_run_query_hash",
        ),
        CheckConstraint(
            "top_k >= 1",
            name="ck_retrieval_run_top_k",
        ),
        CheckConstraint(
            "candidate_count >= 0",
            name="ck_retrieval_run_candidate_count",
        ),
        CheckConstraint(
            "latency_ms >= 0",
            name="ck_retrieval_run_latency",
        ),
        CheckConstraint(
            "physical_call_count >= 0 "
            "AND external_call_count >= 0 "
            "AND external_call_count <= physical_call_count",
            name="ck_retrieval_run_call_counts",
        ),
        CheckConstraint(
            "external_cost_usd >= 0",
            name="ck_retrieval_run_external_cost",
        ),
        CheckConstraint(
            "(fallback_used = false AND fallback_reason_code IS NULL) "
            "OR (fallback_used = true "
            "AND fallback_reason_code IS NOT NULL "
            "AND length(trim(fallback_reason_code)) >= 1)",
            name="ck_retrieval_run_fallback",
        ),
        CheckConstraint(
            "length(trim(safety_reason_code)) >= 1",
            name="ck_retrieval_run_safety_reason",
        ),
        Index(
            "ix_retrieval_run_scope_created",
            "knowledge_base_id",
            "data_scope",
            "created_at",
        ),
        Index(
            "ix_retrieval_run_index",
            "index_version_id",
        ),
        Index(
            "ix_retrieval_run_query_hash",
            "query_sha256",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=KNOWLEDGE_RETRIEVAL_CONTRACT_VERSION,
        server_default=KNOWLEDGE_RETRIEVAL_CONTRACT_VERSION,
    )
    run_key: Mapped[str] = mapped_column(String(128), nullable=False)
    query_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    index_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    retrieval_config: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
    )
    truth_dimensions: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    candidate_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    fallback_used: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    fallback_reason_code: Mapped[str | None] = mapped_column(String(128))
    safety_reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    physical_call_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    external_call_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    external_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(18, 8),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
    )
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class RetrievalRunHit(Base):
    __tablename__ = "retrieval_run_hit"
    __table_args__ = (
        ForeignKeyConstraint(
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
        ForeignKeyConstraint(
            ["canonical_chunk_id", "knowledge_base_id", "data_scope"],
            [
                "canonical_chunk.id",
                "canonical_chunk.knowledge_base_id",
                "canonical_chunk.data_scope",
            ],
            name="fk_retrieval_run_hit_chunk_scope",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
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
        UniqueConstraint(
            "retrieval_run_id",
            "final_rank",
            name="uq_retrieval_run_hit_final_rank",
        ),
        UniqueConstraint(
            "retrieval_run_id",
            "canonical_chunk_id",
            name="uq_retrieval_run_hit_chunk",
        ),
        UniqueConstraint(
            "retrieval_run_id",
            "keyword_rank",
            name="uq_retrieval_run_hit_keyword_rank",
        ),
        UniqueConstraint(
            "retrieval_run_id",
            "vector_rank",
            name="uq_retrieval_run_hit_vector_rank",
        ),
        UniqueConstraint(
            "retrieval_run_id",
            "rrf_rank",
            name="uq_retrieval_run_hit_rrf_rank",
        ),
        CheckConstraint(
            f"data_scope IN ({_quoted(DATA_SCOPES)})",
            name="ck_retrieval_run_hit_data_scope",
        ),
        CheckConstraint(
            "final_rank >= 1",
            name="ck_retrieval_run_hit_final_rank",
        ),
        CheckConstraint(
            "final_score > 0 AND final_score <= 1",
            name="ck_retrieval_run_hit_final_score",
        ),
        CheckConstraint(
            "(keyword_rank IS NULL AND keyword_score IS NULL) "
            "OR (keyword_rank IS NOT NULL AND keyword_score IS NOT NULL "
            "AND keyword_rank >= 1 AND keyword_score >= 0)",
            name="ck_retrieval_run_hit_keyword_pair",
        ),
        CheckConstraint(
            "(vector_rank IS NULL AND vector_score IS NULL) "
            "OR (vector_rank IS NOT NULL AND vector_score IS NOT NULL "
            "AND vector_rank >= 1 "
            "AND vector_score >= -1 AND vector_score <= 1)",
            name="ck_retrieval_run_hit_vector_pair",
        ),
        CheckConstraint(
            "rrf_rank >= 1 AND rrf_score > 0 AND rrf_score <= 1",
            name="ck_retrieval_run_hit_rrf_pair",
        ),
        Index(
            "ix_retrieval_run_hit_run",
            "retrieval_run_id",
            "final_rank",
        ),
        Index(
            "ix_retrieval_run_hit_chunk",
            "canonical_chunk_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    retrieval_run_id: Mapped[int] = mapped_column(Integer, nullable=False)
    materialization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    index_version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    canonical_chunk_id: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    final_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    final_score: Mapped[float] = mapped_column(Float, nullable=False)
    keyword_rank: Mapped[int | None] = mapped_column(Integer)
    keyword_score: Mapped[float | None] = mapped_column(Float)
    vector_rank: Mapped[int | None] = mapped_column(Integer)
    vector_score: Mapped[float | None] = mapped_column(Float)
    rrf_rank: Mapped[int] = mapped_column(Integer, nullable=False)
    rrf_score: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


def compute_index_chunk_materialization_sha256(
    *,
    index_version_id: int,
    canonical_chunk_id: int,
    document_version_id: int,
    knowledge_base_id: str,
    data_scope: str,
    document_length: int,
    term_frequencies: dict[str, int],
    embedding_dimensions: int,
    embedding_sha256: str,
) -> str:
    payload = {
        "canonical_chunk_id": canonical_chunk_id,
        "data_scope": data_scope,
        "document_length": document_length,
        "document_version_id": document_version_id,
        "embedding_dimensions": embedding_dimensions,
        "embedding_sha256": embedding_sha256,
        "index_version_id": index_version_id,
        "knowledge_base_id": knowledge_base_id,
        "term_frequencies": term_frequencies,
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _validate_index_chunk_materialization(
    _mapper: Any,
    _connection: Any,
    target: IndexChunkMaterialization,
) -> None:
    term_frequencies = target.term_frequencies
    if (
        not isinstance(term_frequencies, dict)
        or not term_frequencies
        or any(
            not isinstance(term, str)
            or not term
            or isinstance(frequency, bool)
            or not isinstance(frequency, int)
            or frequency < 1
            for term, frequency in term_frequencies.items()
        )
    ):
        raise ValueError("term_frequencies must contain positive token counts")
    if sum(term_frequencies.values()) != target.document_length:
        raise ValueError("term frequencies must sum to document_length")
    if target.embedding_dimensions != RETRIEVAL_EMBEDDING_DIMENSIONS:
        raise ValueError("embedding dimensions must be exactly 512")
    vector = bytes(target.embedding_vector)
    if len(vector) != RETRIEVAL_EMBEDDING_BYTES:
        raise ValueError("embedding vector must contain 512 float32 values")
    values = struct.unpack(
        f"<{RETRIEVAL_EMBEDDING_DIMENSIONS}f",
        vector,
    )
    if not all(math.isfinite(value) for value in values):
        raise ValueError("embedding vector must contain only finite values")
    norm = math.sqrt(sum(value * value for value in values))
    if not math.isclose(norm, 1.0, rel_tol=1e-5, abs_tol=1e-5):
        raise ValueError("embedding vector must be L2 normalized")
    embedding_sha256 = hashlib.sha256(vector).hexdigest()
    if target.embedding_sha256 != embedding_sha256:
        raise ValueError("embedding vector hash mismatch")
    materialization_sha256 = compute_index_chunk_materialization_sha256(
        index_version_id=target.index_version_id,
        canonical_chunk_id=target.canonical_chunk_id,
        document_version_id=target.document_version_id,
        knowledge_base_id=target.knowledge_base_id,
        data_scope=target.data_scope,
        document_length=target.document_length,
        term_frequencies=term_frequencies,
        embedding_dimensions=target.embedding_dimensions,
        embedding_sha256=target.embedding_sha256,
    )
    if target.materialization_sha256 != materialization_sha256:
        raise ValueError("index chunk materialization hash mismatch")


def _reject_retrieval_record_mutation(
    _mapper: Any,
    _connection: Any,
    _target: Any,
) -> None:
    raise RuntimeError("retrieval records are immutable")


def _reject_document_version_mutation(
    _mapper: Any,
    _connection: Any,
    _target: DocumentVersion,
) -> None:
    raise RuntimeError("document_version rows are immutable")


def _reject_knowledge_index_event_mutation(
    _mapper: Any,
    _connection: Any,
    _target: KnowledgeIndexEvent,
) -> None:
    raise RuntimeError("knowledge_index_event rows are append-only")


def _reject_canonical_chunk_mutation(
    _mapper: Any,
    _connection: Any,
    _target: CanonicalChunk,
) -> None:
    raise RuntimeError("canonical_chunk rows are immutable")


def _reject_index_document_version_mutation(
    _mapper: Any,
    _connection: Any,
    _target: IndexDocumentVersion,
) -> None:
    raise RuntimeError("index_document_version rows are immutable")


def _guard_index_version_update(
    _mapper: Any,
    _connection: Any,
    target: IndexVersion,
) -> None:
    allowed = {
        "status",
        "signature_complete",
        "failure_code",
        "built_at",
        "validated_at",
        "updated_at",
    }
    changed = {
        attribute.key
        for attribute in inspect(target).attrs
        if attribute.history.has_changes()
    }
    forbidden = changed - allowed
    if forbidden:
        raise RuntimeError("index_version provenance is immutable")


def _reject_index_version_delete(
    _mapper: Any,
    _connection: Any,
    _target: IndexVersion,
) -> None:
    raise RuntimeError("index_version rows are immutable")


def _guard_artifact_source_lineage_update(
    _mapper: Any,
    connection: Any,
    target: ArtifactSourceLineage,
) -> None:
    allowed = {
        "freshness_status",
        "review_status",
        "stale_reason_code",
        "updated_at",
    }
    changed = {
        attribute.key
        for attribute in inspect(target).attrs
        if attribute.history.has_changes()
    }
    forbidden = changed - allowed
    if forbidden:
        raise RuntimeError("artifact_source_lineage provenance is immutable")
    persisted = connection.execute(
        ArtifactSourceLineage.__table__.select()
        .with_only_columns(
            ArtifactSourceLineage.__table__.c.freshness_status,
            ArtifactSourceLineage.__table__.c.stale_reason_code,
        )
        .where(ArtifactSourceLineage.__table__.c.id == target.id)
    ).one_or_none()
    previous_freshness = (
        persisted.freshness_status
        if persisted is not None
        else target.freshness_status
    )
    if (
        previous_freshness == "stale"
        and target.freshness_status != "stale"
    ):
        raise RuntimeError("artifact_source_lineage staleness is monotonic")
    previous_stale_reason = (
        persisted.stale_reason_code
        if persisted is not None
        else target.stale_reason_code
    )
    if (
        previous_stale_reason is not None
        and target.stale_reason_code != previous_stale_reason
    ):
        raise RuntimeError("artifact_source_lineage stale reason is immutable")


def _reject_artifact_source_lineage_delete(
    _mapper: Any,
    _connection: Any,
    _target: ArtifactSourceLineage,
) -> None:
    raise RuntimeError("artifact_source_lineage rows are immutable")


event.listen(DocumentVersion, "before_update", _reject_document_version_mutation)
event.listen(DocumentVersion, "before_delete", _reject_document_version_mutation)
event.listen(CanonicalChunk, "before_update", _reject_canonical_chunk_mutation)
event.listen(CanonicalChunk, "before_delete", _reject_canonical_chunk_mutation)
event.listen(
    IndexDocumentVersion,
    "before_update",
    _reject_index_document_version_mutation,
)
event.listen(
    IndexDocumentVersion,
    "before_delete",
    _reject_index_document_version_mutation,
)
event.listen(IndexVersion, "before_update", _guard_index_version_update)
event.listen(IndexVersion, "before_delete", _reject_index_version_delete)
event.listen(
    KnowledgeIndexEvent,
    "before_update",
    _reject_knowledge_index_event_mutation,
)
event.listen(
    KnowledgeIndexEvent,
    "before_delete",
    _reject_knowledge_index_event_mutation,
)
event.listen(
    ArtifactSourceLineage,
    "before_update",
    _guard_artifact_source_lineage_update,
)
event.listen(
    ArtifactSourceLineage,
    "before_delete",
    _reject_artifact_source_lineage_delete,
)
event.listen(
    IndexChunkMaterialization,
    "before_insert",
    _validate_index_chunk_materialization,
)
event.listen(
    IndexChunkMaterialization,
    "before_update",
    _reject_retrieval_record_mutation,
)
event.listen(
    IndexChunkMaterialization,
    "before_delete",
    _reject_retrieval_record_mutation,
)
event.listen(
    RetrievalRun,
    "before_update",
    _reject_retrieval_record_mutation,
)
event.listen(
    RetrievalRun,
    "before_delete",
    _reject_retrieval_record_mutation,
)
event.listen(
    RetrievalRunHit,
    "before_update",
    _reject_retrieval_record_mutation,
)
event.listen(
    RetrievalRunHit,
    "before_delete",
    _reject_retrieval_record_mutation,
)
