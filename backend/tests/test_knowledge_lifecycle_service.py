from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexVersion,
    KnowledgeIndexEvent,
)
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.models.user import UserAccount
from app.schemas.evidence_sidecar import (
    ArtifactEvidenceBinding,
    CanonicalChunkRef,
    ConsumptionAttemptChain,
    ConsumptionReceiptSummary,
    EvidenceSidecar,
    EvidenceSidecarPointer,
    EvidenceSidecarPolicy,
    GroundingRequestProjection,
    RequiredPointChunkBinding,
    RequiredPointDefinition,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.evidence_generation_manifest import (
    build_formal_generation_unit_manifest,
)
from app.services.evidence_sidecar_service import (
    ARTIFACT_BINDING_SET_CONTRACT_VERSION,
    evidence_sidecar_agent_log_metadata,
    validate_evidence_sidecar,
)
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.knowledge_lifecycle_service import (
    DEFAULT_FORMAL_GATE_REFS,
    EMBEDDING_NONE_SIGNATURE,
    KnowledgeIndexCASConflict,
    KnowledgeLifecycleError,
    KnowledgeLifecycleService,
)
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.knowledge_parsers import DocumentParseError, SourceSnapshot


DEFAULT_KNOWLEDGE_ROOT = (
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


def _knowledge_root(tmp_path: Path) -> Path:
    root = tmp_path / "knowledge"
    shutil.copytree(DEFAULT_KNOWLEDGE_ROOT, root)
    return root


def _bootstrap_active_index(db: Session, root: Path):
    service = KnowledgeLifecycleService(db)
    bootstrap = service.bootstrap_legacy_manifest(root)
    built = service.build_index(bootstrap.knowledge_base_id)
    validated = service.validate_index(built.index_version_id)
    assert validated.valid is True
    activated = service.activate_index(
        knowledge_base_id=bootstrap.knowledge_base_id,
        index_version_id=built.index_version_id,
        expected_revision=0,
    )
    return service, bootstrap, built, activated


def _sidecar_for_ref(
    ref: CanonicalChunkRef,
    *,
    task_id: int,
    artifact_selector: str,
    artifact_version: str,
    invocation_mode: str = "test_double",
    use_canonical_ref: bool = True,
    outcome: str = "accepted",
    physical_dispatch_count: int = 1,
) -> EvidenceSidecar:
    definitions = build_formal_generation_unit_manifest()
    target_unit_id = next(
        definition.generation_unit_id
        for definition in definitions
        if definition.unit_kind == "content_chapter"
    )
    kind_by_unit_type = {
        "planning_structure": "learning_path",
        "planning_node": "learning_path_node",
        "content_chapter": "handout_chapter",
        "assessment_item": "assessment_item",
        "practice_guide": "practice_guide",
    }
    receipts: list[ConsumptionReceiptSummary] = []
    chains: list[ConsumptionAttemptChain] = []
    bindings: list[ArtifactEvidenceBinding] = []
    missing_point_ids: list[str] = []
    for ordinal, definition in enumerate(definitions, start=1):
        is_target = definition.generation_unit_id == target_unit_id
        grounded = use_canonical_ref or not is_target
        point_id = f"{definition.generation_unit_id}.point.01"
        point = RequiredPointDefinition(
            required_point_id=point_id,
            text="grounded point",
        )
        point_binding = RequiredPointChunkBinding(
            required_point_id=point_id,
            chunk_ids=(ref.chunk_id,),
        )
        projection = GroundingRequestProjection(
            generation_unit_id=definition.generation_unit_id,
            required_point_ids=(point_id,),
            required_points=(point,),
            point_chunk_bindings=(point_binding,) if grounded else (),
            missing_point_ids=() if grounded else (point_id,),
            canonical_chunk_refs=(ref,) if grounded else (),
            grounding_context_sha256=canonical_sha256(
                {
                    "task_id": task_id,
                    "generation_unit_id": definition.generation_unit_id,
                    "projection": "stage5-backfill-fixture",
                }
            ),
        )
        selected_mode = invocation_mode if is_target else "test_double"
        selected_outcome = outcome if is_target else "accepted"
        selected_dispatch_count = (
            physical_dispatch_count if is_target else 1
        )
        raw_receipt_sha256 = canonical_sha256(
            {
                "task_id": task_id,
                "generation_unit_id": definition.generation_unit_id,
                "raw_receipt": ordinal,
            }
        )
        receipt = ConsumptionReceiptSummary(
            generation_unit_id=definition.generation_unit_id,
            invocation_id=f"{definition.generation_unit_id}:initial",
            invocation_mode=selected_mode,
            invocation_kind=(
                "fallback"
                if selected_mode == "rule_fallback"
                else "initial"
            ),
            logical_attempt_index=1,
            grounding_context_sha256=projection.grounding_context_sha256,
            request_grounding_sha256=canonical_sha256(projection),
            final_request_sha256=canonical_sha256(
                {
                    "task_id": task_id,
                    "generation_unit_id": definition.generation_unit_id,
                    "request": ordinal,
                }
            ),
            accepted_output_sha256=canonical_sha256(
                {
                    "task_id": task_id,
                    "generation_unit_id": definition.generation_unit_id,
                    "output": selected_outcome,
                }
            ),
            consumed_chunk_refs=(ref.chunk_id,) if grounded else (),
            outcome=selected_outcome,
            physical_dispatch_count=selected_dispatch_count,
            transport_retry_count=0,
            local_repair_count=0,
            raw_receipt_sha256=raw_receipt_sha256,
            receipt_sha256="0" * 64,
        )
        receipt_payload = receipt.model_dump(mode="python")
        receipt_payload.pop("receipt_sha256")
        receipt = receipt.model_copy(
            update={"receipt_sha256": canonical_sha256(receipt_payload)}
        )
        chain = ConsumptionAttemptChain(
            generation_unit_id=definition.generation_unit_id,
            receipt_sha256s=(receipt.raw_receipt_sha256,),
            contributing_receipt_sha256=receipt.raw_receipt_sha256,
            chain_sha256="0" * 64,
        )
        chain_payload = chain.model_dump(mode="python")
        chain_payload.pop("chain_sha256")
        chain = chain.model_copy(
            update={"chain_sha256": canonical_sha256(chain_payload)}
        )
        binding = ArtifactEvidenceBinding(
            artifact_selector=(
                artifact_selector if is_target else definition.artifact_selector
            ),
            artifact_kind=kind_by_unit_type[definition.unit_kind],
            artifact_version=(
                artifact_version
                if is_target
                else canonical_sha256(
                    {
                        "task_id": task_id,
                        "generation_unit_id": definition.generation_unit_id,
                        "artifact": ordinal,
                    }
                )
            ),
            generation_unit_id=definition.generation_unit_id,
            required_point_ids=(point_id,),
            point_chunk_bindings=(point_binding,) if grounded else (),
            missing_point_ids=() if grounded else (point_id,),
            canonical_chunk_refs=(ref,) if grounded else (),
            consumed_chunk_refs=(ref.chunk_id,) if grounded else (),
            grounding_request_projection=projection,
            request_grounding_sha256=canonical_sha256(projection),
            attempt_chain_sha256=chain.chain_sha256,
            contributing_receipt_sha256=receipt.raw_receipt_sha256,
        )
        receipts.append(receipt)
        chains.append(chain)
        bindings.append(binding)
        if not grounded:
            missing_point_ids.append(point_id)
    binding_set_sha256 = canonical_sha256(
        {
            "contract_version": ARTIFACT_BINDING_SET_CONTRACT_VERSION,
            "artifact_bindings": [
                binding.model_dump(mode="json") for binding in bindings
            ],
        }
    )
    retrieval_identity_set = tuple(
        sorted(
            {
                "manifest:"
                + canonical_sha256({"status": "verified", "reasons": ()}),
                f"chunk:{ref.chunk_id}@{ref.chunk_version}",
            }
        )
    )
    sidecar = EvidenceSidecar(
        task_id=task_id,
        course_id=task_id,
        phase4_package_sha256="a" * 64,
        retrieval_identity_set=retrieval_identity_set,
        retrieval_identity_sha256=canonical_sha256(
            {
                "contract_version": "phase6.retrieval-identity-set.v1",
                "retrieval_identity_set": retrieval_identity_set,
            }
        ),
        receipt_summaries=tuple(receipts),
        attempt_chains=tuple(chains),
        artifact_bindings=tuple(bindings),
        artifact_binding_set_sha256=binding_set_sha256,
        used_chunk_refs=(ref,),
        missing_point_ids=tuple(missing_point_ids),
        sidecar_sha256="0" * 64,
    )
    sidecar_payload = sidecar.model_dump(mode="python")
    sidecar_payload.pop("sidecar_sha256")
    sidecar = sidecar.model_copy(
        update={"sidecar_sha256": canonical_sha256(sidecar_payload)}
    )
    validate_evidence_sidecar(sidecar)
    return sidecar


def _sidecar_log(db: Session, sidecar: EvidenceSidecar) -> AgentLog:
    user = UserAccount(
        username=f"backfill-{sidecar.task_id}",
        password_hash="unused",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input="RAG",
        topic="RAG",
        confirmed=True,
    )
    db.add(goal)
    db.flush()
    task = GenerationTask(
        id=sidecar.task_id,
        user_id=user.id,
        learning_goal_id=goal.id,
        status="completed",
        generation_options={"_task_meta": {"execution_mode": "test_double"}},
    )
    db.add(task)
    db.flush()
    course = Course(
        id=sidecar.course_id,
        user_id=user.id,
        generation_task_id=task.id,
        title="RAG",
        domain="RAG",
        status="published",
    )
    db.add(course)
    db.flush()
    task.result_course_id = course.id
    db.flush()
    policy = EvidenceSidecarPolicy(
        task_id=sidecar.task_id,
        course_id=sidecar.course_id,
        phase4_package_sha256=sidecar.phase4_package_sha256,
        artifact_binding_set_sha256=sidecar.artifact_binding_set_sha256,
    )
    log = AgentLog(
        task_id=task.id,
        agent_key="evidence_sidecar",
        agent_name="EvidenceSidecarBuilder",
        status="success",
        input_data={"policy": policy.model_dump(mode="json")},
        output_data={
            "evidence_sidecar": sidecar.model_dump(mode="json"),
            "_evidence_sidecar_meta": evidence_sidecar_agent_log_metadata(),
        },
    )
    db.add(log)
    db.flush()
    pointer = EvidenceSidecarPointer(
        task_id=sidecar.task_id,
        course_id=sidecar.course_id,
        agent_log_id=log.id,
        sidecar_sha256=sidecar.sidecar_sha256,
    )
    task.generation_options = {
        **dict(task.generation_options or {}),
        "_evidence_sidecar_policy": policy.model_dump(mode="json"),
        "_evidence_sidecar_meta": pointer.model_dump(mode="json"),
    }
    db.flush()
    return log


def test_legacy_bootstrap_is_idempotent_and_preserves_exact_v2_identity(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    expected = MarkdownKnowledgeBase(root).list_chunks()
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        first = service.bootstrap_legacy_manifest(root)
        second = service.bootstrap_legacy_manifest(root)

        assert first.created_document_count == 1
        assert first.created_version_count == 1
        assert first.chunk_count == len(expected)
        assert second.created_document_count == 0
        assert second.created_version_count == 0
        assert second.reused_version_count == 1
        assert second.document_version_ids == first.document_version_ids
        rows = list(
            db.scalars(select(CanonicalChunk).order_by(CanonicalChunk.sequence_no))
        )
        assert [
            (row.chunk_id, row.chunk_version, row.content_sha256)
            for row in rows
        ] == [
            (chunk.chunk_id, chunk.chunk_version, chunk.content_sha256)
            for chunk in expected
        ]
        assert db.scalar(select(func.count()).select_from(DocumentVersion)) == 1


def test_complete_signature_validate_activate_cas_and_rollback_are_audited(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root)
        built_a = service.build_index(
            bootstrap.knowledge_base_id,
            build_request_key="deployment-a",
        )
        repeated_a = service.build_index(
            bootstrap.knowledge_base_id,
            build_request_key="deployment-a",
        )
        index_a = db.get(IndexVersion, built_a.index_version_id)
        assert index_a is not None
        assert repeated_a.reused is True
        assert repeated_a.index_version_id == index_a.id
        assert built_a.status == "built"
        assert index_a.signature_complete is True
        assert index_a.embedding_signature == EMBEDDING_NONE_SIGNATURE
        assert index_a.signature_payload["embedding"]["mode"] == "none"
        assert index_a.signature_payload["data_scope"] == "formal"
        assert [
            item["source_path"]
            for item in index_a.signature_payload["documents"]
        ] == sorted(
            item["source_path"]
            for item in index_a.signature_payload["documents"]
        )

        assert service.validate_index(index_a.id).valid is True
        first = service.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=index_a.id,
            expected_revision=0,
        )
        with pytest.raises(KnowledgeIndexCASConflict):
            service.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=index_a.id,
                expected_revision=0,
            )
        built_b = service.build_index(
            bootstrap.knowledge_base_id,
            build_request_key="deployment-b",
        )
        index_b = db.get(IndexVersion, built_b.index_version_id)
        assert index_b is not None
        assert index_b.id != index_a.id
        assert index_b.signature_sha256 == index_a.signature_sha256
        assert index_b.version_key != index_a.version_key
        assert service.validate_index(index_b.id).valid is True
        second = service.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=index_b.id,
            expected_revision=first.revision,
        )
        assert second.index_version_id == index_b.id
        rolled_back = service.rollback_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            target_index_version_id=index_a.id,
            expected_revision=second.revision,
        )
        assert rolled_back.index_version_id == index_a.id
        assert rolled_back.revision == 3
        status = service.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id,
            mark_drift=False,
        )
        assert status.active_index_version_id == index_a.id
        assert status.usable is True
        search = DatabaseKnowledgeAuthority(
            db,
            knowledge_base_id=bootstrap.knowledge_base_id,
        ).search(query="RAG")
        assert search.root_path == f"db://knowledge-index/{index_a.id}"
        assert search.knowledge_insufficient is False
        with pytest.raises(
            KnowledgeLifecycleError,
            match="rollback_target_already_active",
        ):
            service.rollback_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                target_index_version_id=index_a.id,
                expected_revision=rolled_back.revision,
            )
        events = list(
            db.scalars(
                select(KnowledgeIndexEvent).order_by(
                    KnowledgeIndexEvent.to_revision
                )
            )
        )
        assert [event.event_type for event in events] == [
            "activated",
            "activated",
            "rolled_back",
        ]
        assert [event.to_revision for event in events] == [1, 2, 3]
        assert [
            (event.from_index_version_id, event.to_index_version_id)
            for event in events
        ] == [
            (None, index_a.id),
            (index_a.id, index_b.id),
            (index_b.id, index_a.id),
        ]
        assert all(
            event.knowledge_base_id == bootstrap.knowledge_base_id
            and event.data_scope == "formal"
            for event in events
        )


def test_demo_index_cannot_be_activated_through_formal_pointer(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root, data_scope="demo")
        built = service.build_index(
            bootstrap.knowledge_base_id, data_scope="demo"
        )
        assert service.validate_index(built.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError, match="index_activation_scope_mismatch"
        ):
            service.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=built.index_version_id,
                expected_revision=0,
                data_scope="formal",
            )


@pytest.mark.parametrize(
    ("execution_mode", "provider_role"),
    (
        ("mock", "generation"),
        ("seed", "none"),
        ("fallback", "none"),
    ),
)
def test_non_offline_provenance_cannot_become_formal_active(
    session_factory,
    tmp_path,
    execution_mode,
    provider_role,
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root)
        built = service.build_index(
            bootstrap.knowledge_base_id,
            execution_mode=execution_mode,
            provider_role=provider_role,
        )
        assert service.validate_index(built.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="formal_index_provenance_forbidden",
        ):
            service.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=built.index_version_id,
                expected_revision=0,
            )


def test_formal_index_cannot_claim_upgraded_formal_gate_state(
    session_factory,
    tmp_path,
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root)
        built = service.build_index(
            bootstrap.knowledge_base_id,
            formal_gate_refs={
                "REAL_LLM": "VERIFIED",
                "PHASE4_6_EXIT_GATE": "PASS",
                "TASK7_FORMAL_GATE": "PASS",
            },
        )
        assert service.validate_index(built.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="formal_gate_state_mismatch",
        ):
            service.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=built.index_version_id,
                expected_revision=0,
            )


@pytest.mark.parametrize(
    ("execution_mode", "provider_role", "formal_gate_refs"),
    (
        ("mock", "generation", DEFAULT_FORMAL_GATE_REFS),
        (
            "human_authored",
            "parser",
            {
                "REAL_LLM": "VERIFIED",
                "PHASE4_6_EXIT_GATE": "PASS",
                "TASK7_FORMAL_GATE": "PASS",
            },
        ),
    ),
)
def test_formal_index_rejects_polluted_document_provenance(
    session_factory,
    execution_mode,
    provider_role,
    formal_gate_refs,
):
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        service.register_snapshot(
            knowledge_base_id="formal-document-provenance-kb",
            knowledge_base_version="formal-document-provenance-v1",
            snapshot=SourceSnapshot(
                source_path="formal.md",
                source_version="formal-v1",
                content=b"# Formal\n\nVerified local source.\n",
            ),
            execution_mode=execution_mode,
            provider_role=provider_role,
            formal_gate_refs=formal_gate_refs,
        )
        built = service.build_index("formal-document-provenance-kb")
        assert service.validate_index(built.index_version_id).valid
        with pytest.raises(
            KnowledgeLifecycleError,
            match="formal_document_provenance_forbidden",
        ):
            service.activate_index(
                knowledge_base_id="formal-document-provenance-kb",
                index_version_id=built.index_version_id,
                expected_revision=0,
            )


def test_source_drift_marks_active_index_and_lineage_stale_but_keeps_history(
    session_factory, tmp_path
):
    from app.services.knowledge_authority import DatabaseKnowledgeAuthority

    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, built, _activated = _bootstrap_active_index(db, root)
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        historical = authority.list_chunks()[0]
        lineage_kwargs = dict(
            artifact_type="course_chapter",
            artifact_id="chapter:01",
            artifact_version="a" * 64,
            canonical_refs=[historical.selector()],
            execution_mode="offline_rule",
            provider_role="none",
        )
        lineage, created = authority.record_lineage(**lineage_kwargs)[0]
        assert created is True
        assert lineage.resolution_status == "resolved"

        source = root / historical.source_path
        source.write_text(
            source.read_text(encoding="utf-8") + "\n\n漂移内容。\n",
            encoding="utf-8",
        )
        drift = service.detect_source_drift(
            root, knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert drift.changed_document_ids
        assert drift.affected_index_version_ids == (built.index_version_id,)
        db.refresh(lineage)
        assert lineage.freshness_status == "stale"
        assert lineage.review_status == "needs_review"
        assert lineage.stale_reason_code == "source_hash_mismatch"
        current = authority.search(query="RAG")
        assert current.knowledge_insufficient is True
        assert "index_needs_reindex" in current.insufficiency_reasons
        resolved = authority.resolve_selector(historical.selector())
        assert resolved is not None
        assert resolved.chunk_version == historical.chunk_version
        replayed, replay_created = authority.record_lineage(
            **lineage_kwargs
        )[0]
        assert replay_created is False
        assert replayed.id == lineage.id
        assert replayed.freshness_status == "stale"
        assert replayed.index_version_id == built.index_version_id


def test_manifest_conflict_fails_without_rewriting_immutable_version(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root)
        manifest_path = root / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        source = root / manifest["sources"][0]["source_path"]
        source.write_text(
            source.read_text(encoding="utf-8") + "\nconflict\n",
            encoding="utf-8",
        )
        with pytest.raises(KnowledgeLifecycleError, match="source_hash_mismatch"):
            service.bootstrap_legacy_manifest(root)
        version = db.get(DocumentVersion, bootstrap.document_version_ids[0])
        assert version is not None
        assert version.source_sha256 == manifest["sources"][0]["source_sha256"]


def test_index_signature_is_cross_database_deterministic_and_has_chunk_set(
    tmp_path,
):
    signatures = []
    payloads = []
    for sequence in (1, 2):
        engine = create_engine("sqlite://", future=True)
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as db:
                service = KnowledgeLifecycleService(db)
                if sequence == 2:
                    service.register_snapshot(
                        knowledge_base_id="unrelated-kb",
                        knowledge_base_version="unrelated-v1",
                        snapshot=SourceSnapshot(
                            source_path="dummy.md",
                            source_version="dummy-v1",
                            content=b"# Dummy\n\nDummy content.\n",
                        ),
                        data_scope="test",
                    )
                bootstrap = service.bootstrap_legacy_manifest(
                    _knowledge_root(tmp_path / str(sequence))
                )
                built = service.build_index(bootstrap.knowledge_base_id)
                index = db.get(IndexVersion, built.index_version_id)
                assert index is not None
                signatures.append(index.signature_sha256)
                payloads.append(index.signature_payload)
        finally:
            Base.metadata.drop_all(engine)
            engine.dispose()
    assert signatures[0] == signatures[1]
    assert payloads[0] == payloads[1]
    document = payloads[0]["documents"][0]
    assert "document_id" not in document
    assert "document_version_id" not in document
    assert document["chunk_count"] == len(document["canonical_chunks"])
    assert document["canonical_chunks"]
    assert set(document["canonical_chunks"][0]) == {
        "chunk_id",
        "chunk_version",
        "content_sha256",
        "source_locator",
    }


def test_same_source_version_cannot_silently_change_knowledge_base_version(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        service.bootstrap_legacy_manifest(root)
        manifest_path = root / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["manifest_version"] = "rag-demo-kb-v2"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False),
            encoding="utf-8",
        )
        with pytest.raises(
            KnowledgeLifecycleError,
            match="knowledge_base_version_conflict",
        ):
            service.bootstrap_legacy_manifest(root)


def test_idempotent_document_and_index_reuse_rejects_provenance_conflicts(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    source_entry = manifest["sources"][0]
    snapshot = SourceSnapshot.from_file(
        root / source_entry["source_path"],
        source_path=source_entry["source_path"],
        source_version=source_entry["source_version"],
    )
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root)
        with pytest.raises(
            KnowledgeLifecycleError,
            match="document_version_provenance_conflict",
        ):
            service.register_snapshot(
                knowledge_base_id=bootstrap.knowledge_base_id,
                knowledge_base_version=bootstrap.knowledge_base_version,
                snapshot=snapshot,
                execution_mode="mock",
                provider_role="generation",
            )
        with pytest.raises(
            KnowledgeLifecycleError,
            match="document_version_provenance_conflict",
        ):
            service.register_snapshot(
                knowledge_base_id=bootstrap.knowledge_base_id,
                knowledge_base_version=bootstrap.knowledge_base_version,
                snapshot=snapshot,
                formal_gate_refs={"REAL_LLM": "VERIFIED"},
            )

        first = service.build_index(bootstrap.knowledge_base_id)
        reused = service.build_index(bootstrap.knowledge_base_id)
        assert reused.reused is True
        assert reused.index_version_id == first.index_version_id
        with pytest.raises(
            KnowledgeLifecycleError,
            match="index_version_provenance_conflict",
        ):
            service.build_index(
                bootstrap.knowledge_base_id,
                execution_mode="mock",
                provider_role="generation",
            )
        with pytest.raises(
            KnowledgeLifecycleError,
            match="index_version_provenance_conflict",
        ):
            service.build_index(
                bootstrap.knowledge_base_id,
                formal_gate_refs={"REAL_LLM": "VERIFIED"},
            )


def test_chunk_tamper_invalidates_signature_and_marks_active_index(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, built, _activated = _bootstrap_active_index(db, root)
        chunk_id = db.scalar(
            select(CanonicalChunk.id).order_by(CanonicalChunk.id).limit(1)
        )
        db.execute(
            text(
                "UPDATE canonical_chunk SET content = :content WHERE id = :id"
            ),
            {"content": "tampered without matching hash", "id": chunk_id},
        )
        db.expire_all()
        status = service.get_status(
            knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert status.usable is False
        assert "index_signature_corrupt" in status.reasons
        index = db.get(IndexVersion, built.index_version_id)
        assert index is not None
        assert index.status == "needs_reindex"


def test_backfill_resolves_exact_refs_preserves_unresolved_and_is_idempotent(
    session_factory, tmp_path
):
    from app.services.knowledge_authority import DatabaseKnowledgeAuthority

    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, old_built, activated = _bootstrap_active_index(db, root)
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        chunk = authority.list_chunks()[0]
        exact_ref = CanonicalChunkRef(
            knowledge_base_id=chunk.knowledge_base_id,
            knowledge_base_version=chunk.knowledge_base_version,
            chunk_id=chunk.chunk_id,
            chunk_version=chunk.chunk_version,
            source_path=chunk.source_path,
            heading_path=tuple(chunk.heading_path),
            occurrence_index=chunk.occurrence_index,
            identity_version=chunk.identity_version,
            parser_version=chunk.parser_version,
            source_version=chunk.source_version,
            content_sha256=chunk.content_sha256,
        )
        exact_sidecar = _sidecar_for_ref(
            exact_ref,
            task_id=101,
            artifact_selector="handout:01",
            artifact_version="9" * 64,
        )
        exact_log = _sidecar_log(db, exact_sidecar)
        binding = next(
            item
            for item in exact_sidecar.artifact_bindings
            if item.artifact_selector == "handout:01"
        )
        preexisting, created = authority.record_lineage(
            artifact_type="evidence_sidecar_handout_chapter",
            artifact_id=f"{exact_log.id}:{binding.artifact_selector}",
            artifact_version=binding.artifact_version,
            canonical_refs=[
                ref.model_dump(mode="json")
                for ref in binding.canonical_chunk_refs
            ],
            execution_mode="mock",
            provider_role="generation",
            formal_gate_refs=DEFAULT_FORMAL_GATE_REFS,
        )[0]
        assert created is True

        unresolved_ref = exact_ref.model_copy(
            update={"chunk_version": "f" * 64}
        )
        unresolved_sidecar = _sidecar_for_ref(
            unresolved_ref,
            task_id=102,
            artifact_selector="handout:02",
            artifact_version="e" * 64,
        )
        unresolved_log = _sidecar_log(db, unresolved_sidecar)

        first = service.backfill_evidence_sidecar_lineage(
            data_scope="formal"
        )
        assert first.created_lineage_count == 43
        assert first.reused_lineage_count == 1
        assert first.unresolved_lineage_count == 22
        service.register_snapshot(
            knowledge_base_id=bootstrap.knowledge_base_id,
            knowledge_base_version=bootstrap.knowledge_base_version,
            snapshot=SourceSnapshot(
                source_path="additional.md",
                source_version="additional-v1",
                content=b"# Additional\n\n## Evidence\n\nAdditional grounded source.\n",
            ),
        )
        new_built = service.build_index(bootstrap.knowledge_base_id)
        assert new_built.index_version_id != old_built.index_version_id
        assert service.validate_index(new_built.index_version_id).valid
        service.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=new_built.index_version_id,
            expected_revision=activated.revision,
        )
        second = service.backfill_evidence_sidecar_lineage(
            data_scope="formal"
        )
        assert second.created_lineage_count == 0
        assert second.reused_lineage_count == 44
        assert (
            db.scalar(select(func.count()).select_from(ArtifactSourceLineage))
            == 44
        )
        db.refresh(preexisting)
        assert preexisting.resolution_status == "resolved"
        assert preexisting.index_version_id == old_built.index_version_id
        assert preexisting.freshness_status == "stale"
        unresolved = db.scalar(
            select(ArtifactSourceLineage).where(
                ArtifactSourceLineage.artifact_id
                == f"{unresolved_log.id}:handout:02"
            )
        )
        assert unresolved is not None
        assert unresolved.resolution_status == "unresolved"
        assert unresolved.unresolved_reason_code == "canonical_ref_unresolved"


def test_empty_ref_online_lineage_and_backfill_use_same_unresolved_identity(
    session_factory, tmp_path
):
    from app.services.knowledge_authority import DatabaseKnowledgeAuthority

    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, built, _activated = _bootstrap_active_index(db, root)
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        chunk = authority.list_chunks()[0]
        ref = CanonicalChunkRef(
            knowledge_base_id=chunk.knowledge_base_id,
            knowledge_base_version=chunk.knowledge_base_version,
            chunk_id=chunk.chunk_id,
            chunk_version=chunk.chunk_version,
            source_path=chunk.source_path,
            heading_path=tuple(chunk.heading_path),
            occurrence_index=chunk.occurrence_index,
            identity_version=chunk.identity_version,
            parser_version=chunk.parser_version,
            source_version=chunk.source_version,
            content_sha256=chunk.content_sha256,
        )
        sidecar = _sidecar_for_ref(
            ref,
            task_id=103,
            artifact_selector="handout:empty",
            artifact_version="1" * 64,
            invocation_mode="rule_fallback",
            use_canonical_ref=False,
            outcome="missing",
            physical_dispatch_count=0,
        )
        log = _sidecar_log(db, sidecar)
        binding = next(
            item
            for item in sidecar.artifact_bindings
            if item.artifact_selector == "handout:empty"
        )
        marker = {
            "knowledge_base_id": bootstrap.knowledge_base_id,
            "knowledge_base_version": "unresolved",
            "artifact_selector": binding.artifact_selector,
            "generation_unit_id": binding.generation_unit_id,
            "reason_code": "knowledge_insufficient",
        }
        online, created = authority.record_lineage(
            artifact_type="evidence_sidecar_handout_chapter",
            artifact_id=f"{log.id}:{binding.artifact_selector}",
            artifact_version=binding.artifact_version,
            canonical_refs=[marker],
            execution_mode="fallback",
            provider_role="none",
            formal_gate_refs=DEFAULT_FORMAL_GATE_REFS,
        )[0]
        assert created is True
        assert online.resolution_status == "unresolved"
        assert online.review_status == "needs_review"
        assert online.unresolved_reason_code == "canonical_ref_unresolved"
        assert online.index_version_id == built.index_version_id

        backfill = service.backfill_evidence_sidecar_lineage(
            data_scope="formal",
            knowledge_base_id=bootstrap.knowledge_base_id,
        )
        assert backfill.created_lineage_count == 21
        assert backfill.reused_lineage_count == 1
        assert backfill.unresolved_lineage_count == 1
        repeated = service.backfill_evidence_sidecar_lineage(
            data_scope="formal",
            knowledge_base_id=bootstrap.knowledge_base_id,
        )
        assert repeated.created_lineage_count == 0
        assert repeated.reused_lineage_count == 22
        assert (
            db.scalar(select(func.count()).select_from(ArtifactSourceLineage))
            == 22
        )


def test_backfill_rejects_shape_valid_tamper_without_partial_lineage(
    session_factory, tmp_path
):
    from app.services.knowledge_authority import DatabaseKnowledgeAuthority

    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, _built, _activated = _bootstrap_active_index(db, root)
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        chunk = authority.list_chunks()[0]
        ref = CanonicalChunkRef.model_validate(
            {
                **chunk.selector(),
                "knowledge_base_id": chunk.knowledge_base_id,
                "knowledge_base_version": chunk.knowledge_base_version,
                "identity_version": chunk.identity_version,
            }
        )
        sidecar = _sidecar_for_ref(
            ref,
            task_id=104,
            artifact_selector="handout:tampered",
            artifact_version="2" * 64,
        )
        log = _sidecar_log(db, sidecar)
        tampered = sidecar.model_dump(mode="json")
        tampered["receipt_summaries"][0]["receipt_sha256"] = "f" * 64
        log.output_data = {
            "evidence_sidecar": tampered,
            "_evidence_sidecar_meta": evidence_sidecar_agent_log_metadata(),
        }
        db.flush()

        result = service.backfill_evidence_sidecar_lineage(
            data_scope="formal"
        )
        assert result.invalid_sidecar_count == 1
        assert result.created_lineage_count == 0
        assert (
            db.scalar(select(func.count()).select_from(ArtifactSourceLineage))
            == 0
        )


def test_backfill_rejects_sidecar_copied_to_another_task(
    session_factory, tmp_path
):
    from app.services.knowledge_authority import DatabaseKnowledgeAuthority

    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, _built, _activated = _bootstrap_active_index(db, root)
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        chunk = authority.list_chunks()[0]
        ref = CanonicalChunkRef.model_validate(
            {
                **chunk.selector(),
                "knowledge_base_id": chunk.knowledge_base_id,
                "knowledge_base_version": chunk.knowledge_base_version,
                "identity_version": chunk.identity_version,
            }
        )
        copied = _sidecar_for_ref(
            ref,
            task_id=105,
            artifact_selector="handout:copied",
            artifact_version="3" * 64,
        )
        owner = _sidecar_for_ref(
            ref,
            task_id=106,
            artifact_selector="handout:owner",
            artifact_version="4" * 64,
        )
        log = _sidecar_log(db, owner)
        log.output_data = {
            "evidence_sidecar": copied.model_dump(mode="json"),
            "_evidence_sidecar_meta": evidence_sidecar_agent_log_metadata(),
        }
        db.flush()

        result = service.backfill_evidence_sidecar_lineage(
            data_scope="formal"
        )
        assert result.invalid_sidecar_count == 1
        assert result.created_lineage_count == 0
        assert (
            db.scalar(select(func.count()).select_from(ArtifactSourceLineage))
            == 0
        )


def test_missing_document_cannot_be_dropped_from_a_multi_document_index(
    session_factory, tmp_path
):
    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        bootstrap = service.bootstrap_legacy_manifest(root)
        additional_path = root / "additional.md"
        additional_path.write_text(
            "# Additional\n\n## Evidence\n\nSecond required source.\n",
            encoding="utf-8",
        )
        service.register_snapshot(
            knowledge_base_id=bootstrap.knowledge_base_id,
            knowledge_base_version=bootstrap.knowledge_base_version,
            snapshot=SourceSnapshot.from_file(
                additional_path,
                source_path="additional.md",
                source_version="additional-v1",
            ),
        )
        complete = service.build_index(bootstrap.knowledge_base_id)
        assert service.validate_index(complete.index_version_id).valid
        activated = service.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=complete.index_version_id,
            expected_revision=0,
        )

        missing_path = root / "rag_knowledge_base_demo.md"
        missing_path.unlink()
        drift = service.detect_source_drift(
            root,
            knowledge_base_id=bootstrap.knowledge_base_id,
        )
        assert drift.missing_document_ids
        replacement = service.build_index(bootstrap.knowledge_base_id)
        assert replacement.index_version_id != complete.index_version_id
        assert replacement.status == "failed"
        assert replacement.failure_code is not None
        assert replacement.failure_code.startswith("document_not_active:")
        validation = service.validate_index(replacement.index_version_id)
        assert validation.valid is False
        with pytest.raises(KnowledgeLifecycleError):
            service.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=replacement.index_version_id,
                expected_revision=activated.revision,
            )


def test_failed_or_incomplete_index_cannot_be_activated(session_factory):
    with session_factory() as db:
        service = KnowledgeLifecycleService(db)
        registered = service.register_snapshot(
            knowledge_base_id="failed-kb",
            knowledge_base_version="failed-kb-v1",
            snapshot=SourceSnapshot(
                source_path="empty.md",
                source_version="empty-v1",
                content=b"",
            ),
            data_scope="test",
        )
        assert registered["document_version"].parse_status == "failed"
        assert registered["chunk_count"] == 0
        built = service.build_index("failed-kb", data_scope="test")
        assert built.status == "failed"
        validation = service.validate_index(built.index_version_id)
        assert validation.valid is False
        with pytest.raises(
            KnowledgeLifecycleError, match="active_index_not_validated"
        ):
            service.activate_index(
                knowledge_base_id="failed-kb",
                index_version_id=built.index_version_id,
                expected_revision=0,
                data_scope="test",
            )


def test_legacy_bootstrap_normalizes_parser_errors_without_partial_rows(
    session_factory, tmp_path, monkeypatch
):
    root = _knowledge_root(tmp_path)

    def fail_snapshot(*_args, **kwargs):
        raise DocumentParseError(
            "source_changed_during_read",
            "changed",
            source_path=str(kwargs.get("source_path") or ""),
        )

    monkeypatch.setattr(SourceSnapshot, "from_file", fail_snapshot)
    with session_factory() as db:
        with pytest.raises(KnowledgeLifecycleError) as raised:
            KnowledgeLifecycleService(db).bootstrap_legacy_manifest(root)
        assert raised.value.code == "source_changed_during_read"
        assert (
            db.scalar(select(func.count()).select_from(DocumentVersion)) == 0
        )


def test_second_session_initial_pointer_insert_is_normalized_to_cas(
    tmp_path,
):
    database = tmp_path / "cas.db"
    engine = create_engine(
        f"sqlite:///{database}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as setup:
            service = KnowledgeLifecycleService(setup)
            bootstrap = service.bootstrap_legacy_manifest(
                _knowledge_root(tmp_path / "kb")
            )
            built = service.build_index(bootstrap.knowledge_base_id)
            assert service.validate_index(built.index_version_id).valid
            setup.commit()
            knowledge_base_id = bootstrap.knowledge_base_id
            index_version_id = built.index_version_id
        with Session(engine) as first, Session(engine) as second:
            first_service = KnowledgeLifecycleService(first)
            second_service = KnowledgeLifecycleService(second)
            first_service.activate_index(
                knowledge_base_id=knowledge_base_id,
                index_version_id=index_version_id,
                expected_revision=0,
            )
            first.commit()

            # Reproduce a second transaction that observed the initial null
            # pointer immediately before the winning insert committed.
            second_service._pointer = lambda **_kwargs: None  # type: ignore[method-assign]
            with pytest.raises(KnowledgeIndexCASConflict):
                second_service.activate_index(
                    knowledge_base_id=knowledge_base_id,
                    index_version_id=index_version_id,
                    expected_revision=0,
                )
            second.rollback()
            status = KnowledgeLifecycleService(second).get_status(
                knowledge_base_id=knowledge_base_id,
                mark_drift=False,
            )
            assert status.pointer_revision == 1
            assert status.active_index_version_id == index_version_id
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_two_live_sqlite_transactions_normalize_initial_pointer_lock_to_cas(
    tmp_path,
):
    database = tmp_path / "live-cas.sqlite3"
    engine = create_engine(
        f"sqlite:///{database.as_posix()}",
        connect_args={"timeout": 0.1},
        future=True,
    )
    Base.metadata.create_all(engine)
    try:
        with Session(engine, future=True) as setup:
            lifecycle = KnowledgeLifecycleService(setup)
            bootstrap = lifecycle.bootstrap_legacy_manifest(
                _knowledge_root(tmp_path / "live-cas-root")
            )
            built = lifecycle.build_index(bootstrap.knowledge_base_id)
            assert lifecycle.validate_index(built.index_version_id).valid
            setup.commit()
            knowledge_base_id = bootstrap.knowledge_base_id
            index_version_id = built.index_version_id

        winner = Session(engine, future=True)
        loser = Session(engine, future=True)
        try:
            winning = KnowledgeLifecycleService(winner).activate_index(
                knowledge_base_id=knowledge_base_id,
                index_version_id=index_version_id,
                expected_revision=0,
            )
            assert winning.revision == 1
            with pytest.raises(KnowledgeIndexCASConflict):
                KnowledgeLifecycleService(loser).activate_index(
                    knowledge_base_id=knowledge_base_id,
                    index_version_id=index_version_id,
                    expected_revision=0,
                )
            loser.rollback()
            winner.commit()
        finally:
            winner.close()
            loser.close()

        with Session(engine, future=True) as verification:
            status = KnowledgeLifecycleService(verification).get_status(
                knowledge_base_id=knowledge_base_id,
                mark_drift=False,
            )
            assert status.pointer_revision == 1
            assert status.active_index_version_id == index_version_id
            assert (
                verification.scalar(
                    select(func.count()).select_from(KnowledgeIndexEvent)
                )
                == 1
            )
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_missing_source_requires_new_version_and_index_after_exact_restore(
    session_factory, tmp_path
):
    from app.services.knowledge_authority import DatabaseKnowledgeAuthority

    root = _knowledge_root(tmp_path)
    with session_factory() as db:
        service, bootstrap, built, activated = _bootstrap_active_index(db, root)
        authority = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        )
        historical = authority.list_chunks()[0]
        source = root / historical.source_path
        held = root / f"{source.name}.held"
        source.rename(held)
        missing = service.detect_source_drift(
            root, knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert missing.missing_document_ids
        assert authority.search(query="RAG").knowledge_insufficient is True
        assert authority.resolve_selector(historical.selector()) is not None

        held.rename(source)
        restored = service.detect_source_drift(
            root, knowledge_base_id=bootstrap.knowledge_base_id
        )
        assert restored.changed_document_ids == ()
        rejected_revalidation = service.validate_index(
            built.index_version_id
        )
        assert rejected_revalidation.valid is False
        assert rejected_revalidation.status == "needs_reindex"
        assert authority.search(query="RAG").knowledge_insufficient is True

        manifest_path = root / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["manifest_version"] = "rag-demo-kb-restored-v2"
        manifest["sources"][0][
            "source_version"
        ] = "rag-knowledge-base-demo-restored-v2"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False),
            encoding="utf-8",
        )
        replacement_bootstrap = service.bootstrap_legacy_manifest(root)
        assert replacement_bootstrap.created_version_count == 1
        rebuilt = service.build_index(bootstrap.knowledge_base_id)
        assert rebuilt.reused is False
        assert rebuilt.index_version_id != built.index_version_id
        assert service.validate_index(rebuilt.index_version_id).valid is True
        service.activate_index(
            knowledge_base_id=bootstrap.knowledge_base_id,
            index_version_id=rebuilt.index_version_id,
            expected_revision=activated.revision,
            reason_code="source_restored",
        )
        recovered = DatabaseKnowledgeAuthority(
            db, knowledge_base_id=bootstrap.knowledge_base_id
        ).search(query="RAG")
        assert recovered.manifest_status == "verified"
        assert recovered.knowledge_insufficient is False
        assert authority.resolve_selector(historical.selector()) is not None
