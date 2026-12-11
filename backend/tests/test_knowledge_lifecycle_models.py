from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401  # register every FK target in Base.metadata
from app.db.base import Base
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexEvent,
    KnowledgeIndexPointer,
)


UTC = timezone.utc
# The Stage 9–14 reconciliation is the linear Alembic head.  Keep historical
# Stage 5 roundtrip assertions tied to the actual current schema rather than
# treating a later compatible migration as evidence that legacy rows changed.
CURRENT_ALEMBIC_HEAD = "20260822_1800"
STAGE5_TABLES = {
    "artifact_source_lineage",
    "canonical_chunk",
    "document_version",
    "index_document_version",
    "index_version",
    "knowledge_document",
    "knowledge_index_event",
    "knowledge_index_pointer",
}
STAGE6_RETRIEVAL_TABLES = {
    "index_chunk_materialization",
    "retrieval_run",
    "retrieval_run_hit",
}
LEGACY_LIFECYCLE_TABLES = (
    "user_account",
    "course",
    "generation_task",
    "agent_log",
    "tutor_session",
    "tutor_message",
    "tutor_request",
    "tutor_grounding_receipt",
    "learning_event",
)


@pytest.fixture()
def lifecycle_store(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'lifecycle.db').as_posix()}",
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(
        bind=engine,
        class_=Session,
        expire_on_commit=False,
        future=True,
    )
    try:
        yield SessionLocal
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _hash(character: str) -> str:
    return character * 64


def _legacy_table_counts(
    connection: sqlite3.Connection,
) -> dict[str, int]:
    return {
        table: int(
            connection.execute(
                f"SELECT count(*) FROM {table}"
            ).fetchone()[0]
        )
        for table in LEGACY_LIFECYCLE_TABLES
    }


def _legacy_table_rows(
    connection: sqlite3.Connection,
) -> dict[str, list[tuple[object, ...]]]:
    return {
        table: list(
            connection.execute(
                f"SELECT * FROM {table} ORDER BY id"
            ).fetchall()
        )
        for table in LEGACY_LIFECYCLE_TABLES
    }


def _document(
    *,
    scope: str = "formal",
    document_key: str = "rag-demo",
) -> KnowledgeDocument:
    return KnowledgeDocument(
        knowledge_base_id="rag-knowledge-base",
        document_key=document_key,
        source_path=f"{document_key}.md",
        source_format="markdown",
        data_scope=scope,
        status="active",
        title="RAG",
    )


def _document_version(
    document: KnowledgeDocument,
    *,
    scope: str = "formal",
) -> DocumentVersion:
    source = b"# RAG\n\nGrounded content."
    return DocumentVersion(
        document_id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        version_key="source-v1:markdown-heading-v2",
        source_version="source-v1",
        source_sha256=_hash("a"),
        source_snapshot=source,
        source_size_bytes=len(source),
        media_type="text/markdown",
        parser_contract_version="local-parser.v1",
        parser_name="markdown",
        parser_version="markdown-heading-v2",
        chunk_contract_version="markdown-heading-v2",
        parse_status="parsed",
        parse_error_code=None,
        parse_metadata={"encoding": "utf-8"},
        execution_mode="human_authored",
        provider_role="none",
        data_scope=scope,
        formal_gate_refs={"REAL_LLM": "NOT_VERIFIED"},
    )


def _index(
    *,
    scope: str = "formal",
    status: str = "validated",
) -> IndexVersion:
    validated_at = datetime.now(UTC) if status == "validated" else None
    return IndexVersion(
        index_key="keyword-baseline",
        knowledge_base_id="rag-knowledge-base",
        version_key=f"index-{scope}-{status}",
        data_scope=scope,
        status=status,
        signature_payload={"embedding": "none"},
        signature_sha256=_hash("b"),
        signature_complete=status == "validated",
        source_set_sha256=_hash("c"),
        parser_signature={"markdown": "markdown-heading-v2"},
        chunker_signature={"name": "markdown-heading-v2"},
        embedding_signature={"provider": "none"},
        retrieval_config={"algorithm": "keyword"},
        execution_mode="offline_rule",
        provider_role="none",
        formal_gate_refs={"REAL_LLM": "NOT_VERIFIED"},
        built_at=datetime.now(UTC),
        validated_at=validated_at,
    )


def test_lifecycle_graph_preserves_exact_canonical_identity(lifecycle_store):
    with lifecycle_store() as session:
        document = _document()
        session.add(document)
        session.flush()
        version = _document_version(document)
        session.add(version)
        session.flush()

        chunk = CanonicalChunk(
            document_version_id=version.id,
            knowledge_base_id=document.knowledge_base_id,
            knowledge_base_version="manifest-v1",
            data_scope="formal",
            chunk_id="knowledge://rag#rag-demo.md/rag/1",
            chunk_version=_hash("d"),
            identity_version="canonical-chunk-id.v1",
            source_path="rag-demo.md",
            source_version=version.source_version,
            parser_version="markdown-heading-v2",
            chunk_contract_version="markdown-heading-v2",
            sequence_no=1,
            heading_path=["RAG"],
            occurrence_index=1,
            source_locator={"line_start": 1, "line_end": 3},
            content="Grounded content.",
            excerpt="Grounded content.",
            content_sha256=_hash("e"),
            metadata_payload={"domain": "RAG"},
            verification_status="verified",
            verification_reasons=[],
        )
        index = _index()
        session.add_all([chunk, index])
        session.flush()
        session.add(
            IndexDocumentVersion(
                index_version_id=index.id,
                document_version_id=version.id,
                knowledge_base_id=document.knowledge_base_id,
                data_scope="formal",
                document_order=1,
                source_sha256=version.source_sha256,
            )
        )
        pointer = KnowledgeIndexPointer(
            index_key=index.index_key,
            knowledge_base_id=index.knowledge_base_id,
            data_scope="formal",
            active_index_version_id=index.id,
            revision=1,
        )
        session.add(pointer)
        session.flush()
        session.add(
            KnowledgeIndexEvent(
                pointer_id=pointer.id,
                index_key=index.index_key,
                knowledge_base_id=index.knowledge_base_id,
                data_scope="formal",
                event_type="activated",
                from_index_version_id=None,
                to_index_version_id=index.id,
                from_revision=0,
                to_revision=1,
                reason_code="initial_activation",
                event_metadata={"signature": index.signature_sha256},
            )
        )
        canonical_ref = {
            "knowledge_base_id": document.knowledge_base_id,
            "knowledge_base_version": chunk.knowledge_base_version,
            "chunk_id": chunk.chunk_id,
            "chunk_version": chunk.chunk_version,
        }
        session.add(
            ArtifactSourceLineage(
                artifact_type="course",
                artifact_id="course-1",
                artifact_version="v1",
                knowledge_base_id=document.knowledge_base_id,
                canonical_ref_hash=_hash("f"),
                canonical_ref=canonical_ref,
                document_version_id=version.id,
                canonical_chunk_id=chunk.id,
                index_version_id=index.id,
                resolution_status="resolved",
                freshness_status="fresh",
                review_status="not_required",
                data_scope="formal",
                execution_mode="offline_rule",
                provider_role="none",
                formal_gate_refs={"REAL_LLM": "NOT_VERIFIED"},
            )
        )
        session.commit()

        stored_chunk = session.scalar(select(CanonicalChunk))
        assert stored_chunk is not None
        assert stored_chunk.chunk_id == canonical_ref["chunk_id"]
        assert stored_chunk.chunk_version == canonical_ref["chunk_version"]
        assert stored_chunk.source_locator == {"line_start": 1, "line_end": 3}
        assert version.source_snapshot == b"# RAG\n\nGrounded content."


def test_document_version_and_activation_event_are_immutable(lifecycle_store):
    with lifecycle_store() as session:
        document = _document()
        session.add(document)
        session.flush()
        version = _document_version(document)
        index = _index()
        session.add_all([version, index])
        session.flush()
        pointer = KnowledgeIndexPointer(
            index_key=index.index_key,
            knowledge_base_id=index.knowledge_base_id,
            data_scope="formal",
            active_index_version_id=index.id,
            revision=1,
        )
        session.add(pointer)
        session.flush()
        activation = KnowledgeIndexEvent(
            pointer_id=pointer.id,
            index_key=index.index_key,
            knowledge_base_id=index.knowledge_base_id,
            data_scope="formal",
            event_type="activated",
            to_index_version_id=index.id,
            from_revision=0,
            to_revision=1,
        )
        session.add(activation)
        session.commit()

        version.parse_metadata = {"changed": True}
        with pytest.raises(RuntimeError, match="immutable"):
            session.commit()
        session.rollback()

        activation.reason_code = "rewritten"
        with pytest.raises(RuntimeError, match="append-only"):
            session.commit()


def test_scope_constraints_block_cross_scope_bindings(lifecycle_store):
    with lifecycle_store() as session:
        document = _document(scope="formal")
        session.add(document)
        session.flush()
        version = _document_version(document)
        demo_index = _index(scope="demo")
        session.add_all([version, demo_index])
        session.flush()

        session.add(
            IndexDocumentVersion(
                index_version_id=demo_index.id,
                document_version_id=version.id,
                knowledge_base_id=document.knowledge_base_id,
                data_scope="formal",
                document_order=1,
                source_sha256=version.source_sha256,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_pointer_revision_supports_compare_and_swap(lifecycle_store):
    with lifecycle_store() as session:
        index = _index()
        session.add(index)
        session.flush()
        pointer = KnowledgeIndexPointer(
            index_key=index.index_key,
            knowledge_base_id=index.knowledge_base_id,
            data_scope="formal",
            revision=0,
        )
        session.add(pointer)
        session.commit()

        first = session.execute(
            update(KnowledgeIndexPointer)
            .where(
                KnowledgeIndexPointer.id == pointer.id,
                KnowledgeIndexPointer.revision == 0,
            )
            .values(active_index_version_id=index.id, revision=1)
        )
        assert first.rowcount == 1
        session.commit()

        stale = session.execute(
            update(KnowledgeIndexPointer)
            .where(
                KnowledgeIndexPointer.id == pointer.id,
                KnowledgeIndexPointer.revision == 0,
            )
            .values(active_index_version_id=None, revision=1)
        )
        assert stale.rowcount == 0


def test_unresolved_and_stale_lineage_remain_explicit(lifecycle_store):
    with lifecycle_store() as session:
        unresolved = ArtifactSourceLineage(
            artifact_type="legacy_sidecar",
            artifact_id="sidecar-1",
            artifact_version="v1",
            knowledge_base_id="rag-knowledge-base",
            canonical_ref_hash=_hash("f"),
            canonical_ref={"chunk_id": "missing"},
            resolution_status="unresolved",
            freshness_status="stale",
            review_status="needs_review",
            unresolved_reason_code="canonical_chunk_unresolved",
            stale_reason_code="source_changed",
            data_scope="formal",
            execution_mode="offline_rule",
            provider_role="none",
            formal_gate_refs={"REAL_LLM": "NOT_VERIFIED"},
        )
        session.add(unresolved)
        session.commit()
        assert unresolved.document_version_id is None
        assert unresolved.canonical_chunk_id is None

        unresolved.review_status = "reviewed"
        with pytest.raises(IntegrityError):
            session.commit()


def test_stale_lineage_cannot_be_reset_or_have_its_reason_rewritten(
    lifecycle_store,
):
    with lifecycle_store() as session:
        lineage = ArtifactSourceLineage(
            artifact_type="legacy_sidecar",
            artifact_id="sidecar-monotonic",
            artifact_version="v1",
            knowledge_base_id="rag-knowledge-base",
            canonical_ref_hash=_hash("e"),
            canonical_ref={"chunk_id": "missing"},
            resolution_status="unresolved",
            freshness_status="stale",
            review_status="needs_review",
            unresolved_reason_code="canonical_chunk_unresolved",
            stale_reason_code="source_changed",
            data_scope="formal",
            execution_mode="offline_rule",
            provider_role="none",
            formal_gate_refs={"REAL_LLM": "NOT_VERIFIED"},
        )
        session.add(lineage)
        session.commit()

        lineage.freshness_status = "fresh"
        lineage.review_status = "not_required"
        with pytest.raises(
            RuntimeError,
            match="staleness is monotonic",
        ):
            session.commit()
        session.rollback()

        lineage.stale_reason_code = "different_reason"
        with pytest.raises(
            RuntimeError,
            match="stale reason is immutable",
        ):
            session.commit()


def _run_alembic(
    backend: Path,
    database: Path,
    *arguments: str,
) -> None:
    environment = dict(os.environ)
    environment["DATABASE_URL"] = f"sqlite:///{database.as_posix()}"
    environment["LLM_PROVIDER"] = "none"
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "alembic",
            "-c",
            str(backend / "alembic.ini"),
            *arguments,
        ],
        cwd=backend,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr


def test_stage5_migration_roundtrip_preserves_legacy_rows_and_triggers(
    tmp_path: Path,
):
    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage5-migration.sqlite3"
    _run_alembic(backend, database, "upgrade", "20260730_1100")

    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        user_id = connection.execute(
            "INSERT INTO user_account "
            "(username, password_hash) VALUES (?, ?)",
            ("stage5-legacy-user", "not-a-real-password-hash"),
        ).lastrowid
        course_id = connection.execute(
            "INSERT INTO course "
            "(user_id, title, domain, status) VALUES (?, ?, ?, ?)",
            (user_id, "Stage 5 legacy course", "AI", "published"),
        ).lastrowid
        goal_id = connection.execute(
            "INSERT INTO learning_goal "
            "(user_id, raw_input, confirmed) VALUES (?, ?, ?)",
            (user_id, "Preserve legacy lifecycle rows", 1),
        ).lastrowid
        task_id = connection.execute(
            "INSERT INTO generation_task "
            "(user_id, learning_goal_id, status, generation_options, "
            "result_course_id) VALUES (?, ?, ?, ?, ?)",
            (user_id, goal_id, "completed", '{"legacy":true}', course_id),
        ).lastrowid
        connection.execute(
            "UPDATE course SET generation_task_id = ? WHERE id = ?",
            (task_id, course_id),
        )
        connection.execute(
            "INSERT INTO agent_log "
            "(task_id, agent_key, agent_name, status, output_data) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                task_id,
                "evidence_sidecar",
                "Legacy evidence sidecar",
                "success",
                '{"evidence_sidecar":{"contract_version":"phase6.evidence-sidecar.v1"}}',
            ),
        )
        tutor_session_id = connection.execute(
            "INSERT INTO tutor_session "
            "(user_id, course_id, title, status) VALUES (?, ?, ?, ?)",
            (user_id, course_id, "Legacy tutor session", "active"),
        ).lastrowid
        tutor_message_id = connection.execute(
            "INSERT INTO tutor_message "
            "(session_id, sequence_no, role, status, content, source, "
            "execution_mode, fallback_used) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tutor_session_id,
                1,
                "assistant",
                "completed",
                "Legacy grounded answer",
                "rule",
                "fallback",
                1,
            ),
        ).lastrowid
        tutor_request_id = connection.execute(
            "INSERT INTO tutor_request "
            "(user_id, course_id, client_request_id, session_id, "
            "assistant_message_id, status, http_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                course_id,
                "legacy-request-1",
                tutor_session_id,
                tutor_message_id,
                "completed",
                200,
            ),
        ).lastrowid
        connection.execute(
            "UPDATE tutor_message SET request_id = ? WHERE id = ?",
            (tutor_request_id, tutor_message_id),
        )
        connection.execute(
            "INSERT INTO tutor_grounding_receipt "
            "(request_id, assistant_message_id, contract_version, "
            "receipt_payload, receipt_sha256) VALUES (?, ?, ?, ?, ?)",
            (
                tutor_request_id,
                tutor_message_id,
                "tutor.grounding-receipt.v1",
                '{"canonical_refs":[],"knowledge_insufficient":true}',
                _hash("e"),
            ),
        )
        connection.execute(
            "INSERT INTO learning_event "
            "(user_id, course_id, event_type, contract_version, "
            "tutor_session_id, tutor_message_id, evidence_payload, "
            "event_payload, source, execution_mode, fallback_used, "
            "idempotency_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                course_id,
                "tutor_answer",
                "learning.event.v1",
                tutor_session_id,
                tutor_message_id,
                '{"canonical_refs":[]}',
                '{"status":"recorded"}',
                "rule",
                "fallback",
                1,
                "legacy-learning-event-1",
            ),
        )
        connection.commit()
        legacy_counts = _legacy_table_counts(connection)
        legacy_rows = _legacy_table_rows(connection)
        assert legacy_counts == {
            table: 1 for table in LEGACY_LIFECYCLE_TABLES
        }
    finally:
        connection.close()

    _run_alembic(backend, database, "upgrade", "head")
    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        revision = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        triggers = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        assert revision == (CURRENT_ALEMBIC_HEAD,)
        assert STAGE5_TABLES <= tables
        assert STAGE6_RETRIEVAL_TABLES <= tables
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute(
            "SELECT count(*) FROM user_account "
            "WHERE username = 'stage5-legacy-user'"
        ).fetchone() == (1,)
        assert _legacy_table_counts(connection) == legacy_counts
        assert _legacy_table_rows(connection) == legacy_rows
        expected_lifecycle_triggers = {
            "trg_artifact_source_lineage_no_delete",
            "trg_artifact_source_lineage_provenance_no_update",
            "trg_canonical_chunk_no_delete",
            "trg_canonical_chunk_no_update",
            "trg_document_version_no_delete",
            "trg_document_version_no_update",
            "trg_index_document_version_no_delete",
            "trg_index_document_version_no_update",
            "trg_index_chunk_materialization_no_delete",
            "trg_index_chunk_materialization_no_update",
            "trg_index_version_no_delete",
            "trg_index_version_provenance_no_update",
            "trg_knowledge_index_event_no_delete",
            "trg_knowledge_index_event_no_update",
            "trg_retrieval_run_hit_no_delete",
            "trg_retrieval_run_hit_no_update",
            "trg_retrieval_run_no_delete",
            "trg_retrieval_run_no_update",
        }
        assert expected_lifecycle_triggers <= triggers

        connection.execute(
            "INSERT INTO knowledge_document "
            "(knowledge_base_id, document_key, source_path, source_format, "
            "data_scope) VALUES (?, ?, ?, ?, ?)",
            ("rag-knowledge-base", "doc", "doc.md", "markdown", "formal"),
        )
        document_id = connection.execute(
            "SELECT id FROM knowledge_document"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO document_version "
            "(document_id, knowledge_base_id, version_key, source_version, "
            "source_sha256, source_snapshot, source_size_bytes, media_type, "
            "parser_contract_version, parser_name, parser_version, "
            "chunk_contract_version, parse_status, execution_mode, "
            "provider_role, data_scope) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document_id,
                "rag-knowledge-base",
                "v1",
                "source-v1",
                _hash("a"),
                b"source",
                6,
                "text/markdown",
                "local-parser.v1",
                "markdown",
                "markdown-heading-v2",
                "markdown-heading-v2",
                "parsed",
                "human_authored",
                "none",
                "formal",
            ),
        )
        connection.commit()
        with pytest.raises(
            sqlite3.IntegrityError,
            match="document_version rows are immutable",
        ):
            connection.execute(
                "UPDATE document_version SET source_snapshot = ?",
                (b"rewritten",),
            )
        connection.rollback()

        now = datetime.now(UTC).isoformat()
        connection.execute(
            "INSERT INTO index_version "
            "(index_key, knowledge_base_id, version_key, data_scope, status, "
            "signature_payload, signature_sha256, signature_complete, "
            "source_set_sha256, parser_signature, chunker_signature, "
            "embedding_signature, retrieval_config, execution_mode, "
            "provider_role, built_at, validated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "keyword",
                "rag-knowledge-base",
                "v1",
                "formal",
                "validated",
                "{}",
                _hash("b"),
                1,
                _hash("c"),
                "{}",
                "{}",
                '{"provider":"none"}',
                "{}",
                "offline_rule",
                "none",
                now,
                now,
            ),
        )
        index_id = connection.execute(
            "SELECT id FROM index_version"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO knowledge_index_pointer "
            "(index_key, knowledge_base_id, data_scope, "
            "active_index_version_id, revision) VALUES (?, ?, ?, ?, ?)",
            ("keyword", "rag-knowledge-base", "formal", index_id, 1),
        )
        pointer_id = connection.execute(
            "SELECT id FROM knowledge_index_pointer"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO knowledge_index_event "
            "(pointer_id, index_key, knowledge_base_id, data_scope, "
            "event_type, to_index_version_id, from_revision, "
            "to_revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                pointer_id,
                "keyword",
                "rag-knowledge-base",
                "formal",
                "activated",
                index_id,
                0,
                1,
            ),
        )
        connection.commit()
        with pytest.raises(
            sqlite3.IntegrityError,
            match="knowledge_index_event rows are append-only",
        ):
            connection.execute(
                "DELETE FROM knowledge_index_event WHERE pointer_id = ?",
                (pointer_id,),
            )
        connection.rollback()

        with pytest.raises(
            sqlite3.IntegrityError,
            match="index_version provenance is immutable",
        ):
            connection.execute(
                "UPDATE index_version SET id = id + 100 WHERE id = ?",
                (index_id,),
            )
        connection.rollback()

        connection.execute(
            "INSERT INTO artifact_source_lineage "
            "(artifact_type, artifact_id, artifact_version, "
            "knowledge_base_id, canonical_ref_hash, canonical_ref, "
            "resolution_status, freshness_status, review_status, "
            "unresolved_reason_code, stale_reason_code, data_scope, "
            "execution_mode, provider_role, formal_gate_refs) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy_sidecar",
                "sidecar-migrated",
                "v1",
                "rag-knowledge-base",
                _hash("d"),
                '{"chunk_id":"missing"}',
                "unresolved",
                "stale",
                "needs_review",
                "canonical_chunk_unresolved",
                "source_changed",
                "formal",
                "offline_rule",
                "none",
                '{"REAL_LLM":"NOT_VERIFIED"}',
            ),
        )
        connection.commit()
        lineage_id = connection.execute(
            "SELECT id FROM artifact_source_lineage "
            "WHERE artifact_id = 'sidecar-migrated'"
        ).fetchone()[0]
        with pytest.raises(
            sqlite3.IntegrityError,
            match="artifact_source_lineage provenance is immutable",
        ):
            connection.execute(
                "UPDATE artifact_source_lineage "
                "SET freshness_status = 'fresh', "
                "review_status = 'not_required' WHERE id = ?",
                (lineage_id,),
            )
        connection.rollback()
        with pytest.raises(
            sqlite3.IntegrityError,
            match="artifact_source_lineage provenance is immutable",
        ):
            connection.execute(
                "UPDATE artifact_source_lineage "
                "SET stale_reason_code = 'different_reason' WHERE id = ?",
                (lineage_id,),
            )
        connection.rollback()
        with pytest.raises(
            sqlite3.IntegrityError,
            match="artifact_source_lineage provenance is immutable",
        ):
            connection.execute(
                "UPDATE artifact_source_lineage SET id = id + 100 "
                "WHERE id = ?",
                (lineage_id,),
            )
        connection.rollback()
    finally:
        connection.close()

    _run_alembic(backend, database, "downgrade", "20260730_1100")
    connection = sqlite3.connect(database)
    try:
        remaining_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert not (STAGE5_TABLES | STAGE6_RETRIEVAL_TABLES).intersection(
            remaining_tables
        )
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute(
            "SELECT count(*) FROM user_account "
            "WHERE username = 'stage5-legacy-user'"
        ).fetchone() == (1,)
        assert _legacy_table_counts(connection) == legacy_counts
        assert _legacy_table_rows(connection) == legacy_rows
    finally:
        connection.close()

    _run_alembic(backend, database, "upgrade", "head")
    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (CURRENT_ALEMBIC_HEAD,)
        final_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert STAGE6_RETRIEVAL_TABLES <= final_tables
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert connection.execute(
            "SELECT count(*) FROM user_account "
            "WHERE username = 'stage5-legacy-user'"
        ).fetchone() == (1,)
        assert _legacy_table_counts(connection) == legacy_counts
        assert _legacy_table_rows(connection) == legacy_rows
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
