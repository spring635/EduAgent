from __future__ import annotations

import shutil
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.knowledge import ArtifactSourceLineage, IndexVersion
from app.services.knowledge_lifecycle_service import (
    DEFAULT_FORMAL_GATE_REFS,
    KnowledgeLifecycleService,
)
from app.services.knowledge_parsers import SourceSnapshot
from app.services.knowledge_runtime_service import database_knowledge_authority


KNOWLEDGE_ROOT = (
    Path(__file__).resolve().parents[1] / "app" / "data" / "knowledge_base"
)


def test_provider_disabled_source_drift_reindex_and_historical_replay(
    monkeypatch,
    tmp_path: Path,
):
    """Exercise the Stage 5 offline lifecycle without any Provider or network."""

    root = tmp_path / "knowledge"
    shutil.copytree(KNOWLEDGE_ROOT, root)
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(root))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.setenv("VOICE_PROVIDER", "none")

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    try:
        with Session(engine, future=True) as db:
            authority = database_knowledge_authority(db)
            first = authority.search(query="RAG")
            assert first.knowledge_insufficient is False
            assert first.retrieved_chunks

            historical = first.retrieved_chunks[0]
            historical_selector = {
                **historical.selector(),
                "source_sha256": historical.source_sha256,
            }
            lineage, created = authority.record_lineage(
                artifact_type="stage5_offline_rule",
                artifact_id="stage5-e2e",
                artifact_version="v1",
                canonical_refs=(historical_selector,),
                execution_mode="offline_rule",
                provider_role="none",
                formal_gate_refs=DEFAULT_FORMAL_GATE_REFS,
            )[0]
            assert created is True
            assert lineage.resolution_status == "resolved"
            first_index_id = lineage.index_version_id
            assert first_index_id is not None
            db.commit()

            source_path = root / historical.source_path
            source_path.write_text(
                source_path.read_text(encoding="utf-8")
                + "\n\n## 阶段 5 新版本\n\n重新索引后恢复当前检索。\n",
                encoding="utf-8",
            )

            drifted_authority = database_knowledge_authority(db)
            rejected = drifted_authority.search(query="RAG")
            assert rejected.knowledge_insufficient is True
            assert rejected.retrieved_chunks == []
            assert "index_needs_reindex" in rejected.insufficiency_reasons

            db.refresh(lineage)
            assert lineage.freshness_status == "stale"
            assert lineage.review_status == "needs_review"
            assert lineage.stale_reason_code == "source_hash_mismatch"
            assert drifted_authority.resolve_selector(historical_selector) is not None

            lifecycle = KnowledgeLifecycleService(db)
            registered = lifecycle.register_snapshot(
                knowledge_base_id=historical.knowledge_base_id,
                knowledge_base_version="rag-demo-kb-v2",
                snapshot=SourceSnapshot.from_file(
                    source_path,
                    source_path=historical.source_path,
                    source_version="rag-knowledge-base-demo-v2",
                ),
            )
            assert registered["created_version"] is True
            built = lifecycle.build_index(historical.knowledge_base_id)
            assert built.index_version_id != first_index_id
            assert lifecycle.validate_index(built.index_version_id).valid is True
            status = lifecycle.get_status(
                knowledge_base_id=historical.knowledge_base_id,
                mark_drift=False,
            )
            activated = lifecycle.activate_index(
                knowledge_base_id=historical.knowledge_base_id,
                index_version_id=built.index_version_id,
                expected_revision=status.pointer_revision,
                reason_code="stage5_e2e_reindex",
            )
            assert activated.revision == status.pointer_revision + 1
            db.commit()

            restored_authority = database_knowledge_authority(db)
            restored = restored_authority.search(query="RAG")
            assert restored.knowledge_insufficient is False
            assert restored.retrieved_chunks
            assert restored_authority.resolve_selector(historical_selector) is not None

            old_index = db.get(IndexVersion, first_index_id)
            assert old_index is not None
            assert old_index.status == "needs_reindex"
            persisted_lineage = db.scalar(
                select(ArtifactSourceLineage).where(
                    ArtifactSourceLineage.artifact_type
                    == "stage5_offline_rule",
                    ArtifactSourceLineage.artifact_id == "stage5-e2e",
                )
            )
            assert persisted_lineage is not None
            assert persisted_lineage.freshness_status == "stale"
            assert persisted_lineage.formal_gate_refs == DEFAULT_FORMAL_GATE_REFS
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
