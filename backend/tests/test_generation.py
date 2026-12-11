from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import sqlite3

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents import mock_orchestrator
from app.agents import assessment_agent as assessment_agent_module
from app.agents import course_content_agent as course_content_agent_module
from app.agents import course_planning_agent as course_planning_agent_module
from app.agents import decision_agent as decision_agent_module
from app.agents import profile_diagnosis_agent as profile_diagnosis_agent_module
from app.agents import quality_audit_agent as quality_audit_agent_module
from app.agents.course_planning_contract import (
    minimal_valid_rag_structure,
    rag_node_envelope_issues,
    rag_structure_envelope_issues,
)
from app.api.v1 import generation as generation_api
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.llm.base import LLMClientError
from app.main import app
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.knowledge import ArtifactSourceLineage
from app.models.profile import LearnerProfile, QuestionnaireAnswer
from app.models.user import UserAccount
from app.schemas.evidence_sidecar import EvidenceSidecar, EvidenceSidecarPolicy
from app.schemas.personalized_rag import (
    RagAgentAuditRecord,
    RagAuditInputSummary,
    RagResourcePackage,
)
from app.services import generation_service, llm_service
from app.services.canonical_hash_service import canonical_sha256
from app.services.generation_evidence_trace import GenerationEvidenceTrace
from app.services.generation_source_service import generation_source_for_task
from app.services.grounding_transport_service import canonical_grounding_block_count
from app.services.personalized_rag_resource_service import build_rule_rag_package
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
    persist_personalized_rag_package,
)
from app.services.planning_diagnostic_observability import PlanningDiagnosticSession
from scripts import planning_only_live_acceptance as planning_live_runner


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
    future=True,
)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-generation-tests-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("LLM_PROVIDER", "")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db

    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def _login_user(client: TestClient, username: str = "generation-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _create_confirmed_goal(client: TestClient, token: str, raw_input: str | None = None) -> int:
    recognize_response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": raw_input or "I want to learn RAG app development and build a demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    goal_id = recognize_response.json()["data"]["learning_goal_id"]
    client.post(
        f"/api/v1/goals/{goal_id}/confirm",
        headers={"Authorization": f"Bearer {token}"},
    )
    return goal_id


def _default_generation_payload(
    goal_id: int,
    extra_options: dict[str, object] | None = None,
) -> dict[str, object]:
    generation_options: dict[str, object] = {
        "need_courseware": True,
        "need_practice_guide": True,
        "need_test_items": True,
        "need_learning_path": True,
        "need_review_report": True,
    }
    if extra_options:
        generation_options.update(extra_options)
    return {
        "learning_goal_id": goal_id,
        "generation_options": generation_options,
    }


def _submit_generation_questionnaire(
    client: TestClient,
    token: str,
    *,
    skill_tags: list[str],
    project_experience: str,
    learning_goal: str = "学习RAG应用开发并完成知识库问答Demo",
    target_level: str = "能完成一个可运行Demo",
) -> None:
    client.post(
        "/api/v1/profile/questionnaire",
        json={
            "questionnaire_version": "v1.0",
            "answers": {
                "education_level": "本科",
                "major": "计算机相关",
                "grade": "大三",
                "skill_tags": skill_tags,
                "project_experience": project_experience,
                "learning_goal": learning_goal,
                "target_level": target_level,
                "learning_preference": ["实操", "项目案例"],
                "weekly_time": "5-10小时",
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )


def _first_json_object(value: str) -> dict[str, object]:
    decoder = json.JSONDecoder()
    for index, character in enumerate(value):
        if character != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(value[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise AssertionError("provider prompt did not contain a JSON request")


def _offline_compact_planning_node(
    planning_node: dict[str, object],
) -> dict[str, object]:
    chapter_seed = planning_node["chapter_seed"]
    assert isinstance(chapter_seed, dict)
    node = deepcopy(chapter_seed)
    node["chapter_index"] = planning_node["chapter_index"]
    learner_segment = planning_node["learner_segment"]
    assert learner_segment in {"beginner", "backend_developer", "knowledge_operator"}
    catalog_chapter = next(
        chapter
        for chapter in build_rule_rag_package(str(learner_segment)).handout.chapters
        if chapter.title == node["chapter_title"]
    )
    node["chapter_goal"] = "；".join(catalog_chapter.learning_objectives)
    node["key_points"] = catalog_chapter.learning_objectives
    node["lecture_note_requirements"] = catalog_chapter.learning_objectives
    node["hands_on_requirements"] = [catalog_chapter.checkpoint]
    node["tiered_practice_requirements"] = [catalog_chapter.checkpoint]
    node["quiz_requirements"] = [catalog_chapter.checkpoint]
    node["expected_deliverable"] = catalog_chapter.checkpoint
    node["acceptance_criteria"] = [catalog_chapter.checkpoint]
    node["knowledge_tags"] = catalog_chapter.knowledge_tags
    assert len(str(node["chapter_title"])) <= 24
    for field_name, maximum in (
        ("chapter_goal", 48),
        ("difficulty", 12),
        ("expected_deliverable", 32),
    ):
        value = node.get(field_name)
        if isinstance(value, str):
            node[field_name] = value[:maximum]
    for field_name, maximum_items, item_maximum in (
        ("key_points", 4, 16),
        ("lecture_note_requirements", 2, 20),
        ("hands_on_requirements", 2, 20),
        ("tiered_practice_requirements", 3, 24),
        ("quiz_requirements", 2, 20),
        ("acceptance_criteria", 2, 20),
    ):
        values = node.get(field_name)
        assert isinstance(values, list) and values
        node[field_name] = [str(item)[:item_maximum] for item in values[:maximum_items]]
    knowledge_tags = node.get("knowledge_tags")
    assert isinstance(knowledge_tags, list) and knowledge_tags
    node["knowledge_tags"] = knowledge_tags[:4]
    node["slide_requirements"] = []
    assert rag_node_envelope_issues(node) == ()
    return node


def _install_offline_structured_provider(
    monkeypatch: pytest.MonkeyPatch,
    *,
    partial_assessment: bool,
    mixed_planning_fallback: bool = False,
    structure_initial_invalid: bool = False,
    structure_initial_empty_truncated: bool = False,
    structure_repair_invalid: bool = False,
    structure_repair_live_matrix_invalid: bool = False,
    structure_repair_synthetic_b974_wrong_envelope: bool = False,
    structure_repair_synthetic_v4_thinking_wrong_envelope: bool = False,
    captured_structure_payloads: list[dict[str, object]] | None = None,
) -> list[str]:
    calls: list[str] = []
    planning_primary_count = 0
    last_planning_kind = ""
    last_planning_request_payload: dict[str, object] | None = None
    encode_json = json.dumps

    def offline_quality_audit_response() -> dict[str, object]:
        """Return a complete provider-shaped audit without rehydrating private input.

        The production prompt intentionally contains only ``input_summary`` and a
        compact rule reference.  This test double must exercise the public
        structured-output contract rather than reaching for the removed full
        request payload.
        """

        return {
            "audit_status": "pass",
            "risk_level": "low",
            "issues": [],
            "revision_suggestions": [],
            "missing_key_points": [],
            "difficulty_match": 0.9,
            "topic_alignment": 0.9,
            "should_regenerate": False,
            "confidence": 0.9,
        }

    def offline_decision_response() -> dict[str, object]:
        """Return actual, complete no-dispute materials for the offline provider."""

        return {
            "scores": [
                {
                    "agent_key": "review",
                    "agent_name": "质量审核 Agent",
                    "dimensions": {"quality": 0.9},
                    "overall_score": 0.9,
                    "rationale": "质量审核的离线结构化结果通过。",
                }
            ],
            "disputes": [],
            "votes": [
                {
                    "agent_key": "review",
                    "agent_name": "质量审核 Agent",
                    "vote": "approve",
                    "vote_label": "允许学习",
                    "reason": "质量审核通过且没有需仲裁争议。",
                    "confidence": 0.9,
                }
            ],
            "arbitration": {
                "final_action": "start_learning",
                "action_label": "开始学习",
                "reason": "实际质量审核材料满足开始学习条件。",
                "rule_basis": ["quality_audit:pass"],
                "evidence": ["quality_audit:offline_structured"],
                "quality_status": "passed",
                "can_start_learning": True,
            },
            "collaboration_summary": "未发现需仲裁争议，基于实际审核材料形成协作结论。",
        }

    def strict_planning_structure(
        payload: dict[str, object],
    ) -> dict[str, object]:
        learner_segment = payload.get("learner_segment")
        assert learner_segment in {
            "beginner",
            "backend_developer",
            "knowledge_operator",
        }
        segment = str(learner_segment)
        output = minimal_valid_rag_structure(segment)
        catalog = build_rule_rag_package(segment).handout.chapters
        catalog_index = 0
        for module_index, module in enumerate(output["modules"], start=1):
            module["module_title"] = f"M{module_index}"
            module["module_goal"] = "x"
            for chapter_index, chapter in enumerate(module["chapters"], start=1):
                catalog_chapter = catalog[catalog_index]
                catalog_index += 1
                chapter["chapter_title"] = catalog_chapter.title
                chapter["chapter_goal"] = "goal plan"
                chapter["expected_deliverable"] = "work"
                for field_name in (
                    "key_points",
                    "lecture_note_requirements",
                    "hands_on_requirements",
                    "tiered_practice_requirements",
                    "quiz_requirements",
                ):
                    chapter[field_name] = ["x"]
                chapter["acceptance_criteria"] = ["complete"]
                chapter["slide_requirements"] = []
                chapter["knowledge_tags"] = catalog_chapter.knowledge_tags
        assert rag_structure_envelope_issues(output) == ()
        return output

    class OfflineStructuredProvider:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json: dict[str, object], headers):
            nonlocal last_planning_kind, last_planning_request_payload
            nonlocal planning_primary_count
            messages = json["messages"]
            assert isinstance(messages, list)
            system_prompt = str(messages[0]["content"])
            user_prompt = str(messages[-1]["content"])
            request_payload = _first_json_object(user_prompt)
            finish_reason = "stop"

            if "user_basic_info" in request_payload:
                calls.append("profile_diagnosis")
                provider_output = profile_diagnosis_agent_module.diagnose_profile_by_rules(
                    request_payload
                )
            elif "output_type" in request_payload:
                if captured_structure_payloads is not None:
                    captured_structure_payloads.append(deepcopy(json))
                calls.append("planning")
                is_repair = llm_service._LLM_CALL_KIND.get() == "model_repair"
                if not is_repair:
                    planning_primary_count += 1
                    last_planning_kind = "structure"
                    last_planning_request_payload = request_payload
                if structure_initial_empty_truncated and not is_repair:
                    provider_output = ""
                    finish_reason = "length"
                elif structure_initial_invalid and not is_repair:
                    provider_output = {"modules": []}
                elif mixed_planning_fallback and planning_primary_count == 2:
                    provider_output = '{"modules":'
                    finish_reason = "length"
                else:
                    provider_output = strict_planning_structure(request_payload)
            elif "planning_node" in request_payload:
                calls.append("planning")
                assert llm_service._LLM_CALL_KIND.get() != "model_repair"
                planning_primary_count += 1
                last_planning_kind = "node"
                last_planning_request_payload = request_payload
                planning_node = request_payload["planning_node"]
                assert isinstance(planning_node, dict)
                provider_node = _offline_compact_planning_node(planning_node)
                if mixed_planning_fallback and planning_primary_count == 2:
                    provider_output = '{"chapter_id":'
                    finish_reason = "length"
                else:
                    provider_output = provider_node
            elif "repair" in request_payload:
                if (
                    captured_structure_payloads is not None
                    and last_planning_kind == "structure"
                ):
                    captured_structure_payloads.append(deepcopy(json))
                calls.append("planning")
                assert llm_service._LLM_CALL_KIND.get() == "model_repair"
                assert last_planning_request_payload is not None
                if mixed_planning_fallback and planning_primary_count == 2:
                    provider_output = (
                        '{"chapter_id":'
                        if last_planning_kind == "node"
                        else '{"modules":'
                    )
                    finish_reason = "length"
                elif last_planning_kind == "node":
                    planning_node = last_planning_request_payload["planning_node"]
                    assert isinstance(planning_node, dict)
                    provider_output = _offline_compact_planning_node(planning_node)
                elif structure_repair_invalid:
                    provider_output = {"modules": []}
                elif structure_repair_live_matrix_invalid:
                    provider_output = strict_planning_structure(
                        last_planning_request_payload
                    )
                    learner_segment = provider_output["learner_segment"]
                    wrong_segment = (
                        "beginner"
                        if learner_segment != "beginner"
                        else "backend_developer"
                    )
                    provider_output["learner_segment"] = wrong_segment
                    modules = provider_output["modules"]
                    assert isinstance(modules, list)
                    for module in modules:
                        assert isinstance(module, dict)
                        chapters = module["chapters"]
                        assert isinstance(chapters, list)
                        for chapter in chapters:
                            assert isinstance(chapter, dict)
                            chapter["learner_segment"] = wrong_segment
                    modules[0]["chapters"][0]["lecture_note_requirements"] = [
                        "x" * 13
                    ]
                    modules[2]["chapters"][0]["key_points"] = ["x" * 13]
                elif structure_repair_synthetic_b974_wrong_envelope:
                    provider_output = (
                        "SYNTHETIC_B974_RAW_PRIVATE_MARKER before-json\n"
                        '{"contract":"synthetic","identity":"synthetic",'
                        '"limits":"synthetic","rules":"synthetic",'
                        '"example":"synthetic"}'
                        "\nSYNTHETIC_B974_RAW_PRIVATE_MARKER after-json"
                    )
                    finish_reason = "length"
                elif structure_repair_synthetic_v4_thinking_wrong_envelope:
                    synthetic_wrong_envelope = {
                        "course_title": "synthetic",
                        "course_goal": "synthetic",
                        **{
                            f"synthetic_field_{field_index:02d}": "synthetic"
                            for field_index in range(1, 15)
                        },
                    }
                    provider_output = (
                        "SYNTHETIC_V4_THINKING_PRIVATE_MARKER before-json\n"
                        f"{encode_json(synthetic_wrong_envelope)}\n"
                        "SYNTHETIC_V4_THINKING_PRIVATE_MARKER after-json"
                    )
                    finish_reason = "length"
                else:
                    provider_output = strict_planning_structure(
                        last_planning_request_payload
                    )
            elif "acceptance_criteria" in request_payload:
                calls.append("content_generation")
                provider_output = (
                    course_content_agent_module.generate_course_content_by_rules(
                        request_payload
                    )
                )
            elif "quiz_question_count" in request_payload:
                calls.append("assessment")
                if partial_assessment:
                    provider_output = '{"quiz_questions":'
                    finish_reason = "length"
                else:
                    provider_output = assessment_agent_module.generate_assessment_by_rules(
                        request_payload
                    )
            elif "rule_audit_reference" in request_payload:
                calls.append("review")
                provider_output = offline_quality_audit_response()
            elif "rule_reference" in request_payload:
                calls.append("decision")
                provider_output = offline_decision_response()
            else:
                raise AssertionError(
                    "unexpected provider prompt: "
                    f"system={system_prompt[:160]!r}, keys={sorted(request_payload)}"
                )

            content = (
                provider_output
                if isinstance(provider_output, str)
                else encode_json(provider_output, ensure_ascii=False)
            )
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {
                            "message": {"content": content},
                            "finish_reason": finish_reason,
                        }
                    ]
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", OfflineStructuredProvider)
    return calls


def test_formal_rag_mixed_planning_node_fallback_keeps_structure_sealable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client, username="phase4-mixed-planning-fallback")
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI", "API"],
        project_experience="backend API delivery experience",
        target_level="deploy a RAG service",
    )
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-contract-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    provider_calls = _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=False,
        mixed_planning_fallback=True,
    )

    task_id = _create_and_run_formal_test_double_task(goal_id)

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "completed", task.error_message
        planning_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "planning",
            )
        )
        assert planning_log is not None
        planning_meta = planning_log.output_data["_agent_meta"]
        assert planning_meta["fallback_used"] is True
        assert planning_meta["attempt_count"] == 10
        assert planning_meta["retry_count"] == 0
        assert planning_meta["repair_count"] == 1
        assert planning_meta["partial_output"] is True
        assert planning_meta["partial_recovered"] is False
        sidecar_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "evidence_sidecar",
            )
        )
        assert sidecar_log is not None
        sidecar = EvidenceSidecar.model_validate(
            sidecar_log.output_data["evidence_sidecar"]
        )

    node_receipts = [
        receipt
        for receipt in sidecar.receipt_summaries
        if receipt.generation_unit_id == "phase4.planning.node.01.v1"
    ]
    assert [receipt.invocation_kind for receipt in node_receipts] == [
        "initial",
        "repair",
        "fallback",
    ]
    assert (
        node_receipts[0].grounding_context_sha256
        == node_receipts[1].grounding_context_sha256
    )
    assert (
        node_receipts[0].request_grounding_sha256
        == node_receipts[1].request_grounding_sha256
    )
    assert node_receipts[0].consumed_chunk_refs == node_receipts[1].consumed_chunk_refs
    assert node_receipts[0].final_request_sha256 != node_receipts[1].final_request_sha256
    assert (
        node_receipts[1].previous_receipt_sha256
        == node_receipts[0].raw_receipt_sha256
    )
    assert (
        node_receipts[2].previous_receipt_sha256
        == node_receipts[1].raw_receipt_sha256
    )

    assert Counter(provider_calls)["planning"] == 10


@pytest.mark.parametrize("initial_failure", ["schema_invalid", "empty_truncated"])
def test_formal_rag_structure_repair_receipt_preserves_grounding_identity(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    initial_failure: str,
):
    token = _login_user(
        client,
        username=f"phase4-structure-repair-receipt-{initial_failure}",
    )
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI", "API"],
        project_experience="backend API delivery experience",
        target_level="deploy a RAG service",
    )
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "deepseek-v4-flash")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    captured_structure_payloads: list[dict[str, object]] = []
    _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=False,
        structure_initial_invalid=initial_failure == "schema_invalid",
        structure_initial_empty_truncated=initial_failure == "empty_truncated",
        captured_structure_payloads=captured_structure_payloads,
    )

    task_id = _create_and_run_formal_test_double_task(goal_id)

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "completed", task.error_message
        sidecar_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "evidence_sidecar",
            )
        )
        assert sidecar_log is not None
        sidecar = EvidenceSidecar.model_validate(
            sidecar_log.output_data["evidence_sidecar"]
        )

    receipts = [
        receipt
        for receipt in sidecar.receipt_summaries
        if receipt.generation_unit_id == "phase4.planning.structure.v1"
    ]
    assert [receipt.invocation_kind for receipt in receipts] == ["initial", "repair"]
    assert receipts[0].grounding_context_sha256 == receipts[1].grounding_context_sha256
    assert receipts[0].request_grounding_sha256 == receipts[1].request_grounding_sha256
    assert receipts[0].consumed_chunk_refs == receipts[1].consumed_chunk_refs
    assert receipts[0].final_request_sha256 != receipts[1].final_request_sha256
    assert receipts[1].previous_receipt_sha256 == receipts[0].raw_receipt_sha256
    assert len(captured_structure_payloads) == 2
    for payload, receipt in zip(captured_structure_payloads, receipts, strict=True):
        assert payload["thinking"] == {"type": "disabled"}
        assert list(payload).count("thinking") == 1
        assert canonical_grounding_block_count(payload) == 1
        assert receipt.final_request_sha256 == canonical_sha256(payload)


@pytest.mark.parametrize("terminal_status", ["cancelled", "failed"])
def test_planning_terminal_log_keeps_transient_fallback_without_artifacts(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    terminal_status: str,
):
    token = _login_user(
        client,
        username=f"planning-fallback-{terminal_status}",
    )
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI", "API"],
        project_experience="backend API delivery experience",
        target_level="deploy a RAG service",
    )
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv(
        "OPENAI_COMPATIBLE_BASE_URL",
        "http://offline-provider.local/v1",
    )
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-contract-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    provider_calls = _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=False,
        mixed_planning_fallback=True,
    )
    captured_budgets = []
    original_budget_context = mock_orchestrator._generation_budget_context

    @contextmanager
    def capture_budget(*args, **kwargs):
        with original_budget_context(*args, **kwargs) as budget:
            captured_budgets.append(budget)
            yield budget

    monkeypatch.setattr(
        mock_orchestrator,
        "_generation_budget_context",
        capture_budget,
    )
    original_execute_unit = mock_orchestrator._execute_grounded_generation_unit
    fallback_seen = False

    def terminate_after_fallback(*args, **kwargs):
        nonlocal fallback_seen
        result = original_execute_unit(*args, **kwargs)
        if result.response.get("fallback_used") is not True:
            return result
        fallback_seen = True
        task = kwargs["task"]
        if terminal_status == "cancelled":
            task.status = "cancelled"
            task.error_message = "cancelled_by_user"
            raise mock_orchestrator.GenerationCancelled("generation_cancelled")
        raise RuntimeError("synthetic_planning_terminal_failure")

    monkeypatch.setattr(
        mock_orchestrator,
        "_execute_grounded_generation_unit",
        terminate_after_fallback,
    )

    task_id = _create_and_run_formal_test_double_task(goal_id)

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == terminal_status
        assert task.result_course_id is None
        planning_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "planning",
            )
        )
        assert planning_log is not None
        assert planning_log.status == terminal_status
        meta = planning_log.output_data["_agent_meta"]
        assert meta["source"] == "rule_fallback"
        assert meta["fallback_used"] is True
        assert meta["fallback_reason"] == "formal_rag_stage_fallback"
        assert meta["attempt_count"] == 3
        assert meta["retry_count"] == 0
        assert meta["repair_count"] == 1
        assert meta["partial_output"] is True
        assert meta["partial_recovered"] is False
        assert meta["output_complete"] is False
        assert meta["contributes_to_result"] is False
        audit = RagAgentAuditRecord.model_validate(
            {
                key: value
                for key, value in planning_log.output_data.items()
                if key != "_agent_meta"
            }
        )
        assert audit.resource_source == "rule_fallback"
        assert audit.audit_events == ["fallback", "rejected"]
        source_summary = generation_source_for_task(db, task)
        planning_source = source_summary["source_breakdown"]["planning"]
        assert source_summary["fallback_used"] is True
        assert "planning" in source_summary["fallback_stages"]
        assert source_summary["content_source"] != "real_llm"
        assert source_summary["output_complete"] is False
        assert source_summary["attempt_count"] == 4
        assert source_summary["retry_count"] == 0
        assert source_summary["repair_count"] == 1
        assert planning_source["fallback_used"] is True
        assert planning_source["attempt_count"] == 3
        assert planning_source["retry_count"] == 0
        assert planning_source["repair_count"] == 1
        assert planning_source["output_complete"] is False
        assert planning_source["contributes_to_result"] is False
        for model in (
            Course,
            CourseSlide,
            PracticeGuide,
            CourseTestItem,
            LearningPath,
            UserCourse,
            ReviewReport,
        ):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        assert db.scalar(
            select(func.count())
            .select_from(AgentLog)
            .where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "evidence_sidecar",
            )
        ) == 0
        assert "_evidence_meta" not in task.generation_options
        assert "_evidence_sidecar_policy" not in task.generation_options
        assert "_evidence_sidecar_meta" not in task.generation_options

    assert fallback_seen is True
    assert len(captured_budgets) == 1
    budget = captured_budgets[0]
    budget.assert_dispatch_ledger_balanced()
    ledger = budget.dispatch_ledger_snapshot()
    assert budget.provider_request_count == 4
    assert budget.model_repair_count == 1
    assert ledger.provider_request_count == 4
    assert ledger.evidence_dispatch_count == 3
    assert ledger.non_evidence_dispatch_count == 1
    assert ledger.unclassified_dispatch_count == 0
    assert ledger.primary_logical_call_count == 3
    assert ledger.repair_logical_call_count == 1
    assert ledger.retry_count == 0
    assert Counter(provider_calls) == Counter(
        {"profile_diagnosis": 1, "planning": 3}
    )


def test_planning_diagnostic_mode_is_task_scoped_capped_and_privacy_safe(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    caplog,
):
    token = _login_user(client, username="planning-diagnostic-privacy")
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI"],
        project_experience="backend delivery",
    )
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-diagnostic-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "API_KEY_PRIVATE_MARKER")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED", "true")
    monkeypatch.setattr(
        course_planning_agent_module,
        "PHASE4_RAG_PLANNING_PROMPT",
        "PROMPT_PRIVATE_MARKER",
    )
    get_settings.cache_clear()
    transport_calls = 0

    class OfflineDiagnosticProvider:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json: dict[str, object], headers):
            nonlocal transport_calls
            transport_calls += 1
            messages = json["messages"]
            assert isinstance(messages, list)
            user_prompt = str(messages[-1]["content"])
            request_payload = _first_json_object(user_prompt)
            if "user_basic_info" in request_payload:
                content = json_module.dumps(
                    profile_diagnosis_agent_module.diagnose_profile_by_rules(
                        request_payload
                    ),
                    ensure_ascii=False,
                )
            else:
                content = json_module.dumps(
                    {
                        "modules": [],
                        "RESPONSE_PRIVATE_MARKER": "raw response body",
                    },
                    ensure_ascii=False,
                )
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {"message": {"content": content}, "finish_reason": "stop"}
                    ],
                    "usage": {
                        "prompt_tokens": 11,
                        "completion_tokens": 13,
                        "total_tokens": 24,
                        "PROVIDER_METADATA_MARKER": "private",
                    },
                },
            )

    json_module = json
    monkeypatch.setattr(llm_service.httpx, "AsyncClient", OfflineDiagnosticProvider)
    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        created = generation_service.create_generation_task(
            db,
            user_id=goal.user_id,
            learning_goal_id=goal_id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        task_id = created["task_id"]

    settings = get_settings()
    session = PlanningDiagnosticSession.create(
        feature_allowed=settings.planning_diagnostic_observability_allowed,
        diagnostic_session_id="planning-diag-privacy-001",
        task_id=task_id,
        output_directory=tmp_path,
        planning_structure_only=True,
    )
    with caplog.at_level("DEBUG"):
        with TestingSessionLocal() as db:
            task, fixture_path = mock_orchestrator.run_planning_diagnostic_task(
                db,
                task_id=task_id,
                diagnostic_session=session,
            )
            assert task.status == "failed"
            assert task.error_message == (
                "planning_diagnostic_structure_fallback_observed"
            )
            assert db.scalar(
                select(func.count())
                .select_from(Course)
                .where(Course.generation_task_id == task_id)
            ) == 0
            logs = db.scalars(
                select(AgentLog).where(AgentLog.task_id == task_id)
            ).all()
            assert not any(log.agent_key == "evidence_sidecar" for log in logs)

    assert transport_calls == 3
    fixture_text = fixture_path.read_text(encoding="utf-8")
    fixture = json.loads(fixture_text)
    assert fixture["status"] == "failed"
    assert fixture["physical_dispatch_count"] == 3
    assert fixture["budget_provider_request_count"] == 3
    assert fixture["agent_log_attempt_count"] == 3
    assert fixture["transport_dispatch_count"] == 3
    assert fixture["course_artifact_count"] == 0
    assert fixture["sidecar_artifact_count"] == 0
    database_snapshot = tmp_path / "planning-only-runtime.sqlite3"
    source_connection = engine.raw_connection()
    try:
        with sqlite3.connect(database_snapshot) as target_connection:
            source_connection.driver_connection.backup(target_connection)
    finally:
        source_connection.close()
    audited = planning_live_runner.audit_database(database_snapshot, task_id=task_id)
    assert set(audited["stage_records"]) == {"diagnosis", "planning"}
    assert set(audited["local_stage_records"]) == {
        "target_recognition",
        "retrieval",
    }
    assert audited["agent_totals"] == {
        "attempt_count": 3,
        "retry_count": 0,
        "repair_count": 1,
    }
    assert fixture["reconciliation_status"] == "balanced"

    response = client.get(
        f"/api/v1/generation/tasks/{task_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    persisted_logs = json.dumps(
        [
            {
                "input": log.input_data,
                "output": log.output_data,
                "error": log.error_message,
            }
            for log in logs
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    combined = fixture_text + caplog.text + persisted_logs + response.text
    if any(
        marker in combined
        for marker in (
            "PROMPT_PRIVATE_MARKER",
            "API_KEY_PRIVATE_MARKER",
            "RESPONSE_PRIVATE_MARKER",
            "PROVIDER_METADATA_MARKER",
        )
    ):
        pytest.fail("planning_diagnostic_privacy_scan_failed", pytrace=False)


def test_planning_diagnostic_stops_when_initial_planning_does_not_reproduce_failure(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    token = _login_user(client, username="planning-diagnostic-not-reproduced")
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI"],
        project_experience="backend delivery",
    )
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-diagnostic-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED", "true")
    get_settings.cache_clear()
    provider_calls = _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=False,
    )

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        created = generation_service.create_generation_task(
            db,
            user_id=goal.user_id,
            learning_goal_id=goal_id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        task_id = created["task_id"]

    session = PlanningDiagnosticSession.create(
        feature_allowed=get_settings().planning_diagnostic_observability_allowed,
        diagnostic_session_id="planning-diag-not-reproduced-001",
        task_id=task_id,
        output_directory=tmp_path,
        planning_structure_only=True,
    )
    with TestingSessionLocal() as db:
        task, fixture_path = mock_orchestrator.run_planning_diagnostic_task(
            db,
            task_id=task_id,
            diagnostic_session=session,
        )
        assert task.status == "failed"
        assert task.error_message == "planning_diagnostic_failure_not_reproduced"
        assert db.scalar(
            select(func.count())
            .select_from(Course)
            .where(Course.generation_task_id == task_id)
        ) == 0

    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert provider_calls == ["profile_diagnosis", "planning"]
    assert fixture["status"] == "not_reproduced"
    assert fixture["physical_dispatch_count"] == 2
    assert fixture["reconciliation_status"] == "balanced"
    assert [call["generation_unit_id"] for call in fixture["calls"]] == [
        "profile_diagnosis",
        "phase4.planning.structure.v1",
    ]


def test_planning_diagnostic_acceptance_profile_reaches_diagnosis_transport(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    _login_user(client, username="planning-diagnostic-null-derived-profile")
    answers = {
        "education_level": "bachelor",
        "major": "computer science",
        "grade": "professional",
        "skill_tags": ["Python", "FastAPI", "backend"],
        "project_experience": "backend delivery",
        "learning_goal": "build a deployable RAG service",
        "target_level": "production backend delivery",
        "learning_preference": ["hands_on", "project"],
        "weekly_time": "5-10 hours",
    }
    with TestingSessionLocal() as db:
        user = db.scalar(
            select(UserAccount).where(
                UserAccount.username == "planning-diagnostic-null-derived-profile"
            )
        )
        assert user is not None
        db.add_all(
            [
                QuestionnaireAnswer(
                    user_id=user.id,
                    questionnaire_version="v1.0",
                    answers=answers,
                ),
                LearnerProfile(
                    user_id=user.id,
                    education_level="bachelor",
                    major="computer science",
                    grade="professional",
                    skill_tags=["Python", "FastAPI", "backend"],
                    project_experience="backend delivery",
                    learning_goal="build a deployable RAG service",
                    target_level="production backend delivery",
                    learning_preference={"modes": ["hands_on", "project"]},
                    weekly_time="5-10 hours",
                    current_level=None,
                    ability_scores=None,
                    recommended_difficulty=None,
                    profile_source="questionnaire",
                ),
            ]
        )
        goal = LearningGoal(
            user_id=user.id,
            raw_input="Build a deployable RAG service with Python and FastAPI.",
            domain="artificial intelligence",
            topic="RAG application development",
            target_depth="project delivery",
            intent_type="course_generation",
            confirmed=True,
        )
        db.add(goal)
        db.commit()
        db.refresh(goal)
        created = generation_service.create_generation_task(
            db,
            user_id=user.id,
            learning_goal_id=goal.id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        task_id = created["task_id"]

    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-diagnostic-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED", "true")
    get_settings.cache_clear()
    provider_calls = _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=False,
    )
    session = PlanningDiagnosticSession.create(
        feature_allowed=get_settings().planning_diagnostic_observability_allowed,
        diagnostic_session_id="planning-diag-null-derived-profile-001",
        task_id=task_id,
        output_directory=tmp_path,
        planning_structure_only=True,
    )

    with TestingSessionLocal() as db:
        task, fixture_path = mock_orchestrator.run_planning_diagnostic_task(
            db,
            task_id=task_id,
            diagnostic_session=session,
        )
        assert task.status == "failed"
        assert task.error_message == "planning_diagnostic_failure_not_reproduced"

    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert provider_calls == ["profile_diagnosis", "planning"]
    assert fixture["physical_dispatch_count"] == 2
    assert fixture["transport_dispatch_count"] == 2
    assert fixture["calls"][0]["generation_unit_id"] == "profile_diagnosis"
    assert fixture["calls"][0]["invocation_kind"] == "initial"
    assert fixture["reconciliation_status"] == "balanced"


@pytest.mark.parametrize(
    (
        "repair_valid",
        "initial_empty_truncated",
        "repair_live_matrix_invalid",
        "synthetic_b974_wrong_envelope",
        "synthetic_v4_thinking_wrong_envelope",
        "expected_error",
        "expected_fixture_status",
        "expected_structure_changed",
    ),
    [
        (
            True,
            False,
            False,
            False,
            False,
            "planning_diagnostic_structure_repair_accepted",
            "not_reproduced",
            True,
        ),
        (
            False,
            False,
            False,
            False,
            False,
            "planning_diagnostic_structure_fallback_observed",
            "failed",
            False,
        ),
        (
            False,
            True,
            True,
            False,
            False,
            "planning_diagnostic_structure_fallback_observed",
            "failed",
            None,
        ),
        (
            False,
            True,
            False,
            True,
            False,
            "planning_diagnostic_structure_fallback_observed",
            "failed",
            None,
        ),
        (
            False,
            True,
            False,
            False,
            True,
            "planning_diagnostic_structure_fallback_observed",
            "failed",
            None,
        ),
    ],
)
def test_planning_structure_only_stops_after_repair_or_fallback(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
    repair_valid: bool,
    initial_empty_truncated: bool,
    repair_live_matrix_invalid: bool,
    synthetic_b974_wrong_envelope: bool,
    synthetic_v4_thinking_wrong_envelope: bool,
    expected_error: str,
    expected_fixture_status: str,
    expected_structure_changed: bool | None,
):
    synthetic_private_marker = (
        "SYNTHETIC_B974_RAW_PRIVATE_MARKER"
        if synthetic_b974_wrong_envelope
        else (
            "SYNTHETIC_V4_THINKING_PRIVATE_MARKER"
            if synthetic_v4_thinking_wrong_envelope
            else None
        )
    )
    token = _login_user(
        client,
        username=(
            f"planning-structure-only-{repair_valid}-"
            f"{initial_empty_truncated}-{repair_live_matrix_invalid}-"
            f"{synthetic_b974_wrong_envelope}-"
            f"{synthetic_v4_thinking_wrong_envelope}"
        ),
    )
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI"],
        project_experience="backend delivery",
    )
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-diagnostic-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "1")
    monkeypatch.setenv("PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED", "true")
    get_settings.cache_clear()
    provider_calls = _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=False,
        structure_initial_invalid=not initial_empty_truncated,
        structure_initial_empty_truncated=initial_empty_truncated,
        structure_repair_invalid=(
            not repair_valid
            and not repair_live_matrix_invalid
            and not synthetic_b974_wrong_envelope
            and not synthetic_v4_thinking_wrong_envelope
        ),
        structure_repair_live_matrix_invalid=repair_live_matrix_invalid,
        structure_repair_synthetic_b974_wrong_envelope=(
            synthetic_b974_wrong_envelope
        ),
        structure_repair_synthetic_v4_thinking_wrong_envelope=(
            synthetic_v4_thinking_wrong_envelope
        ),
    )

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        created = generation_service.create_generation_task(
            db,
            user_id=goal.user_id,
            learning_goal_id=goal_id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        task_id = created["task_id"]

    session = PlanningDiagnosticSession.create(
        feature_allowed=get_settings().planning_diagnostic_observability_allowed,
        diagnostic_session_id=f"planning-structure-only-{repair_valid}",
        task_id=task_id,
        output_directory=tmp_path,
        planning_structure_only=True,
    )
    with TestingSessionLocal() as db:
        task, fixture_path = mock_orchestrator.run_planning_diagnostic_task(
            db,
            task_id=task_id,
            diagnostic_session=session,
        )
        assert task.status == "failed"
        assert task.error_message == expected_error
        assert task.result_course_id is None
        assert db.scalar(
            select(func.count())
            .select_from(Course)
            .where(Course.generation_task_id == task_id)
        ) == 0
        for artifact_model in (
            CourseSlide,
            PracticeGuide,
            CourseTestItem,
            LearningPath,
            UserCourse,
            ReviewReport,
        ):
            assert db.scalar(select(func.count()).select_from(artifact_model)) == 0
        planning_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "planning",
            )
        )
        assert planning_log is not None
        planning_meta = planning_log.output_data["_agent_meta"]
        assert planning_meta["attempt_count"] == 2
        assert planning_meta["retry_count"] == 0
        assert planning_meta["repair_count"] == 1
        assert planning_meta["fallback_used"] is (not repair_valid)
        assert not any(
            log.agent_key == "evidence_sidecar"
            for log in db.scalars(
                select(AgentLog).where(AgentLog.task_id == task_id)
            ).all()
        )
        if synthetic_private_marker is not None:
            persisted_task_and_logs = json.dumps(
                {
                    "task": {
                        "status": task.status,
                        "error_message": task.error_message,
                        "generation_options": task.generation_options,
                    },
                    "logs": [
                        {
                            "input_data": log.input_data,
                            "output_data": log.output_data,
                            "summary": log.summary,
                            "error_message": log.error_message,
                        }
                        for log in db.scalars(
                            select(AgentLog).where(AgentLog.task_id == task_id)
                        ).all()
                    ],
                },
                ensure_ascii=False,
            )
            assert synthetic_private_marker not in persisted_task_and_logs

    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert provider_calls == ["profile_diagnosis", "planning", "planning"]
    assert fixture["status"] == expected_fixture_status
    assert fixture["physical_dispatch_count"] == 3
    assert fixture["budget_provider_request_count"] == 3
    assert fixture["agent_log_attempt_count"] == 3
    assert fixture["transport_dispatch_count"] == 3
    assert fixture["reconciliation_status"] == "balanced"
    assert [call["generation_unit_id"] for call in fixture["calls"]] == [
        "profile_diagnosis",
        "phase4.planning.structure.v1",
        "phase4.planning.structure.v1",
    ]
    assert [call["invocation_kind"] for call in fixture["calls"]] == [
        "initial",
        "initial",
        "repair",
    ]
    assert (
        fixture["calls"][2]["structure_changed_from_previous"]
        is expected_structure_changed
    )
    if repair_live_matrix_invalid:
        repair_call = fixture["calls"][2]
        assert repair_call["finish_reason"] == "stop"
        assert repair_call["json_status"] == "valid_json"
        assert repair_call["schema_status"] == "invalid"
        assert repair_call["validation_error_count"] == 11
        errors = {
            (tuple(item["field_path"]), item["error_type"])
            for item in repair_call["validation_errors"]
        }
        assert sum(error_type == "value_mismatch" for _, error_type in errors) == 9
        assert sum(
            error_type == "item_string_too_long" for _, error_type in errors
        ) == 2
    if synthetic_b974_wrong_envelope:
        initial_call = fixture["calls"][1]
        repair_call = fixture["calls"][2]
        assert initial_call["finish_reason"] == "length"
        assert initial_call["response_length_bytes"] == 0
        assert initial_call["raw_response_sha256"] == hashlib.sha256(b"").hexdigest()
        assert initial_call["extracted_sha256"] is None
        assert initial_call["normalized_sha256"] is None
        assert initial_call["structure_sha256"] is None
        assert initial_call["json_status"] == "not_observed"
        assert initial_call["schema_status"] == "not_observed"
        assert initial_call["validation_error_count"] == 0
        assert repair_call["finish_reason"] == "length"
        assert repair_call["response_length_bytes"] > 0
        assert repair_call["fence_detected"] is False
        assert repair_call["prose_detected"] is True
        assert repair_call["suspected_truncation"] is True
        assert repair_call["json_status"] == "valid_json"
        assert repair_call["schema_status"] == "invalid"
        assert repair_call["validation_error_count"] == 19
        assert len(repair_call["raw_response_sha256"]) == 64
        assert len(repair_call["extracted_sha256"]) == 64
        assert len(repair_call["normalized_sha256"]) == 64
        assert len(repair_call["structure_sha256"]) == 64
        error_types = [
            item["error_type"] for item in repair_call["validation_errors"]
        ]
        assert error_types.count("missing") == 14
        assert error_types.count("extra_forbidden") == 5
        assert all(
            item["field_path"][-1] == "<extra>"
            for item in repair_call["validation_errors"]
            if item["error_type"] == "extra_forbidden"
        )
    if synthetic_v4_thinking_wrong_envelope:
        initial_call = fixture["calls"][1]
        repair_call = fixture["calls"][2]
        assert initial_call["finish_reason"] == "length"
        assert initial_call["response_length_bytes"] == 0
        assert initial_call["suspected_truncation"] is True
        assert repair_call["finish_reason"] == "length"
        assert repair_call["response_length_bytes"] > 0
        assert repair_call["fence_detected"] is False
        assert repair_call["prose_detected"] is True
        assert repair_call["suspected_truncation"] is True
        assert repair_call["json_status"] == "valid_json"
        assert repair_call["schema_status"] == "invalid"
        assert repair_call["validation_error_count"] == 26
        error_types = [
            item["error_type"] for item in repair_call["validation_errors"]
        ]
        assert error_types.count("missing") == 12
        assert error_types.count("extra_forbidden") == 14
    if synthetic_private_marker is not None:
        fixture_text = fixture_path.read_text(encoding="utf-8")
        assert synthetic_private_marker not in fixture_text
        task_response = client.get(
            f"/api/v1/generation/tasks/{task_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert task_response.status_code == 200
        assert synthetic_private_marker not in task_response.text
    assert fixture["course_artifact_count"] == 0
    assert fixture["sidecar_artifact_count"] == 0
    database_snapshot = tmp_path / "planning-only-structure-runtime.sqlite3"
    source_connection = engine.raw_connection()
    try:
        with sqlite3.connect(database_snapshot) as target_connection:
            source_connection.driver_connection.backup(target_connection)
    finally:
        source_connection.close()
    audited = planning_live_runner.audit_database(database_snapshot, task_id=task_id)
    assert set(audited["stage_records"]) == {"diagnosis", "planning"}
    assert set(audited["local_stage_records"]) == {
        "target_recognition",
        "retrieval",
    }
    assert audited["agent_totals"] == {
        "attempt_count": 3,
        "retry_count": 0,
        "repair_count": 1,
    }
    assert all(count == 0 for count in audited["artifact_counts"].values())
    if synthetic_private_marker is not None:
        database_text = database_snapshot.read_bytes().decode(
            "utf-8", errors="ignore"
        )
        assert synthetic_private_marker not in database_text


def _run_offline_formal_test_double(task_id: int) -> None:
    """Run an explicitly marked offline fixture without bypassing P0 routing.

    A public endpoint may create a formal-shaped task so its API contract can
    be exercised, but generic workers must not execute it.  This test helper
    deliberately stamps a mock/test-double execution mode and invokes the
    legacy offline executor; its artifacts cannot satisfy formal evidence.
    """

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        options = dict(task.generation_options or {})
        task_meta = dict(options.get("_task_meta") or {})
        task_meta["execution_mode"] = "test_double"
        options["_task_meta"] = task_meta
        task.generation_options = options
        db.commit()

    with TestingSessionLocal() as db:
        mock_orchestrator.run_mock_generation_task(db, task_id=task_id)


def _create_and_run_formal_test_double_task(goal_id: int) -> int:
    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        created = generation_service.create_generation_task(
            db,
            user_id=goal.user_id,
            learning_goal_id=goal_id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        task_id = created["task_id"]
        db.commit()

    _run_offline_formal_test_double(task_id)
    return task_id


def _create_formal_test_double_from_preview(
    preview_course_id: int,
    *,
    idempotency_key: str | None = None,
) -> dict[str, object]:
    with TestingSessionLocal() as db:
        preview_course = db.get(Course, preview_course_id)
        assert preview_course is not None
        return generation_service.create_full_generation_task_from_preview(
            db,
            user_id=preview_course.user_id,
            preview_course_id=preview_course_id,
            idempotency_key=idempotency_key,
        )


def test_failed_generation_task_exposes_safe_failure_receipt_and_openapi_contract(
    client: TestClient,
):
    token = _login_user(client, username="generation-failure-receipt")
    goal_id = _create_confirmed_goal(client, token)
    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        task = GenerationTask(
            user_id=goal.user_id,
            learning_goal_id=goal.id,
            status="failed",
            current_stage="failed",
            progress=Decimal("100.00"),
            generation_options=_default_generation_payload(goal.id)["generation_options"],
            error_message="phase4_rag_quality_rejected",
            result_course_id=None,
        )
        db.add(task)
        db.flush()
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key="failed",
                agent_name="GenerationFinalizer",
                status="failed",
                input_data={"task_id": task.id},
                output_data={
                    "_agent_meta": {
                        "contract_version": "1.0",
                        "stage_code": "failed",
                        "validation_observability": {
                            "rollback_completed": True,
                            "quality_gate_observability": {
                                "error_codes": ["missing_assessment_dimension"],
                                "raw_response": "PRIVATE_PROVIDER_CONTENT_MUST_NOT_LEAK",
                            },
                        },
                    }
                },
                error_message="phase4_rag_quality_rejected",
            )
        )
        db.commit()
        task_id = task.id

    response = client.get(
        f"/api/v1/generation/tasks/{task_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["generation_source"]["error_code"] == "phase4_rag_quality_rejected"
    assert data["generation_source"]["recoverable"] is False
    assert data["failure"] == {
        "contract_version": "generation.failure.v1",
        "category": "quality",
        "stage_code": "quality_gate",
        "reason_code": "phase4_rag_quality_rejected",
        "retryable": False,
        "recommended_action": "contact_admin",
        "fallback_used": False,
        "quality_reason_codes": ["missing_assessment_dimension"],
        "rollback_completed": True,
        "artifacts_persisted": False,
    }
    assert "PRIVATE_PROVIDER_CONTENT_MUST_NOT_LEAK" not in response.text

    result_response = client.get(
        f"/api/v1/generation/tasks/{task_id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert result_response.status_code == 400
    assert result_response.json()["message"] == "phase4_rag_quality_rejected"

    openapi = client.get("/openapi.json").json()
    schemas = openapi["components"]["schemas"]
    assert "GenerationFailurePublicV1" in schemas
    assert "failure" in schemas["GenerationTaskPublicV1"]["properties"]
    cancel_schema = openapi["paths"]["/api/v1/generation/tasks/{task_id}/cancel"][
        "post"
    ]["responses"]["200"]["content"]["application/json"]["schema"]
    assert cancel_schema["$ref"].endswith("/GenerationTaskEnvelopeV1")


def test_background_generation_exception_log_uses_a_safe_code_only(monkeypatch, caplog):
    private_marker = "PRIVATE_PROVIDER_EXCEPTION_MUST_NOT_BE_LOGGED"

    def fail_generation(*_args, **_kwargs):
        raise RuntimeError(private_marker)

    monkeypatch.setattr(
        generation_service.mock_orchestrator,
        "run_mock_generation_task",
        fail_generation,
    )
    with TestingSessionLocal() as db, caplog.at_level("ERROR"):
        generation_service.run_generation_task(db, task_id=997)

    records = [
        record
        for record in caplog.records
        if record.name == generation_service.__name__
    ]
    assert records
    assert private_marker not in caplog.text
    assert all(record.exc_info is None for record in records)
    assert records[-1].error_code == "generation_failed"


def test_create_generation_task_runs_mock_pipeline_and_persists_resources(
    client: TestClient,
):
    token = _login_user(client)
    goal_id = _create_confirmed_goal(client, token)

    response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "generation-create-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["trace_id"] == "generation-create-trace-id"
    assert data["task_id"] == 1
    assert data["status"] == "created"
    assert data["current_stage"] == "target_recognition"

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, data["task_id"])
        logs = db.scalars(select(AgentLog).order_by(AgentLog.id)).all()
        course = db.scalar(select(Course))
        slide_count = db.scalar(select(func.count()).select_from(CourseSlide))
        guide_count = db.scalar(select(func.count()).select_from(PracticeGuide))
        item_count = db.scalar(select(func.count()).select_from(CourseTestItem))
        path_count = db.scalar(select(func.count()).select_from(LearningPath))
        report = db.scalar(select(ReviewReport))
        user_course = db.scalar(select(UserCourse))

    assert task is not None
    assert task.status == "completed"
    assert float(task.progress) == 100
    assert task.result_course_id is not None
    assert task.error_message is None
    assert task.generation_options["generation_mode"] == "project_fast"
    assert task.generation_options["course_variant"] == "preview"
    assert [log.agent_key for log in logs] == [
        "target_recognition",
        "diagnosis",
        "retrieval",
        "planning",
        "course_generation",
        "practice_test",
        "review",
        "decision",
    ]
    assert all(log.status in {"success", "fallback"} for log in logs)
    assert any(log.status == "fallback" for log in logs)
    assert course is not None
    assert course.id == task.result_course_id
    assert course.generation_task_id == task.id
    assert course.status == "draft"
    assert course.review_status in {"preview_ready", "preview_warning"}
    assert slide_count >= 4
    assert guide_count == 1
    assert item_count >= 4
    assert path_count == 1
    assert report is not None
    assert report.task_id == task.id
    assert report.course_id == course.id
    assert report.review_status in {"preview_ready", "preview_warning"}
    assert user_course is not None
    assert user_course.course_id == course.id

    task_response = client.get(
        f"/api/v1/generation/tasks/{task.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert task_response.status_code == 200
    assert task_response.json()["data"]["status"] == "completed"
    assert task_response.json()["data"]["progress"] == 100
    assert task_response.json()["data"]["failure"] is None

    progress_response = client.get(
        f"/api/v1/generation/tasks/{task.id}/agent-progress",
        headers={"Authorization": f"Bearer {token}"},
    )
    agents = progress_response.json()["data"]["agents"]
    assert progress_response.status_code == 200
    assert len(agents) == 8
    assert {agent["status"] for agent in agents} <= {"success", "fallback"}
    assert any(agent["fallback_used"] for agent in agents)
    for agent in agents:
        assert {"agent_key", "agent_name", "status", "summary"} <= set(agent)
        assert {"source", "fallback_used", "fallback_reason"} <= set(agent)
        assert {"started_at", "ended_at", "duration_ms"} <= set(agent)
        assert {"input_summary", "output_summary", "error_message"} <= set(agent)
        assert {"model_provider", "model_name"} <= set(agent)
        assert agent["fallback_reason"] != "fallback_reason_unavailable"
    course_generation_agent = next(
        agent for agent in agents if agent["agent_key"] == "course_generation"
    )
    assert "full_chapters=" in course_generation_agent["output_summary"]
    assert "summary_chapters=" in course_generation_agent["output_summary"]
    assert "mode=project_fast" in course_generation_agent["output_summary"]
    assert "variant=preview" in course_generation_agent["output_summary"]
    decision_agent = next(agent for agent in agents if agent["agent_key"] == "decision")
    assert "arbitration=" in decision_agent["output_summary"]
    assert decision_agent["collaboration_summary"]
    assert decision_agent["votes"]
    assert decision_agent["scores"]

    with TestingSessionLocal() as db:
        decision_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "decision",
            )
        )
    assert decision_log is not None
    decision_output = decision_log.output_data
    assert decision_output["arbitration"]["reason"]
    assert decision_output["votes"]
    assert decision_output["scores"]

    result_response = client.get(
        f"/api/v1/generation/tasks/{task.id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )
    result = result_response.json()["data"]
    assert result_response.status_code == 200
    assert result["task_id"] == task.id
    assert result["status"] == "completed"
    assert result["course_id"] == course.id
    assert result["course_title"] == course.title
    assert result["generation_mode"] == "project_fast"
    assert result["course_variant"] == "preview"
    assert result["is_preview"] is True
    assert result["source_preview_course_id"] is None
    assert result["can_generate_full"] is True
    assert result["can_start_learning"] is False
    assert result["quality_status"] in {"preview_ready", "preview_warning"}

    course_response = client.get(
        f"/api/v1/courses/{course.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    resources = course_response.json()["data"]["resources"]
    course_view = course_response.json()["data"]["view"]
    assert course_response.status_code == 200
    assert course_response.json()["data"]["generation_mode"] == "project_fast"
    assert course_response.json()["data"]["course_variant"] == "preview"
    assert course_response.json()["data"]["is_preview"] is True
    assert course_response.json()["data"]["can_generate_full"] is True
    assert course_response.json()["data"]["can_start_learning"] is False
    assert course_response.json()["data"]["view"]["basicInfo"]["courseVariant"] == "preview"
    assert course_response.json()["data"]["view"]["basicInfo"]["isPreview"] is True
    assert resources["slides_count"] >= 4
    assert resources["has_practice_guide"] is True
    assert resources["test_items_count"] >= 4
    assert resources["has_learning_path"] is True
    assert resources["has_review_report"] is True
    assert course_view["chapters"]
    assert course_view["chapterContents"]
    assert course_view["chapterContents"][0]["contentType"] == "full"
    assert any(
        content["contentType"] == "summary"
        for content in course_view["chapterContents"][1:]
    )

    review_response = client.get(
        f"/api/v1/courses/{course.id}/review-report",
        headers={"Authorization": f"Bearer {token}"},
    )
    review = review_response.json()["data"]
    assert review_response.status_code == 200
    assert review["review_status"] in {"preview_ready", "preview_warning"}
    assert review["risk_level"] in {"low", "medium"}
    assert 0 <= review["knowledge_coverage"] <= 1
    assert review["summary"]
    assert review["can_start_learning"] is False


def test_generation_diagnosis_log_contains_fused_profile_evidence_for_same_goal(
    client: TestClient,
):
    weak_token = _login_user(client, username="weak-profile-user")
    strong_token = _login_user(client, username="strong-profile-user")
    _submit_generation_questionnaire(
        client,
        weak_token,
        skill_tags=[],
        project_experience="暂无项目经验",
    )
    _submit_generation_questionnaire(
        client,
        strong_token,
        skill_tags=["Python", "数据库", "RAG理解", "FastAPI"],
        project_experience="有完整项目经验",
        target_level="能完成项目交付",
    )
    weak_goal_id = _create_confirmed_goal(
        client,
        weak_token,
        raw_input="我想学习RAG应用开发并完成知识库问答Demo",
    )
    strong_goal_id = _create_confirmed_goal(
        client,
        strong_token,
        raw_input="我想学习RAG应用开发并完成知识库问答Demo",
    )

    weak_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(weak_goal_id),
        headers={"Authorization": f"Bearer {weak_token}"},
    )
    strong_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(strong_goal_id),
        headers={"Authorization": f"Bearer {strong_token}"},
    )

    assert weak_response.status_code == 200
    assert strong_response.status_code == 200

    with TestingSessionLocal() as db:
        weak_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == weak_response.json()["data"]["task_id"],
                AgentLog.agent_key == "diagnosis",
            )
        )
        strong_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == strong_response.json()["data"]["task_id"],
                AgentLog.agent_key == "diagnosis",
            )
        )

    assert weak_log is not None
    assert strong_log is not None
    weak_output = weak_log.output_data
    strong_output = strong_log.output_data
    assert weak_output["profile_summary"]["recommended_difficulty"] == "入门"
    assert strong_output["profile_summary"]["recommended_difficulty"] in {
        "中级",
        "中级到进阶",
    }
    assert weak_output["recommended_difficulty"] != strong_output["recommended_difficulty"]
    assert "profile_evidence" in weak_output
    assert "questionnaire" in weak_output["profile_evidence_sources"]
    assert "learner_profile" in weak_output["profile_evidence_sources"]
    assert weak_output["_agent_meta"]["output_summary"].startswith("level=")


def test_generation_records_markdown_knowledge_sources(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
):
    knowledge_file = tmp_path / "rag-demo.md"
    knowledge_file.write_text(
        """---
title: RAG 应用开发知识库
domain: AI 应用开发
difficulty: 中级
knowledge_points: RAG, Markdown, 文档切分, Embedding, 向量检索, Prompt
---

# RAG 应用开发知识库

## 文档切分

文档切分要保留标题、来源路径和 chunk 序号。切分结果必须能追溯到原始 Markdown 片段。
本节覆盖 RAG应用开发核心概念，并补足相关技术基础。

## Embedding 与向量检索

Embedding 用于把 chunk 转换为向量；向量检索需要记录 Top-K、召回片段和引用依据。
本节说明 RAG应用开发学习流程，并结合 Python工程基础完成向量处理。

## Prompt 组装

Prompt 组装时只放入检索到的上下文，并在回答或课程内容中保留引用依据。
本节提供 RAG应用开发实践清单，并通过质量复盘与迭代持续改进结果。
""",
        encoding="utf-8",
    )
    source_text = knowledge_file.read_text(encoding="utf-8")
    normalized_source = "\n".join(
        line.rstrip()
        for line in source_text.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    )
    source_sha256 = hashlib.sha256(normalized_source.encode("utf-8")).hexdigest()
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "contract_version": "phase6.evidence.v1",
                "knowledge_base_id": "eduagent-rag-demo",
                "manifest_version": "test-rag-kb-v1",
                "parser_version": "markdown-heading-v2",
                "sources": [
                    {
                        "source_path": "rag-demo.md",
                        "source_version": "test-rag-demo-v1",
                        "source_sha256": source_sha256,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))

    # Hermetic identity override: a developer .env may pin the competition
    # knowledge-base identity (KNOWLEDGE_BASE_ID/DATA_SCOPE/INDEX_KEY), which
    # would make bootstrap of the tmp manifest above fail closed with
    # active_index_missing (identity mismatch). The tmp manifest identity must
    # win for the duration of this test.
    _hermetic_kb_settings = get_settings().model_copy(
        update={"knowledge_base_id": "eduagent-rag-demo"}
    )
    monkeypatch.setattr(
        "app.services.knowledge_runtime_service.get_settings",
        lambda: _hermetic_kb_settings,
    )

    token = _login_user(client, username="markdown-knowledge-user")
    goal_id = _create_confirmed_goal(
        client,
        token,
        raw_input="我想学习 RAG 应用开发，并完成知识库问答 Demo",
    )

    response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    task_id = response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        retrieval_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "retrieval",
            )
        )
        course_generation_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "course_generation",
            )
        )
        review_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "review",
            )
        )
        slides = db.scalars(
            select(CourseSlide)
            .where(CourseSlide.course_id == task.result_course_id)
            .order_by(CourseSlide.slide_no)
        ).all()
        test_items = db.scalars(
            select(CourseTestItem).where(CourseTestItem.course_id == task.result_course_id)
        ).all()
        report = db.scalar(select(ReviewReport).where(ReviewReport.task_id == task_id))

    assert retrieval_log is not None
    retrieval = retrieval_log.output_data
    assert retrieval["source"] == "markdown_knowledge_base"
    assert retrieval["knowledge_insufficient"] is False
    assert retrieval["retrieved_chunks"]
    assert all(
        str(chunk["chunk_id"]).startswith("knowledge://")
        for chunk in retrieval["retrieved_chunks"]
    )
    assert retrieval["manifest_status"] == "verified"
    assert retrieval["knowledge_base_id"] == "eduagent-rag-demo"
    assert all(
        chunk["verification_status"] == "verified"
        and len(chunk["chunk_version"]) == 64
        and chunk["content"]
        for chunk in retrieval["retrieved_chunks"]
    )
    assert all(
        reference["verification_status"] != "unknown"
        for reference in retrieval["references"]
    )
    assert any("文档切分" in point for point in retrieval["knowledge_points"])

    assert course_generation_log is not None
    course_generation = course_generation_log.output_data
    chapter_contents = course_generation["chapter_contents"]
    assert any(content["used_chunk_ids"] for content in chapter_contents)
    assert any(content["knowledge_references"] for content in chapter_contents)
    evidence_bundle = course_generation["evidence_bundle"]
    assert evidence_bundle["contract_version"] == "phase6.evidence.v1"
    assert evidence_bundle["manifest_status"] == "verified"
    assert evidence_bundle["bundle_sha256"]
    assert evidence_bundle["used_chunks"]
    assert all(
        snapshot["content"]
        and snapshot["snapshot_sha256"]
        and snapshot["verification_status"] == "verified"
        for snapshot in evidence_bundle["used_chunks"]
    )
    chapter_used_ids = {
        chunk_id
        for content in chapter_contents
        for chunk_id in content["used_chunk_ids"]
    }
    assert {
        snapshot["chunk_id"] for snapshot in evidence_bundle["used_chunks"]
    } == chapter_used_ids

    assert any(
        any(str(chunk_id).startswith("knowledge://") for chunk_id in (slide.used_chunk_ids or []))
        for slide in slides
    )
    assert any(
        "文档切分" in (item.knowledge_tags or [])
        or "向量检索" in (item.knowledge_tags or [])
        for item in test_items
    )

    assert review_log is not None
    review_audit = review_log.output_data["audit"]
    assert review_audit["knowledge_source_coverage"] > 0
    assert review_audit["knowledge_insufficient"] is False
    assert report is not None
    assert float(report.knowledge_coverage) > 0


def test_generate_full_course_from_preview_creates_formal_task_and_course(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        mock_orchestrator,
        "_llm_model_info",
        lambda: ("configured-provider", "configured-model"),
    )
    token = _login_user(client, username="full-from-preview-user")
    goal_id = _create_confirmed_goal(
        client,
        token,
        raw_input="我想学习RAG应用技术，并完成知识库问答demo",
    )
    preview_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    preview_task_id = preview_response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        preview_task = db.get(GenerationTask, preview_task_id)
        assert preview_task is not None
        preview_course_id = preview_task.result_course_id

    full_idempotency_key = "full-from-preview-replay-20260730"
    full_data = _create_formal_test_double_from_preview(
        preview_course_id,
        idempotency_key=full_idempotency_key,
    )
    full_replay_data = _create_formal_test_double_from_preview(
        preview_course_id,
        idempotency_key=full_idempotency_key,
    )

    assert full_replay_data["task_id"] == full_data["task_id"]
    assert full_data["status"] == "created"
    assert full_data["generation_mode"] == "full"
    assert full_data["course_variant"] == "formal"
    assert full_data["source_preview_course_id"] == preview_course_id

    _run_offline_formal_test_double(full_data["task_id"])

    with TestingSessionLocal() as db:
        full_task = db.get(GenerationTask, full_data["task_id"])
        formal_course = db.get(Course, full_task.result_course_id)
        preview_task = db.get(GenerationTask, preview_task_id)
        course_generation_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == full_task.id,
                AgentLog.agent_key == "course_generation",
            )
        )
        practice_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == full_task.id,
                AgentLog.agent_key == "practice_test",
            )
        )
        slide_count = db.scalar(
            select(func.count())
            .select_from(CourseSlide)
            .where(CourseSlide.course_id == formal_course.id)
        )
        guide = db.scalar(select(PracticeGuide).where(PracticeGuide.course_id == formal_course.id))
        learning_path = db.scalar(
            select(LearningPath).where(LearningPath.course_id == formal_course.id)
        )
        package = load_personalized_rag_package(db, course=formal_course)
        reused_logs = db.scalars(
            select(AgentLog).where(
                AgentLog.task_id == full_task.id,
                AgentLog.agent_key.in_({"target_recognition", "diagnosis"}),
            )
        ).all()
        reused_output_by_stage = {
            log.agent_key: dict(log.output_data or {}) for log in reused_logs
        }
        formal_source_summary = dict(
            full_task.generation_options["_task_meta"]
        )
        idempotent_full_tasks = db.scalars(
            select(GenerationTask).where(
                GenerationTask.user_id == full_task.user_id,
                GenerationTask.idempotency_key == full_idempotency_key,
            )
        ).all()

    assert full_task is not None
    assert full_task.status == "completed"
    assert full_task.learning_goal_id == goal_id
    assert full_task.generation_options["generation_mode"] == "full"
    assert full_task.generation_options["course_variant"] == "formal"
    assert full_task.generation_options["source_preview_course_id"] == preview_course_id
    assert formal_course is not None
    # Stage 9: the offline test-double run has no qualifying formal Typed
    # Block evidence, so it may finish its private artifact build but must not
    # become a public published course.
    assert formal_course.status == "draft"
    assert formal_course.review_status == "approved"
    assert preview_task.generation_options["formal_course_id"] == formal_course.id
    assert preview_task.generation_options["formal_generation_task_id"] == full_task.id
    assert len(idempotent_full_tasks) == 1

    assert set(reused_output_by_stage) == {
        "target_recognition",
        "diagnosis",
    }
    expected_stage_codes = {
        "target_recognition": "target_recognition",
        "diagnosis": "profile_diagnosis",
    }
    for agent_key, stage_code in expected_stage_codes.items():
        output_data = reused_output_by_stage[agent_key]
        meta = output_data["_agent_meta"]
        assert "_reuse_meta" not in output_data
        assert meta["execution_mode"] == "reused"
        assert meta["origin_task_id"] == preview_task_id
        assert meta["origin_source"] in {
            "real_llm",
            "rule_fallback",
            "seed",
            "mock",
            "unknown",
        }
        assert len(meta["origin_content_sha256"]) == 64
        assert set(meta["origin_content_sha256"]) <= set("0123456789abcdef")
        assert meta["attempt_count"] == 0
        assert meta["retry_count"] == 0
        assert meta["repair_count"] == 0
        assert meta["model_provider"] == ""
        assert meta["model_name"] == ""

        breakdown = formal_source_summary["source_breakdown"][stage_code]
        assert breakdown["execution_mode"] == "reused"
        assert breakdown["origin_task_id"] == preview_task_id
        assert breakdown["origin_source"] == meta["origin_source"]
        assert breakdown["origin_content_sha256"] == meta["origin_content_sha256"]

    assert formal_source_summary["content_source"] != "real_llm"

    assert course_generation_log is not None
    assert formal_source_summary["resource_contract_version"] == "phase4.rag.v1"
    assert formal_source_summary["quality_gate_version"] == "phase4.rag.quality.v1"
    assert formal_source_summary["source_breakdown"]["planning"]["execution_mode"] == "live"
    assert package is not None
    assert package.handout.chapters
    assert package.sources.model_dump() == {
        "contract_version": "phase4.rag.v1",
        "handout": "mock",
        "practice": "mock",
        "assessment": "mock",
        "learning_path": "mock",
    }
    assert all(chapter.explanation for chapter in package.handout.chapters)
    assert len(package.practice_guides[0].steps) >= 3
    assert {item.assessment_dimension for item in package.assessment.items} == {
        "concept_understanding",
        "implementation_configuration",
        "troubleshooting",
        "effect_evaluation",
    }
    assert slide_count == len(package.handout.chapters)
    assert guide is not None
    assert learning_path is not None
    assert practice_log is not None
    for resource_log in (course_generation_log, practice_log):
        audit_payload = dict(resource_log.output_data or {})
        audit_payload.pop("_agent_meta")
        audit = RagAgentAuditRecord.model_validate(audit_payload)
        assert audit.resource_source == "mock"
        assert audit.schema_validation.status == "passed"
        assert "chapter_contents" not in str(audit_payload)
        assert "practice_tasks" not in str(audit_payload)

    progress_response = client.get(
        f"/api/v1/generation/tasks/{full_task.id}/agent-progress",
        headers={"Authorization": f"Bearer {token}"},
    )
    planning_agent = next(
        agent
        for agent in progress_response.json()["data"]["agents"]
        if agent["stage_code"] == "planning"
    )
    assert planning_agent["execution_mode"] == "live"
    assert planning_agent["source"] == "rule_fallback"
    assert planning_agent["fallback_used"] is True
    course_generation_agent = next(
        agent
        for agent in progress_response.json()["data"]["agents"]
        if agent["agent_key"] == "course_generation"
    )
    assert course_generation_agent["source"] == "rule_fallback"
    assert course_generation_agent["fallback_used"] is True


def test_generation_result_uses_central_phase4_quality_status(
    client: TestClient,
):
    token = _login_user(client, username="phase4-result-quality-user")
    goal_id = _create_confirmed_goal(client, token)
    preview_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    preview_task_id = preview_response.json()["data"]["task_id"]
    with TestingSessionLocal() as db:
        preview_task = db.get(GenerationTask, preview_task_id)
        assert preview_task is not None
        preview_course_id = preview_task.result_course_id

    full_task_id = int(
        _create_formal_test_double_from_preview(preview_course_id)["task_id"]
    )
    _run_offline_formal_test_double(full_task_id)
    with TestingSessionLocal() as db:
        full_task = db.get(GenerationTask, full_task_id)
        assert full_task is not None
        formal_course = db.get(Course, full_task.result_course_id)
        assert formal_course is not None
        persist_personalized_rag_package(
            db,
            course=formal_course,
            user_id=formal_course.user_id,
            package=build_rule_rag_package("backend_developer"),
        )
        db.commit()

    response = client.get(
        f"/api/v1/generation/tasks/{full_task_id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    result = response.json()["data"]
    assert result["quality_gate_version"] == "phase4.rag.quality.v1"
    assert result["quality_status"] == "approved"
    assert result["quality_risk_level"] == "low"
    assert result["can_start_learning"] is True
    assert result["quality_message"] == "课程资源已通过 Phase 4 质量门禁。"


def test_formal_rag_test_double_persists_v1_package_and_audit_only_logs(
    client: TestClient,
):
    token = _login_user(client, username="phase4-formal-rule-user")
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI", "接口开发"],
        project_experience="有后端接口项目经验",
        target_level="完成可部署的 RAG 服务",
    )
    goal_id = _create_confirmed_goal(client, token)
    headers = {"Authorization": f"Bearer {token}"}
    preview_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers=headers,
    )
    with TestingSessionLocal() as db:
        preview_task = db.get(
            GenerationTask,
            preview_response.json()["data"]["task_id"],
        )
        assert preview_task is not None
        preview_course_id = preview_task.result_course_id

    full_task_id = int(
        _create_formal_test_double_from_preview(preview_course_id)["task_id"]
    )
    _run_offline_formal_test_double(full_task_id)

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, full_task_id)
        assert task is not None
        assert task.status == "completed", task.error_message
        course = db.get(Course, task.result_course_id)
        assert course is not None
        package = load_personalized_rag_package(db, course=course)
        report = db.scalar(
            select(ReviewReport).where(ReviewReport.task_id == full_task_id)
        )
        logs = db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == full_task_id)
            .order_by(AgentLog.id)
        ).all()
        lineages = db.scalars(
            select(ArtifactSourceLineage)
            .where(
                ArtifactSourceLineage.artifact_type.like(
                    "evidence_sidecar_%"
                )
            )
            .order_by(ArtifactSourceLineage.id)
        ).all()

    assert task.status == "completed"
    assert package is not None
    assert package.handout.learner_segment == "backend_developer"
    assert package.handout.resource_source == "mock"
    assert package.practice_guides[0].learner_segment == "backend_developer"
    assert task.generation_options["_task_meta"]["resource_contract_version"] == (
        "phase4.rag.v1"
    )
    assert task.generation_options["_task_meta"]["quality_gate_version"] == (
        "phase4.rag.quality.v1"
    )
    assert report is not None
    assert report.hallucination_risk is None
    assert report.knowledge_coverage is None
    assert report.difficulty_match is None
    assert lineages
    assert all(item.freshness_status == "fresh" for item in lineages)
    # Sidecar lineage retains the stage-level fallback receipt; the enclosing
    # package is labelled mock because the test harness stamped its executor.
    assert all(item.execution_mode == "fallback" for item in lineages)
    assert {
        item.resolution_status for item in lineages
    } <= {"resolved", "unresolved"}
    assert all(
        item.review_status
        == (
            "not_required"
            if item.resolution_status == "resolved"
            else "needs_review"
        )
        for item in lineages
    )
    assert all(
        item.formal_gate_refs
        == {
            "REAL_LLM": "NOT_VERIFIED",
            "PHASE4_6_EXIT_GATE": "FAIL",
            "TASK7_FORMAL_GATE": "BLOCKED",
        }
        for item in lineages
    )
    assert {log.agent_key for log in logs} >= {
        "target_recognition",
        "diagnosis",
        "retrieval",
        "planning",
        "course_generation",
        "practice_test",
        "review",
        "decision",
    }
    _assert_formal_rag_logs_are_audit_only(
        logs,
        expected_segment="backend_developer",
    )
    for log in logs:
        if log.agent_key == "evidence_sidecar":
            assert log.output_data["_evidence_sidecar_meta"]["deterministic"] is True
            continue
        assert log.output_data["_agent_meta"]["output_complete"] is True

    result = client.get(
        f"/api/v1/generation/tasks/{full_task_id}/result",
        headers=headers,
    ).json()["data"]
    assert result["generation_source"]["resource_contract_version"] == (
        "phase4.rag.v1"
    )
    assert result["generation_source"]["quality_gate_version"] == (
        "phase4.rag.quality.v1"
    )


@pytest.mark.parametrize(
    (
        "scenario",
        "partial_assessment",
        "execution_mode",
        "expected_handout_source",
        "expected_practice_source",
        "expected_content_source",
    ),
    [
        ("offline_complete", False, "test_double", "mock", "mock", "mock"),
        ("offline_partial", True, "test_double", "mock", "mock", "mock"),
    ],
    ids=["offline-complete", "offline-partial"],
)
def test_formal_rag_provider_boundary_preserves_v1_contract_and_audit_only_logs(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    partial_assessment: bool,
    execution_mode: str,
    expected_handout_source: str,
    expected_practice_source: str,
    expected_content_source: str,
):
    """Offline synthetic Provider boundary; never live/paid REAL_LLM evidence."""
    token = _login_user(client, username=f"phase4-provider-{scenario}")
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI", "API"],
        project_experience="backend API delivery experience",
        target_level="deploy a RAG service",
    )
    goal_id = _create_confirmed_goal(client, token)

    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("LLM_MODEL", "offline-contract-model")
    monkeypatch.setenv("LLM_API_KEY", "offline-test-key")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://offline-provider.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "offline-contract-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "offline-test-key")
    monkeypatch.setenv("LLM_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    provider_calls = _install_offline_structured_provider(
        monkeypatch,
        partial_assessment=partial_assessment,
    )
    if execution_mode == "test_double":
        task_id = _create_and_run_formal_test_double_task(goal_id)
    else:
        response = client.post(
            "/api/v1/generation/tasks",
            json=_default_generation_payload(
                goal_id,
                {"generation_mode": "full", "course_variant": "formal"},
            ),
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        task_id = response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == "completed", task.error_message
        course = db.get(Course, task.result_course_id)
        assert course is not None
        package = load_personalized_rag_package(db, course=course)
        logs = db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task_id)
            .order_by(AgentLog.id)
        ).all()

    assert package is not None
    assert package.handout.resource_source == expected_handout_source
    assert package.practice_guides[0].resource_source == expected_practice_source
    assert package.handout.learner_segment == "backend_developer"
    assert package.practice_guides[0].learner_segment == "backend_developer"
    assert {
        "profile_diagnosis",
        "planning",
        "content_generation",
        "assessment",
        "review",
        "decision",
    } <= set(provider_calls)
    assert {log.agent_key for log in logs} >= {
        "target_recognition",
        "diagnosis",
        "retrieval",
        "planning",
        "course_generation",
        "practice_test",
        "review",
        "decision",
    }
    _assert_formal_rag_logs_are_audit_only(
        logs,
        expected_segment="backend_developer",
    )

    result_response = client.get(
        f"/api/v1/generation/tasks/{task_id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert result_response.status_code == 200
    source = result_response.json()["data"]["generation_source"]
    assert source["attempt_count"] == len(provider_calls)
    assert source["content_source"] == expected_content_source
    assert source["resource_contract_version"] == "phase4.rag.v1"
    assert source["quality_gate_version"] == "phase4.rag.quality.v1"
    if scenario == "offline_complete":
        dispatches = Counter(provider_calls)
        assert dispatches == {
            "profile_diagnosis": 1,
            "planning": 9,
            "content_generation": 8,
            "assessment": 5,
            "review": 1,
            "decision": 1,
        }
        assert (
            dispatches["planning"]
            + dispatches["content_generation"]
            + dispatches["assessment"]
        ) == 22
        assert (
            dispatches["profile_diagnosis"]
            + dispatches["review"]
            + dispatches["decision"]
        ) == 3
        assert len(provider_calls) == 25
    if partial_assessment:
        assert source["fallback_used"] is True
        assert source["partial_output"] is True
        assert source["partial_recovered"] is False


def test_rejected_phase4_course_rerun_creates_new_course_id(
    client: TestClient,
):
    token = _login_user(client, username="phase4-rejected-rerun-user")
    goal_id = _create_confirmed_goal(client, token)
    payload = _default_generation_payload(goal_id)
    first_response = client.post(
        "/api/v1/generation/tasks",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    first_task_id = first_response.json()["data"]["task_id"]
    with TestingSessionLocal() as db:
        first_task = db.get(GenerationTask, first_task_id)
        assert first_task is not None
        first_course = db.get(Course, first_task.result_course_id)
        assert first_course is not None
        rejected_payload = deepcopy(
            build_rule_rag_package("backend_developer").model_dump(mode="json")
        )
        _replace_phase4_persona_anchors(rejected_payload)
        persist_personalized_rag_package(
            db,
            course=first_course,
            user_id=first_course.user_id,
            package=RagResourcePackage.model_validate(rejected_payload),
        )
        first_course.status = "draft"
        first_course.review_status = "rejected"
        first_course_id = first_course.id
        db.commit()

    second_response = client.post(
        "/api/v1/generation/tasks",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    second_task_id = second_response.json()["data"]["task_id"]
    with TestingSessionLocal() as db:
        first_course = db.get(Course, first_course_id)
        second_task = db.get(GenerationTask, second_task_id)
        assert first_course is not None
        assert second_task is not None
        assert second_task.result_course_id != first_course_id
        assert first_course.status == "draft"
        assert first_course.review_status == "rejected"


def _replace_phase4_persona_anchors(value: object) -> None:
    replacements = {
        "FastAPI": "服务框架",
        "/ask": "问答端点",
        "接口": "服务入口",
        "日志": "运行记录",
        "部署": "上线运行",
    }
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                for source, replacement in replacements.items():
                    item = item.replace(source, replacement)
                value[key] = item
            else:
                _replace_phase4_persona_anchors(item)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, str):
                for source, replacement in replacements.items():
                    item = item.replace(source, replacement)
                value[index] = item
            else:
                _replace_phase4_persona_anchors(item)


def test_generate_full_course_rejects_other_users_preview_course(client: TestClient):
    owner_token = _login_user(client, username="preview-owner")
    other_token = _login_user(client, username="preview-other")
    goal_id = _create_confirmed_goal(client, owner_token)
    preview_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    with TestingSessionLocal() as db:
        preview_task = db.get(GenerationTask, preview_response.json()["data"]["task_id"])
        preview_course_id = preview_task.result_course_id

    response = client.post(
        f"/api/v1/courses/{preview_course_id}/generate-full",
        headers={"Authorization": f"Bearer {other_token}"},
    )

    assert response.status_code == 403
    assert response.json()["message"] == "preview course access denied"


def test_public_generate_full_from_preview_rejects_without_creating_task(
    client: TestClient,
):
    token = _login_user(client, username="public-preview-formal-user")
    goal_id = _create_confirmed_goal(client, token)
    preview_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    with TestingSessionLocal() as db:
        preview_task = db.get(
            GenerationTask,
            preview_response.json()["data"]["task_id"],
        )
        assert preview_task is not None
        preview_course_id = preview_task.result_course_id
        task_count_before = db.scalar(select(func.count()).select_from(GenerationTask))

    response = client.post(
        f"/api/v1/courses/{preview_course_id}/generate-full",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 409
    assert response.json()["message"] == "formal_generation_requires_authorized_session"
    assert response.json()["error"]["reason_code"] == "formal_session_required"
    with TestingSessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == task_count_before


def test_generate_full_course_reexecutes_an_incomplete_preview_stage(
    client: TestClient,
):
    token = _login_user(client, username="incomplete-preview-stage-user")
    goal_id = _create_confirmed_goal(client, token)
    headers = {"Authorization": f"Bearer {token}"}
    preview_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers=headers,
    )
    preview_task_id = preview_response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        preview_task = db.get(GenerationTask, preview_task_id)
        assert preview_task is not None
        preview_course_id = preview_task.result_course_id
        preview_planning_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == preview_task_id,
                AgentLog.agent_key == "planning",
            )
        )
        assert preview_planning_log is not None
        planning_output = dict(preview_planning_log.output_data or {})
        planning_meta = dict(planning_output["_agent_meta"])
        planning_meta["output_complete"] = False
        planning_output["_agent_meta"] = planning_meta
        preview_planning_log.output_data = planning_output
        db.commit()

    full_task_id = int(
        _create_formal_test_double_from_preview(preview_course_id)["task_id"]
    )
    _run_offline_formal_test_double(full_task_id)

    with TestingSessionLocal() as db:
        full_task = db.get(GenerationTask, full_task_id)
        full_planning_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == full_task_id,
                AgentLog.agent_key == "planning",
            )
        )
        assert full_task is not None
        assert full_planning_log is not None
        full_planning_meta = full_planning_log.output_data["_agent_meta"]

    assert full_task.status == "completed"
    assert full_planning_meta["execution_mode"] == "live"
    assert "origin_task_id" not in full_planning_meta
    assert full_task.generation_options["_task_meta"]["content_source"] != "real_llm"


def test_default_python_spider_goal_generates_preview_course(client: TestClient):
    token = _login_user(client, username="python-preview-user")
    goal_id = _create_confirmed_goal(
        client,
        token,
        raw_input="我想学习Python爬虫，并完成一次简单的爬虫测试",
    )

    response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    task_id = response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        course = db.get(Course, task.result_course_id)
        log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "course_generation",
            )
        )

    assert response.status_code == 200
    assert task.generation_options["generation_mode"] == "project_fast"
    assert task.generation_options["course_variant"] == "preview"
    assert course.status == "draft"
    assert course.review_status in {"preview_ready", "preview_warning"}
    assert "Python" in course.title or "爬虫" in course.title
    assert log.output_data["course_variant"] == "preview"
    assert any(
        content["content_type"] == "summary"
        for content in log.output_data["chapter_contents"]
    )


def test_public_personal_generation_creates_learnable_offline_course(
    client: TestClient,
):
    token = _login_user(client, username="handoff-personal-course-user")
    _submit_generation_questionnaire(
        client,
        token,
        skill_tags=["Python", "FastAPI"],
        project_experience="完成过基础接口开发，希望学习 RAG 工程。",
    )
    goal_id = _create_confirmed_goal(
        client,
        token,
        raw_input="我有 Python 后端基础，希望系统学习 RAG 工程开发",
    )

    response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(
            goal_id,
            {"generation_mode": "full", "course_variant": "personal"},
        ),
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    task_id = response.json()["data"]["task_id"]
    result_response = client.get(
        f"/api/v1/generation/tasks/{task_id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert result_response.status_code == 200
    result = result_response.json()["data"]
    assert result["generation_mode"] == "full"
    assert result["course_variant"] == "personal"
    assert result["is_preview"] is False
    assert result["can_start_learning"] is True
    generation_source = result["generation_source"]
    assert generation_source["content_source"] == "rule_fallback"
    assert generation_source["fallback_used"] is True
    assert generation_source["provider"] == "none"
    assert generation_source["model"] is None
    assert generation_source["attempt_count"] == 0
    assert all(
        stage["model"] is None
        for stage in generation_source["source_breakdown"].values()
        if stage["source"] == "rule_fallback" and stage["attempt_count"] == 0
    )

    progress_response = client.get(
        f"/api/v1/generation/tasks/{task_id}/agent-progress",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert progress_response.status_code == 200
    course_generation_agent = next(
        agent
        for agent in progress_response.json()["data"]["agents"]
        if agent["agent_key"] == "course_generation"
    )
    assert "variant=personal" in course_generation_agent["output_summary"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        course = db.get(Course, task.result_course_id)
        assert course is not None
        assert task.status == "completed"
        assert task.provider_request_count == 0
        assert task.generation_options["course_variant"] == "personal"
        assert course.status == "draft"
        assert course.review_status in {"passed", "warning", "approved"}
        assert db.scalar(
            select(func.count())
            .select_from(CourseSlide)
            .where(CourseSlide.course_id == course.id)
        ) >= 4
        assert db.scalar(
            select(func.count())
            .select_from(CourseTestItem)
            .where(CourseTestItem.course_id == course.id)
        ) >= 4
        assert db.scalar(
            select(func.count())
            .select_from(PracticeGuide)
            .where(PracticeGuide.course_id == course.id)
        ) == 1
        assert db.scalar(
            select(func.count())
            .select_from(LearningPath)
            .where(LearningPath.course_id == course.id)
        ) == 1


def test_public_formal_generation_is_rejected_before_task_creation(
    client: TestClient,
):
    token = _login_user(client, username="handoff-public-formal-user")
    goal_id = _create_confirmed_goal(client, token)
    with TestingSessionLocal() as db:
        task_count_before = db.scalar(select(func.count()).select_from(GenerationTask))

    response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(
            goal_id,
            {"generation_mode": "full", "course_variant": "formal"},
        ),
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 409
    assert response.json()["message"] == "formal_generation_requires_authorized_session"
    assert response.json()["error"]["reason_code"] == "formal_session_required"
    with TestingSessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == task_count_before


def test_create_generation_task_requires_confirmed_goal(client: TestClient):
    token = _login_user(client)
    recognize_response = client.post(
        "/api/v1/goals/recognize",
        json={"raw_input": "I want to learn Vue 3 project development"},
        headers={"Authorization": f"Bearer {token}"},
    )
    goal_id = recognize_response.json()["data"]["learning_goal_id"]

    response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "generation-unconfirmed-trace-id",
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": 400,
        "message": "learning goal must be confirmed first",
        "error": {},
        "trace_id": "generation-unconfirmed-trace-id",
    }


def test_user_cannot_use_or_read_other_users_generation_task(client: TestClient):
    owner_token = _login_user(client, username="generation-owner")
    other_token = _login_user(client, username="generation-other")
    goal_id = _create_confirmed_goal(client, owner_token)

    denied_create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={
            "Authorization": f"Bearer {other_token}",
            "X-Request-ID": "generation-other-goal-trace-id",
        },
    )
    assert denied_create_response.status_code == 404
    assert denied_create_response.json()["message"] == "learning goal not found"

    create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    task_id = create_response.json()["data"]["task_id"]

    for path in [
        f"/api/v1/generation/tasks/{task_id}",
        f"/api/v1/generation/tasks/{task_id}/agent-progress",
        f"/api/v1/generation/tasks/{task_id}/result",
    ]:
        response = client.get(
            path,
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert response.status_code == 404
        assert response.json()["message"] == "generation task not found"


def test_agent_progress_api_never_exposes_provider_or_request_secrets(client: TestClient):
    token = _login_user(client, username="generation-progress-redaction")
    ordinary_goal = "Build a RAG knowledge-base API with Python, FastAPI, citations, and evaluation."
    plain_provider_payload = "plain-provider-payload-without-secret-marker"
    goal_id = _create_confirmed_goal(client, token, raw_input=ordinary_goal)
    secret = "sk-live-sensitive-progress-value"
    raw_error = (
        "1 validation error for CoursePlan input_value={'api_key': '"
        f"{secret}'}} Authorization: Bearer hidden-progress-token "
        r"D:\\private\\provider-response.json"
    )

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        task = GenerationTask(
            user_id=goal.user_id,
            learning_goal_id=goal.id,
            status="running",
            current_stage="planning",
            progress=35,
            generation_options={},
        )
        db.add(task)
        db.flush()
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key="planning",
                agent_name="CoursePlanningAgent",
                status="fallback",
                input_data={
                    "api_key": secret,
                    "Authorization": "Bearer hidden-progress-token",
                    "prompt": "complete private prompt",
                    "internal_path": r"D:\\private\\prompt.json",
                },
                output_data={
                    "fallback_reason": "schema_validation_failed",
                    "error_message": raw_error,
                    "llm_raw_response_excerpt": "provider-private-payload",
                    "profile_summary": {
                        "current_level": "Bearer nested-profile-token",
                        "x_api_key": "opaque-progress-api-key",
                        "openaiApiKey": "opaque-progress-camel-key",
                        "authorization_header": "opaque-progress-auth-header",
                        "http_headers": "opaque-progress-http-headers",
                        "provider_payload": "opaque-progress-provider-payload",
                        "response_excerpt": "opaque-progress-response-excerpt",
                        "prompt_text": "opaque-progress-prompt-text",
                        "evidence_count": float("inf"),
                    },
                    "weaknesses": [
                        "API key rotation",
                        "OAuth Authorization header",
                        "/home/private/profile.json",
                        "/data/private/provider.json",
                        "../private/provider.json",
                        r"D:private\\provider.json",
                    ],
                    "profile_evidence_sources": ["questionnaire", secret],
                    "scores": [
                        {
                            "agent_key": "review",
                            "agent_name": plain_provider_payload,
                            "dimensions": {"knowledge_coverage": 0.5},
                            "overall_score": 0.5,
                            "rationale": f"api_key={secret}",
                        },
                    ],
                    "disputes": [
                        {
                            "topic": plain_provider_payload,
                            "severity": "low",
                            "decision": ordinary_goal,
                            "evidence": "provider-private-payload",
                        },
                    ],
                    "votes": [
                        {
                            "agent_key": "review",
                            "agent_name": plain_provider_payload,
                            "vote": "approve",
                            "vote_label": plain_provider_payload,
                            "reason": "Authorization: Bearer nested-vote",
                            "confidence": 0.8,
                        },
                    ],
                    "arbitration": {
                        "final_action": "approve_learning",
                        "action_label": plain_provider_payload,
                        "quality_status": "preview_ready",
                        "can_start_learning": "false",
                        "evidence": r"\\server\\private\\result.json",
                    },
                    "collaboration_summary": "complete private prompt",
                    "_agent_meta": {
                        "contract_version": f"Authorization: Bearer {secret}",
                        "stage_code": "planning",
                        "display_name": plain_provider_payload,
                        "source": f"Authorization: Bearer {secret}",
                        "fallback_used": True,
                        "fallback_reason": "schema_validation_failed",
                        "input_summary": ordinary_goal,
                        "output_summary": (
                            f"modules={plain_provider_payload}, tests=4, "
                            "title=RAG API key management"
                        ),
                        "error_message": raw_error,
                        "model_provider": plain_provider_payload,
                        "model_name": "plaincredential",
                        "duration_ms": -5,
                        "attempt_count": -4,
                        "retry_count": True,
                        "repair_count": "-2",
                    },
                },
                summary=f"planning fallback Authorization: Bearer {secret}",
                error_message=raw_error,
            )
        )
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key="review",
                agent_name=plain_provider_payload,
                status="failed",
                input_data={"headers": {"Authorization": "Bearer legacy-token"}},
                output_data={
                    "error_message": raw_error,
                    "raw_response_excerpt": "legacy-provider-response",
                },
                summary="legacy-provider-response",
                error_message=raw_error,
            )
        )
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key="retrieval",
                agent_name="MarkdownKnowledgeBase",
                status="success",
                input_data={"known_context_keys": ["rag_topic"]},
                output_data={
                    "_agent_meta": {
                        "stage_code": "retrieval",
                        "source": "rules",
                        "fallback_used": False,
                        "output_complete": True,
                        "model_provider": "https://internal.example/v1",
                        "model_name": "C:/models/qwen3.bin",
                    }
                },
                summary="deterministic retrieval",
            )
        )
        db.commit()
        task_id = task.id

    response = client.get(
        f"/api/v1/generation/tasks/{task_id}/agent-progress",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    agents = response.json()["data"]["agents"]
    agent = next(item for item in agents if item["agent_key"] == "planning")
    assert agent["contract_version"] == "1.0"
    assert agent["source"] == "unknown"
    assert agent["fallback_used"] is True
    assert agent["fallback_reason"] == "schema_validation_failed"
    assert agent["error_message"] == "schema_validation_failed"
    legacy_agent = next(item for item in agents if item["agent_key"] == "review")
    assert legacy_agent["error_message"] == "generation_failed"
    assert legacy_agent["input_summary"] == ""
    assert legacy_agent["output_summary"] == ""
    rule_agent = next(item for item in agents if item["agent_key"] == "retrieval")
    assert rule_agent["source"] == "unknown"
    assert rule_agent["fallback_used"] is False
    assert rule_agent["fallback_reason"] == ""
    assert agent["profile_weak_points"][:2] == [
        "API key rotation",
        "OAuth Authorization header",
    ]
    # Public progress must not manufacture collaboration details from a
    # malformed/untrusted payload.  The persisted issue remains visible as an
    # unresolved decision, but no inferred vote, score, or arbitration appears.
    assert agent["scores"] == []
    assert agent["votes"] == []
    assert agent["arbitration"] is None
    assert agent["decision_status"] == "unresolved"
    assert agent["evidence_status"] == "incomplete"
    assert agent["missing_fields"]
    assert agent["duration_ms"] == 0
    assert agent["attempt_count"] == 0
    assert agent["retry_count"] == 0
    assert agent["repair_count"] == 0
    rendered = response.text
    for forbidden in (
        secret,
        "hidden-progress-token",
        "nested-profile-token",
        "nested-vote",
        "legacy-token",
        ordinary_goal,
        "opaque-progress-api-key",
        "opaque-progress-camel-key",
        "opaque-progress-auth-header",
        "opaque-progress-http-headers",
        "opaque-progress-provider-payload",
        "opaque-progress-response-excerpt",
        "opaque-progress-prompt-text",
        "complete private prompt",
        "provider-private-payload",
        plain_provider_payload,
        "plaincredential",
        "https://internal.example/v1",
        "C:/models/qwen3.bin",
        "legacy-provider-response",
        r"D:\\private",
        "/home/private",
        "/data/private",
        "../private",
        r"D:private",
        r"\\server\\private",
        "input_value",
    ):
        assert forbidden not in rendered


@pytest.mark.parametrize("contract_version", [None, "0.9", True])
def test_unversioned_agent_progress_downgrades_provenance(contract_version):
    meta = {
        "stage_code": "planning",
        "source": "llm",
        "execution_mode": "live",
        "model_provider": "untrusted-provider",
        "model_name": "untrusted-model",
        "attempt_count": 4,
        "retry_count": 2,
        "repair_count": 1,
        "partial_output": True,
        "partial_recovered": True,
        "output_complete": True,
        "origin_task_id": 17,
        "origin_source": "real_llm",
        "origin_content_sha256": "a" * 64,
    }
    if contract_version is not None:
        meta["contract_version"] = contract_version
    log = AgentLog(
        task_id=1,
        agent_key="planning",
        agent_name="UntrustedAgent",
        status="success",
        output_data={"_agent_meta": meta},
    )

    progress = generation_service._agent_progress_response(log)

    assert progress["contract_version"] == "1.0"
    assert progress["stage_code"] == "planning"
    assert progress["source"] == "unknown"
    assert progress["execution_mode"] == "deterministic"
    assert progress["model_provider"] == ""
    assert progress["model_name"] == ""
    assert progress["attempt_count"] == 0
    assert progress["retry_count"] == 0
    assert progress["repair_count"] == 0
    assert progress["partial_output"] is False
    assert progress["partial_recovered"] is False
    assert progress["output_complete"] is False
    assert progress["origin_task_id"] is None
    assert progress["origin_source"] is None
    assert progress["origin_content_sha256"] is None


def test_versioned_decision_progress_exposes_only_explicit_complete_collaboration():
    log = AgentLog(
        task_id=1,
        agent_key="decision",
        agent_name="DecisionAgent",
        status="success",
        output_data={
            "_agent_meta": {
                "contract_version": "1.0",
                "stage_code": "decision",
                "source": "llm",
                "fallback_used": False,
            },
            "scores": [
                {
                    "agent_key": "review",
                    "agent_name": "Quality Audit Agent",
                    "dimensions": {"knowledge_coverage": 0.8},
                    "overall_score": 0.8,
                    "rationale": "Coverage is complete.",
                }
            ],
            "disputes": [],
            "votes": [
                {
                    "agent_key": "review",
                    "agent_name": "Quality Audit Agent",
                    "vote": "approve",
                    "vote_label": "Approved",
                    "reason": "All required checks passed.",
                    "confidence": 0.8,
                }
            ],
            "arbitration": {
                "final_action": "approve_learning",
                "action_label": "Allow learning",
                "reason": "The recorded vote and review agree.",
                "rule_basis": ["quality_gate_approved"],
                "evidence": ["review.status=approved"],
                "quality_status": "approved",
                "can_start_learning": True,
            },
            "collaboration_summary": "All recorded agents agree.",
        },
    )

    progress = generation_service._agent_progress_response(log)

    assert progress["decision_status"] == "not_applicable"
    assert progress["evidence_status"] == "complete"
    assert progress["scores"] == [
        {
            "agent_key": "review",
            "agent_name": "Quality Audit Agent",
            "dimensions": {"knowledge_coverage": 0.8},
            "overall_score": 0.8,
            "rationale": "Coverage is complete.",
        }
    ]
    assert progress["votes"] == [
        {
            "agent_key": "review",
            "agent_name": "Quality Audit Agent",
            "vote": "approve",
            "vote_label": "Approved",
            "reason": "All required checks passed.",
            "confidence": 0.8,
        }
    ]
    assert progress["arbitration"] == {
        "final_action": "approve_learning",
        "action_label": "Allow learning",
        "reason": "The recorded vote and review agree.",
        "rule_basis": ["quality_gate_approved"],
        "evidence": ["review.status=approved"],
        "quality_status": "approved",
        "can_start_learning": True,
    }


def test_failed_generation_result_uses_only_a_safe_error_code(client: TestClient):
    token = _login_user(client, username="generation-result-redaction")
    goal_id = _create_confirmed_goal(client, token)
    raw_error = (
        "ValidationError input_value={'Authorization': 'Bearer result-secret'} "
        r"File \"D:\\private\\provider.py\", line 4"
    )

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal is not None
        task = GenerationTask(
            user_id=goal.user_id,
            learning_goal_id=goal.id,
            status="failed",
            current_stage="failed",
            progress=100,
            generation_options={},
            error_message=raw_error,
        )
        db.add(task)
        db.commit()
        task_id = task.id

    response = client.get(
        f"/api/v1/generation/tasks/{task_id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "generation_failed"
    assert "result-secret" not in response.text
    assert "D:\\private" not in response.text
    assert "input_value" not in response.text


def test_generation_chat_uses_local_demo_when_llm_is_unconfigured(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/generation/chat",
        json={"message": "please make the course more project based", "history": []},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "generation-chat-no-llm-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["trace_id"] == "generation-chat-no-llm-trace-id"
    assert data["provider"] == "local-simulated"
    assert data["model"] == "course-chat-demo"
    assert data["simulated"] is True
    assert data["fallback_reason"] == "missing_config"
    assert data["reply"]


def test_generation_chat_calls_configured_llm(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client)
    monkeypatch.setenv("LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.local/v1")
    monkeypatch.setenv("LLM_MODEL", "course-chat-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://llm.local/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "course-chat-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "test-key")
    get_settings.cache_clear()
    captured: dict[str, object] = {}

    class FakeLLMClient:
        def __init__(self, *args, **kwargs):
            captured["settings_model"] = kwargs["settings"].llm_model

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return None

        async def achat_text(self, messages, *, max_tokens=None, temperature=None):
            return self.chat_text(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )

        def chat_text(self, messages, *, max_tokens=None, temperature=None):
            captured["messages"] = messages
            captured["max_tokens"] = max_tokens
            captured["temperature"] = temperature
            return "我会把课程调整为更多实操任务，并保留必要概念说明。"

    def fake_get_llm_client(*, settings, **kwargs):
        return FakeLLMClient(settings=settings)

    monkeypatch.setattr(generation_service, "get_llm_client", fake_get_llm_client)

    response = client.post(
        "/api/v1/generation/chat",
        json={
            "message": "请增加项目练习",
            "history": [
                {"role": "user", "content": "我想学 RAG"},
                {"role": "ai", "content": "可以，我先确认你的目标。"},
            ],
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["reply"] == "我会把课程调整为更多实操任务，并保留必要概念说明。"
    assert response.json()["data"]["simulated"] is False
    assert captured["settings_model"] == "course-chat-model"
    messages = captured["messages"]
    assert messages[0]["role"] == "system"
    assert messages[2] == {"role": "assistant", "content": "可以，我先确认你的目标。"}
    assert messages[-1] == {"role": "user", "content": "请增加项目练习"}


def test_generation_chat_strips_think_blocks_from_llm_reply(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client)
    monkeypatch.setenv("LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.local/v1")
    monkeypatch.setenv("LLM_MODEL", "course-chat-model")
    get_settings.cache_clear()

    class FakeLLMClient:
        async def achat_text(self, messages, *, max_tokens=None, temperature=None):
            return "<think>hidden reasoning</think>\nFinal course answer"

    def fake_get_llm_client(*, settings, **kwargs):
        return FakeLLMClient()

    monkeypatch.setattr(generation_service, "get_llm_client", fake_get_llm_client)

    response = client.post(
        "/api/v1/generation/chat",
        json={"message": "adjust the course", "history": []},
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]
    assert response.status_code == 200
    assert data["reply"] == "Final course answer"
    assert "<think>" not in data["reply"]
    assert data["simulated"] is False


def test_generation_chat_returns_error_when_configured_llm_fails(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client)
    monkeypatch.setenv("LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.local/v1")
    monkeypatch.setenv("LLM_MODEL", "course-chat-model")
    get_settings.cache_clear()

    class FailingLLMClient:
        async def achat_text(self, messages, *, max_tokens=None, temperature=None):
            raise LLMClientError("provider unavailable")

    def fake_get_llm_client(*, settings, **kwargs):
        return FailingLLMClient()

    monkeypatch.setattr(generation_service, "get_llm_client", fake_get_llm_client)

    response = client.post(
        "/api/v1/generation/chat",
        json={"message": "adjust the course", "history": []},
        headers={"Authorization": f"Bearer {token}"},
    )

    body = response.json()
    assert response.status_code == 503
    assert body["message"] == "本地大模型暂时不可用，请检查 Ollama 服务、模型名称或后端环境变量"


def test_review_status_from_audit_rejects_high_risk():
    output = {
        "audit": {
            "audit_status": "warning",
            "risk_level": "high",
            "should_regenerate": False,
        },
        "review_status": "warning",
        "risk_level": "high",
    }

    assert mock_orchestrator._review_status_from_audit(output["audit"]) == "rejected"
    assert "不通过" in mock_orchestrator._review_stage_summary(
        {**output, "review_status": "rejected"}
    )


def test_generate_chapter_contents_marks_fast_and_full_modes(monkeypatch):
    monkeypatch.setattr(
        mock_orchestrator.CourseContentAgent,
        "generate",
        lambda _self, payload: mock_orchestrator.generate_course_content_by_rules(payload),
    )
    course = Course(
        user_id=1,
        title="Python爬虫入门：完成一次简单爬虫测试",
        domain="编程",
        topic="Python爬虫",
        difficulty="入门",
        summary="完成一次简单爬虫测试。",
        status="published",
    )
    chapter_refs = [
        {
            "chapter_id": "chapter-1-1",
            "order": 1,
            "module_index": 1,
            "chapter_index": 1,
            "module_title": "环境准备",
            "chapter_title": "Python 爬虫环境准备",
            "chapter_goal": "产出可运行的爬虫项目目录",
            "key_points": ["Python 环境", "pip", "项目目录"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        },
        {
            "chapter_id": "chapter-1-2",
            "order": 2,
            "module_index": 1,
            "chapter_index": 2,
            "module_title": "环境准备",
            "chapter_title": "HTTP 请求与网页响应",
            "chapter_goal": "产出一次手动请求分析记录",
            "key_points": ["HTTP", "状态码", "响应内容"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        },
    ]

    fast_contents = mock_orchestrator._generate_chapter_contents(
        course=course,
        chapter_refs=chapter_refs,
        diagnosis={},
        generation_mode="fast",
    )
    full_contents = mock_orchestrator._generate_chapter_contents(
        course=course,
        chapter_refs=chapter_refs,
        diagnosis={},
        generation_mode="full",
    )

    assert [content["content_type"] for content in fast_contents] == ["full", "summary"]
    assert [content["content_type"] for content in full_contents] == ["full", "full"]
    assert fast_contents[1]["source"] == "fallback"
    assert fast_contents[1]["fallback_used"] is True
    assert fast_contents[1]["fallback_reason"] == "summary_generated_by_rules"


def test_generate_chapter_contents_progressive_callback_drains_in_order(monkeypatch):
    """Progressive path hands chapters to the callback in planning order even
    when a later chapter's LLM work finishes first (ordered draining keeps
    slide_no assignment aligned with chapter order)."""
    import time

    def fake_page_level(self, payload):
        content = mock_orchestrator.generate_course_content_by_rules(payload)
        if payload["chapter_title"].startswith("HTTP"):
            return content  # chapter 2 completes immediately
        time.sleep(0.2)  # chapter 1 finishes last
        return content

    monkeypatch.setattr(
        mock_orchestrator.CourseContentAgent,
        "generate_page_level",
        fake_page_level,
    )
    course = Course(
        user_id=1,
        title="Python爬虫入门：完成一次简单爬虫测试",
        domain="编程",
        topic="Python爬虫",
        difficulty="入门",
        summary="完成一次简单爬虫测试。",
        status="published",
    )
    chapter_refs = [
        {
            "chapter_id": "chapter-1-1",
            "order": 1,
            "module_index": 1,
            "chapter_index": 1,
            "module_title": "环境准备",
            "chapter_title": "Python 爬虫环境准备",
            "chapter_goal": "产出可运行的爬虫项目目录",
            "key_points": ["Python 环境", "pip", "项目目录"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        },
        {
            "chapter_id": "chapter-1-2",
            "order": 2,
            "module_index": 1,
            "chapter_index": 2,
            "module_title": "环境准备",
            "chapter_title": "HTTP 请求与网页响应",
            "chapter_goal": "产出一次手动请求分析记录",
            "key_points": ["HTTP", "状态码", "响应内容"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        },
    ]

    seen_orders: list[int] = []
    contents = mock_orchestrator._generate_chapter_contents(
        course=course,
        chapter_refs=chapter_refs,
        diagnosis={},
        generation_mode="full",
        on_chapter_completed=lambda content: seen_orders.append(content["order"]),
    )

    assert seen_orders == [1, 2]
    assert [content["order"] for content in contents] == [1, 2]
    assert contents[0]["chapter_title"] == "Python 爬虫环境准备"
    assert contents[1]["chapter_title"] == "HTTP 请求与网页响应"


def test_generation_mode_defaults_project_fast_for_practical_goal():
    task = GenerationTask(user_id=1, generation_options={})
    goal = LearningGoal(
        user_id=1,
        raw_input="我想学习Python爬虫，并完成一次简单的爬虫测试",
        topic="Python爬虫",
        target_depth="中级",
        intent_type="项目实操",
        confirmed=True,
    )

    assert mock_orchestrator._generation_mode(task, goal=goal, context={}) == "project_fast"


def test_project_fast_expands_rag_anchor_chapters_and_marks_bounded_full_set(monkeypatch):
    monkeypatch.setattr(
        mock_orchestrator.CourseContentAgent,
        "generate_page_level",
        lambda _self, payload: mock_orchestrator.generate_course_content_by_rules(payload),
    )
    goal = LearningGoal(
        user_id=1,
        raw_input="我想学习RAG应用技术，并完成知识库问答demo",
        topic="RAG应用技术",
        target_depth="中级",
        intent_type="项目实操",
        confirmed=True,
    )
    course = Course(
        user_id=1,
        title="RAG应用技术项目课",
        domain="AI 应用开发",
        topic="RAG应用技术",
        difficulty="中级",
        summary="完成知识库问答 demo。",
        status="published",
    )
    chapter_refs = [
        {
            "chapter_id": f"chapter-{index}-1",
            "order": index,
            "module_index": index,
            "chapter_index": 1,
            "module_title": f"模块 {index}",
            "chapter_title": f"章节 {index}",
            "chapter_goal": "完成章节目标",
            "key_points": ["RAG"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        }
        for index in range(1, 6)
    ]

    adapted_refs = mock_orchestrator._adapt_chapter_refs_for_generation(
        goal=goal,
        course=course,
        chapter_refs=chapter_refs,
        generation_mode="project_fast",
    )
    contents = mock_orchestrator._generate_chapter_contents(
        course=course,
        chapter_refs=adapted_refs,
        diagnosis={},
        generation_mode="project_fast",
    )

    assert [ref["chapter_title"] for ref in adapted_refs[:4]] == [
        "环境搭建与 RAG 基础",
        "核心实现：文档处理与向量检索",
        "前后端接口与问答页面",
        "测试验收与效果优化",
    ]
    # project_fast keeps a bounded full set (PROJECT_FAST_FULL_CHAPTERS);
    # anchor expansion fills metadata for the first four refs but only the
    # bounded prefix is generated as full chapters, the rest are summaries.
    bounded_full = mock_orchestrator.PROJECT_FAST_FULL_CHAPTERS
    assert [content["content_type"] for content in contents] == [
        "full" if index < bounded_full else "summary"
        for index in range(len(contents))
    ]
    assert all(content["difficulty"] == "中级" for content in contents[:bounded_full])


def test_full_generation_prioritizes_project_key_chapters_instead_of_all_ten(monkeypatch):
    def fake_generate(_self, payload):
        result = mock_orchestrator.generate_course_content_by_rules(payload)
        result["source"] = "llm"
        result["fallback_used"] = False
        result.pop("fallback_reason", None)
        return result

    monkeypatch.setattr(
        mock_orchestrator.CourseContentAgent,
        "generate_page_level",
        fake_generate,
    )

    goal = LearningGoal(
        user_id=1,
        raw_input="我想学习RAG应用技术，并完成知识库问答demo",
        topic="RAG应用技术",
        target_depth="中级",
        intent_type="项目实操",
        confirmed=True,
    )
    course = Course(
        user_id=1,
        title="RAG应用技术项目课",
        domain="AI 应用开发",
        topic="RAG应用技术",
        difficulty="中级",
        summary="完成知识库问答 demo。",
        status="published",
    )
    chapter_refs = [
        {
            "chapter_id": f"chapter-{index}-1",
            "order": index,
            "module_index": index,
            "chapter_index": 1,
            "module_title": f"模块 {index}",
            "chapter_title": f"章节 {index}",
            "chapter_goal": "完成章节目标",
            "key_points": ["RAG"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        }
        for index in range(1, 11)
    ]

    adapted_refs = mock_orchestrator._adapt_chapter_refs_for_generation(
        goal=goal,
        course=course,
        chapter_refs=chapter_refs,
        generation_mode="full",
    )
    contents = mock_orchestrator._generate_chapter_contents(
        course=course,
        chapter_refs=adapted_refs,
        diagnosis={},
        generation_mode="full",
    )

    full_contents = [content for content in contents if content["content_type"] == "full"]
    summary_contents = [content for content in contents if content["content_type"] == "summary"]
    full_title_blob = " ".join(content["chapter_title"] for content in full_contents)

    assert len(contents) == 10
    bounded_full = mock_orchestrator.PROJECT_FAST_FULL_CHAPTERS
    assert len(full_contents) == bounded_full
    assert len(summary_contents) == len(contents) - bounded_full
    # Priority selection must prefer the anchor-merged project key chapters
    # (environment setup, core implementation) over later generic chapters.
    assert "环境" in full_title_blob
    assert "核心" in full_title_blob
    assert "章节 10" not in full_title_blob
    assert all(content["lecture_notes"]["body"] for content in contents)
    assert all(content["slide_outline"] for content in contents)
    assert all(content["hands_on_guide"]["steps"] for content in contents)


def test_adapt_chapter_refs_honors_frozen_outline_over_project_anchors():
    # Gap 1 regression: when the planning was replayed from a user-confirmed
    # frozen outline, _adapt_chapter_refs_for_generation must keep the frozen
    # chapter structure instead of overwriting it with hard-coded project
    # anchor chapters. The goal mentions "python" and targets "full" mode,
    # which previously triggered the canned 爬虫 anchor overwrite drift.
    goal = LearningGoal(
        user_id=1,
        raw_input="我想系统学习 Python 数据分析，能独立完成销售数据清洗、透视分析和可视化报表",
        topic="Python数据分析",
        target_depth="中级",
        intent_type="项目实操",
        confirmed=True,
    )
    course = Course(
        user_id=1,
        title="Python数据分析系统课程",
        domain="数据分析",
        topic="Python数据分析",
        difficulty="中级",
        summary="完成销售数据清洗与透视分析报表。",
        status="published",
    )
    frozen_chapter_refs = [
        {
            "chapter_id": f"chapter-{index}-1",
            "order": index,
            "module_index": index,
            "chapter_index": 1,
            "module_title": f"数据分析模块 {index}",
            "chapter_title": f"数据分析之{title}",
            "chapter_goal": "完成章节目标",
            "key_points": ["pandas"],
            "difficulty": "入门",
            "estimated_minutes": 40,
        }
        for index, title in enumerate(
            ["数据清洗", "透视分析", "可视化报表", "综合实战"], start=1
        )
    ]

    adapted_refs = mock_orchestrator._adapt_chapter_refs_for_generation(
        goal=goal,
        course=course,
        chapter_refs=frozen_chapter_refs,
        generation_mode="full",
        honor_frozen_outline=True,
    )

    # The locked structure must survive: no drift to canned 爬虫 anchor titles.
    assert [ref["chapter_title"] for ref in adapted_refs] == [
        "数据分析之数据清洗",
        "数据分析之透视分析",
        "数据分析之可视化报表",
        "数据分析之综合实战",
    ]
    assert [ref["module_title"] for ref in adapted_refs] == [
        "数据分析模块 1",
        "数据分析模块 2",
        "数据分析模块 3",
        "数据分析模块 4",
    ]


def test_prepare_course_generation_wiring_honors_frozen_outline():
    # Gap 1 runtime wiring regression: _prepare_course_generation must pass the
    # frozen-outline signal through so that generation uses the frozen "数据分析"
    # chapters and not the canned crawl anchors (goal mentions "python").
    # Uses a chapter_generator stub to stay fast and deterministic (no LLM/DB).
    goal = LearningGoal(
        user_id=1,
        raw_input="我想系统学习 Python 数据分析，能独立完成销售数据清洗、透视分析和可视化报表",
        topic="Python数据分析",
        target_depth="中级",
        intent_type="项目实操",
        confirmed=True,
    )
    task = GenerationTask(
        user_id=1,
        generation_options={"generation_mode": "full", "course_variant": "personal"},
    )
    planning = {
        "course_title": "Python数据分析系统课程",
        "course_summary": "掌握销售数据清洗、透视分析与可视化报表。",
        "target_audience": "希望系统学习数据分析的学习者",
        "planning_replayed_from_frozen_outline": True,
        "modules": [
            {
                "module_title": "数据分析基础",
                "module_index": 1,
                "chapters": [
                    {
                        "chapter_index": 1,
                        "chapter_title": "销售数据清洗实战",
                        "chapter_goal": "掌握缺失值与异常值清洗方法",
                        "key_points": ["数据清洗", "pandas"],
                        "difficulty": "入门",
                        "estimated_minutes": 45,
                    },
                    {
                        "chapter_index": 2,
                        "chapter_title": "透视分析与数据聚合",
                        "chapter_goal": "掌握透视表与聚合统计",
                        "key_points": ["透视分析", "数据聚合"],
                        "difficulty": "中级",
                        "estimated_minutes": 50,
                    },
                    {
                        "chapter_index": 3,
                        "chapter_title": "销售数据可视化实战",
                        "chapter_goal": "掌握图表绘制与洞察",
                        "key_points": ["可视化", "matplotlib"],
                        "difficulty": "中级",
                        "estimated_minutes": 50,
                    },
                ],
            }
        ],
    }
    context = {"planning": planning, "diagnosis": {}, "retrieval": {}}
    captured: dict[str, Any] = {}

    def stub_chapter_generator(*, course, chapter_refs, diagnosis, generation_mode):
        captured["chapter_refs"] = [dict(reference) for reference in chapter_refs]
        return [
            {
                "chapter_id": reference["chapter_id"],
                "chapter_title": reference["chapter_title"],
            }
            for reference in chapter_refs
        ]

    mock_orchestrator._prepare_course_generation(
        task=task,
        goal=goal,
        context=context,
        chapter_generator=stub_chapter_generator,
    )

    titles = [ref["chapter_title"] for ref in captured["chapter_refs"]]
    assert titles == [
        "销售数据清洗实战",
        "透视分析与数据聚合",
        "销售数据可视化实战",
    ]
    # No canned crawl-anchor drift.
    blob = " ".join(titles)
    assert "爬虫" not in blob and "requests" not in blob.lower() and "BeautifulSoup" not in blob


def test_knowledge_grounding_text_production_and_prompt_injection():
    # Gap 2: retrieved chunk原文 must be turned into a writing basis and the
    # page-level prompt must actually inject it; empty basis stays ungrounded.
    from app.agents.course_content_page_parts import build_page_user_prompt
    from app.schemas.course_content import CourseContentRequest

    # 1) _knowledge_grounding_text renders source/heading/excerpt, empty→"".
    ref = {
        "knowledge_references": [
            {
                "chunk_id": "c1",
                "source_path": "销售分析.md",
                "heading_path": "缺失值处理",
                "excerpt": "缺失值应结合字段业务含义处理，先探查缺失比例再选用删除或填充。",
            }
        ]
    }
    basis = mock_orchestrator._knowledge_grounding_text(ref)
    assert "销售分析.md" in basis
    assert "缺失比例" in basis
    assert mock_orchestrator._knowledge_grounding_text({}) == ""
    assert mock_orchestrator._knowledge_grounding_text(None) == ""

    # 2) build_page_user_prompt injects the basis as grounding context.
    grounded = CourseContentRequest.model_validate(
        {
            "course_title": "数据分析课",
            "module_title": "模块一",
            "chapter_title": "数据清洗",
            "chapter_goal": "掌握缺失值清洗",
            "key_points": ["清洗"],
            "difficulty": "中级",
            "knowledge_grounding": basis,
        }
    )
    prompt = build_page_user_prompt(
        grounded, point="清洗", index=1, total=2, others=["透视"]
    )
    assert "知识库" in prompt and "缺失比例" in prompt
    assert "不得凭空编造" in prompt

    # 3) No basis → no grounding block (honest knowledge-gap degradation).
    ungrounded = CourseContentRequest.model_validate(
        {
            "course_title": "数据分析课",
            "module_title": "模块一",
            "chapter_title": "数据清洗",
            "chapter_goal": "掌握缺失值清洗",
            "key_points": ["清洗"],
            "difficulty": "中级",
        }
    )
    plain = build_page_user_prompt(
        ungrounded, point="清洗", index=1, total=2, others=["透视"]
    )
    assert "不得凭空编造" not in plain


def test_quality_correction_status_does_not_report_false_success():
    status = mock_orchestrator._quality_correction_status(
        plan={"should_retry": True},
        data_changed=False,
        final_review_status="rejected",
        final_risk_level="high",
        repeated_high_issue=False,
    )

    assert status != "success"
    assert status == "skipped"


def test_quality_correction_returns_skipped_for_passed_low_risk(client: TestClient):
    goal = LearningGoal(
        user_id=1,
        raw_input="learn stable JSON output",
        topic="JSON",
        confirmed=True,
    )
    task = GenerationTask(user_id=1, status="running", generation_options={})

    with TestingSessionLocal() as db:
        result = mock_orchestrator._run_quality_correction_if_needed(
            db,
            task=task,
            goal=goal,
            context={},
            initial_audit={
                "audit_status": "pass",
                "risk_level": "low",
                "should_regenerate": False,
                "issues": [],
            },
            initial_review_status="passed",
        )

    assert result["triggered"] is False
    assert result["status"] == "skipped"
    assert result["final_review_status"] == "passed"


def test_decision_stage_enables_llm_when_provider_is_configured(
    monkeypatch: pytest.MonkeyPatch,
):
    configured: dict[str, bool] = {}

    class CapturingDecisionAgent:
        def __init__(self, *, use_llm: bool = False) -> None:
            configured["use_llm"] = use_llm

        def decide(self, payload: dict[str, object]) -> dict[str, object]:
            return {"source": "llm", "payload_received": bool(payload)}

    monkeypatch.setattr(mock_orchestrator, "_llm_configured", lambda: True)
    monkeypatch.setattr(mock_orchestrator, "DecisionAgent", CapturingDecisionAgent)
    goal = LearningGoal(
        user_id=1,
        raw_input="Build a RAG knowledge-base Q&A API",
        topic="RAG",
        confirmed=True,
    )

    result = mock_orchestrator._run_decision(
        None,  # type: ignore[arg-type]
        GenerationTask(user_id=1, status="running", generation_options={}),
        goal,
        {"review": {"audit": {"risk_level": "low"}}},
    )

    assert configured["use_llm"] is True
    assert result["source"] == "llm"


@pytest.mark.parametrize("stage_key", ["course_generation", "practice_test"])
def test_stage_fallback_detects_any_nested_chapter_fallback(stage_key: str):
    output = {
        "source": "llm",
        "fallback_used": False,
        "items": [
            {"source": "llm", "fallback_used": False},
            {
                "source": "fallback",
                "fallback_used": True,
                "fallback_reason": "partial_output_incomplete",
            },
        ],
    }

    assert mock_orchestrator._stage_fallback_used(stage_key, output) is True


def test_content_stage_treats_design_intended_summary_as_non_fallback():
    # Design-intended summary chapters (bounded full set + rule summaries for
    # the rest) must not mark the whole course_generation stage as fallback.
    output = {
        "chapter_contents": [
            {"content_type": "full", "source": "llm", "fallback_used": False},
            {
                "content_type": "summary",
                "source": "rules",
                "fallback_used": True,
                "fallback_reason": "summary_generated_by_rules",
            },
        ]
    }

    assert mock_orchestrator._stage_fallback_used("course_generation", output) is False


def test_content_stage_treats_failed_full_chapter_as_fallback():
    output = {
        "chapter_contents": [
            {"content_type": "full", "source": "rules", "fallback_used": True},
            {"content_type": "summary", "source": "rules", "fallback_used": False},
        ]
    }

    assert mock_orchestrator._stage_fallback_used("course_generation", output) is True
    assert mock_orchestrator._stage_source(
        "course_generation",
        output,
        fallback_used=True,
    ) == "fallback"


def test_courseware_topup_keeps_llm_chapter_source_honest():
    content = {
        "chapter_title": "RAG 检索",
        "intro": "本章介绍检索。",
        "summary": "完成检索链路。",
        "learning_objectives": ["理解检索", "完成验证"],
        "sections": [],
        "hands_on_task": {},
        "slide_outline": [],
        "source": "llm",
        "fallback_used": False,
    }

    slides = mock_orchestrator._slides_from_chapter_content(content, formal=True)

    # Slide-outline top-up is presentation-layer only: a fully-LLM chapter
    # must keep its honest source/fallback flags (Plan 4.4 fallback rate).
    assert len(slides) >= 4
    assert content["source"] == "llm"
    assert content["fallback_used"] is False
    assert "courseware_outline_rules_topup" in (
        content.get("generation_events") or []
    )
    assert "fallback_reason" not in content


def test_review_fallback_does_not_absorb_separately_logged_correction_fallback():
    output = {
        "audit": {"source": "llm", "fallback_used": False},
        "quality_correction": {
            "source": "fallback",
            "fallback_used": True,
            "fallback_reason": "partial_output_incomplete",
        },
    }

    assert mock_orchestrator._stage_fallback_used("review", output) is False


def test_quality_correction_owns_nested_traces_and_persists_full_contract_meta(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    plan = {
        "revision_round": 1,
        "should_retry": True,
        "stop_reason": "",
        "target_agents": ["practice_test"],
        "correction_reason": "assessment needs regeneration",
        "actions": [
            {
                "agent": "practice_test",
                "action": "regenerate_assessment",
                "target_chapters": [1],
                "requirements": ["cover the full chapter"],
            }
        ],
        "expected_change": {"assessment_coverage_required": True},
    }
    monkeypatch.setattr(
        mock_orchestrator,
        "_build_quality_correction_plan",
        lambda **kwargs: plan,
    )

    def regenerate(*args, **kwargs):
        llm_service._record_llm_trace(
            provider="test-provider",
            model="test-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="length",
            partial_output=True,
            output_complete=False,
            error_code="partial_output_incomplete",
        )
        return {
            "assessment": {
                "assessment_coverage": {
                    "full_chapters": 1,
                    "covered_chapters": 1,
                    "summary_chapters": 0,
                },
                "source": "fallback",
                "fallback_used": True,
                "fallback_reason": "partial_output_incomplete",
            },
            "assessment_coverage": {
                "full_chapters": 1,
                "covered_chapters": 1,
                "summary_chapters": 0,
            },
            "fallback_used": True,
            "fallback_reason": "partial_output_incomplete",
        }

    monkeypatch.setattr(mock_orchestrator, "_generate_assessment_resources", regenerate)
    def final_audit(**kwargs):
        llm_service._record_llm_trace(
            provider="audit-provider",
            model="audit-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
        )
        return {
            "audit_status": "pass",
            "risk_level": "low",
            "issues": [],
            "source": "llm",
            "fallback_used": False,
        }

    monkeypatch.setattr(mock_orchestrator, "_audit_course_quality", final_audit)

    outer_review_traces: list[dict[str, object]] = []
    trace_token = llm_service.activate_llm_trace_collection(outer_review_traces)
    try:
        with TestingSessionLocal() as db:
            goal = LearningGoal(
                user_id=1,
                raw_input="Build a RAG knowledge-base Q&A API",
                topic="RAG",
                confirmed=True,
            )
            db.add(goal)
            db.flush()
            task = GenerationTask(
                user_id=1,
                learning_goal_id=goal.id,
                status="running",
                generation_options={},
            )
            db.add(task)
            db.flush()
            context = {
                "course_generation": {
                    "chapter_contents": [
                        {
                            "chapter_id": "chapter-1",
                            "chapter_title": "RAG retrieval",
                            "content_type": "full",
                        }
                    ]
                },
                "practice_test": {
                    "assessment": {
                        "assessment_coverage": {
                            "full_chapters": 1,
                            "covered_chapters": 0,
                            "summary_chapters": 0,
                        }
                    }
                },
            }

            result = mock_orchestrator._run_quality_correction_if_needed(
                db,
                task=task,
                goal=goal,
                context=context,
                initial_audit={
                    "audit_status": "failed",
                    "risk_level": "high",
                    "issues": [
                        {
                            "issue_type": "assessment_coverage_incomplete",
                            "severity": "high",
                            "location": "assessment",
                            "description": "coverage incomplete",
                            "suggestion": "regenerate",
                            "requires_regeneration": True,
                        }
                    ],
                },
                initial_review_status="rejected",
                course=Course(
                    user_id=1,
                    title="RAG",
                    domain="AI",
                    topic="RAG",
                    status="draft",
                ),
                persist_artifacts=False,
            )
            correction_log = db.scalar(
                select(AgentLog).where(AgentLog.agent_key == "quality_correction")
            )
    finally:
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["status"] == "success"
    assert len(outer_review_traces) == 1
    assert outer_review_traces[0]["provider"] == "audit-provider"
    assert correction_log is not None
    meta = correction_log.output_data["_agent_meta"]
    assert meta["contract_version"] == "1.0"
    assert meta["stage_code"] == "correction"
    assert meta["execution_mode"] == "live"
    assert meta["source"] == "rule_fallback"
    assert meta["fallback_used"] is True
    assert meta["attempt_count"] == 1
    assert meta["partial_output"] is True
    assert meta["output_complete"] is True
    assert meta["contributes_to_result"] is True


def test_agent_meta_cannot_claim_llm_without_provider_trace():
    now = datetime.now(timezone.utc)

    meta = mock_orchestrator._agent_meta(
        stage_key="quality_correction",
        input_data={"task_id": 1},
        output={"source": "llm", "fallback_used": False},
        started_at=now,
        ended_at=now,
        llm_traces=[],
    )

    assert meta["stage_code"] == "correction"
    assert meta["source"] == "unknown"
    assert meta["model_provider"] == ""
    assert meta["model_name"] == ""
    assert meta["attempt_count"] == 0
    assert meta["output_complete"] is False


def test_review_meta_accepts_final_llm_audit_after_earlier_partial_trace():
    now = datetime.now(timezone.utc)

    meta = mock_orchestrator._agent_meta(
        stage_key="review",
        input_data={"task_id": 1},
        output={
            "audit": {"source": "llm", "fallback_used": False},
            "review_status": "warning",
        },
        started_at=now,
        ended_at=now,
        llm_traces=[
            {
                "provider": "audit-provider",
                "model": "audit-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": True,
                "partial_recovered": False,
                "output_complete": False,
            },
            {
                "provider": "audit-provider",
                "model": "audit-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 1,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": False,
            },
            {
                "provider": "audit-provider",
                "model": "audit-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
            },
        ],
    )

    assert meta["stage_code"] == "review"
    assert meta["source"] == "llm"
    assert meta["model_provider"] == "audit-provider"
    assert meta["model_name"] == "audit-model"
    assert meta["attempt_count"] == 3
    assert meta["repair_count"] == 1
    assert meta["partial_output"] is True
    assert meta["partial_recovered"] is True
    assert meta["output_complete"] is True


def test_review_meta_rejects_llm_claim_when_final_audit_trace_incomplete():
    now = datetime.now(timezone.utc)

    meta = mock_orchestrator._agent_meta(
        stage_key="review",
        input_data={"task_id": 1},
        output={
            "audit": {"source": "llm", "fallback_used": False},
            "review_status": "warning",
        },
        started_at=now,
        ended_at=now,
        llm_traces=[
            {
                "provider": "audit-provider",
                "model": "audit-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
            },
            {
                "provider": "audit-provider",
                "model": "audit-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": True,
                "partial_recovered": False,
                "output_complete": False,
            },
        ],
    )

    assert meta["stage_code"] == "review"
    assert meta["source"] == "unknown"
    assert meta["model_provider"] == ""
    assert meta["model_name"] == ""
    assert meta["output_complete"] is False


def test_required_llm_stage_rule_output_is_explicit_fallback():
    now = datetime.now(timezone.utc)

    meta = mock_orchestrator._agent_meta(
        stage_key="course_planning",
        input_data={"task_id": 1},
        output={"source": "rules", "fallback_used": False},
        started_at=now,
        ended_at=now,
        llm_traces=[],
    )

    assert meta["stage_code"] == "planning"
    assert meta["source"] == "rule_fallback"
    assert meta["fallback_used"] is True
    assert meta["fallback_reason"] == "rule_fallback"
    assert meta["output_complete"] is True


def test_deterministic_correction_meta_cannot_hide_unrecovered_provider_partial():
    now = datetime.now(timezone.utc)
    meta = mock_orchestrator._agent_meta(
        stage_key="quality_correction",
        input_data={"task_id": 1},
        output={"source": "rules", "fallback_used": False},
        started_at=now,
        ended_at=now,
        llm_traces=[
            {
                "provider": "test-provider",
                "model": "test-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": True,
                "partial_recovered": False,
                "output_complete": False,
            }
        ],
    )

    assert meta["source"] == "deterministic"
    assert meta["partial_output"] is True
    assert meta["partial_recovered"] is False
    assert meta["output_complete"] is False


def test_rule_only_quality_correction_is_persisted_as_deterministic(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    plan = {
        "revision_round": 1,
        "should_retry": True,
        "stop_reason": "",
        "target_agents": ["practice_test"],
        "correction_reason": "assessment coverage",
        "actions": [
            {
                "agent": "practice_test",
                "action": "regenerate_assessment",
                "target_chapters": [1],
                "requirements": ["cover chapter"],
            }
        ],
        "expected_change": {"assessment_coverage_required": True},
    }
    monkeypatch.setattr(
        mock_orchestrator,
        "_build_quality_correction_plan",
        lambda **kwargs: plan,
    )
    correction_output = {
            "assessment": {
                "source": "rules",
                "fallback_used": False,
                "assessment_coverage": {
                    "full_chapters": 1,
                    "covered_chapters": 1,
                    "summary_chapters": 0,
                },
            },
            "assessment_coverage": {
                "full_chapters": 1,
                "covered_chapters": 1,
                "summary_chapters": 0,
            },
        }
    monkeypatch.setattr(
        mock_orchestrator,
        "_generate_grounded_phase4_rag_assessment_resource",
        lambda *args, evidence_trace, **kwargs: (
            correction_output,
            evidence_trace,
        ),
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_audit_course_quality",
        lambda **kwargs: {
            "audit_status": "pass",
            "risk_level": "low",
            "issues": [],
            "source": "rules",
            "fallback_used": False,
        },
    )

    with TestingSessionLocal() as db:
        goal = LearningGoal(
            user_id=1,
            raw_input="Build a RAG knowledge-base Q&A API",
            topic="RAG",
            confirmed=True,
        )
        db.add(goal)
        db.flush()
        task = GenerationTask(
            user_id=1,
            learning_goal_id=goal.id,
            status="running",
            generation_options={
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        db.add(task)
        db.flush()
        evidence_trace = GenerationEvidenceTrace.start(
            task_id=task.id,
            execution_id=f"task:{task.id}:test-quality-correction",
            retrieval_identity_set=("test-retrieval",),
        )
        result, returned_trace = mock_orchestrator._run_quality_correction_if_needed(
            db,
            task=task,
            goal=goal,
            context={
                "course_generation": {
                    "chapter_contents": [
                        {
                            "chapter_id": "chapter-1",
                            "chapter_title": "RAG",
                            "content_type": "full",
                        }
                    ]
                },
                "practice_test": {
                    "assessment": {
                        "assessment_coverage": {
                            "full_chapters": 1,
                            "covered_chapters": 0,
                            "summary_chapters": 0,
                        }
                    }
                },
            },
            initial_audit={
                "audit_status": "failed",
                "risk_level": "high",
                "issues": [
                    {
                        "issue_type": "assessment_coverage_incomplete",
                        "severity": "high",
                        "requires_regeneration": True,
                    }
                ],
            },
            initial_review_status="rejected",
            course=Course(
                user_id=1,
                title="RAG",
                domain="AI",
                topic="RAG",
                status="draft",
            ),
            persist_artifacts=False,
            evidence_trace=evidence_trace,
        )
        correction_log = db.scalar(
            select(AgentLog).where(AgentLog.agent_key == "quality_correction")
        )

    assert returned_trace is evidence_trace
    assert result["source"] == "rules"
    assert correction_log is not None
    _assert_formal_rag_logs_are_audit_only(
        [correction_log],
        expected_segment="beginner",
    )
    meta = correction_log.output_data["_agent_meta"]
    assert meta["source"] == "deterministic"
    assert meta["attempt_count"] == 0
    assert meta["model_provider"] == ""
    assert meta["model_name"] == ""
    assert meta["output_complete"] is True
    assert meta["contributes_to_result"] is True


def test_formal_rag_finalizer_preserves_failed_quality_correction_audit(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        goal = LearningGoal(
            user_id=1,
            raw_input="学习 RAG",
            domain="AI",
            topic="RAG",
            target_depth="入门",
            confirmed=True,
        )
        db.add(goal)
        db.flush()
        task = GenerationTask(
            user_id=1,
            learning_goal_id=goal.id,
            status="running",
            generation_options={
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        db.add(task)
        db.flush()
        input_summary = RagAuditInputSummary(
            learner_segment="beginner",
            task_id=task.id,
            input_character_count=len(goal.raw_input),
            requested_resource_count=1,
        )
        failed_audit = RagAgentAuditRecord.model_validate(
            {
                "input_summary": input_summary.model_dump(mode="json"),
                "resource_source": "rule_fallback",
                "schema_validation": {
                    "status": "failed",
                    "errors": ["quality_correction_failed"],
                },
                "audit_events": ["fallback", "rejected"],
            }
        )
        log = AgentLog(
            task_id=task.id,
            agent_key="quality_correction",
            agent_name="质量修正 Agent",
            status="failed",
            input_data=input_summary.model_dump(mode="json"),
            output_data={
                **failed_audit.model_dump(mode="json"),
                "_agent_meta": {
                    "source": "deterministic",
                    "input_summary": "formal RAG audit input summary",
                    "output_summary": "formal RAG audit record",
                    "error_message": "formal_rag_stage_failed",
                },
            },
        )
        db.add(log)
        db.flush()

        mock_orchestrator._finalize_phase4_resource_audit_logs(
            db,
            task=task,
            goal=goal,
            context={},
            package=build_rule_rag_package("beginner"),
            quality_status="approved",
            generation_source={},
        )
        db.flush()
        db.refresh(log)

    audit = RagAgentAuditRecord.model_validate(
        {
            key: value
            for key, value in log.output_data.items()
            if key != "_agent_meta"
        }
    )
    assert log.status == "failed"
    assert audit.schema_validation.status == "failed"
    assert audit.schema_validation.errors == ["quality_correction_failed"]
    assert audit.audit_events == ["fallback", "rejected"]
    assert "persisted" not in audit.audit_events


def _assert_formal_rag_logs_are_audit_only(
    logs: list[AgentLog],
    *,
    expected_segment: str,
) -> None:
    forbidden_business_keys = {
        "raw_input",
        "diagnosis",
        "profile_diagnosis_result",
        "retrieved_chunks",
        "knowledge_insufficient",
        "decision",
        "arbitration",
        "scores",
        "votes",
        "chapters",
        "chapter_contents",
        "practice_tasks",
        "quiz_questions",
        "short_answer_questions",
        "reference_answer",
        "review_summary",
        "report",
    }
    for log in logs:
        if log.agent_key == "evidence_sidecar":
            assert set(log.input_data or {}) == {"policy"}
            EvidenceSidecarPolicy.model_validate(log.input_data["policy"])
            assert set(log.output_data or {}) == {
                "evidence_sidecar",
                "_evidence_sidecar_meta",
            }
            EvidenceSidecar.model_validate(log.output_data["evidence_sidecar"])
            assert log.output_data["_evidence_sidecar_meta"] == {
                "contract_version": "phase6.evidence-sidecar.v1",
                "deterministic": True,
                "contributes_to_result": False,
                "attempt_count": 0,
                "retry_count": 0,
                "repair_count": 0,
                "physical_dispatch_count": 0,
                "fallback_used": False,
                "synthetic_trace": False,
            }
            continue
        input_summary = RagAuditInputSummary.model_validate(log.input_data)
        assert input_summary.learner_segment == expected_segment
        output = dict(log.output_data or {})
        meta = output.pop("_agent_meta")
        assert isinstance(meta, dict)
        audit = RagAgentAuditRecord.model_validate(output)
        assert audit.input_summary == input_summary
        assert audit.schema_validation.status in {"passed", "failed"}
        assert set(log.output_data) == {
            "contract_version",
            "input_summary",
            "resource_source",
            "schema_validation",
            "audit_events",
            "_agent_meta",
        }
        serialized = json.dumps(
            {"input_data": log.input_data, "output_data": log.output_data},
            ensure_ascii=False,
        )
        assert "knowledge_insufficient" not in serialized
        assert "retrieved_chunks" not in serialized
        assert "chapter_contents" not in serialized
        assert forbidden_business_keys.isdisjoint(
            _nested_mapping_keys(log.input_data)
            | _nested_mapping_keys(log.output_data)
        )


def _nested_mapping_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        return {
            *(str(key) for key in value),
            *(
                key
                for item in value.values()
                for key in _nested_mapping_keys(item)
            ),
        }
    if isinstance(value, list):
        return {
            key
            for item in value
            for key in _nested_mapping_keys(item)
        }
    return set()


def test_quality_correction_expands_summary_chapters(monkeypatch: pytest.MonkeyPatch):
    def fake_generate(self, payload):
        return {
            "chapter_title": payload["chapter_title"],
            "content_type": "full",
            "learning_objectives": ["完成目标", "通过验收"],
            "intro": "扩展后的完整正文。",
            "sections": [
                {
                    "section_title": "实操步骤",
                    "explanation": "完成可检查步骤。",
                    "why_it_matters": "保证学习闭环。",
                    "usage_scenario": "项目实践。",
                    "example": "运行一次并记录结果。",
                    "common_mistakes": [],
                    "key_terms": [],
                }
            ],
            "summary": "已扩展。",
            "next_step_suggestion": "继续下一章。",
            "source": "rules",
            "fallback_used": False,
        }

    monkeypatch.setattr(mock_orchestrator.CourseContentAgent, "generate", fake_generate)

    course = Course(
        user_id=1,
        title="Python爬虫项目课",
        domain="编程",
        topic="Python爬虫",
        difficulty="中级",
        summary="完成一次简单爬虫测试。",
        status="published",
    )
    chapter_contents = [
        {
            "chapter_id": "chapter-1",
            "order": 1,
            "chapter_title": "环境搭建与 requests",
            "chapter_goal": "完成一次网页请求",
            "key_points": ["requests"],
            "content_type": "full",
        },
        *[
            {
                "chapter_id": f"chapter-{index}",
                "order": index,
                "module_title": "项目实操闭环",
                "chapter_title": f"爬虫节点 {index}",
                "chapter_goal": "完成项目闭环节点",
                "key_points": ["爬虫", "验收标准"],
                "difficulty": "中级",
                "content_type": "summary",
            }
            for index in range(2, 8)
        ],
    ]
    before = mock_orchestrator._chapter_content_counts(chapter_contents)

    expanded = mock_orchestrator._expand_summary_chapters_for_quality(
        course=course,
        chapter_contents=chapter_contents,
        diagnosis={},
        target_full_chapters=4,
    )
    after = mock_orchestrator._chapter_content_counts(chapter_contents)

    assert len(expanded) > 0
    assert after["full"] > before["full"]
    assert all(content["content_type"] == "full" for content in chapter_contents[:4])


def test_quality_correction_plan_routes_assessment_coverage_gap():
    chapter_contents = [
        {
            "chapter_id": f"chapter-{index}",
            "order": index,
            "chapter_title": f"章节 {index}",
            "chapter_goal": "完成章节目标",
            "key_points": ["RAG"],
            "content_type": "full",
        }
        for index in range(1, 5)
    ]
    context = {
        "course_generation": {"chapter_contents": chapter_contents},
        "practice_test": {
            "assessment": {
                "assessment_coverage": {
                    "full_chapters": 4,
                    "covered_chapters": 1,
                    "summary_chapters": 0,
                }
            }
        },
    }
    plan = mock_orchestrator._build_quality_correction_plan(
        audit={
            "risk_level": "high",
            "issues": [
                {
                    "issue_type": "assessment_coverage_incomplete",
                    "severity": "high",
                    "location": "assessment_result.assessment_coverage",
                    "description": "练习测评未覆盖所有完整章节。",
                    "suggestion": "逐章生成测评。",
                    "requires_regeneration": True,
                }
            ],
        },
        context=context,
        revision_round=1,
    )

    assert plan["should_retry"] is True
    assert "practice_test" in plan["target_agents"]
    assert any(action["agent"] == "practice_test" for action in plan["actions"])


def test_assessment_coverage_from_context_reads_formal_top_level_output():
    context = {
        "practice_test": {
            "assessment": {
                "source": "llm",
                "fallback_used": False,
            },
            "assessment_coverage": {
                "full_chapters": 8,
                "covered_chapters": 8,
                "summary_chapters": 0,
            },
        }
    }

    assert mock_orchestrator._assessment_coverage_from_context(context) == {
        "full_chapters": 8,
        "covered_chapters": 8,
        "summary_chapters": 0,
    }
    assert mock_orchestrator._assessment_coverage_is_incomplete(context) is False


def test_audit_course_quality_preserves_formal_top_level_assessment_coverage(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(mock_orchestrator, "_llm_configured", lambda: False)
    chapter_contents = [
        {
            "chapter_id": f"chapter-{index}",
            "chapter_title": f"RAG 章节 {index}",
            "chapter_goal": "完成 RAG 学习闭环",
            "content_type": "full",
            "learning_objectives": ["理解 RAG", "检查引用"],
            "sections": [{"section_title": "RAG", "explanation": "围绕 RAG 检索与引用。"}],
            "summary": "RAG 检索与引用检查。",
        }
        for index in range(1, 9)
    ]
    goal = LearningGoal(
        user_id=1,
        raw_input="学习 RAG 并完成知识库问答 demo",
        domain="AI应用开发",
        topic="RAG",
        target_depth="项目实操",
        intent_type="project",
        confirmed=True,
    )
    assessment = mock_orchestrator.generate_assessment_by_rules(
        {
            "course_title": "RAG 项目课",
            "chapter_title": "RAG 章节 1",
            "chapter_content": "RAG 检索、生成和引用检查。",
            "chapter_goal": "理解 RAG 检索与引用",
            "difficulty": "intermediate",
            "key_points": ["retrieval", "source_attribution_display"],
            "learner_segment": "backend_developer",
        }
    )
    context = {
        "target_recognition": {
            "domain": "AI应用开发",
            "topic": "RAG",
            "target_depth": "项目实操",
            "intent_type": "project",
            "confidence": 0.9,
        },
        "diagnosis": {
            "baseline_level": "intermediate",
            "recommended_difficulty": "intermediate",
            "weaknesses": [],
            "confidence": 0.9,
        },
        "planning": {
            "course_title": "RAG 项目课",
            "source": "llm",
            "fallback_used": False,
            "estimated_total_minutes": 240,
            "modules": [],
        },
        "course_generation": {
            "chapter_contents": chapter_contents,
        },
        "practice_test": {
            "assessment": assessment,
            "assessment_coverage": {
                "full_chapters": 8,
                "covered_chapters": 8,
                "summary_chapters": 0,
            },
        },
    }

    audit = mock_orchestrator._audit_course_quality(goal=goal, context=context)

    assert not any(
        issue["issue_type"]
        in {"assessment_coverage_incomplete", "practice_only_covers_first_chapter"}
        for issue in audit["issues"]
    )


def test_generate_assessment_resources_fallbacks_only_failed_chapter(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    class FlakyAssessmentAgent:
        def __init__(self):
            self.calls = 0

        def generate(self, payload):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError("simulated chapter timeout")
            result = mock_orchestrator.generate_assessment_by_rules(payload)
            result["source"] = "llm"
            result["fallback_used"] = False
            result.pop("fallback_reason", None)
            return result

    monkeypatch.setattr(mock_orchestrator, "AssessmentAgent", FlakyAssessmentAgent)

    with TestingSessionLocal() as db:
        goal = LearningGoal(
            user_id=1,
            raw_input="我想学习 RAG，并完成一个知识库问答 demo",
            domain="AI应用开发",
            topic="RAG",
            target_depth="完成 demo",
            intent_type="项目实操",
            confirmed=True,
        )
        db.add(goal)
        db.flush()
        task = GenerationTask(
            user_id=1,
            learning_goal_id=goal.id,
            status="running",
            generation_options={},
        )
        db.add(task)
        db.flush()
        course = Course(
            user_id=1,
            generation_task_id=task.id,
            title="RAG 项目课",
            domain="AI应用开发",
            topic="RAG",
            difficulty="中级",
            summary="完成知识库问答 demo。",
            status="published",
        )
        db.add(course)
        db.flush()
        task.result_course_id = course.id

        output = mock_orchestrator._generate_assessment_resources(
            db,
            task=task,
            goal=goal,
            context={
                "course_generation": {
                    "chapter_contents": [
                        {
                            "chapter_id": "chapter-1",
                            "order": 1,
                            "chapter_title": "RAG 基础",
                            "chapter_goal": "理解 RAG 输入输出边界",
                            "key_points": ["RAG", "输入输出"],
                            "difficulty": "中级",
                            "content_type": "full",
                        },
                        {
                            "chapter_id": "chapter-2",
                            "order": 2,
                            "chapter_title": "检索与回答生成",
                            "chapter_goal": "完成一次检索和回答生成",
                            "key_points": ["检索", "回答生成"],
                            "difficulty": "中级",
                            "content_type": "full",
                        },
                    ]
                }
            },
            replace_existing=False,
            create_learning_path_record=False,
            create_user_course_record=False,
        )

    assessment = output["assessment"]
    assert assessment["assessment_coverage"] == {
        "full_chapters": 2,
        "covered_chapters": 2,
        "summary_chapters": 0,
    }
    assert len(assessment["chapter_assessments"]) == 2
    first = assessment["chapter_assessments"][0]["assessment"]
    second = assessment["chapter_assessments"][1]["assessment"]
    assert first["fallback_reason"] == "chapter_assessment_failed"
    assert first["error_message"] == "generation_failed"
    assert "simulated chapter timeout" not in first["error_message"]
    assert second.get("fallback_reason") != "chapter_assessment_failed"
    assert assessment["tiered_practices"]["basic"]
    assert len(assessment["chapter_quizzes"]) == 2
    stats = output["assessment_generation_stats"]
    assert stats["total_full_chapters"] == 2
    assert stats["llm_success_chapters"] == 1
    assert stats["fallback_chapters"] == 1
    assert stats["timeout_chapters"] == 1
    assert isinstance(stats["total_duration_ms"], int)


def test_generate_chapter_contents_fallbacks_only_failed_chapter(monkeypatch):
    class FlakyCourseContentAgent:
        def __init__(self, **_kwargs):
            pass

        # Phase 1.2: the orchestrator now drives page-level generation.
        def generate_page_level(self, payload):
            return self.generate(payload)

        def generate(self, payload):
            if payload.get("chapter_title") == "环境准备":
                raise TimeoutError("simulated content timeout")
            result = mock_orchestrator.generate_course_content_by_rules(payload)
            result["source"] = "llm"
            result["fallback_used"] = False
            result.pop("fallback_reason", None)
            return result

    monkeypatch.setattr(mock_orchestrator, "CourseContentAgent", FlakyCourseContentAgent)

    course = Course(
        user_id=1,
        title="RAG 项目课",
        domain="AI应用开发",
        topic="RAG",
        difficulty="中级",
        summary="完成知识库问答 demo。",
        status="published",
    )
    chapter_refs = [
        {
            "chapter_id": "chapter-1",
            "order": 1,
            "module_index": 1,
            "chapter_index": 1,
            "module_title": "项目基础",
            "chapter_title": "环境准备",
            "chapter_goal": "搭建环境",
            "key_points": ["环境"],
            "difficulty": "中级",
            "estimated_minutes": 40,
        },
        {
            "chapter_id": "chapter-2",
            "order": 2,
            "module_index": 2,
            "chapter_index": 1,
            "module_title": "核心实现",
            "chapter_title": "检索与回答生成",
            "chapter_goal": "完成核心链路",
            "key_points": ["检索", "回答生成"],
            "difficulty": "中级",
            "estimated_minutes": 45,
        },
    ]

    contents = mock_orchestrator._generate_chapter_contents(
        course=course,
        chapter_refs=chapter_refs,
        diagnosis={},
        generation_mode="full",
    )

    assert len(contents) == 2
    assert contents[0]["fallback_used"] is True
    assert contents[0]["fallback_reason"] == "chapter_content_failed"
    assert contents[0]["error_message"] == "generation_failed"
    assert "simulated content timeout" not in contents[0]["error_message"]
    assert contents[1]["source"] == "llm"
    assert contents[1]["fallback_used"] is False


def test_mock_orchestrator_marks_task_failed_when_stage_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client)
    goal_id = _create_confirmed_goal(client, token)

    def fail_retrieval(
        db: Session,
        task: GenerationTask,
        goal: object,
        context: dict[str, object],
    ) -> dict[str, object]:
        raise RuntimeError("mock retrieval failed")

    monkeypatch.setattr(mock_orchestrator, "_run_retrieval", fail_retrieval)

    create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    task_data = create_response.json()["data"]

    assert create_response.status_code == 200
    assert task_data["status"] == "created"
    assert task_data["current_stage"] == "target_recognition"

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_data["task_id"])
        logs = db.scalars(select(AgentLog).order_by(AgentLog.id)).all()
        course_count = db.scalar(select(func.count()).select_from(Course))

    assert task is not None
    assert task.status == "failed"
    assert task.error_message == "generation_failed"
    assert [log.status for log in logs] == ["success", "fallback", "failed"]
    assert logs[-1].agent_key == "retrieval"
    assert logs[-1].error_message == "generation_failed"
    assert course_count == 0

    result_response = client.get(
        f"/api/v1/generation/tasks/{task.id}/result",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert result_response.status_code == 400
    assert result_response.json()["message"] == "generation_failed"
    assert "mock retrieval failed" not in result_response.text


def test_generation_endpoints_require_login(client: TestClient):
    response = client.get(
        "/api/v1/generation/tasks/1",
        headers={"X-Request-ID": "generation-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "generation-no-token-trace-id",
    }


def test_generation_task_api_normalizes_legacy_current_stage(client: TestClient):
    token = _login_user(client, username="canonical-current-stage")
    goal_id = _create_confirmed_goal(client, token)
    create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    task_id = create_response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        task.current_stage = "course_generation"
        db.commit()

    response = client.get(
        f"/api/v1/generation/tasks/{task_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["current_stage"] == "content_generation"


def test_cancel_endpoint_conditionally_cancels_created_task_once(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client, username="cancel-created-user")
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setattr(generation_api, "run_generation_task", lambda db, task_id: None)
    create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    task_id = create_response.json()["data"]["task_id"]

    first = client.post(
        f"/api/v1/generation/tasks/{task_id}/cancel",
        headers={"Authorization": f"Bearer {token}"},
    )
    second = client.post(
        f"/api/v1/generation/tasks/{task_id}/cancel",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert first.status_code == 200
    assert first.json()["data"]["status"] == "cancelled"
    assert second.status_code == 200
    assert second.json()["data"]["status"] == "cancelled"
    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None and task.status == "cancelled"
        assert task.error_message == "cancelled_by_user"
        assert db.scalar(select(func.count()).select_from(Course)) == 0


@pytest.mark.parametrize("terminal_status", ["completed", "failed"])
def test_cancel_endpoint_rejects_terminal_task_conflict(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    terminal_status: str,
):
    token = _login_user(client, username=f"cancel-{terminal_status}-user")
    goal_id = _create_confirmed_goal(client, token)
    monkeypatch.setattr(generation_api, "run_generation_task", lambda db, task_id: None)
    create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers={"Authorization": f"Bearer {token}"},
    )
    task_id = create_response.json()["data"]["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        task.status = terminal_status
        task.current_stage = terminal_status
        db.commit()

    response = client.post(
        f"/api/v1/generation/tasks/{task_id}/cancel",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 409
    assert response.json()["message"] == "generation_task_not_cancellable"
    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        assert task is not None
        assert task.status == terminal_status


def test_generation_course_and_learning_apis_reuse_one_source_summary(
    client: TestClient,
):
    token = _login_user(client, "source-contract-user")
    goal_id = _create_confirmed_goal(client, token)
    headers = {"Authorization": f"Bearer {token}"}
    create_response = client.post(
        "/api/v1/generation/tasks",
        json=_default_generation_payload(goal_id),
        headers=headers,
    )
    task_id = create_response.json()["data"]["task_id"]
    task_data = client.get(
        f"/api/v1/generation/tasks/{task_id}",
        headers=headers,
    ).json()["data"]
    result_data = client.get(
        f"/api/v1/generation/tasks/{task_id}/result",
        headers=headers,
    ).json()["data"]
    course_id = result_data["course_id"]
    course_data = client.get(
        f"/api/v1/courses/{course_id}",
        headers=headers,
    ).json()["data"]
    my_courses = client.get("/api/v1/my/courses", headers=headers).json()["data"]
    path_data = client.get(
        f"/api/v1/courses/{course_id}/learning-path",
        headers=headers,
    ).json()["data"]

    summaries = [
        task_data["generation_source"],
        result_data["generation_source"],
        course_data["generation_source"],
        my_courses["items"][0]["generation_source"],
        path_data["generation_source"],
    ]
    assert all(summary == summaries[0] for summary in summaries[1:])
    assert {
        "contract_version",
        "content_source",
        "profile_source",
        "current_stage",
        "required_llm_stages",
        "source_breakdown",
        "fallback_stages",
        "attempt_count",
        "retry_count",
        "repair_count",
        "partial_output",
        "partial_recovered",
        "output_complete",
    } <= summaries[0].keys()


# --- Gap 3: partial delivery with knowledge gap (personal path only) --------

def _gap_rejected_audit() -> dict[str, object]:
    return {
        "audit_status": "failed",
        "risk_level": "high",
        "topic_alignment": 0.35,
        "knowledge_source_coverage": 0.35,
        "difficulty_match": 0.5,
    }


def _gap_personal_task() -> GenerationTask:
    return GenerationTask(
        user_id=1,
        generation_options={"course_variant": "personal", "generation_mode": "full"},
    )


def _gap_personal_goal() -> LearningGoal:
    return LearningGoal(
        user_id=1,
        raw_input="我想学习Python数据分析",
        topic="Python数据分析",
        target_depth="中级",
        intent_type="项目实操",
        confirmed=True,
    )


def test_delivered_content_exists() -> None:
    # Empty context / no chapter_contents -> no deliverable.
    assert mock_orchestrator._delivered_content_exists({}) is False  # noqa: SLF001
    assert (
        mock_orchestrator._delivered_content_exists({"course_generation": {}}) is False  # noqa: SLF001
    )

    # At least one chapter with published page content -> delivered.
    assert (
        mock_orchestrator._delivered_content_exists(  # noqa: SLF001
            {
                "course_generation": {
                    "chapter_contents": [
                        {
                            "chapter_title": "数据清洗",
                            "page_generation": {"page_count": 4},
                        }
                    ]
                }
            }
        )
        is True
    )

    # knowledge_insufficient chapter with no pages -> NOT delivered.
    assert (
        mock_orchestrator._delivered_content_exists(  # noqa: SLF001
            {
                "course_generation": {
                    "chapter_contents": [
                        {
                            "chapter_title": "高级透视图",
                            "knowledge_insufficient": True,
                            "page_generation": {"page_count": 0},
                        }
                    ]
                }
            }
        )
        is False
    )

    # Plain pages list counts as delivered content too.
    assert (
        mock_orchestrator._delivered_content_exists(  # noqa: SLF001
            {
                "course_generation": {
                    "chapter_contents": [{"pages": [{"title": "p1"}]}]
                }
            }
        )
        is True
    )


def test_knowledge_gap_summary_fields() -> None:
    context: dict[str, object] = {
        "retrieval": {
            "searched_topics": ["数据分析", "pandas"],
            "supported_required_points": ["数据清洗"],
            "missing_required_points": ["透视分析"],
            "missing_points": ["高级透视图", "数据透视表"],
            "retrieved_chunks": [{"chunk_id": "c1"}, {"chunk_id": "c2"}],
        },
        "course_generation": {
            "chapter_contents": [
                {
                    "chapter_title": "数据清洗",
                    "knowledge_insufficient": False,
                    "page_generation": {"page_count": 4},
                },
                {
                    "chapter_title": "高级透视图",
                    "chapter_goal": "掌握透视分析",
                    "knowledge_insufficient": True,
                    "page_generation": {"page_count": 0},
                },
            ]
        },
    }
    summary = mock_orchestrator._knowledge_gap_summary_from_context(  # noqa: SLF001
        context,
        blocks_learning=False,
    )
    assert summary["blocks_learning"] is False
    assert summary["searched_topics"] == ["数据分析", "pandas"]
    assert summary["supported_topics"] == ["数据清洗"]
    assert "高级透视图" in summary["missing_topics"]
    assert "数据透视表" in summary["missing_topics"]
    assert summary["retrieved_evidence_count"] == 2
    assert set(summary.keys()) == {
        "blocks_learning",
        "searched_topics",
        "supported_topics",
        "missing_topics",
        "retrieved_evidence_count",
    }


def test_knowledge_gap_summary_searches_fallback_and_count() -> None:
    context: dict[str, object] = {
        "retrieval": {
            "supported_required_points": ["数据清洗"],
            "missing_required_points": ["透视分析"],
            "retrieved_chunks": [{"chunk_id": "c1"}],
        },
        "course_generation": {"chapter_contents": []},
    }
    summary = mock_orchestrator._knowledge_gap_summary_from_context(  # noqa: SLF001
        context,
        blocks_learning=True,
    )
    assert summary["blocks_learning"] is True
    assert summary["searched_topics"] == ["数据清洗", "透视分析"]
    assert summary["retrieved_evidence_count"] == 1


def test_run_review_partial_delivery_with_gap_when_content_exists(monkeypatch) -> None:
    task = _gap_personal_task()
    goal = _gap_personal_goal()
    audit = _gap_rejected_audit()
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda *args, **kwargs: Course(),
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_audit_course_quality",
        lambda *args, **kwargs: audit,
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_run_quality_correction_if_needed",
        lambda *args, **kwargs: {"audit": audit},
    )
    context: dict[str, object] = {
        "retrieval": {
            "searched_topics": ["数据分析"],
            "retrieved_chunks": [{"chunk_id": "c1"}],
        },
        "course_generation": {
            "chapter_contents": [
                {
                    "chapter_title": "数据清洗",
                    "knowledge_insufficient": False,
                    "page_generation": {"page_count": 4},
                },
                {
                    "chapter_title": "高级透视图",
                    "knowledge_insufficient": True,
                    "page_generation": {"page_count": 0},
                },
            ]
        },
    }

    output = mock_orchestrator._run_review(None, task, goal, context)  # noqa: SLF001

    # Residual high-risk overridden to partial delivery because content exists.
    assert output["can_start_learning"] is True
    assert output["quality_status"] == "warning"
    assert output["knowledge_gap"]["blocks_learning"] is False
    assert output["knowledge_gap"]["supported_topics"] == ["数据清洗"]
    assert "高级透视图" in output["knowledge_gap"]["missing_topics"]
    assert output["knowledge_gap"]["retrieved_evidence_count"] == 1


def test_run_review_blocks_learning_when_no_delivered_content(monkeypatch) -> None:
    task = _gap_personal_task()
    goal = _gap_personal_goal()
    audit = _gap_rejected_audit()
    monkeypatch.setattr(
        mock_orchestrator,
        "_course_from_generation_context",
        lambda *args, **kwargs: Course(),
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_audit_course_quality",
        lambda *args, **kwargs: audit,
    )
    monkeypatch.setattr(
        mock_orchestrator,
        "_run_quality_correction_if_needed",
        lambda *args, **kwargs: {"audit": audit},
    )
    context: dict[str, object] = {
        "retrieval": {"retrieved_chunks": []},
        "course_generation": {
            "chapter_contents": [
                {
                    "chapter_title": "甲",
                    "knowledge_insufficient": True,
                    "page_generation": {"page_count": 0},
                },
                {
                    "chapter_title": "乙",
                    "knowledge_insufficient": True,
                    "page_generation": {"page_count": 0},
                },
            ]
        },
    }

    output = mock_orchestrator._run_review(None, task, goal, context)  # noqa: SLF001

    # No delivered content -> genuine blocked/insufficient state.
    assert output["can_start_learning"] is False
    assert output["knowledge_gap"]["blocks_learning"] is True
    assert output["knowledge_gap"]["supported_topics"] == []
    assert "甲" in output["knowledge_gap"]["missing_topics"]


def test_quality_correction_status_partial_when_delivered_content() -> None:
    plan = {"should_retry": True}
    status_no_delivery = mock_orchestrator._quality_correction_status(  # noqa: SLF001
        plan=plan,
        data_changed=True,
        final_review_status="rejected",
        final_risk_level="high",
        repeated_high_issue=True,
        delivered_content=False,
    )
    assert status_no_delivery == "failed"

    status_partial = mock_orchestrator._quality_correction_status(  # noqa: SLF001
        plan=plan,
        data_changed=True,
        final_review_status="rejected",
        final_risk_level="high",
        repeated_high_issue=True,
        delivered_content=True,
    )
    assert status_partial == "partial"

    reason = mock_orchestrator._quality_correction_failure_reason(  # noqa: SLF001
        status="partial",
        plan=plan,
        data_changed=True,
        repeated_high_issue=True,
        final_review_status="rejected",
        final_risk_level="high",
        delivered_content=True,
    )
    assert "知识缺口" in reason or "部分交付" in reason or "残留高风险" in reason
