from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    IndexVersion,
)
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.knowledge_parsers import DocumentParseError
from app.services.knowledge_parsers import SourceSnapshot, parse_document
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
)


KNOWLEDGE_ROOT = (
    Path(__file__).resolve().parents[1] / "app" / "data" / "knowledge_base"
)


@pytest.fixture()
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, class_=Session, future=True)
    Base.metadata.drop_all(engine)
    engine.dispose()


def _active_authority(db: Session):
    lifecycle = KnowledgeLifecycleService(db)
    bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
    built = lifecycle.build_index(bootstrap.knowledge_base_id)
    assert lifecycle.validate_index(built.index_version_id).valid
    lifecycle.activate_index(
        knowledge_base_id=bootstrap.knowledge_base_id,
        index_version_id=built.index_version_id,
        expected_revision=0,
    )
    authority = DatabaseKnowledgeAuthority(
        db, knowledge_base_id=bootstrap.knowledge_base_id
    )
    return lifecycle, bootstrap, built, authority


def test_current_reads_require_database_active_pointer_and_never_scan_files(
    session_factory,
):
    with session_factory() as db:
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id="missing-kb"
        )
        result = authority.search(query="RAG")
        assert result.knowledge_insufficient is True
        assert result.retrieved_chunks == []
        assert result.root_path == "db://knowledge-index/unavailable"
        assert "active_index_missing" in result.insufficiency_reasons
        assert authority.list_chunks() == []
        assert authority.resolve_locator(
            {
                "source_path": "rag.md",
                "heading_path": ["RAG"],
                "occurrence_index": 1,
            }
        ) is None


def test_current_search_and_historical_exact_selector_use_persisted_chunks(
    session_factory,
):
    with session_factory() as db:
        _lifecycle, bootstrap, _built, authority = _active_authority(db)
        result = authority.search(query="RAG")
        assert result.manifest_status == "verified"
        assert result.knowledge_insufficient is False
        assert result.retrieved_chunks
        chunk = authority.list_chunks()[0]
        selector = {
            **chunk.selector(),
            "knowledge_base_id": bootstrap.knowledge_base_id,
            "knowledge_base_version": chunk.knowledge_base_version,
            "source_sha256": chunk.source_sha256,
        }
        resolved = authority.resolve_selector(selector)
        assert resolved is not None
        assert resolved.chunk_id == chunk.chunk_id
        assert authority.resolve_selector(
            {**selector, "source_sha256": "f" * 64}
        ) is None
        assert authority.resolve_selector(
            {**selector, "chunk_version": "f" * 64}
        ) is None


def test_historical_resolution_rejects_tampered_document_snapshot_hash(
    session_factory,
):
    with session_factory() as db:
        _lifecycle, _bootstrap, _built, authority = _active_authority(db)
        chunk = authority.list_chunks()[0]
        selector = {**chunk.selector(), "source_sha256": chunk.source_sha256}
        assert authority.resolve_selector(selector) is not None
        db.execute(
            text(
                "UPDATE document_version "
                "SET source_sha256 = :sha WHERE id = :version_id"
            ),
            {"sha": "f" * 64, "version_id": 1},
        )
        db.expire_all()
        assert authority.resolve_selector(selector) is None


def test_lineage_is_idempotent_unresolved_is_explicit_and_truth_cannot_change(
    session_factory,
):
    with session_factory() as db:
        _lifecycle, _bootstrap, _built, authority = _active_authority(db)
        chunk = authority.list_chunks()[0]
        kwargs = {
            "artifact_type": "handout_chapter",
            "artifact_id": "chapter:01",
            "artifact_version": "a" * 64,
            "canonical_refs": [chunk.selector()],
            "execution_mode": "offline_rule",
            "provider_role": "none",
            "formal_gate_refs": {"quality_gate": "offline_only"},
        }
        first, first_created = authority.record_lineage(**kwargs)[0]
        second, second_created = authority.record_lineage(**kwargs)[0]
        assert first.id == second.id
        assert first_created is True
        assert second_created is False
        assert first.resolution_status == "resolved"
        assert (
            db.scalar(select(func.count()).select_from(ArtifactSourceLineage))
            == 1
        )
        with pytest.raises(ValueError, match="artifact lineage identity conflict"):
            authority.record_lineage(
                **{**kwargs, "execution_mode": "mock"}
            )

        unresolved, created = authority.record_lineage(
            artifact_type="handout_chapter",
            artifact_id="chapter:02",
            artifact_version="b" * 64,
            canonical_refs=[
                {**chunk.selector(), "chunk_version": "f" * 64}
            ],
            execution_mode="offline_rule",
            provider_role="none",
        )[0]
        assert created is True
        assert unresolved.resolution_status == "unresolved"
        assert unresolved.document_version_id is None
        assert unresolved.canonical_chunk_id is None
        assert unresolved.unresolved_reason_code == "canonical_ref_unresolved"
        historical_current, historical_created = authority.record_lineage(
            artifact_type="handout_chapter",
            artifact_id="chapter:historical-current",
            artifact_version="c" * 64,
            canonical_refs=[chunk.selector()],
            execution_mode="offline_rule",
            provider_role="none",
            strict_current_index=False,
        )[0]
        assert historical_created is True
        assert historical_current.resolution_status == "resolved"
        assert historical_current.index_version_id is None


def test_runtime_signature_mismatch_and_dependency_failure_fail_closed(
    session_factory, monkeypatch
):
    with session_factory() as db:
        _lifecycle, bootstrap, built, _authority = _active_authority(db)
        mismatch = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=bootstrap.knowledge_base_id,
            runtime_signature={"parser": {"contract_version": "wrong"}},
        )
        result = mismatch.search(query="RAG")
        assert result.knowledge_insufficient is True
        assert "runtime_parser_signature_mismatch" in result.insufficiency_reasons
        index = db.get(IndexVersion, built.index_version_id)
        assert index is not None
        assert index.status == "needs_reindex"

    with session_factory() as db:
        _lifecycle, bootstrap, built, authority = _active_authority(db)

        def unavailable_signature():
            raise DocumentParseError(
                "parser_dependency_unavailable",
                "missing",
                source_path="",
            )

        monkeypatch.setattr(
            "app.services.knowledge_parsers.parser_signature",
            unavailable_signature,
        )
        result = authority.search(query="RAG")
        assert result.knowledge_insufficient is True
        assert "runtime_parser_signature_unavailable" in result.insufficiency_reasons
        index = db.get(IndexVersion, built.index_version_id)
        assert index is not None
        assert index.status == "needs_reindex"


@pytest.mark.parametrize(
    ("component", "reason"),
    (
        ("parser", "runtime_parser_signature_mismatch"),
        ("chunker", "runtime_chunker_signature_mismatch"),
        ("embedding", "runtime_embedding_signature_mismatch"),
        ("retrieval", "runtime_retrieval_config_mismatch"),
    ),
)
def test_each_runtime_signature_component_drifts_fail_closed(
    session_factory, component, reason
):
    with session_factory() as db:
        _lifecycle, bootstrap, built, _authority = _active_authority(db)
        authority = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=bootstrap.knowledge_base_id,
            runtime_signature={component: {"contract_version": "drifted"}},
        )
        result = authority.search(query="RAG")
        assert result.knowledge_insufficient is True
        assert reason in result.insufficiency_reasons
        index = db.get(IndexVersion, built.index_version_id)
        assert index is not None
        assert index.status == "needs_reindex"


def test_new_lineage_rejects_historical_chunk_outside_active_index_but_backfill_can_resolve(
    session_factory,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        registered = lifecycle.register_snapshot(
            knowledge_base_id=bootstrap.knowledge_base_id,
            knowledge_base_version=bootstrap.knowledge_base_version,
            snapshot=SourceSnapshot(
                source_path="retired.md",
                source_version="retired-v1",
                content=b"# Retired\n\n## History\n\nHistorical evidence only.\n",
            ),
        )
        retired_document = registered["document"]
        retired_document.status = "retired"
        built = lifecycle.build_index(bootstrap.knowledge_base_id)
        assert lifecycle.validate_index(built.index_version_id).valid
        lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=built.index_version_id,
            expected_revision=0,
        )
        retired_row = db.scalar(
            select(CanonicalChunk).where(
                CanonicalChunk.document_version_id
                == registered["document_version"].id
            )
        )
        assert retired_row is not None
        selector = {
            "knowledge_base_id": retired_row.knowledge_base_id,
            "knowledge_base_version": retired_row.knowledge_base_version,
            "chunk_id": retired_row.chunk_id,
            "chunk_version": retired_row.chunk_version,
            "source_path": retired_row.source_path,
            "heading_path": retired_row.heading_path,
            "occurrence_index": retired_row.occurrence_index,
            "identity_version": retired_row.identity_version,
            "parser_version": retired_row.parser_version,
            "source_version": retired_row.source_version,
            "content_sha256": retired_row.content_sha256,
        }
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert authority.resolve_selector(selector) is not None
        with pytest.raises(
            ValueError, match="outside the active index"
        ):
            authority.record_lineage(
                artifact_type="handout_chapter",
                artifact_id="new:retired",
                artifact_version="a" * 64,
                canonical_refs=[selector],
                execution_mode="offline_rule",
                provider_role="none",
            )
        historical, created = authority.record_lineage(
            artifact_type="handout_chapter",
            artifact_id="backfill:retired",
            artifact_version="b" * 64,
            canonical_refs=[selector],
            execution_mode="offline_rule",
            provider_role="none",
            strict_current_index=False,
        )[0]
        assert created is True
        assert historical.resolution_status == "resolved"
        assert historical.index_version_id is None
        assert historical.freshness_status == "stale"
        assert historical.review_status == "needs_review"
        assert (
            historical.stale_reason_code
            == "historical_ref_outside_active_index"
        )


def test_first_historical_backfill_after_replacement_is_resolved_but_stale(
    session_factory,
):
    with session_factory() as db:
        lifecycle, bootstrap, _built, authority = _active_authority(db)
        historical_chunk = authority.list_chunks()[0]
        historical_selector = {
            **historical_chunk.selector(),
            "source_sha256": historical_chunk.source_sha256,
        }

        lifecycle.register_snapshot(
            knowledge_base_id=bootstrap.knowledge_base_id,
            knowledge_base_version="rag-demo-kb-replacement-v2",
            snapshot=SourceSnapshot(
                source_path=historical_chunk.source_path,
                source_version="replacement-v2",
                content=(
                    b"# Replacement\n\n"
                    b"## Current evidence\n\n"
                    b"Only the replacement belongs to the active index.\n"
                ),
            ),
        )
        replacement = lifecycle.build_index(bootstrap.knowledge_base_id)
        assert lifecycle.validate_index(replacement.index_version_id).valid
        status = lifecycle.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id,
            mark_drift=False,
        )
        lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=replacement.index_version_id,
            expected_revision=status.pointer_revision,
        )

        refreshed = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert refreshed.resolve_selector(historical_selector) is not None
        lineage, created = refreshed.record_lineage(
            artifact_type="evidence_sidecar",
            artifact_id="late-backfill:historical",
            artifact_version="e" * 64,
            canonical_refs=[historical_selector],
            execution_mode="offline_rule",
            provider_role="none",
            strict_current_index=False,
        )[0]
        assert created is True
        assert lineage.resolution_status == "resolved"
        assert lineage.document_version_id is not None
        assert lineage.canonical_chunk_id is not None
        assert lineage.index_version_id is None
        assert lineage.freshness_status == "stale"
        assert lineage.review_status == "needs_review"
        assert (
            lineage.stale_reason_code
            == "historical_ref_outside_active_index"
        )


def test_same_artifact_and_ref_can_coexist_across_data_scopes(
    session_factory,
):
    with session_factory() as db:
        lifecycle = KnowledgeLifecycleService(db)
        bootstrap = lifecycle.bootstrap_legacy_manifest(KNOWLEDGE_ROOT)
        formal_index = lifecycle.build_index(bootstrap.knowledge_base_id)
        assert lifecycle.validate_index(formal_index.index_version_id).valid
        lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=formal_index.index_version_id,
            expected_revision=0,
        )
        lifecycle.bootstrap_legacy_manifest(
            KNOWLEDGE_ROOT, data_scope="test"
        )
        test_index = lifecycle.build_index(
            bootstrap.knowledge_base_id, data_scope="test"
        )
        assert lifecycle.validate_index(test_index.index_version_id).valid
        lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=test_index.index_version_id,
            expected_revision=0,
            data_scope="test",
        )
        formal = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="formal",
        )
        test = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
        )
        selector = formal.list_chunks()[0].selector()
        first = formal.record_lineage(
            artifact_type="handout_chapter",
            artifact_id="chapter:shared",
            artifact_version="c" * 64,
            canonical_refs=[selector],
            execution_mode="offline_rule",
            provider_role="none",
        )[0]
        second = test.record_lineage(
            artifact_type="handout_chapter",
            artifact_id="chapter:shared",
            artifact_version="c" * 64,
            canonical_refs=[selector],
            execution_mode="offline_rule",
            provider_role="none",
        )[0]
        assert first[1] is True and second[1] is True
        assert first[0].id != second[0].id
        assert {first[0].data_scope, second[0].data_scope} == {
            "formal",
            "test",
        }


def test_existing_unresolved_lineage_stays_immutable_when_ref_later_resolves(
    session_factory,
):
    with session_factory() as db:
        lifecycle, bootstrap, _old_index, authority = _active_authority(db)
        snapshot = SourceSnapshot(
            source_path="future.md",
            source_version="future-v1",
            content=b"# Future\n\n## Evidence\n\nAvailable later.\n",
        )
        parsed = parse_document(snapshot)
        section = parsed.sections[0]
        chunk_id = compute_chunk_id(
            source_path=snapshot.source_path,
            heading_path=section.heading_path,
            occurrence_index=section.occurrence_index,
        )
        chunk_version = compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=parsed.parser_version,
            source_version=snapshot.source_version,
            content_sha256=section.content_sha256,
        )
        selector = {
            "knowledge_base_id": bootstrap.knowledge_base_id,
            "knowledge_base_version": bootstrap.knowledge_base_version,
            "chunk_id": chunk_id,
            "chunk_version": chunk_version,
            "source_path": snapshot.source_path,
            "heading_path": list(section.heading_path),
            "occurrence_index": section.occurrence_index,
            "identity_version": CHUNK_IDENTITY_VERSION,
            "parser_version": parsed.parser_version,
            "source_version": snapshot.source_version,
            "content_sha256": section.content_sha256,
        }
        kwargs = {
            "artifact_type": "handout_chapter",
            "artifact_id": "future:01",
            "artifact_version": "d" * 64,
            "canonical_refs": [selector],
            "execution_mode": "offline_rule",
            "provider_role": "none",
            "strict_current_index": False,
        }
        unresolved, created = authority.record_lineage(**kwargs)[0]
        assert created is True
        assert unresolved.resolution_status == "unresolved"

        lifecycle.register_snapshot(
            knowledge_base_id=bootstrap.knowledge_base_id,
            knowledge_base_version=bootstrap.knowledge_base_version,
            snapshot=snapshot,
        )
        rebuilt = lifecycle.build_index(bootstrap.knowledge_base_id)
        assert lifecycle.validate_index(rebuilt.index_version_id).valid
        status = lifecycle.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id,
            mark_drift=False,
        )
        lifecycle.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=rebuilt.index_version_id,
            expected_revision=status.pointer_revision,
        )
        refreshed = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert refreshed.resolve_selector(selector) is not None
        replayed, replay_created = refreshed.record_lineage(**kwargs)[0]
        assert replay_created is False
        assert replayed.id == unresolved.id
        assert replayed.resolution_status == "unresolved"
        assert replayed.document_version_id is None
        assert replayed.canonical_chunk_id is None
        assert replayed.index_version_id is None
