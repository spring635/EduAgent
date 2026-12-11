from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
from typing import Any

import pytest
from sqlalchemy import create_engine, event, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401  # register every FK target in Base.metadata
from app.db.base import Base
from app.models.knowledge import (
    CanonicalChunk,
    DocumentVersion,
    IndexChunkMaterialization,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    RetrievalRun,
    RetrievalRunHit,
    compute_index_chunk_materialization_sha256,
)


UTC = timezone.utc
CURRENT_ALEMBIC_HEAD = "20260822_1800"
STAGE6_TABLES = {
    "index_chunk_materialization",
    "retrieval_run",
    "retrieval_run_hit",
}
STAGE6_TRIGGERS = {
    "trg_index_chunk_materialization_no_delete",
    "trg_index_chunk_materialization_no_update",
    "trg_retrieval_run_hit_no_delete",
    "trg_retrieval_run_hit_no_update",
    "trg_retrieval_run_no_delete",
    "trg_retrieval_run_no_update",
}


@pytest.fixture()
def retrieval_store(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'retrieval.db').as_posix()}",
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


def _hash(value: bytes | str) -> str:
    payload = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(payload).hexdigest()


def _normalized_vector_blob() -> bytes:
    return struct.pack("<512f", 1.0, *([0.0] * 511))


def _persist_index_graph(
    session: Session,
    *,
    scope: str = "test",
) -> tuple[IndexVersion, CanonicalChunk, DocumentVersion]:
    source = b"# RAG\n\nGrounded retrieval content."
    document = KnowledgeDocument(
        knowledge_base_id="rag-knowledge-base",
        document_key=f"rag-demo-{scope}",
        source_path=f"rag-demo-{scope}.md",
        source_format="markdown",
        data_scope=scope,
        status="active",
        title="RAG",
    )
    session.add(document)
    session.flush()
    document_version = DocumentVersion(
        document_id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        version_key="source-v1:markdown-heading-v2",
        source_version="source-v1",
        source_sha256=_hash(source),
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
    session.add(document_version)
    session.flush()
    chunk_content = "Grounded retrieval content."
    chunk = CanonicalChunk(
        document_version_id=document_version.id,
        knowledge_base_id=document.knowledge_base_id,
        knowledge_base_version="manifest-v1",
        data_scope=scope,
        chunk_id=f"knowledge://rag#{scope}/rag/1",
        chunk_version=_hash(f"chunk-{scope}"),
        identity_version="canonical-chunk-id.v1",
        source_path=document.source_path,
        source_version=document_version.source_version,
        parser_version="markdown-heading-v2",
        chunk_contract_version="markdown-heading-v2",
        sequence_no=1,
        heading_path=["RAG"],
        occurrence_index=1,
        source_locator={"line_start": 1, "line_end": 3},
        content=chunk_content,
        excerpt=chunk_content,
        content_sha256=_hash(chunk_content),
        metadata_payload={"domain": "RAG"},
        verification_status="verified",
        verification_reasons=[],
    )
    index = IndexVersion(
        index_key="canonical-keyword",
        knowledge_base_id=document.knowledge_base_id,
        version_key=f"hybrid-{scope}-v1",
        data_scope=scope,
        status="validated",
        signature_payload={"contract_version": "knowledge.index.v1"},
        signature_sha256=_hash(f"signature-{scope}"),
        signature_complete=True,
        source_set_sha256=_hash(f"source-set-{scope}"),
        parser_signature={"markdown": "markdown-heading-v2"},
        chunker_signature={"name": "markdown-heading-v2"},
        embedding_signature={"provider": "local_bge", "dimensions": 512},
        retrieval_config={"algorithm": "hybrid"},
        execution_mode="offline_rule",
        provider_role="none",
        formal_gate_refs={"REAL_LLM": "NOT_VERIFIED"},
        built_at=datetime.now(UTC),
        validated_at=datetime.now(UTC),
    )
    session.add_all([chunk, index])
    session.flush()
    session.add(
        IndexDocumentVersion(
            index_version_id=index.id,
            document_version_id=document_version.id,
            knowledge_base_id=document.knowledge_base_id,
            data_scope=scope,
            document_order=1,
            source_sha256=document_version.source_sha256,
        )
    )
    session.flush()
    return index, chunk, document_version


def _materialization(
    index: IndexVersion,
    chunk: CanonicalChunk,
    document_version: DocumentVersion,
    **overrides: Any,
) -> IndexChunkMaterialization:
    vector = overrides.pop("embedding_vector", _normalized_vector_blob())
    term_frequencies = overrides.pop(
        "term_frequencies",
        {"rag": 2, "retrieval": 1},
    )
    document_length = overrides.pop(
        "document_length",
        sum(term_frequencies.values()),
    )
    embedding_dimensions = overrides.pop("embedding_dimensions", 512)
    embedding_sha256 = overrides.pop(
        "embedding_sha256",
        _hash(vector),
    )
    values: dict[str, Any] = {
        "index_version_id": index.id,
        "canonical_chunk_id": chunk.id,
        "document_version_id": document_version.id,
        "knowledge_base_id": index.knowledge_base_id,
        "data_scope": index.data_scope,
        "document_length": document_length,
        "term_frequencies": term_frequencies,
        "embedding_dimensions": embedding_dimensions,
        "embedding_vector": vector,
        "embedding_sha256": embedding_sha256,
    }
    values.update(overrides)
    values.setdefault(
        "materialization_sha256",
        compute_index_chunk_materialization_sha256(
            index_version_id=values["index_version_id"],
            canonical_chunk_id=values["canonical_chunk_id"],
            document_version_id=values["document_version_id"],
            knowledge_base_id=values["knowledge_base_id"],
            data_scope=values["data_scope"],
            document_length=values["document_length"],
            term_frequencies=values["term_frequencies"],
            embedding_dimensions=values["embedding_dimensions"],
            embedding_sha256=values["embedding_sha256"],
        ),
    )
    return IndexChunkMaterialization(**values)


def _retrieval_run(index: IndexVersion, **overrides: Any) -> RetrievalRun:
    values: dict[str, Any] = {
        "run_key": "retrieval-run-1",
        "query_sha256": _hash("how does RAG retrieval work"),
        "purpose": "evaluation",
        "knowledge_base_id": index.knowledge_base_id,
        "data_scope": index.data_scope,
        "index_version_id": index.id,
        "retrieval_config": {
            "strategy": "hybrid",
            "bm25": {"k1": 1.2, "b": 0.75},
            "rrf": {"k": 60},
        },
        "truth_dimensions": {
            "split": "development",
            "category": "semantic_paraphrase",
        },
        "top_k": 5,
        "status": "completed",
        "candidate_count": 1,
        "latency_ms": 12,
        "fallback_used": False,
        "fallback_reason_code": None,
        "safety_reason_code": "retrieval_completed",
        "physical_call_count": 1,
        "external_call_count": 0,
        "external_cost_usd": Decimal("0"),
        "execution_mode": "offline_rule",
        "provider_role": "embedding",
    }
    values.update(overrides)
    return RetrievalRun(**values)


def test_retrieval_graph_persists_only_hash_and_branch_scores(
    retrieval_store,
):
    with retrieval_store() as session:
        index, chunk, document_version = _persist_index_graph(session)
        materialization = _materialization(index, chunk, document_version)
        session.add(materialization)
        session.flush()
        run = _retrieval_run(index)
        session.add(run)
        session.flush()
        hit = RetrievalRunHit(
            retrieval_run_id=run.id,
            materialization_id=materialization.id,
            index_version_id=index.id,
            canonical_chunk_id=chunk.id,
            knowledge_base_id=index.knowledge_base_id,
            data_scope=index.data_scope,
            final_rank=1,
            final_score=0.032786885,
            keyword_rank=2,
            keyword_score=1.25,
            vector_rank=1,
            vector_score=0.88,
            rrf_rank=1,
            rrf_score=0.032786885,
        )
        session.add(hit)
        session.commit()

        assert run.query_sha256 == _hash("how does RAG retrieval work")
        assert "query" not in RetrievalRun.__table__.columns
        assert run.external_call_count == 0
        assert run.external_cost_usd == Decimal("0")
        assert materialization.embedding_dimensions == 512
        assert len(materialization.embedding_vector) == 2048
        assert hit.keyword_rank == 2
        assert hit.vector_rank == 1
        assert hit.rrf_rank == 1


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"embedding_vector": b"\x00" * 2044},
            "512 float32",
        ),
        (
            {"embedding_sha256": "0" * 64},
            "vector hash mismatch",
        ),
        (
            {"embedding_vector": struct.pack("<512f", *([0.5] * 512))},
            "L2 normalized",
        ),
        (
            {"materialization_sha256": "0" * 64},
            "materialization hash mismatch",
        ),
        (
            {"document_length": 4},
            "sum to document_length",
        ),
    ],
)
def test_materialization_rejects_invalid_or_tampered_payload(
    retrieval_store,
    overrides,
    message,
):
    with retrieval_store() as session:
        index, chunk, document_version = _persist_index_graph(session)
        materialization = _materialization(
            index,
            chunk,
            document_version,
            **overrides,
        )
        session.add(materialization)
        with pytest.raises(ValueError, match=message):
            session.commit()


def test_database_constraints_reject_wrong_dimensions_and_scope(
    retrieval_store,
):
    with retrieval_store() as session:
        index, chunk, document_version = _persist_index_graph(session)
        valid = _materialization(index, chunk, document_version)
        values = {
            column.name: getattr(valid, column.name)
            for column in IndexChunkMaterialization.__table__.columns
            if column.name not in {"id", "created_at"}
        }
        values["embedding_dimensions"] = 511
        with pytest.raises(IntegrityError):
            session.execute(
                insert(IndexChunkMaterialization.__table__).values(**values)
            )
            session.commit()
        session.rollback()

        wrong_scope = _materialization(
            index,
            chunk,
            document_version,
            data_scope="formal",
        )
        session.add(wrong_scope)
        with pytest.raises(IntegrityError):
            session.commit()


def test_retrieval_records_are_immutable_in_the_orm(retrieval_store):
    with retrieval_store() as session:
        index, chunk, document_version = _persist_index_graph(session)
        materialization = _materialization(index, chunk, document_version)
        session.add(materialization)
        session.flush()
        run = _retrieval_run(index)
        session.add(run)
        session.flush()
        hit = RetrievalRunHit(
            retrieval_run_id=run.id,
            materialization_id=materialization.id,
            index_version_id=index.id,
            canonical_chunk_id=chunk.id,
            knowledge_base_id=index.knowledge_base_id,
            data_scope=index.data_scope,
            final_rank=1,
            final_score=0.03,
            keyword_rank=1,
            keyword_score=1.0,
            vector_rank=1,
            vector_score=0.8,
            rrf_rank=1,
            rrf_score=0.03,
        )
        session.add(hit)
        session.commit()

        materialization.document_length = 4
        with pytest.raises(RuntimeError, match="immutable"):
            session.commit()
        session.rollback()

        run.safety_reason_code = "rewritten"
        with pytest.raises(RuntimeError, match="immutable"):
            session.commit()
        session.rollback()

        hit.final_score = 0.5
        with pytest.raises(RuntimeError, match="immutable"):
            session.commit()
        session.rollback()

        session.delete(hit)
        with pytest.raises(RuntimeError, match="immutable"):
            session.commit()


def test_keyword_fallback_hit_still_requires_index_materialization(
    retrieval_store,
):
    with retrieval_store() as session:
        index, chunk, document_version = _persist_index_graph(session)
        materialization = _materialization(
            index,
            chunk,
            document_version,
        )
        session.add(materialization)
        session.flush()
        run = _retrieval_run(
            index,
            run_key="keyword-fallback-run",
            fallback_used=True,
            fallback_reason_code="query_embedding_failed",
            physical_call_count=1,
        )
        session.add(run)
        session.flush()
        session.add(
            RetrievalRunHit(
                retrieval_run_id=run.id,
                materialization_id=materialization.id,
                index_version_id=index.id,
                canonical_chunk_id=chunk.id,
                knowledge_base_id=index.knowledge_base_id,
                data_scope=index.data_scope,
                final_rank=1,
                final_score=0.016393442,
                keyword_rank=1,
                keyword_score=1.0,
                vector_rank=None,
                vector_score=None,
                rrf_rank=1,
                rrf_score=0.016393442,
            )
        )
        session.commit()

        missing_binding = {
            column.name: getattr(session.query(RetrievalRunHit).one(), column.name)
            for column in RetrievalRunHit.__table__.columns
            if column.name not in {"id", "created_at"}
        }
        missing_binding.update(
            {
                "retrieval_run_id": run.id,
                "materialization_id": None,
                "final_rank": 2,
                "rrf_rank": 2,
            }
        )
        with pytest.raises(IntegrityError):
            session.execute(
                insert(RetrievalRunHit.__table__).values(**missing_binding)
            )
            session.commit()


def test_run_and_hit_constraints_reject_unsafe_audit_states(retrieval_store):
    with retrieval_store() as session:
        index, chunk, document_version = _persist_index_graph(session)
        materialization = _materialization(index, chunk, document_version)
        session.add(materialization)
        session.commit()
        invalid_run = _retrieval_run(
            index,
            run_key="invalid-fallback",
            fallback_used=True,
            fallback_reason_code=None,
        )
        session.add(invalid_run)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        run = _retrieval_run(index, run_key="valid-run")
        session.add(run)
        session.flush()
        invalid_hit = RetrievalRunHit(
            retrieval_run_id=run.id,
            materialization_id=materialization.id,
            index_version_id=index.id,
            canonical_chunk_id=chunk.id,
            knowledge_base_id=index.knowledge_base_id,
            data_scope=index.data_scope,
            final_rank=1,
            final_score=0.03,
            keyword_rank=1,
            keyword_score=None,
            vector_rank=1,
            vector_score=0.8,
            rrf_rank=1,
            rrf_score=0.03,
        )
        session.add(invalid_hit)
        with pytest.raises(IntegrityError):
            session.commit()


def _run_alembic(backend: Path, database: Path, *arguments: str) -> None:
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


def test_stage6_migration_roundtrip_and_sqlite_immutability(tmp_path: Path):
    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage6-retrieval-migration.sqlite3"
    _run_alembic(backend, database, "upgrade", "20260730_1200")
    _run_alembic(backend, database, "upgrade", "head")

    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (CURRENT_ALEMBIC_HEAD,)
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
        assert STAGE6_TABLES <= tables
        assert STAGE6_TRIGGERS <= triggers
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        connection.close()

    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    with Session(engine, expire_on_commit=False) as session:
        index, chunk, document_version = _persist_index_graph(session)
        materialization = _materialization(index, chunk, document_version)
        session.add(materialization)
        session.flush()
        run = _retrieval_run(index, run_key="migration-trigger-run")
        session.add(run)
        session.flush()
        hit = RetrievalRunHit(
            retrieval_run_id=run.id,
            materialization_id=materialization.id,
            index_version_id=index.id,
            canonical_chunk_id=chunk.id,
            knowledge_base_id=index.knowledge_base_id,
            data_scope=index.data_scope,
            final_rank=1,
            final_score=0.03,
            keyword_rank=1,
            keyword_score=1.0,
            vector_rank=1,
            vector_score=0.8,
            rrf_rank=1,
            rrf_score=0.03,
        )
        session.add(hit)
        session.commit()
        row_ids = (materialization.id, run.id, hit.id)
    engine.dispose()

    connection = sqlite3.connect(database)
    try:
        for table_name, row_id in zip(
            (
                "index_chunk_materialization",
                "retrieval_run",
                "retrieval_run_hit",
            ),
            row_ids,
            strict=True,
        ):
            with pytest.raises(
                sqlite3.IntegrityError,
                match="immutable",
            ):
                connection.execute(
                    f"UPDATE {table_name} SET id = id WHERE id = ?",
                    (row_id,),
                )
            connection.rollback()
            with pytest.raises(
                sqlite3.IntegrityError,
                match="immutable",
            ):
                connection.execute(
                    f"DELETE FROM {table_name} WHERE id = ?",
                    (row_id,),
                )
            connection.rollback()
    finally:
        connection.close()

    _run_alembic(backend, database, "downgrade", "20260730_1200")
    connection = sqlite3.connect(database)
    try:
        remaining_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        remaining_triggers = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        assert not STAGE6_TABLES.intersection(remaining_tables)
        assert not STAGE6_TRIGGERS.intersection(remaining_triggers)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        connection.close()

    _run_alembic(backend, database, "upgrade", "head")
    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone() == (CURRENT_ALEMBIC_HEAD,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
