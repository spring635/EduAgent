"""Offline contracts for the compact competition-local generation path.

The competition path is deliberately not a formal path: it keeps the preview
course variant, but it still needs enough real-Provider-shaped RAG output for
the non-formal materializer.  These tests use rule DTOs and monkeypatched
audits only; they never build an LLM client or dispatch a Provider call.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents import mock_orchestrator
from app.agents.assessment_agent import PHASE4_RAG_TAG_ALIASES
from app.agents.course_planning_agent import plan_course_by_rules
from app.models.course import Course
from app.models.generation import GenerationTask, LearningGoal
from app.services.competition_planning_evidence_service import (
    COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
    CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS,
    seal_competition_planning_evidence_receipt,
)
from app.services.competition_materialization_service import (
    build_competition_task_provenance,
)


def _competition_task(*, persona: str = "backend_developer") -> GenerationTask:
    provenance = build_competition_task_provenance()
    provenance["persona"] = persona
    return GenerationTask(
        id=101,
        user_id=7,
        learning_goal_id=13,
        status="running",
        generation_options={
            "generation_mode": "project_fast",
            "course_variant": "preview",
            "_competition_demo": provenance,
        },
    )


def _competition_goal() -> LearningGoal:
    return LearningGoal(
        id=13,
        user_id=7,
        raw_input="学习 RAG 并完成可验证的本机演示",
        domain="RAG",
        topic="RAG",
    )


def _competition_course() -> Course:
    return Course(
        id=31,
        user_id=7,
        generation_task_id=101,
        title="RAG 本机演示",
        domain="RAG",
        topic="RAG",
        difficulty="中级",
        summary="摘要",
        target_level="完成演示",
        status="draft",
    )


def _verified_retrieved_chunk(*, verification_status: str = "verified") -> dict:
    alias_text = " ".join(
        alias
        for aliases in PHASE4_RAG_TAG_ALIASES.values()
        for alias in aliases
    )
    return {
        "knowledge_base_id": "eduagent-competition-rag-demo",
        "knowledge_base_version": "competition-rag-v1",
        "data_scope": "demo",
        "chunk_id": "knowledge://competition-rag/foundations-001",
        "chunk_version": "a" * 64,
        "content_sha256": "b" * 64,
        "document_title": "RAG competition fixture",
        "heading": "RAG 检索、生成与引用",
        "source_path": "competition-rag.md",
        "heading_path": ["RAG", "检索、生成与引用"],
        "occurrence_index": 1,
        "parser_version": "competition-test-parser-v1",
        "source_version": "competition-test-source-v1",
        "verification_status": verification_status,
        "verification_reasons": [],
        "knowledge_tags": [],
        "excerpt": alias_text,
        "content": alias_text,
    }


def _competition_coverage_receipt(
    chapter_refs: list[dict],
    chunk: dict,
) -> dict:
    return {
        "contract_version": "competition.planning-evidence-cover.v1",
        "status": "covered",
        "missing_tags": [],
        "chapter_bindings": [
            {
                "chapter_id": reference["chapter_id"],
                "required_tags": list(reference["knowledge_tags"]),
                "covered_tags": list(reference["knowledge_tags"]),
                "missing_tags": [],
                "selected_refs": [
                    {
                        "chunk_id": chunk["chunk_id"],
                        "chunk_version": chunk["chunk_version"],
                        "content_sha256": chunk["content_sha256"],
                        "supported_tags": list(reference["knowledge_tags"]),
                    }
                ],
            }
            for reference in chapter_refs
        ],
    }


def _assessment_supporting_chunk(*, suffix: str, tags: list[str]) -> dict:
    chunk = {
        **_verified_retrieved_chunk(),
        "chunk_id": f"knowledge://competition-rag/assessment-{suffix}",
        "chunk_version": suffix[0] * 64,
        "content_sha256": suffix[-1] * 64,
    }
    support_text = " ".join(
        CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS[tag][0] for tag in tags
    )
    chunk["content"] = support_text
    chunk["excerpt"] = support_text
    chunk["verification_reasons"] = []
    return chunk


def _assessment_planning_receipt(
    chunks: list[dict],
    *,
    required_tags: list[str] | None = None,
) -> dict:
    refs = [
        {
            "chunk_id": chunk["chunk_id"],
            "chunk_version": chunk["chunk_version"],
            "content_sha256": chunk["content_sha256"],
        }
        for chunk in chunks
    ]
    return seal_competition_planning_evidence_receipt(
        {
            "contract_version": COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
            "status": "covered",
            "missing_tags": [],
            "effective_refs": refs,
            "required_tags": required_tags
            or list(CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS),
        }
    )


def test_competition_retrieval_projects_server_owned_demo_scope(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    authority = SimpleNamespace(data_scope="demo")

    monkeypatch.setattr(
        mock_orchestrator,
        "_generation_knowledge_authority",
        lambda *_args, **_kwargs: authority,
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "search_knowledge",
        lambda *_args, **_kwargs: SimpleNamespace(
            to_output=lambda: {
                "knowledge_base_id": "eduagent-competition-rag-demo",
                "knowledge_base_version": "competition-rag-v1",
                "knowledge_insufficient": False,
                "fallback_used": False,
                "retrieved_chunks": [_verified_retrieved_chunk()],
            }
        ),
    )

    result = mock_orchestrator._run_retrieval(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        {"diagnosis": {}},
    )

    assert result["data_scope"] == "demo"


def test_competition_compacts_provider_rag_plan_to_a_bounded_full_tag_cover() -> None:
    raw = plan_course_by_rules(
        {
            "raw_learning_goal": "学习 RAG 并完成可验证的本机演示",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "完成本机演示",
            },
            "profile_diagnosis_result": {},
            "learner_segment": "backend_developer",
        }
    )
    # A Provider may place the persona completion tag on a later chapter that
    # overlaps an earlier common-tag candidate.  The compact selector must
    # prefer the combined cover instead of dropping the persona contract.
    raw["modules"][-1]["chapters"][-1]["knowledge_tags"] = [
        "document_loading",
        "service_deployment",
    ]

    compact = mock_orchestrator._compact_competition_planning_output(  # noqa: SLF001
        raw,
        learner_segment="backend_developer",
    )

    chapters = [
        chapter
        for module in compact["modules"]
        for chapter in module["chapters"]
    ]
    assert compact["learner_segment"] == "backend_developer"
    # Six is the largest compact cover that can still fit with diagnosis,
    # planning, one course-level assessment, one audit, and ten multi-agent
    # calls inside the competition-local twenty-call task ceiling.
    assert 1 <= len(chapters) <= 6
    assert all(chapter["learner_segment"] == "backend_developer" for chapter in chapters)
    assert all(chapter["knowledge_tags"] for chapter in chapters)
    tags = {tag for chapter in chapters for tag in chapter["knowledge_tags"]}
    assert mock_orchestrator.COMMON_RAG_TAGS <= tags
    assert "service_deployment" in tags
    # diagnosis + planning + contents + one assessment + one audit + protocol
    # calls: every compact selection must remain inside the task ceiling.
    assert 1 + 1 + len(chapters) + 1 + 1 + 10 <= 24


def test_competition_compaction_disambiguates_duplicate_learning_path_goals() -> None:
    raw = plan_course_by_rules(
        {
            "raw_learning_goal": "Build a grounded RAG learning path",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "project",
            },
            "profile_diagnosis_result": {},
            "learner_segment": "beginner",
        }
    )
    for module in raw["modules"]:
        for chapter in module["chapters"]:
            chapter["chapter_goal"] = "Complete one verifiable RAG learning outcome"

    compact = mock_orchestrator._compact_competition_planning_output(  # noqa: SLF001
        raw,
        learner_segment="beginner",
    )

    chapters = [
        chapter
        for module in compact["modules"]
        for chapter in module["chapters"]
    ]
    goals = [chapter["chapter_goal"] for chapter in chapters]
    assert len(goals) == len(set(goals))
    assert compact["competition_compaction"]["disambiguated_chapter_goal_count"] == (
        len(goals) - 1
    )


def test_competition_compaction_rejects_indistinguishable_title_goal_pairs() -> None:
    raw = plan_course_by_rules(
        {
            "raw_learning_goal": "Build a grounded RAG learning path",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "project",
            },
            "profile_diagnosis_result": {},
            "learner_segment": "beginner",
        }
    )
    for module in raw["modules"]:
        for chapter in module["chapters"]:
            chapter["chapter_title"] = "Repeated chapter"
            chapter["chapter_goal"] = "Complete one verifiable RAG learning outcome"

    with pytest.raises(
        ValueError,
        match="competition_planning_chapter_goal_duplicate",
    ):
        mock_orchestrator._compact_competition_planning_output(  # noqa: SLF001
            raw,
            learner_segment="beginner",
        )


def test_competition_planning_explicitly_selects_the_compact_provider_contract(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    seen: dict[str, object] = {}

    class FakePlanningAgent:
        def plan(self, payload, *, competition_compact=False):
            seen["payload"] = payload
            seen["competition_compact"] = competition_compact
            return {
                "source": "llm",
                "fallback_used": False,
                "modules": [],
            }

    monkeypatch.setattr(
        mock_orchestrator,
        "_get_profile",
        lambda *_args, **_kwargs: SimpleNamespace(learning_preference=[]),
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "resolve_rag_learner_segment",
        lambda *_args, **_kwargs: "backend_developer",
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "CoursePlanningAgent",
        FakePlanningAgent,
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_compact_competition_planning_output",
        lambda plan, *, learner_segment: {
            **plan,
            "learner_segment": learner_segment,
        },
    )

    result = mock_orchestrator._run_planning(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        {
            "target_recognition": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "project",
            },
            "diagnosis": {},
            "retrieval": {},
        },
    )

    assert seen["competition_compact"] is True
    assert seen["payload"]["learner_segment"] == "backend_developer"
    assert result["learner_segment"] == "backend_developer"


def test_competition_planning_uses_server_owned_persona_not_profile_heuristics(
    monkeypatch,
) -> None:
    task = _competition_task(persona="beginner_student")
    goal = _competition_goal()
    seen: dict[str, object] = {}

    class FakePlanningAgent:
        def plan(self, payload, *, competition_compact=False):
            seen["payload"] = payload
            seen["competition_compact"] = competition_compact
            return {
                "source": "llm",
                "fallback_used": False,
                "modules": [],
            }

    monkeypatch.setattr(
        mock_orchestrator,
        "_get_profile",
        lambda *_args, **_kwargs: SimpleNamespace(
            learning_preference=[],
            project_experience={"python": "none", "http_api": "none"},
        ),
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "resolve_rag_learner_segment",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("competition persona must not use profile heuristics")
        ),
    )
    monkeypatch.setattr(mock_orchestrator, "CoursePlanningAgent", FakePlanningAgent)
    monkeypatch.setattr(
        mock_orchestrator,
        "_compact_competition_planning_output",
        lambda plan, *, learner_segment: {
            **plan,
            "learner_segment": learner_segment,
        },
    )

    result = mock_orchestrator._run_planning(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        {
            "target_recognition": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "introductory",
            },
            "diagnosis": {"recommended_difficulty": "introductory"},
            "retrieval": {},
        },
    )

    assert seen["competition_compact"] is True
    assert seen["payload"]["learner_segment"] == "beginner"
    assert result["learner_segment"] == "beginner"


def test_competition_project_fast_generation_keeps_compact_rag_refs_and_citations(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    raw = plan_course_by_rules(
        {
            "raw_learning_goal": goal.raw_input,
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "完成本机演示",
            },
            "profile_diagnosis_result": {},
            "learner_segment": "backend_developer",
        }
    )
    raw["modules"][-1]["chapters"][-1]["knowledge_tags"] = [
        "document_loading",
        "service_deployment",
    ]
    planning = mock_orchestrator._compact_competition_planning_output(  # noqa: SLF001
        raw,
        learner_segment="backend_developer",
    )
    seen: dict[str, object] = {}

    def chapter_generator(**kwargs):
        refs = kwargs["chapter_refs"]
        seen["refs"] = refs
        return [
            {
                "chapter_id": item["chapter_id"],
                "chapter_title": item["chapter_title"],
                "source": "llm",
                "fallback_used": False,
                "summary": "模型内容",
            }
            for item in refs
        ]

    def attach_refs(refs, **_kwargs):
        return [
            {
                **item,
                "knowledge_insufficient": False,
                "used_chunk_ids": ["knowledge://competition-rag/foundations-001"],
                "knowledge_references": [
                    {
                        "chunk_id": "knowledge://competition-rag/foundations-001",
                        "chunk_version": "a" * 64,
                        "content_sha256": "b" * 64,
                        "verification_status": "verified",
                    }
                ],
            }
            for item in refs
        ]

    monkeypatch.setattr(
        mock_orchestrator,
        "_attach_knowledge_references_to_chapter_refs",
        attach_refs,
    )

    _course, contents, _blueprint = mock_orchestrator._prepare_course_generation(  # noqa: SLF001
        task=task,
        goal=goal,
        context={
            "planning": planning,
            "retrieval": {
                "knowledge_insufficient": False,
                "retrieved_chunks": [],
            },
        },
        chapter_generator=chapter_generator,
    )

    refs = seen["refs"]
    assert isinstance(refs, list)
    assert len(refs) <= 6
    assert len(contents) == len(refs)
    assert all(content["knowledge_insufficient"] is False for content in contents)
    assert all(content["knowledge_references"] for content in contents)


def test_competition_tag_alias_selection_preserves_provider_key_points() -> None:
    original_key_points = ["provider-specific-canary-without-canonical-support"]
    references = [
        {
            "chapter_id": "rag-chapter-1-1",
            "chapter_title": "RAG 检索与引用",
            "chapter_goal": "完成可追溯的检索结果",
            "key_points": list(original_key_points),
            "knowledge_tags": ["retrieval", "source_attribution_display"],
        }
    ]
    verified = _verified_retrieved_chunk()

    attached = mock_orchestrator._attach_knowledge_references_to_chapter_refs(  # noqa: SLF001
        references,
        retrieval={
            "retrieved_chunks": [
                verified,
                _verified_retrieved_chunk(verification_status="unverified"),
            ],
            "knowledge_insufficient": False,
            "competition_evidence_coverage": _competition_coverage_receipt(
                references,
                verified,
            ),
        },
        competition_tag_alias_selection=True,
    )

    assert attached[0]["key_points"] == original_key_points
    assert attached[0]["used_chunk_ids"] == [verified["chunk_id"]]
    assert attached[0]["knowledge_insufficient"] is False
    canonical_reference = attached[0]["knowledge_references"][0]
    assert canonical_reference["verification_status"] == "verified"
    assert canonical_reference["knowledge_base_id"] == verified["knowledge_base_id"]
    assert canonical_reference["knowledge_base_version"] == verified["knowledge_base_version"]


def test_noncompetition_attachment_does_not_project_competition_tag_aliases() -> None:
    attached = mock_orchestrator._attach_knowledge_references_to_chapter_refs(  # noqa: SLF001
        [
            {
                "chapter_id": "rag-chapter-1-1",
                "chapter_title": "RAG 检索与引用",
                "chapter_goal": "完成可追溯的检索结果",
                "key_points": ["provider-specific-canary-without-canonical-support"],
                "knowledge_tags": ["retrieval", "source_attribution_display"],
            }
        ],
        retrieval={
            "retrieved_chunks": [_verified_retrieved_chunk()],
            "knowledge_insufficient": False,
        },
    )

    assert attached[0]["used_chunk_ids"] == []
    assert attached[0]["knowledge_references"] == []
    assert attached[0]["knowledge_insufficient"] is True


def test_competition_attachment_fails_closed_when_receipt_is_missing() -> None:
    references = [
        {
            "chapter_id": "rag-chapter-1-1",
            "chapter_title": "RAG retrieval",
            "chapter_goal": "Build a verified retrieval result",
            "key_points": ["provider-canary"],
            "knowledge_tags": ["retrieval"],
        }
    ]

    with pytest.raises(
        ValueError,
        match="competition_planning_canonical_tag_coverage_missing",
    ):
        mock_orchestrator._attach_knowledge_references_to_chapter_refs(  # noqa: SLF001
            references,
            retrieval={
                "retrieved_chunks": [_verified_retrieved_chunk()],
                "knowledge_insufficient": False,
            },
            competition_tag_alias_selection=True,
        )


def test_competition_attachment_consumes_only_exact_receipt_identities() -> None:
    original_key_points = ["provider-canary-must-not-change"]
    selected = _verified_retrieved_chunk()
    unrelated = {
        **_verified_retrieved_chunk(),
        "chunk_id": "knowledge://competition-rag/unrelated-002",
        "chunk_version": "c" * 64,
        "content_sha256": "d" * 64,
    }
    references = [
        {
            "chapter_id": "rag-chapter-1-1",
            "chapter_title": "RAG retrieval",
            "chapter_goal": "Build a verified retrieval result",
            "key_points": list(original_key_points),
            "knowledge_tags": ["retrieval"],
        }
    ]
    receipt = {
        "contract_version": "competition.planning-evidence-cover.v1",
        "status": "covered",
        "missing_tags": [],
        "chapter_bindings": [
            {
                "chapter_id": "rag-chapter-1-1",
                "required_tags": ["retrieval"],
                "covered_tags": ["retrieval"],
                "missing_tags": [],
                "selected_refs": [
                    {
                        "chunk_id": selected["chunk_id"],
                        "chunk_version": selected["chunk_version"],
                        "content_sha256": selected["content_sha256"],
                        "supported_tags": ["retrieval"],
                    }
                ],
            }
        ],
    }

    attached = mock_orchestrator._attach_knowledge_references_to_chapter_refs(  # noqa: SLF001
        references,
        retrieval={
            "retrieved_chunks": [unrelated, selected],
            "knowledge_insufficient": False,
            "competition_evidence_coverage": receipt,
        },
        competition_tag_alias_selection=True,
    )

    assert attached[0]["key_points"] == original_key_points
    assert attached[0]["used_chunk_ids"] == [selected["chunk_id"]]
    assert attached[0]["knowledge_insufficient"] is False


def test_competition_course_generation_rejects_uncovered_plan_before_content_call(
    monkeypatch,
) -> None:
    task = _competition_task(persona="knowledge_operator")
    goal = _competition_goal()
    planning = {
        "course_title": "RAG operations",
        "course_summary": "Operate a grounded RAG knowledge base safely.",
        "modules": [
            {
                "module_id": "module-1",
                "module_title": "Governance",
                "module_goal": "Apply governed knowledge operations.",
                "chapters": [
                    {
                        "chapter_id": "chapter-1-1",
                        "chapter_title": "Permission boundary",
                        "chapter_goal": "Verify audience and sensitivity boundaries.",
                        "key_points": ["provider-canary"],
                        "knowledge_tags": ["permission_boundaries"],
                        "difficulty": "intermediate",
                        "estimated_minutes": 30,
                    }
                ],
            }
        ],
    }
    calls = 0

    def must_not_generate(**_kwargs):
        nonlocal calls
        calls += 1
        return []

    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_chapter_contents",
        must_not_generate,
    )

    with pytest.raises(
        ValueError,
        match="competition_planning_canonical_tag_coverage_missing",
    ):
        mock_orchestrator._prepare_course_generation(  # noqa: SLF001
            task=task,
            goal=goal,
            context={
                "planning": planning,
                "retrieval": {
                    "knowledge_insufficient": False,
                    "retrieved_chunks": [_verified_retrieved_chunk()],
                },
            },
        )

    assert calls == 0


def test_competition_run_binds_and_revalidates_evidence_before_content(
    monkeypatch,
) -> None:
    task = _competition_task(persona="backend_developer")
    goal = _competition_goal()
    authority = SimpleNamespace(
        knowledge_base_id="eduagent-competition-rag-demo",
        data_scope="demo",
        index_key="competition-keyword-v1",
    )
    context = {"planning": {"modules": []}, "retrieval": {}}
    events: list[str] = []
    bound_plan = {
        "modules": [],
        "competition_evidence_coverage": {"receipt_sha256": "a" * 64},
    }
    bound_retrieval = {"competition_evidence_coverage": {"receipt_sha256": "a" * 64}}

    monkeypatch.setattr(
        mock_orchestrator,
        "_generation_knowledge_authority",
        lambda *_args, **_kwargs: authority,
    )

    def bind(*_args, **kwargs):
        events.append("bind")
        assert kwargs["planning"] == {"modules": []}
        return bound_plan, bound_retrieval

    def verify(*_args, **kwargs):
        events.append("verify")
        assert kwargs["planning"] is bound_plan
        assert kwargs["retrieval"] is bound_retrieval
        return {}

    def prepare(**kwargs):
        events.append("prepare")
        assert kwargs["context"]["planning"] is bound_plan
        assert kwargs["context"]["retrieval"] is bound_retrieval
        kwargs["before_competition_content_dispatch"]()
        events.append("content")
        return _competition_course(), [
            {
                "chapter_id": "chapter-1",
                "source": "llm",
                "fallback_used": False,
                "knowledge_references": [
                    {
                        "chunk_id": "knowledge://competition-rag/foundations-001",
                        "chunk_version": "a" * 64,
                        "content_sha256": "b" * 64,
                    }
                ],
            }
        ], {"title": "RAG"}

    monkeypatch.setattr(mock_orchestrator, "bind_competition_planning_evidence", bind)
    monkeypatch.setattr(mock_orchestrator, "verify_competition_planning_evidence", verify)
    monkeypatch.setattr(mock_orchestrator, "_prepare_course_generation", prepare)
    monkeypatch.setattr(mock_orchestrator, "_build_course_slides", lambda **_kwargs: [])
    monkeypatch.setattr(mock_orchestrator, "_course_evidence_bundle", lambda **_kwargs: {})

    output = mock_orchestrator._run_course_generation(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        context,
    )

    assert events == ["bind", "prepare", "verify", "content"]
    assert output["competition_evidence_coverage"]["receipt_sha256"] == "a" * 64


def test_competition_course_generation_attaches_alias_supported_canonical_refs() -> None:
    task = _competition_task(persona="beginner_student")
    goal = _competition_goal()
    raw = plan_course_by_rules(
        {
            "raw_learning_goal": goal.raw_input,
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "introductory",
            },
            "profile_diagnosis_result": {},
            "learner_segment": "beginner",
        }
    )
    planning = mock_orchestrator._compact_competition_planning_output(  # noqa: SLF001
        raw,
        learner_segment="beginner",
    )
    generated_chapters: list[str] = []

    def chapter_generator(**kwargs):
        generated_chapters.extend(item["chapter_id"] for item in kwargs["chapter_refs"])
        return [
            {
                "chapter_id": item["chapter_id"],
                "chapter_title": item["chapter_title"],
                "source": "llm",
                "fallback_used": False,
                "summary": "provider content",
            }
            for item in kwargs["chapter_refs"]
        ]

    retrieved = _verified_retrieved_chunk()
    planning_refs = mock_orchestrator._normalize_chapter_orders(  # noqa: SLF001
        mock_orchestrator._chapter_references(planning)  # noqa: SLF001
    )
    _course, contents, _blueprint = mock_orchestrator._prepare_course_generation(  # noqa: SLF001
        task=task,
        goal=goal,
        context={
            "planning": planning,
            "retrieval": {
                "knowledge_insufficient": False,
                "retrieved_chunks": [retrieved],
                "competition_evidence_coverage": _competition_coverage_receipt(
                    planning_refs,
                    retrieved,
                ),
            },
        },
        chapter_generator=chapter_generator,
    )

    assert len(generated_chapters) == len(contents)
    assert generated_chapters
    assert all(content["knowledge_insufficient"] is False for content in contents)
    assert all(content["used_chunk_ids"] == [retrieved["chunk_id"]] for content in contents)
    assert all(
        content["knowledge_references"][0]["verification_status"] == "verified"
        for content in contents
    )


def test_competition_content_generation_disables_provider_thinking(
    monkeypatch,
) -> None:
    task = _competition_task(persona="beginner_student")
    goal = _competition_goal()
    raw = plan_course_by_rules(
        {
            "raw_learning_goal": goal.raw_input,
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG",
                "target_depth": "introductory",
            },
            "profile_diagnosis_result": {},
            "learner_segment": "beginner",
        }
    )
    planning = mock_orchestrator._compact_competition_planning_output(  # noqa: SLF001
        raw,
        learner_segment="beginner",
    )
    seen: dict[str, object] = {}

    def attach_refs(refs, **_kwargs):
        return [
            {
                **item,
                "knowledge_insufficient": False,
                "used_chunk_ids": ["knowledge://competition-rag/foundations-001"],
                "knowledge_references": [
                    {
                        "chunk_id": "knowledge://competition-rag/foundations-001",
                        "chunk_version": "a" * 64,
                        "content_sha256": "b" * 64,
                        "verification_status": "verified",
                    }
                ],
            }
            for item in refs
        ]

    def generate_contents(**kwargs):
        seen.update(kwargs)
        return [
            {
                "chapter_id": item["chapter_id"],
                "chapter_title": item["chapter_title"],
                "source": "llm",
                "fallback_used": False,
                "summary": "provider content",
            }
            for item in kwargs["chapter_refs"]
        ]

    monkeypatch.setattr(
        mock_orchestrator,
        "_attach_knowledge_references_to_chapter_refs",
        attach_refs,
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_chapter_contents",
        generate_contents,
    )

    mock_orchestrator._prepare_course_generation(  # noqa: SLF001
        task=task,
        goal=goal,
        context={
            "planning": planning,
            "retrieval": {
                "knowledge_insufficient": False,
                "retrieved_chunks": [],
            },
        },
    )

    assert seen["disable_thinking"] is True
    assert seen["competition_mode"] is True


def test_competition_uses_one_course_level_assessment_and_server_citations(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    course = _competition_course()
    supporting_chunk = _assessment_supporting_chunk(
        suffix="c1",
        tags=["retrieval"],
    )
    contents = [
        {
            "chapter_id": "chapter-1",
            "chapter_title": "RAG 基础",
            "knowledge_insufficient": False,
            "knowledge_references": [supporting_chunk],
            "used_chunk_ids": [supporting_chunk["chunk_id"]],
        }
    ]
    receipt = _assessment_planning_receipt([supporting_chunk])
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda **_kwargs: course,
    )

    def one_assessment(**kwargs):
        seen["contents"] = kwargs["chapter_contents"]
        seen["disable_thinking"] = kwargs["disable_thinking"]
        seen["competition_mode"] = kwargs["competition_mode"]
        seen["allowed_knowledge_tags"] = kwargs["allowed_knowledge_tags"]
        return {
            "assessment": {
                "source": "llm",
                "fallback_used": False,
                "quiz_questions": [
                    {"question_id": "q1", "knowledge_tags": ["retrieval"]}
                ],
                "short_answer_questions": [],
                "practice_tasks": [],
                "tiered_practices": {},
            }
        }

    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_phase4_rag_assessment_resource",
        one_assessment,
    )

    output = mock_orchestrator._run_practice_test(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        {
            "planning": {"competition_evidence_coverage": receipt},
            "retrieval": {"retrieved_chunks": [supporting_chunk]},
            "course_generation": {"chapter_contents": contents},
        },
    )

    assert seen["contents"] == contents
    assert seen["disable_thinking"] is True
    assert seen["competition_mode"] is True
    assert seen["allowed_knowledge_tags"] == receipt["required_tags"]
    assert output["assessment"]["knowledge_insufficient"] is False
    assert output["assessment"]["used_chunk_ids"] == [
        supporting_chunk["chunk_id"]
    ]


def test_competition_assessment_resource_carries_server_allowed_tags(
    monkeypatch,
) -> None:
    seen: dict[str, object] = {}

    class CaptureAssessmentAgent:
        def __init__(self, **kwargs) -> None:
            seen["agent_kwargs"] = kwargs

        def generate(self, payload):
            seen["payload"] = payload
            return {"source": "llm", "fallback_used": False}

    monkeypatch.setattr(
        mock_orchestrator,
        "AssessmentAgent",
        CaptureAssessmentAgent,
    )
    output = mock_orchestrator._generate_phase4_rag_assessment_resource(  # noqa: SLF001
        course=_competition_course(),
        chapter_contents=[
            {
                "chapter_id": "chapter-1",
                "chapter_title": "RAG 基础",
                "knowledge_tags": ["retrieval"],
            }
        ],
        diagnosis={},
        disable_thinking=True,
        competition_mode=True,
        allowed_knowledge_tags=["retrieval", "effect_evaluation"],
    )

    assert output["assessment"]["source"] == "llm"
    assert seen["agent_kwargs"] == {
        "disable_thinking": True,
        "competition_mode": True,
    }
    assert seen["payload"]["evidence_generation"] == {
        "competition_allowed_knowledge_tags": [
            "retrieval",
            "effect_evaluation",
        ]
    }


def test_competition_assessment_binds_each_item_to_minimal_exact_tag_cover(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    course = _competition_course()
    retrieval = _assessment_supporting_chunk(
        suffix="c1",
        tags=["retrieval", "source_attribution_display"],
    )
    evaluation = _assessment_supporting_chunk(
        suffix="d2",
        tags=["effect_evaluation"],
    )
    unrelated = _assessment_supporting_chunk(
        suffix="e3",
        tags=["permission_boundaries"],
    )
    chunks = [retrieval, evaluation, unrelated]
    planning_receipt = _assessment_planning_receipt(chunks)
    contents = [
        {
            "chapter_id": "chapter-1",
            "knowledge_insufficient": False,
            "knowledge_references": chunks,
            "used_chunk_ids": [chunk["chunk_id"] for chunk in chunks],
            "competition_evidence_coverage": planning_receipt,
        }
    ]
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda **_kwargs: course,
    )

    def one_assessment(**_kwargs):
        assert _kwargs["allowed_knowledge_tags"] == planning_receipt["required_tags"]
        return {
            "assessment": {
                "source": "llm",
                "fallback_used": False,
                "quiz_questions": [
                    {
                        "question_id": "q1",
                        "knowledge_tags": [
                            "retrieval",
                            "source_attribution_display",
                        ],
                    },
                    {
                        "question_id": "q2",
                        "knowledge_tags": ["effect_evaluation"],
                    },
                ],
                "short_answer_questions": [],
                "practice_tasks": [
                    {
                        "task_id": "pt1",
                        "knowledge_tags": ["retrieval", "effect_evaluation"],
                    }
                ],
                "tiered_practices": {},
            }
        }

    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_phase4_rag_assessment_resource",
        one_assessment,
    )

    output = mock_orchestrator._run_practice_test(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        {
            "planning": {"competition_evidence_coverage": planning_receipt},
            "retrieval": {"retrieved_chunks": chunks},
            "course_generation": {"chapter_contents": contents},
        },
    )
    assessment = output["assessment"]

    assert assessment["quiz_questions"][0]["used_chunk_ids"] == [
        retrieval["chunk_id"]
    ]
    assert assessment["quiz_questions"][1]["used_chunk_ids"] == [
        evaluation["chunk_id"]
    ]
    assert assessment["practice_tasks"][0]["used_chunk_ids"] == [
        retrieval["chunk_id"],
        evaluation["chunk_id"],
    ]
    assert assessment["used_chunk_ids"] == [
        retrieval["chunk_id"],
        evaluation["chunk_id"],
    ]
    assert unrelated["chunk_id"] not in assessment["used_chunk_ids"]
    assert all("content" not in ref for ref in assessment["knowledge_references"])
    assert "permission_boundaries" not in str(assessment)
    receipt = assessment["competition_assessment_evidence"]
    assert receipt["contract_version"] == "competition.assessment-evidence-cover.v1"
    assert [item["item_id"] for item in receipt["item_bindings"]] == [
        "q1",
        "q2",
        "pt1",
    ]


def test_competition_assessment_fails_closed_when_an_item_has_no_support(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    course = _competition_course()
    retrieval = _assessment_supporting_chunk(suffix="c1", tags=["retrieval"])
    planning_receipt = _assessment_planning_receipt([retrieval])
    contents = [
        {
            "chapter_id": "chapter-1",
            "knowledge_insufficient": False,
            "knowledge_references": [retrieval],
            "used_chunk_ids": [retrieval["chunk_id"]],
            "competition_evidence_coverage": planning_receipt,
        }
    ]
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda **_kwargs: course,
    )
    def unsupported_assessment(**kwargs):
        assert kwargs["allowed_knowledge_tags"] == planning_receipt["required_tags"]
        return {
            "assessment": {
                "source": "llm",
                "fallback_used": False,
                "quiz_questions": [
                    {"question_id": "q1", "knowledge_tags": ["effect_evaluation"]}
                ],
                "short_answer_questions": [],
                "practice_tasks": [],
                "tiered_practices": {},
            }
        }

    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_phase4_rag_assessment_resource",
        unsupported_assessment,
    )

    with pytest.raises(
        ValueError,
        match="competition_assessment_canonical_tag_coverage_missing",
    ):
        mock_orchestrator._run_practice_test(  # noqa: SLF001
            None,  # type: ignore[arg-type]
            task,
            goal,
            {
                "planning": {"competition_evidence_coverage": planning_receipt},
                "retrieval": {"retrieved_chunks": [retrieval]},
                "course_generation": {"chapter_contents": contents},
            },
        )


def test_competition_assessment_rejects_supported_but_unplanned_tag(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    course = _competition_course()
    chunk = _assessment_supporting_chunk(
        suffix="c1",
        tags=["retrieval", "effect_evaluation"],
    )
    planning_receipt = _assessment_planning_receipt(
        [chunk],
        required_tags=["retrieval"],
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda **_kwargs: course,
    )
    def unplanned_assessment(**kwargs):
        assert kwargs["allowed_knowledge_tags"] == ["retrieval"]
        return {
            "assessment": {
                "source": "llm",
                "fallback_used": False,
                "quiz_questions": [
                    {"question_id": "q1", "knowledge_tags": ["effect_evaluation"]}
                ],
                "short_answer_questions": [],
                "practice_tasks": [],
                "tiered_practices": {},
            }
        }

    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_phase4_rag_assessment_resource",
        unplanned_assessment,
    )

    with pytest.raises(
        ValueError,
        match="competition_assessment_canonical_tag_coverage_missing",
    ):
        mock_orchestrator._run_practice_test(  # noqa: SLF001
            None,  # type: ignore[arg-type]
            task,
            goal,
            {
                "planning": {"competition_evidence_coverage": planning_receipt},
                "retrieval": {"retrieved_chunks": [chunk]},
                "course_generation": {"chapter_contents": [{}]},
            },
        )


def test_competition_preview_runs_one_llm_audit_not_preview_rules(
    monkeypatch,
) -> None:
    task = _competition_task()
    goal = _competition_goal()
    course = _competition_course()
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda **_kwargs: course,
    )
    seen: dict[str, object] = {}

    def audit_course(**kwargs):
        seen.update(kwargs)
        return {
            "audit_status": "pass",
            "risk_level": "low",
            "topic_alignment": 0.9,
            "difficulty_match": 0.9,
            "source": "llm",
            "fallback_used": False,
        }

    monkeypatch.setattr(mock_orchestrator, "_audit_course_quality", audit_course)

    def preview_rules_must_not_run(**_kwargs):
        raise AssertionError("competition path must not use preview rule review")

    monkeypatch.setattr(mock_orchestrator, "_run_preview_review", preview_rules_must_not_run)

    output = mock_orchestrator._run_review(  # noqa: SLF001
        None,  # type: ignore[arg-type]
        task,
        goal,
        {
            "planning": {},
            "course_generation": {},
            "practice_test": {},
        },
    )

    assert output["review_status"] == "passed"
    assert output["can_start_learning"] is True
    assert output["quality_correction"]["status"] == "not_attempted"
    assert seen["disable_thinking"] is True
    assert seen["competition_mode"] is True
