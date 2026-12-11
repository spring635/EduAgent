"""Offline contracts for competition planning/evidence joint coverage."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register every mapped foreign key
from app.db.base import Base
from app.models.generation import GenerationTask
from app.models.knowledge import CanonicalChunk, KnowledgeIndexPointer
from app.schemas.personalized_rag import COMMON_RAG_TAGS, PERSONA_COMPLETION_TAGS
from app.services.competition_planning_evidence_service import (
    CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS,
    CompetitionPlanningEvidenceError,
    assert_competition_knowledge_binding,
    bind_competition_planning_evidence,
    verify_competition_planning_evidence,
)
from app.services.knowledge_runtime_service import database_knowledge_authority
from app.services.knowledge_term_policy import point_supported_by_blob
from scripts import competition_demo_runner as runner
from scripts import provision_competition_rag_demo as provision


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        app_env="competition_local",
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_model="competition-test-model",
        knowledge_retrieval_mode="keyword",
        knowledge_base_id="eduagent-competition-rag-demo",
        knowledge_data_scope="demo",
        knowledge_index_key="competition-keyword-v1",
        embedding_provider="none",
        tts_enabled=False,
        tts_provider="none",
        voice_provider="none",
        tutor_provider="none",
        llm_max_attempts=1,
        llm_task_max_model_repairs=6,
        llm_structured_max_model_repairs=0,
        llm_structured_max_local_repairs=1,
        llm_task_max_provider_requests=24,
        llm_max_tokens=4096,
        competition_demo_budget_cny_micros=30_000_000,
        competition_demo_max_physical_dispatches=72,
        competition_demo_pricing_version="provider-price-test",
        competition_demo_input_cny_micros_per_million_tokens=1_000_000,
        competition_demo_output_cny_micros_per_million_tokens=2_000_000,
        retrieval_allow_keyword_fallback=True,
    )


@pytest.fixture()
def provisioned(monkeypatch: pytest.MonkeyPatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(provision.RUNTIME_KNOWLEDGE_ROOT))
    try:
        with Session(engine, future=True) as db:
            provision.provision_competition_rag_demo(
                db,
                fixture_password="offline-test-password",
            )
            db.commit()
            prepared = runner.prepare_competition_demo_session(
                db,
                settings=_settings(),
                session_id="competition-local-evidence-001",
            )
            task = db.get(
                GenerationTask,
                prepared["targets"][2]["generation_task_id"],
            )
            assert task is not None
            authority = database_knowledge_authority(
                db,
                knowledge_base_id="eduagent-competition-rag-demo",
                data_scope="demo",
                index_key="competition-keyword-v1",
                bootstrap_if_missing=False,
                detect_source_drift=True,
                settings=_settings(),
            )
            yield db, task, authority
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _planning() -> dict:
    tags = sorted(
        set(COMMON_RAG_TAGS)
        | {tag for values in PERSONA_COMPLETION_TAGS.values() for tag in values}
    )
    chapters = []
    for index in range(0, len(tags), 2):
        ordinal = index // 2 + 1
        chapters.append(
            {
                "chapter_id": f"chapter-{ordinal}",
                "chapter_title": f"Controlled RAG outcome {ordinal}",
                "chapter_goal": f"Complete controlled RAG outcome {ordinal}.",
                "key_points": [f"provider-canary-{ordinal}"],
                "knowledge_tags": tags[index : index + 2],
            }
        )
    return {
        "course_title": "Grounded RAG operations",
        "course_summary": "A compact verified RAG course.",
        "modules": [
            {
                "module_id": "module-1",
                "module_title": "Controlled coverage",
                "module_goal": "Cover all controlled RAG evidence outcomes.",
                "chapters": chapters,
            }
        ],
    }


def _retrieval(authority) -> dict:
    output = authority.search(query="RAG", top_k=8).to_output()
    output["data_scope"] = "demo"
    return output


def test_runtime_authority_has_verified_support_for_every_controlled_tag(
    provisioned,
) -> None:
    _db, _task, authority = provisioned
    chunks = authority.list_chunks()
    required = set(COMMON_RAG_TAGS) | {
        tag for values in PERSONA_COMPLETION_TAGS.values() for tag in values
    }

    assert set(CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS) == required
    assert all(
        any(
            point_supported_by_blob(
                expression,
                f"{chunk.content} {chunk.excerpt}",
            )
            for chunk in chunks
            for expression in CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS[tag]
        )
        for tag in required
    )


def test_joint_coverage_supplements_only_verified_active_support_before_content(
    provisioned,
) -> None:
    db, task, authority = provisioned
    planning = _planning()
    original = deepcopy(planning)
    retrieval = _retrieval(authority)

    augmented_plan, augmented_retrieval = bind_competition_planning_evidence(
        db,
        task=task,
        planning=planning,
        retrieval=retrieval,
        authority=authority,
    )
    proof = verify_competition_planning_evidence(
        db,
        task=task,
        planning=augmented_plan,
        retrieval=augmented_retrieval,
        authority=authority,
    )

    receipt = proof["receipt"]
    assert planning == original
    assert receipt["missing_tags"] == []
    assert len(receipt["supplemental_refs"]) <= 12
    assert len(receipt["chapter_bindings"]) == len(
        augmented_plan["modules"][0]["chapters"]
    )
    assert all(
        set(item["required_tags"]) == set(item["covered_tags"])
        and item["missing_tags"] == []
        and 1 <= len(item["selected_refs"]) <= 3
        for item in receipt["chapter_bindings"]
    )
    assert augmented_plan["competition_evidence_coverage"] == (
        augmented_retrieval["competition_evidence_coverage"]
    )


def test_multi_tag_chapter_requires_each_tag_and_rejects_unrelated_fallback(
    provisioned,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, task, authority = provisioned
    planning = {
        "modules": [
            {
                "chapters": [
                    {
                        "chapter_id": "chapter-permission",
                        "key_points": ["provider-canary"],
                        "knowledge_tags": [
                            "effect_evaluation",
                            "permission_boundaries",
                        ],
                    }
                ]
            }
        ]
    }
    monkeypatch.setitem(
        CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS,
        "permission_boundaries",
        ("definitely absent permission canary",),
    )

    with pytest.raises(
        CompetitionPlanningEvidenceError,
        match="competition_planning_canonical_tag_coverage_missing",
    ):
        bind_competition_planning_evidence(
            db,
            task=task,
            planning=planning,
            retrieval=_retrieval(authority),
            authority=authority,
        )


def test_planning_rejects_authoritative_db_row_with_verification_reasons(
    provisioned,
) -> None:
    db, task, authority = provisioned
    row = db.scalar(select(CanonicalChunk).order_by(CanonicalChunk.id))
    assert row is not None
    db.execute(
        CanonicalChunk.__table__.update()
        .where(CanonicalChunk.id == row.id)
        .values(verification_reasons=["controlled-test-reason"])
    )
    db.flush()
    db.expire_all()

    with pytest.raises(
        CompetitionPlanningEvidenceError,
        match="competition_planning_canonical_tag_coverage_missing",
    ):
        bind_competition_planning_evidence(
            db,
            task=task,
            planning=_planning(),
            retrieval=_retrieval(authority),
            authority=authority,
        )


def test_planning_rejects_authoritative_dto_with_verification_reasons(
    provisioned,
) -> None:
    db, task, authority = provisioned

    class ReasonedAuthority:
        knowledge_base_id = authority.knowledge_base_id
        data_scope = authority.data_scope
        index_key = authority.index_key

        def list_chunks(self):
            chunks = [chunk.to_dict() for chunk in authority.list_chunks()]
            chunks[0]["verification_reasons"] = ["controlled-test-reason"]
            return chunks

    with pytest.raises(
        CompetitionPlanningEvidenceError,
        match="competition_planning_canonical_tag_coverage_missing",
    ):
        bind_competition_planning_evidence(
            db,
            task=task,
            planning=_planning(),
            retrieval=_retrieval(authority),
            authority=ReasonedAuthority(),
        )


def test_planning_rejects_initial_retrieval_with_verification_reasons(
    provisioned,
) -> None:
    db, task, authority = provisioned
    retrieval = _retrieval(authority)
    retrieval["retrieved_chunks"][0]["verification_reasons"] = [
        "controlled-test-reason"
    ]

    with pytest.raises(
        CompetitionPlanningEvidenceError,
        match="competition_planning_canonical_tag_coverage_missing",
    ):
        bind_competition_planning_evidence(
            db,
            task=task,
            planning=_planning(),
            retrieval=retrieval,
            authority=authority,
        )


def test_permission_boundary_requires_both_controlled_anchors(provisioned) -> None:
    _db, _task, authority = provisioned
    expression = CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS[
        "permission_boundaries"
    ][0]

    assert point_supported_by_blob(expression, "适用对象包括业务运营人员") is False
    assert point_supported_by_blob(expression, "敏感级别应经过审核") is False
    assert point_supported_by_blob(
        expression,
        "资料登记同时标注适用对象与敏感级别。",
    ) is True
    assert any(
        point_supported_by_blob(expression, f"{chunk.content} {chunk.excerpt}")
        for chunk in authority.list_chunks()
    )


def test_binding_revision_drift_is_rejected(provisioned) -> None:
    db, task, authority = provisioned
    binding = assert_competition_knowledge_binding(
        db, task=task, authority=authority
    )
    pointer = db.scalar(select(KnowledgeIndexPointer))
    assert pointer is not None
    pointer.revision += 1
    db.flush()

    with pytest.raises(
        CompetitionPlanningEvidenceError,
        match="competition_knowledge_authority_drift",
    ):
        assert_competition_knowledge_binding(db, task=task, authority=authority)
    assert binding["index_pointer_revision"] + 1 == pointer.revision


def test_coverage_receipt_is_deterministic_under_candidate_reordering(
    provisioned,
) -> None:
    db, task, authority = provisioned
    planning = _planning()
    retrieval = _retrieval(authority)
    first_plan, _first_retrieval = bind_competition_planning_evidence(
        db,
        task=task,
        planning=planning,
        retrieval=retrieval,
        authority=authority,
    )

    class ReversedAuthority:
        knowledge_base_id = authority.knowledge_base_id
        data_scope = authority.data_scope
        index_key = authority.index_key

        def list_chunks(self):
            return list(reversed(authority.list_chunks()))

    second_plan, _second_retrieval = bind_competition_planning_evidence(
        db,
        task=task,
        planning=planning,
        retrieval=retrieval,
        authority=ReversedAuthority(),
    )

    assert first_plan["competition_evidence_coverage"] == second_plan[
        "competition_evidence_coverage"
    ]
