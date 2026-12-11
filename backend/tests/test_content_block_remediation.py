"""Stage 9 整改新增测试：只读 resolver、课程目标覆盖、practice/test 适配、版本校验。

运行：python -m pytest tests/test_content_block_remediation.py -q
适配最终冻结合同（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
- body 判别联合（含 block_type 判别字段）；KP 绑定 id/version；
- 旧测评投影为 quiz 块（保留答案/解释语义）；
- gate resolver 差异化绑定：REAL_LLM 需真实 Provider 计数；quality_gate/audit.v1/
  assessment.v1 分别绑定 review_report 的 risk_level/幻觉指标/评估指标。
"""

from __future__ import annotations

import hashlib
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import mock_orchestrator
from app.db.base import Base
from app.models.course import Course, PracticeGuide
from app.models.generation import GenerationTask, ReviewReport
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexChunkMaterialization,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexPointer,
    RETRIEVAL_EMBEDDING_DIMENSIONS,
    compute_index_chunk_materialization_sha256,
)
from app.models.mastery import KnowledgePoint
from app.models.user import UserAccount
from app.schemas.typed_block import (
    FormalGateRef,
    TypedContentBlock,
    can_publish_formal,
    check_course_goal_coverage,
    check_unknown_version,
)
from app.services.content_block_resolvers import (
    resolve_block_sources,
    resolve_gate_artifact,
)
from app.services.content_block_revision import compute_block_revision_hash
from app.services.knowledge_lifecycle_service import (
    EMBEDDING_NONE_SIGNATURE,
    KEYWORD_BASELINE_CONFIG,
)
from app.services.knowledge_retrieval_service import HYBRID_RETRIEVAL_CONFIG
import app.services.content_block_persistence_service as content_block_persistence
from app.services.typed_block_adapter import (
    adapt_course_slide_to_legacy_block,
    adapt_practice_guide_to_legacy_blocks,
    adapt_test_item_to_legacy_block,
)

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, class_=Session, future=True
)


@pytest.fixture(autouse=True)
def _db():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


def _valid_block(**overrides) -> dict:
    payload = {
        "schema_version": "typed.block.v1",
        "block_id": "rag-concept-01",
        "block_type": "concept",
        "block_category": "required_knowledge",
        "course_id": 1,
        "position": 1,
        "title": "RAG 概念",
        "body": {"block_type": "concept", "text": "RAG 将检索与生成结合。", "key_terms": []},
        "difficulty": "foundational",
        "knowledge_point_key": "rag:rag_concept",
        "knowledge_point_id": 1,
        "knowledge_point_version": 1,
        "canonical_source_anchor": {
            "document_version_id": 1,
            "canonical_chunk_id": 1,
            "index_version_id": 1,
        },
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "data_scope": "formal",
        "audit_status": "passed",
        "formal_gate_refs": [
            {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1},
            {"gate": "quality_gate", "status": "PASS", "artifact_id": 2},
        ],
        "revision_hash": None,
        "stale": False,
        "legacy": False,
    }
    payload.update(overrides)
    if payload["revision_hash"] is None:
        provisional = TypedContentBlock.model_validate(payload)
        payload["revision_hash"] = compute_block_revision_hash(provisional)
    return payload


def _seed_sources(
    db: Session,
    *,
    verified: bool = True,
    index_status: str = "validated",
    create_active_pointer: bool = True,
    create_materialization: bool = True,
    embedding_signature: dict | None = None,
    retrieval_config: dict | None = None,
) -> None:
    vector = struct.pack(
        f"<{RETRIEVAL_EMBEDDING_DIMENSIONS}f",
        1.0,
        *([0.0] * (RETRIEVAL_EMBEDDING_DIMENSIONS - 1)),
    )
    vector_hash = hashlib.sha256(vector).hexdigest()
    db.add(
        KnowledgeDocument(
            id=1,
            knowledge_base_id="kb-rag",
            document_key="rag-doc",
            source_path="doc.md",
            source_format="markdown",
            data_scope="formal",
            status="active",
        )
    )
    db.add(
        DocumentVersion(
            id=1,
            document_id=1,
            knowledge_base_id="kb-rag",
            version_key="v1",
            source_version="sv1",
            source_sha256="a" * 64,
            source_snapshot=b"",
            source_size_bytes=10,
            media_type="text/markdown",
            parser_contract_version="parser.v1",
            parser_name="markdown",
            parser_version="1",
            chunk_contract_version="chunk.v1",
            parse_status="parsed",
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="formal",
        )
    )
    db.add(
        CanonicalChunk(
            id=1,
            document_version_id=1,
            knowledge_base_id="kb-rag",
            knowledge_base_version="kb1",
            data_scope="formal",
            chunk_id="c1",
            chunk_version="c" * 64,
            identity_version="i1",
            source_path="doc.md",
            source_version="sv1",
            parser_version="1",
            chunk_contract_version="chunk.v1",
            sequence_no=1,
            heading_path=[],
            occurrence_index=1,
            source_locator={},
            content="RAG 概念正文",
            excerpt="RAG 概念正文",
            content_sha256="a" * 64,
            verification_status="verified" if verified else "unverified",
        )
    )
    db.add(
        IndexVersion(
            id=1,
            contract_version="knowledge.lifecycle.v1",
            index_key="idx-rag",
            knowledge_base_id="kb-rag",
            version_key="v1",
            data_scope="formal",
            status=index_status,
            signature_payload={},
            signature_sha256="a" * 64,
            signature_complete=True,
            source_set_sha256="a" * 64,
            parser_signature={},
            chunker_signature={},
            embedding_signature=dict(embedding_signature or {}),
            retrieval_config=dict(retrieval_config or {}),
            execution_mode="offline_rule",
            provider_role="none",
            validated_at=datetime.now(timezone.utc),
        )
    )
    if create_active_pointer:
        db.add(
            KnowledgeIndexPointer(
                id=1,
                index_key="idx-rag",
                knowledge_base_id="kb-rag",
                data_scope="formal",
                active_index_version_id=1,
                revision=1,
            )
        )
    db.add(
        IndexDocumentVersion(
            id=1,
            index_version_id=1,
            document_version_id=1,
            knowledge_base_id="kb-rag",
            data_scope="formal",
            document_order=1,
            source_sha256="a" * 64,
        )
    )
    if create_materialization:
        db.add(
            IndexChunkMaterialization(
                id=1,
                index_version_id=1,
                canonical_chunk_id=1,
                document_version_id=1,
                knowledge_base_id="kb-rag",
                data_scope="formal",
                document_length=1,
                term_frequencies={"rag": 1},
                embedding_dimensions=RETRIEVAL_EMBEDDING_DIMENSIONS,
                embedding_vector=vector,
                embedding_sha256=vector_hash,
                materialization_sha256=compute_index_chunk_materialization_sha256(
                    index_version_id=1,
                    canonical_chunk_id=1,
                    document_version_id=1,
                    knowledge_base_id="kb-rag",
                    data_scope="formal",
                    document_length=1,
                    term_frequencies={"rag": 1},
                    embedding_dimensions=RETRIEVAL_EMBEDDING_DIMENSIONS,
                    embedding_sha256=vector_hash,
                ),
            )
        )
    db.add(
        KnowledgePoint(
            id=1,
            namespace="rag",
            knowledge_key="rag_concept",
            label="RAG 概念",
            data_scope="formal",
            status="active",
            version=1,
        )
    )
    db.add(
        ArtifactSourceLineage(
            artifact_type="typed_content_block_revision",
            artifact_id="rag-concept-01",
            artifact_version=str(_valid_block()["revision_hash"]),
            knowledge_base_id="kb-rag",
            canonical_ref_hash="d" * 64,
            canonical_ref={"canonical_chunk_id": 1},
            document_version_id=1,
            canonical_chunk_id=1,
            index_version_id=1,
            resolution_status="resolved",
            freshness_status="fresh",
            review_status="reviewed",
            data_scope="formal",
            execution_mode="real_provider",
            provider_role="generation",
            formal_gate_refs={
                "REAL_LLM": "NOT_VERIFIED",
                "PHASE4_6_EXIT_GATE": "FAIL",
                "TASK7_FORMAL_GATE": "BLOCKED",
            },
        )
    )
    db.commit()


class TestResolveSources:
    def test_all_sources_verified(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db)
            block = TypedContentBlock.model_validate(_valid_block())
            blockers = resolve_block_sources(db, block)
            assert blockers == []

    def test_chunk_unverified_blocked(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db, verified=False)
            block = TypedContentBlock.model_validate(_valid_block())
            blockers = resolve_block_sources(db, block)
            assert any("verification_status" in b for b in blockers)

    def test_knowledge_point_missing_blocked(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db)
            # 删除知识点
            db.query(KnowledgePoint).delete()
            db.commit()
            block = TypedContentBlock.model_validate(_valid_block())
            blockers = resolve_block_sources(db, block)
            assert any("knowledge_point" in b for b in blockers)

    def test_knowledge_point_version_mismatch_blocked(self) -> None:
        # 确定的 KP version 绑定：version 不匹配必须 fail closed
        with TestingSessionLocal() as db:
            _seed_sources(db)
            block = TypedContentBlock.model_validate(_valid_block(knowledge_point_version=99))
            blockers = resolve_block_sources(db, block)
            assert any("knowledge_point" in b for b in blockers)

    def test_knowledge_point_key_mismatch_blocked(self) -> None:
        # KP id/version 与 knowledge_point_key 不一致必须 fail closed
        with TestingSessionLocal() as db:
            _seed_sources(db)
            block = TypedContentBlock.model_validate(
                _valid_block(knowledge_point_key="rag:other_key")
            )
            blockers = resolve_block_sources(db, block)
            assert any("knowledge_point_key" in b for b in blockers)

    def test_knowledge_point_scope_mismatch_blocked(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(KnowledgePoint).update({"data_scope": "demo"})
            db.commit()
            block = TypedContentBlock.model_validate(_valid_block())
            blockers = resolve_block_sources(db, block)
            assert any("data_scope" in b for b in blockers)

    def test_retired_index_blocked(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(IndexVersion).update({"status": "retired"})
            db.commit()
            block = TypedContentBlock.model_validate(_valid_block())
            blockers = resolve_block_sources(db, block)
            assert any("retired" in b for b in blockers)

    def test_pointer_drift_blocked(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(KnowledgeIndexPointer).update({"active_index_version_id": 999})
            db.commit()
            block = TypedContentBlock.model_validate(_valid_block())
            blockers = resolve_block_sources(db, block)
            assert any("active pointer" in b for b in blockers)

    def test_chunk_document_binding_mismatch_blocked(self) -> None:
        """Anchor 中的 chunk 必须属于同一个 DocumentVersion，而不是只要两行都存在。"""
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(CanonicalChunk).update({"document_version_id": 999})
            db.commit()
            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("does not belong to document_version" in blocker for blocker in blockers)

    def test_cross_scope_document_index_and_chunk_blocked(self) -> None:
        """formal Block 不能借 demo 文档、chunk 或 index 拼出伪来源。"""
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(DocumentVersion).update({"data_scope": "demo"})
            db.query(CanonicalChunk).update({"data_scope": "demo"})
            db.query(IndexVersion).update({"data_scope": "demo"})
            db.commit()
            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("data_scope" in blocker for blocker in blockers)

    def test_index_document_membership_and_chunk_materialization_required(self) -> None:
        """已激活 index 还必须实际包含该文档和该 chunk 的材料化记录。"""
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(IndexDocumentVersion).delete()
            db.query(IndexChunkMaterialization).delete()
            db.commit()
            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("index_document_version" in blocker for blocker in blockers)
            assert any("index_chunk_materialization" in blocker for blocker in blockers)

    def test_verified_keyword_baseline_without_vector_materialization_is_allowed(self) -> None:
        """The exact offline keyword contract intentionally has no vector row.

        The exception is deliberately narrow: it still has to resolve the same
        verified chunk/document/index lineage and use the active formal index.
        """

        with TestingSessionLocal() as db:
            _seed_sources(
                db,
                embedding_signature=dict(EMBEDDING_NONE_SIGNATURE),
                retrieval_config=dict(KEYWORD_BASELINE_CONFIG),
                create_materialization=False,
            )

            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert blockers == []

    def test_hybrid_index_without_materialization_remains_blocked(self) -> None:
        """Removing a hybrid/vector row can never borrow the keyword exception."""

        with TestingSessionLocal() as db:
            _seed_sources(
                db,
                retrieval_config=dict(HYBRID_RETRIEVAL_CONFIG),
                create_materialization=False,
            )

            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("index_chunk_materialization" in blocker for blocker in blockers)

    def test_keyword_baseline_without_materialization_rejects_inactive_index(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(
                db,
                index_status="retired",
                embedding_signature=dict(EMBEDDING_NONE_SIGNATURE),
                retrieval_config=dict(KEYWORD_BASELINE_CONFIG),
                create_materialization=False,
            )

            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("status='retired'" in blocker for blocker in blockers)

    def test_keyword_baseline_without_materialization_rejects_stale_pointer(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(
                db,
                create_active_pointer=False,
                embedding_signature=dict(EMBEDDING_NONE_SIGNATURE),
                retrieval_config=dict(KEYWORD_BASELINE_CONFIG),
                create_materialization=False,
            )

            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("is not the active pointer" in blocker for blocker in blockers)

    def test_revision_hash_and_lineage_must_bind_exact_block_revision(self) -> None:
        """伪造 revision_hash 或不相符的 immutable lineage 均不得成为正式来源证明。"""
        with TestingSessionLocal() as db:
            _seed_sources(db)
            block = TypedContentBlock.model_validate(_valid_block(revision_hash="e" * 64))
            blockers = resolve_block_sources(db, block)
            assert any("revision_hash" in blocker for blocker in blockers)

    def test_missing_exact_revision_lineage_blocked(self) -> None:
        with TestingSessionLocal() as db:
            _seed_sources(db)
            db.query(ArtifactSourceLineage).delete()
            db.commit()
            blockers = resolve_block_sources(db, TypedContentBlock.model_validate(_valid_block()))
            assert any("typed_content_block_revision lineage" in blocker for blocker in blockers)

    def test_inherits_from_blocked_before_persistence(self) -> None:
        # optional_presentation 的 inherits_from 在 1700 持久化未物化前 fail closed
        with TestingSessionLocal() as db:
            _seed_sources(db)
            block = TypedContentBlock.model_validate(
                _valid_block(
                    block_id="rag-diagram-01",
                    block_type="diagram",
                    block_category="optional_presentation",
                    canonical_source_anchor=None,
                    inherits_from={
                        "block_id": "rag-concept-01",
                        "revision_hash": "a" * 64,
                    },
                    body={"block_type": "diagram", "description": "图", "caption": "图注"},
                )
            )
            blockers = resolve_block_sources(db, block)
            assert any("inherits_from" in b for b in blockers)

    def test_inherits_from_resolves_after_persistence(self) -> None:
        # 1700 持久化物化后：inherits_from 引用已审核 Block revision 可解析；
        # audit 非 passed 或归属课程不符 → fail closed
        from app.models.typed_content_block import TypedContentBlockRevision
        from app.services.content_block_persistence_service import materialize_blocks

        with TestingSessionLocal() as db:
            _seed_sources(db)
            parent = TypedContentBlock.model_validate(_valid_block())
            materialize_blocks(db, [parent], operator="tester")
            db.commit()

            block = TypedContentBlock.model_validate(
                _valid_block(
                    block_id="rag-diagram-01",
                    block_type="diagram",
                    block_category="optional_presentation",
                    canonical_source_anchor=None,
                    inherits_from={
                        "block_id": "rag-concept-01",
                        "revision_hash": parent.revision_hash,
                    },
                    body={"block_type": "diagram", "description": "图", "caption": "图注"},
                )
            )
            assert resolve_block_sources(db, block) == []

            # audit 非 passed → fail closed
            db.query(TypedContentBlockRevision).update({"audit_status": "rejected"})
            db.commit()
            blockers = resolve_block_sources(db, block)
            assert any("audit_status" in b for b in blockers)


class TestResolveGateArtifact:
    def _seed_course_task_report(
        self,
        db: Session,
        *,
        provider_request_count: int = 3,
        task_status: str = "completed",
        review_status: str = "passed",
        risk_level: str = "low",
        hallucination_risk=None,
        knowledge_coverage=None,
        difficulty_match=None,
    ) -> None:
        db.add(UserAccount(id=1, username="g", password_hash="x", role="user", status="active"))
        db.add(Course(id=1, user_id=1, title="c", domain="rag", status="published"))
        db.add(
            GenerationTask(
                id=1,
                user_id=1,
                status=task_status,
                generation_options={},
                result_course_id=1,
                provider_request_count=provider_request_count,
            )
        )
        db.add(
            ReviewReport(
                id=11,
                course_id=1,
                task_id=1,
                review_status=review_status,
                risk_level=risk_level,
                hallucination_risk=hallucination_risk,
                knowledge_coverage=knowledge_coverage,
                difficulty_match=difficulty_match,
            )
        )
        db.commit()

    def test_assessment_gate_without_sealed_hash_session_binding_fails_closed(self) -> None:
        with TestingSessionLocal() as db:
            self._seed_course_task_report(
                db, knowledge_coverage=0.9, difficulty_match=0.8
            )
            ref = FormalGateRef(gate="assessment.v1", status="PASS", artifact_id=11)
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_assessment_gate_requires_metrics(self) -> None:
        # assessment.v1 必须绑定完整的评估指标（knowledge_coverage/difficulty_match）
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, knowledge_coverage=None, difficulty_match=None)
            ref = FormalGateRef(gate="assessment.v1", status="PASS", artifact_id=11)
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_audit_gate_requires_sealed_hash_session_binding(self) -> None:
        # audit.v1 必须绑定受控的幻觉风险指标
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, hallucination_risk=None)
            ref = FormalGateRef(gate="audit.v1", status="PASS", artifact_id=11)
            assert resolve_gate_artifact(db, ref, course_id=1) is False
            # 即使补记普通指标，缺独立正式 Artifact 的 hash/session/revision 绑定仍 fail closed。
            db.query(ReviewReport).update({"hallucination_risk": 0.10})
            db.commit()
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_quality_gate_rejects_high_risk_and_unsealed_report(self) -> None:
        # quality_gate 绑定 review_report 的 risk_level（high 拒绝）
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, risk_level="high")
            ref = FormalGateRef(gate="quality_gate", status="PASS", artifact_id=11)
            assert resolve_gate_artifact(db, ref, course_id=1) is False
            db.query(ReviewReport).update({"risk_level": "low"})
            db.commit()
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_gate_artifact_course_mismatch_rejected(self) -> None:
        # 纵深防御：Artifact 归属其他课程时 fail closed
        with TestingSessionLocal() as db:
            self._seed_course_task_report(
                db, knowledge_coverage=0.9, difficulty_match=0.8
            )
            ref = FormalGateRef(gate="assessment.v1", status="PASS", artifact_id=11)
            assert resolve_gate_artifact(db, ref, course_id=999) is False

    def test_real_llm_does_not_infer_truth_from_provider_request_count(self) -> None:
        # provider_request_count 只是预算遥测，不是可验证的正式 Provider Artifact。
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, provider_request_count=3)
            ref = FormalGateRef(gate="REAL_LLM", status="PASS", artifact_id=1)
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_forged_hash_and_session_do_not_turn_unsealed_task_into_real_llm(self) -> None:
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, provider_request_count=3)
            ref = FormalGateRef(
                gate="REAL_LLM",
                status="PASS",
                artifact_id=1,
                artifact_hash="a" * 64,
                session_id="forged-session",
            )
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_real_llm_rejects_zero_provider_completed_task(self) -> None:
        # 反例（§9 决议）：零 Provider 请求的 completed task 不得当作 REAL_LLM
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, provider_request_count=0)
            ref = FormalGateRef(gate="REAL_LLM", status="PASS", artifact_id=1)
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_real_llm_gate_rejects_incomplete_task(self) -> None:
        with TestingSessionLocal() as db:
            self._seed_course_task_report(db, task_status="running")
            ref = FormalGateRef(gate="REAL_LLM", status="PASS", artifact_id=1)
            assert resolve_gate_artifact(db, ref, course_id=1) is False

    def test_missing_artifact_fails_closed(self) -> None:
        with TestingSessionLocal() as db:
            ref = FormalGateRef(gate="REAL_LLM", status="PASS", artifact_id=999)
            assert resolve_gate_artifact(db, ref, course_id=1) is False


class TestFormalPublicationGate:
    def test_failed_authoritative_verdict_keeps_course_draft(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A legacy published status must not bypass the Stage 9 course gate."""
        with TestingSessionLocal() as db:
            course = Course(user_id=1, title="formal", domain="rag", status="published")
            db.add(course)
            db.flush()
            calls: dict[str, object] = {}

            def _failed_verdict(
                _db: Session, course_id: int, required_goals: list[str]
            ) -> dict[str, object]:
                calls["course_id"] = course_id
                calls["required_goals"] = required_goals
                return {
                    "course_publishable": False,
                    "course_publish_blockers": ["formal evidence unavailable"],
                }

            monkeypatch.setattr(
                content_block_persistence,
                "evaluate_course_publishability",
                _failed_verdict,
            )
            context: dict[str, object] = {}
            verdict = mock_orchestrator._apply_formal_course_publish_gate(
                db,
                course=course,
                context=context,
            )

            assert verdict["course_publishable"] is False
            assert calls == {"course_id": course.id, "required_goals": []}
            assert course.status == "draft"
            assert context["formal_publication"]["status"] == "blocked"
            assert context["formal_publication"]["blocker_count"] == 1

    def test_only_true_authoritative_verdict_may_publish_course(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The transition is centralized: no quality report or task counter is consulted."""
        with TestingSessionLocal() as db:
            course = Course(user_id=1, title="formal", domain="rag", status="draft")
            db.add(course)
            db.flush()
            monkeypatch.setattr(
                content_block_persistence,
                "evaluate_course_publishability",
                lambda _db, _course_id, _required_goals: {
                    "course_publishable": True,
                    "course_publish_blockers": [],
                },
            )
            context: dict[str, object] = {}

            verdict = mock_orchestrator._apply_formal_course_publish_gate(
                db,
                course=course,
                context=context,
            )

            assert verdict["course_publishable"] is True
            assert course.status == "published"
            assert context["formal_publication"]["status"] == "published"


class TestCourseGoalCoverage:
    def test_all_goals_covered(self) -> None:
        blocks = [
            TypedContentBlock.model_validate(_valid_block(position=1)),
            TypedContentBlock.model_validate(
                _valid_block(
                    block_id="rag-flow-01",
                    position=2,
                    knowledge_point_key="rag:rag_flow",
                    knowledge_point_id=2,
                )
            ),
        ]
        ok, blockers = check_course_goal_coverage(
            blocks, ["rag:rag_concept", "rag:rag_flow"]
        )
        assert ok is True
        assert blockers == []

    def test_missing_goal_blocked(self) -> None:
        blocks = [TypedContentBlock.model_validate(_valid_block(position=1))]
        ok, blockers = check_course_goal_coverage(blocks, ["rag:rag_concept", "rag:rag_flow"])
        assert ok is False
        assert any("rag:rag_flow" in b for b in blockers)

    def test_gap_only_goal_blocked(self) -> None:
        gap = TypedContentBlock.model_validate(
            _valid_block(
                block_id="rag-gap-01",
                block_type="knowledge_gap",
                block_category="knowledge_gap",
                canonical_source_anchor=None,
                data_scope="demo",
                execution_mode="offline_rule",
                body={"block_type": "knowledge_gap", "note": "缺口", "missing_goals": ["rag:rag_concept"]},
            )
        )
        ok, blockers = check_course_goal_coverage([gap], ["rag:rag_concept"])
        assert ok is False


class TestLegacyPracticeTestAdapter:
    def test_adapter_positions_use_disjoint_course_namespaces(self) -> None:
        slide = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=1, title="课程导览"
        )
        practice = adapt_practice_guide_to_legacy_blocks(
            course_id=1,
            guide={
                "id": 1,
                "title": "实操",
                "objective": "完成最小可运行示例",
                "steps": ["第一步"],
            },
        )
        assessment = adapt_test_item_to_legacy_block(
            course_id=1,
            item={
                "id": 1,
                "question": "RAG 的 R 代表什么？",
                "options": ["检索", "随机"],
            },
        )

        blocks = [slide, *practice, assessment]
        assert {block.position for block in blocks} == {1, 2, 3, 4}
        # Scene ordering changes must not rewrite historical block identities.
        assert slide.block_id == "legacy-1-slide-1"
        assert {block.block_id for block in practice} == {
            "legacy-1-practice-1-steps",
            "legacy-1-practice-1-obj",
        }
        assert assessment.block_id == "legacy-1-test-1"

    def test_practice_guide_steps_projection(self) -> None:
        blocks = adapt_practice_guide_to_legacy_blocks(
            course_id=1,
            guide={
                "id": 1,
                "title": "RAG 实操",
                "objective": "跑通最小 Demo",
                "steps": [{"content": "安装依赖"}, {"content": "构建索引"}],
            },
        )
        assert len(blocks) == 2
        assert all(b.legacy is True for b in blocks)
        assert all(b.legacy_production_mode in ("legacy_unknown", "unverified") for b in blocks)
        steps_block = next(b for b in blocks if b.block_type == "steps")
        assert steps_block.body.steps == ["安装依赖", "构建索引"]

    def test_test_item_projection_keeps_quiz_semantics(self) -> None:
        # 旧测评保留 quiz/答案/解释语义（legacy 不可发布）
        block = adapt_test_item_to_legacy_block(
            course_id=1,
            item={
                "id": 5,
                "question": "RAG 的 R 代表？",
                "options": [{"label": "Retrieval"}, {"label": "Random"}],
                "answer": "Retrieval",
                "explanation": "R 即 Retrieval。",
                "difficulty": "intermediate",
                "knowledge_tags": ["rag"],
            },
        )
        assert block.legacy is True
        assert block.block_type == "quiz"
        assert block.block_category == "required_assessment"
        assert block.body.question == "RAG 的 R 代表？"
        assert block.body.options == ["Retrieval", "Random"]
        assert block.body.answer_index == 0
        assert block.body.explanation == "R 即 Retrieval。"
        assert block.legacy_production_mode == "legacy_unknown"
        assert block.execution_mode == "unknown"

    def test_test_item_unmappable_answer_kept_null(self) -> None:
        # 答案无法证明时不伪装：answer_index=None，仅保留题目/选项展示语义
        block = adapt_test_item_to_legacy_block(
            course_id=1,
            item={
                "id": 5,
                "question": "q",
                "options": [{"label": "A"}, {"label": "B"}],
                "answer": "未知答案文本",
            },
        )
        assert block.body.answer_index is None
        assert "无法映射" in block.body.explanation

    def test_practice_empty_steps_fallback(self) -> None:
        # 整改：steps 为空/全空时兜底文本，避免投影失败
        blocks = adapt_practice_guide_to_legacy_blocks(
            course_id=1,
            guide={"id": 1, "title": "空实操", "steps": None},
        )
        assert len(blocks) >= 1
        steps_block = next(b for b in blocks if b.block_type == "steps")
        assert steps_block.body.steps == ["（无步骤内容）"]

    def test_practice_steps_strip_html(self) -> None:
        # 与 slide 路径一致：steps 内容剔除 HTML 标签（防注入脚本进入渲染层）
        blocks = adapt_practice_guide_to_legacy_blocks(
            course_id=1,
            guide={
                "id": 1,
                "title": "实操",
                "steps": [{"content": "<script>alert(1)</script>安装依赖"}],
            },
        )
        steps_block = next(b for b in blocks if b.block_type == "steps")
        assert "<script>" not in steps_block.body.steps[0]
        assert "安装依赖" in steps_block.body.steps[0]

    def test_test_item_options_strip_html(self) -> None:
        block = adapt_test_item_to_legacy_block(
            course_id=1,
            item={
                "id": 5,
                "question": "q",
                "options": [{"label": "<img src=x onerror=alert(1)>Retrieval"}],
            },
        )
        assert "<img" not in block.body.options[0]
        assert "Retrieval" in block.body.options[0]

    def test_practice_objective_strip_html(self) -> None:
        blocks = adapt_practice_guide_to_legacy_blocks(
            course_id=1,
            guide={
                "id": 1,
                "title": "实操",
                "objective": "<script>x</script>跑通 Demo",
            },
        )
        obj_block = next(b for b in blocks if b.title == "实操目标")
        assert "<script>" not in obj_block.body.text
        assert "跑通 Demo" in obj_block.body.text

    def test_test_item_question_strip_html(self) -> None:
        block = adapt_test_item_to_legacy_block(
            course_id=1,
            item={"id": 5, "question": "<script>alert(1)</script>R 代表？"},
        )
        assert "<script>" not in block.body.question
        assert "R 代表" in block.body.question

    def test_test_item_never_formal(self) -> None:
        block = adapt_test_item_to_legacy_block(course_id=1, item={"id": 1, "question": "q"})
        ok, _ = can_publish_formal(block)
        assert ok is False


class TestQuizBodyValidation:
    def test_answer_index_out_of_range_rejected(self) -> None:
        # 整改：answer_index 必须落在 options 范围内（防判分/渲染越界）
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _valid_block(
                    block_id="quiz-bad",
                    block_type="quiz",
                    block_category="required_assessment",
                    body={
                        "block_type": "quiz",
                        "question": "q",
                        "options": ["A", "B"],
                        "answer_index": 5,
                    },
                )
            )

    def test_answer_index_in_range_ok(self) -> None:
        block = TypedContentBlock.model_validate(
            _valid_block(
                block_id="quiz-ok",
                block_type="quiz",
                block_category="required_assessment",
                body={
                    "block_type": "quiz",
                    "question": "q",
                    "options": ["A", "B"],
                    "answer_index": 1,
                },
            )
        )
        assert block.block_type == "quiz"
        assert block.body.answer_index == 1


class TestUnknownVersion:
    def test_unknown_required_reject(self) -> None:
        verdict, _ = check_unknown_version("typed.block.v99", "required_knowledge")
        assert verdict == "reject"

    def test_unknown_optional_degrade(self) -> None:
        verdict, _ = check_unknown_version("typed.block.v99", "optional_presentation")
        assert verdict == "degrade"
