"""Offline contracts for the non-formal three-persona live-demo runner.

These tests exercise only synthetic safe receipts.  They never construct an
LLM client, read a Provider key, or execute a network call.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register all FK targets
from app.db.base import Base
from app.models.generation import GenerationTask, GenerationTaskEvent
from scripts import provision_competition_rag_demo as provision
from scripts import competition_demo_runner as runner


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
        competition_demo_pricing_version="provider-price-20260809",
        competition_demo_input_cny_micros_per_million_tokens=1_000_000,
        competition_demo_output_cny_micros_per_million_tokens=2_000_000,
        retrieval_allow_keyword_fallback=True,
    )


def _knowledge_binding(**overrides: object) -> dict[str, object]:
    binding: dict[str, object] = {
        "contract_version": "competition.knowledge-binding.v1",
        "knowledge_base_id": "eduagent-competition-rag-demo",
        "knowledge_base_version": "competition-rag-v1",
        "data_scope": "demo",
        "index_key": "competition-keyword-v1",
        "index_version_id": 11,
        "index_pointer_revision": 12,
        "release_id": 13,
        "release_revision": 14,
        "release_pointer_revision": 15,
    }
    binding.update(overrides)
    return binding


def _competition_evidence_coverage_receipt() -> dict[str, object]:
    return {
        "contract_version": "competition.planning-evidence-cover.v1",
        "status": "covered",
        "missing_tags": [],
        "chapter_bindings": [
            {
                "chapter_id": "chapter-1-1",
                "required_tags": ["retrieval", "permission_boundaries"],
                "covered_tags": ["retrieval", "permission_boundaries"],
                "missing_tags": [],
                "selected_refs": [
                    {
                        "chunk_id": "knowledge://competition-rag/foundations-001",
                        "chunk_version": "a" * 64,
                        "content_sha256": "b" * 64,
                        "supported_tags": ["retrieval"],
                    },
                    {
                        "chunk_id": "knowledge://competition-rag/governance-001",
                        "chunk_version": "c" * 64,
                        "content_sha256": "d" * 64,
                        "supported_tags": ["permission_boundaries"],
                    },
                ],
            }
        ],
    }


def _outcome(
    *,
    persona: str,
    dispatches: int = 24,
    cost: int = 1_000_000,
    multi_agent_repairs: int = 0,
) -> dict[str, object]:
    return {
        "persona": persona,
        "task_id": {"beginner_student": 101, "backend_developer": 102, "knowledge_operator": 103}[persona],
        "course_id": {"beginner_student": 201, "backend_developer": 202, "knowledge_operator": 203}[persona],
        "content_source": "real_llm",
        "execution_mode": "live",
        "fallback_used": False,
        "physical_dispatches": dispatches,
        "actual_cost_cny_micros": cost,
        "canonical_chunk_ids": ["knowledge://competition-rag/foundations-001"],
        "competition_evidence_coverage": {
            "contract_version": "competition.planning-evidence-cover.v1",
            "status": "covered",
            "chapter_count": 1,
            "required_tag_count": 2,
            "selected_ref_count": 2,
            "receipt_sha256": "e" * 64,
        },
        "multi_agent": {
            "state": "FINALIZED",
            "accepted": True,
            "execution_mode": "real_provider",
            "provider_role": "generation",
            "physical_dispatches": 10 + multi_agent_repairs,
            "logical_actions": 10,
            "repair_dispatches": multi_agent_repairs,
            "trace_sha256": "a" * 64,
            "evidence_sha256": "b" * 64,
        },
        "resources": {
            "lecture": {"ids": [1]},
            "practice": {"ids": [2]},
            "assessment": {"ids": [3]},
            "learning_path": {"id": 4},
        },
        "feedback": {
            "status": "projected",
            "feedback_kind": "synthetic_fixture_feedback",
            "formal_gate": "NOT_VERIFIED",
            "recommendation_id": 9,
        },
    }


def test_runner_builds_server_owned_preview_demo_task_options() -> None:
    options = runner.build_competition_task_options(
        session_id="competition-local-20260809-001",
        persona="beginner_student",
        knowledge_binding=_knowledge_binding(),
    )

    assert options["generation_mode"] == "project_fast"
    assert options["course_variant"] == "preview"
    assert options["is_preview"] is True
    assert options["_competition_demo"] == {
        "contract_version": "eduagent.competition-demo.v1",
        "data_scope": "demo",
        "fixture_family": "competition-rag-synthetic-fixture",
        "fixture_version": "competition-rag-v1",
        "session_id": "competition-local-20260809-001",
        "persona": "beginner_student",
        "knowledge_binding": _knowledge_binding(),
    }


@pytest.mark.parametrize(
    ("session_id", "persona", "reason"),
    [
        ("", "beginner_student", "competition_session_id_invalid"),
        ("formal-accept-001", "beginner_student", "competition_session_id_invalid"),
        ("competition-local-001", "unknown", "competition_persona_invalid"),
    ],
)
def test_runner_rejects_untrusted_session_or_persona(
    session_id: str,
    persona: str,
    reason: str,
) -> None:
    with pytest.raises(runner.CompetitionDemoBlocked, match=reason):
        runner.build_competition_task_options(
            session_id=session_id,
            persona=persona,
            knowledge_binding=_knowledge_binding(),
        )


@pytest.mark.parametrize(
    "knowledge_binding",
    [
        {},
        _knowledge_binding(index_version_id=0),
        _knowledge_binding(index_pointer_revision=True),
        _knowledge_binding(release_pointer_revision=False),
        {**_knowledge_binding(), "unexpected": "field"},
    ],
)
def test_runner_rejects_malformed_server_owned_knowledge_binding(
    knowledge_binding: dict[str, object],
) -> None:
    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_knowledge_binding_invalid",
    ):
        runner.build_competition_task_options(
            session_id="competition-local-20260809-binding-invalid",
            persona="beginner_student",
            knowledge_binding=knowledge_binding,
        )


def test_live_ledger_accepts_three_complete_nonformal_personas() -> None:
    ledger = runner.CompetitionDemoLedger(settings=_settings())

    for persona in runner.REQUIRED_PERSONAS:
        ledger.record(_outcome(persona=persona))

    result = ledger.seal()
    assert result["status"] == "passed"
    assert result["formal_gate"] == "NOT_VERIFIED"
    assert result["physical_dispatches"] == 72
    assert result["actual_cost_cny_micros"] == 3_000_000
    assert [item["persona"] for item in result["personas"]] == list(
        runner.REQUIRED_PERSONAS
    )
    assert all(
        item["competition_evidence_coverage"]["status"] == "covered"
        for item in result["personas"]
    )


def test_live_ledger_accepts_bounded_multi_agent_schema_repairs_and_projects_counts() -> None:
    ledger = runner.CompetitionDemoLedger(settings=_settings())

    outcome = _outcome(
        persona="beginner_student",
        dispatches=24,
        multi_agent_repairs=2,
    )
    ledger.record(outcome)

    projected = ledger._personas[0]  # noqa: SLF001 - safe receipt contract
    assert projected["multi_agent"]["logical_actions"] == 10
    assert projected["multi_agent"]["repair_dispatches"] == 2
    assert projected["multi_agent"]["physical_dispatches"] == 12


def test_runner_summarizes_strict_planning_evidence_coverage_receipt() -> None:
    summary = runner._competition_evidence_coverage_summary(  # noqa: SLF001
        _competition_evidence_coverage_receipt()
    )

    assert summary == {
        "contract_version": "competition.planning-evidence-cover.v1",
        "status": "covered",
        "chapter_count": 1,
        "required_tag_count": 2,
        "selected_ref_count": 2,
        "receipt_sha256": summary["receipt_sha256"],
    }
    assert len(summary["receipt_sha256"]) == 64


def test_runner_preserves_and_verifies_materializer_coverage_receipt_hash() -> None:
    from app.services.canonical_hash_service import canonical_sha256

    receipt = _competition_evidence_coverage_receipt()
    receipt["receipt_sha256"] = canonical_sha256(receipt)

    summary = runner._competition_evidence_coverage_summary(receipt)  # noqa: SLF001
    assert summary["receipt_sha256"] == receipt["receipt_sha256"]

    receipt["chapter_bindings"][0]["chapter_id"] = "chapter-tampered"  # type: ignore[index]
    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_planning_evidence_coverage_required",
    ):
        runner._competition_evidence_coverage_summary(receipt)  # noqa: SLF001


@pytest.mark.parametrize(
    "mutate",
    [
        lambda item: item.update({"missing_tags": ["permission_boundaries"]}),
        lambda item: item["chapter_bindings"][0].update({"covered_tags": ["retrieval"]}),  # type: ignore[index]
        lambda item: item["chapter_bindings"][0].update({"selected_refs": []}),  # type: ignore[index]
        lambda item: item["chapter_bindings"][0]["selected_refs"][0].update({"chunk_version": "invalid"}),  # type: ignore[index]
        lambda item: item["chapter_bindings"][0]["selected_refs"][0].update({"supported_tags": ["unrelated"]}),  # type: ignore[index]
    ],
)
def test_runner_rejects_incomplete_or_unverified_planning_evidence_coverage(
    mutate: object,
) -> None:
    receipt = _competition_evidence_coverage_receipt()
    assert callable(mutate)
    mutate(receipt)

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_planning_evidence_coverage_required",
    ):
        runner._competition_evidence_coverage_summary(receipt)  # noqa: SLF001


@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda item: item.update({"fallback_used": True}), "competition_live_fallback_forbidden"),
        (
            lambda item: item["multi_agent"].update({"accepted": False}),  # type: ignore[index]
            "competition_live_multi_agent_required",
        ),
        (
            lambda item: item["feedback"].update({"status": "observed"}),  # type: ignore[index]
            "competition_live_feedback_projection_required",
        ),
        (
            lambda item: item.update({"physical_dispatches": 25}),
            "competition_live_task_dispatch_limit_exceeded",
        ),
        (
            lambda item: item["multi_agent"].update({"logical_actions": 9}),  # type: ignore[index]
            "competition_live_multi_agent_required",
        ),
        (
            lambda item: item["multi_agent"].update({"repair_dispatches": 1}),  # type: ignore[index]
            "competition_live_multi_agent_required",
        ),
        (
            lambda item: item["multi_agent"].update({"physical_dispatches": 11}),  # type: ignore[index]
            "competition_live_multi_agent_required",
        ),
        (
            lambda item: item.pop("competition_evidence_coverage"),
            "competition_live_planning_evidence_coverage_required",
        ),
    ],
)
def test_live_ledger_fails_closed_for_incomplete_persona_outcomes(
    mutate: object,
    reason: str,
) -> None:
    ledger = runner.CompetitionDemoLedger(settings=_settings())
    outcome = _outcome(persona="beginner_student")
    assert callable(mutate)
    mutate(outcome)

    with pytest.raises(runner.CompetitionDemoBlocked, match=reason):
        ledger.record(outcome)


def test_live_ledger_stops_at_global_currency_budget() -> None:
    ledger = runner.CompetitionDemoLedger(settings=_settings())
    ledger.record(_outcome(persona="beginner_student", cost=15_000_000))
    ledger.record(_outcome(persona="backend_developer", cost=15_000_000))

    with pytest.raises(runner.CompetitionDemoBlocked, match="competition_live_budget_exceeded"):
        ledger.record(_outcome(persona="knowledge_operator", cost=1))


def test_live_budget_preflight_rejects_a_predictable_envelope_over_30_yuan() -> None:
    """Known token ceilings and pricing must fail before task creation or HTTP."""

    settings = _settings()
    settings.competition_demo_input_cny_micros_per_million_tokens = 100_000_000
    settings.competition_demo_output_cny_micros_per_million_tokens = 100_000_000

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_budget_envelope_exceeded",
    ):
        runner.validate_competition_live_budget_configuration(settings)


def test_live_budget_preflight_exposes_the_fixed_three_persona_reservation() -> None:
    envelope = runner.validate_competition_live_budget_configuration(_settings())

    assert envelope["physical_dispatch_limit"] == 72
    assert envelope["per_persona_dispatch_limit"] == 24
    assert envelope["multi_agent_dispatches_per_persona"] == 10
    assert envelope["session_reserved_cost_cny_micros"] <= 30_000_000


def test_live_cost_guard_blocks_a_generic_agent_prompt_before_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The main generation chain shares the same pre-dispatch cost guard as MA."""

    from app.agents import course_planning_agent
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        CompetitionProviderCostGuard,
    )

    calls = 0

    async def fake_chat(*_args, **_kwargs):  # noqa: ANN001 - local transport seam
        nonlocal calls
        calls += 1
        return "{}"

    monkeypatch.setattr(course_planning_agent, "chat", fake_chat)
    guard = CompetitionProviderCostGuard.from_settings(
        _settings(),
        max_cost_cny_micros=30_000_000,
    )
    with runner._competition_live_cost_guard(guard):
        with pytest.raises(
            CompetitionMultiAgentExecutionError,
            match="competition_live_input_token_limit_exceeded",
        ):
            asyncio.run(
                course_planning_agent.chat(
                    messages=[{"role": "user", "content": "x" * 40_000}],
                    max_tokens=64,
                )
            )

    assert calls == 0


def test_live_cost_guard_allows_bounded_model_repair_to_reach_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repair payload above the old 16K envelope must remain pre-priced."""

    from datetime import UTC, datetime

    from app.agents import course_content_agent
    from app.services import llm_service
    from app.services.competition_multi_agent_executor import (
        CompetitionProviderCostGuard,
    )
    from app.services.generation_budget import (
        GenerationBudget,
        ProviderDispatchScope,
        activate_generation_budget,
        activate_provider_dispatch_scope,
        reset_generation_budget,
        reset_provider_dispatch_scope,
    )

    calls = 0
    budget = GenerationBudget(
        max_provider_requests=24,
        max_runtime_seconds=300,
        max_model_repairs=2,
    )

    async def fake_chat(*_args, **_kwargs):  # noqa: ANN001 - local transport seam
        nonlocal calls
        calls += 1
        budget.before_provider_request()
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content="{}",
            usage={
                "prompt_tokens": 4_500,
                "completion_tokens": 2,
                "total_tokens": 4_502,
            },
        )
        return "{}"

    monkeypatch.setattr(course_content_agent, "chat", fake_chat)
    guard = CompetitionProviderCostGuard.from_settings(
        _settings(),
        max_cost_cny_micros=30_000_000,
    )
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="course_generation",
            logical_call_id="phase4.content.chapter.01.v1",
            generation_unit_id="phase4.content.chapter.01.v1",
            logical_call_kind="primary",
        )
    )
    try:
        with runner._competition_live_cost_guard(guard):
            async def run_repair():
                response = await llm_service.call_model_repair(
                    course_content_agent.chat,
                    messages=[
                        {"role": "system", "content": "s" * 4_500},
                        {"role": "user", "content": "u" * 14_000},
                    ],
                    max_tokens=3_600,
                )
                return response, llm_service.get_last_model_repair_status()

            response, status = asyncio.run(run_repair())
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    receipt = guard.require_sealed_receipt()
    assert response == "{}"
    assert calls == 1
    assert budget.model_repair_count == 1
    assert budget.provider_request_count == 1
    assert status["repair_dispatch_attempted"] is True
    assert status["repair_dispatch_observed"] is True
    assert status["repair_response_received"] is True
    assert receipt["physical_dispatches"] == 1
    assert receipt["unsettled_dispatches"] == 0


def test_live_persona_lease_heartbeat_uses_independent_session_and_stops(
    provisioned_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A long synchronous persona run must renew its exact claimed lease."""

    from app.services import generation_runtime

    prepared = runner.prepare_competition_demo_session(
        provisioned_db,
        settings=_settings(),
        session_id="competition-local-20260813-heartbeat",
    )
    task_id = int(prepared["targets"][0]["generation_task_id"])
    guard = generation_runtime.claim_generation_task(
        provisioned_db,
        task_id=task_id,
        worker_owner=(
            "competition-local:competition-local-20260813-heartbeat:beginner_student"
        ),
        lease_seconds=1,
        max_recoveries=0,
    )
    assert guard is not None
    task = provisioned_db.get(GenerationTask, task_id)
    assert task is not None
    initial_heartbeat_at = task.heartbeat_at
    observed = Event()
    calls: list[tuple[bool, object, int]] = []
    heartbeat_generation_task = generation_runtime.heartbeat_generation_task

    def observe_heartbeat(
        db: Session,
        *,
        guard: object,
        lease_seconds: int,
    ) -> bool:
        calls.append((db is provisioned_db, guard, lease_seconds))
        result = heartbeat_generation_task(
            db,
            guard=guard,
            lease_seconds=lease_seconds,
        )
        observed.set()
        return result

    monkeypatch.setattr(
        generation_runtime,
        "heartbeat_generation_task",
        observe_heartbeat,
    )

    with pytest.raises(RuntimeError, match="offline-main-flow-failure"):
        with runner._competition_live_lease_heartbeat(
            provisioned_db,
            guard=guard,
            lease_seconds=1,
            heartbeat_seconds=0.01,
        ) as heartbeat:
            assert observed.wait(timeout=1)
            assert heartbeat.thread.is_alive()
            raise RuntimeError("offline-main-flow-failure")

    provisioned_db.expire_all()
    renewed_task = provisioned_db.get(GenerationTask, task_id)
    assert renewed_task is not None
    assert renewed_task.heartbeat_at > initial_heartbeat_at
    assert heartbeat.thread.is_alive() is False
    assert calls
    assert all(same_session is False for same_session, _, _ in calls)
    assert all(observed_guard == guard for _, observed_guard, _ in calls)
    assert all(observed_lease == 1 for _, _, observed_lease in calls)


def test_live_persona_lease_heartbeat_failure_stops_and_fails_closed(
    provisioned_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import generation_runtime

    attempted = Event()

    def fail_heartbeat(*_args, **_kwargs) -> None:
        attempted.set()
        raise RuntimeError("offline-heartbeat-failure")

    monkeypatch.setattr(
        generation_runtime,
        "heartbeat_generation_task",
        fail_heartbeat,
    )
    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_heartbeat_failed",
    ):
        with runner._competition_live_lease_heartbeat(
            provisioned_db,
            guard=SimpleNamespace(task_id=999),
            lease_seconds=1,
            heartbeat_seconds=0.01,
        ) as heartbeat:
            assert attempted.wait(timeout=1)

    assert heartbeat.thread.is_alive() is False


def test_live_persona_lease_heartbeat_tolerates_terminal_runtime_fence(
    provisioned_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import generation_runtime

    attempted = Event()

    def terminal_fence(*_args, **_kwargs) -> None:
        attempted.set()
        raise generation_runtime.GenerationRuntimeFenceError(
            "generation_runtime_fenced"
        )

    monkeypatch.setattr(
        generation_runtime,
        "heartbeat_generation_task",
        terminal_fence,
    )
    with runner._competition_live_lease_heartbeat(
        provisioned_db,
        guard=SimpleNamespace(task_id=999),
        lease_seconds=1,
        heartbeat_seconds=0.01,
    ) as heartbeat:
        assert attempted.wait(timeout=1)

    assert heartbeat.thread.is_alive() is False


def test_execute_live_persona_rejects_heartbeat_not_shorter_than_lease(
    provisioned_db: Session,
) -> None:
    settings = _settings()
    settings.generation_worker_lease_seconds = 60
    settings.generation_worker_heartbeat_seconds = 60

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_heartbeat_interval_invalid",
    ):
        runner._execute_live_persona(
            provisioned_db,
            settings=settings,
            session_id="competition-local-20260813-invalid-heartbeat",
            persona="beginner_student",
            task_id=999,
            remaining_budget_cny_micros=30_000_000,
        )

    assert provisioned_db.get(GenerationTask, 999) is None


def test_execute_live_persona_wraps_generation_with_lease_heartbeat(
    provisioned_db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner heartbeat must cover the synchronous Provider stage only."""

    from app.services import competition_multi_agent_executor

    prepared = runner.prepare_competition_demo_session(
        provisioned_db,
        settings=_settings(),
        session_id="competition-local-20260813-wiring",
    )
    task_id = int(prepared["targets"][0]["generation_task_id"])
    state = {"entered": False, "exited": False}

    @contextmanager
    def fake_heartbeat(
        _db: Session,
        *,
        guard: object,
        lease_seconds: int,
        heartbeat_seconds: int,
    ):
        assert guard.task_id == task_id
        assert lease_seconds == 60
        assert heartbeat_seconds == 15
        state["entered"] = True
        try:
            yield SimpleNamespace()
        finally:
            state["exited"] = True

    def stop_after_observing_heartbeat(*_args, **_kwargs) -> None:
        assert state == {"entered": True, "exited": False}
        raise RuntimeError("offline-stop-after-heartbeat-check")

    monkeypatch.setattr(
        runner,
        "_competition_live_lease_heartbeat",
        fake_heartbeat,
    )
    monkeypatch.setattr(
        competition_multi_agent_executor,
        "run_competition_generation_task",
        stop_after_observing_heartbeat,
    )

    with pytest.raises(RuntimeError, match="offline-stop-after-heartbeat-check"):
        runner._execute_live_persona(
            provisioned_db,
            settings=_settings(),
            session_id="competition-local-20260813-wiring",
            persona="beginner_student",
            task_id=task_id,
            remaining_budget_cny_micros=30_000_000,
        )

    assert state == {"entered": True, "exited": True}


def test_live_runner_rejects_an_unaffordable_known_configuration_before_task_creation(
    provisioned_db: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The execution path must not even prepare the three tasks when known cost is too high."""

    settings = _settings()
    settings.competition_demo_input_cny_micros_per_million_tokens = 100_000_000
    settings.competition_demo_output_cny_micros_per_million_tokens = 100_000_000
    key_file = tmp_path / "provider.key"
    key_file.write_text("test-only-key", encoding="utf-8")
    called = False

    def must_not_execute(*_args, **_kwargs):  # noqa: ANN001 - monkeypatch seam
        nonlocal called
        called = True
        raise AssertionError("Provider path must not be reached")

    monkeypatch.setattr(runner, "_execute_live_persona", must_not_execute)

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_budget_envelope_exceeded",
    ):
        runner.execute_competition_demo_live(
            provisioned_db,
            settings=settings,
            session_id="competition-local-20260809-001",
            provider_key_file=key_file,
        )

    assert called is False
    assert provisioned_db.scalar(select(func.count()).select_from(GenerationTask)) == 0


@pytest.fixture()
def provisioned_db(monkeypatch: pytest.MonkeyPatch):
    """One already-migrated isolated fixture, never a Provider test."""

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
                fixture_password="unit-test-only-password",
            )
            db.commit()
            yield db
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_database_preflight_requires_exact_provisioned_demo_authority(
    provisioned_db: Session,
) -> None:
    receipt = runner.inspect_competition_demo_database(
        provisioned_db,
        settings=_settings(),
    )

    assert receipt["knowledge_base_id"] == "eduagent-competition-rag-demo"
    assert receipt["data_scope"] == "demo"
    assert receipt["index_pointer_revision"] > 0
    assert receipt["release_pointer_revision"] > 0
    assert receipt["document_count"] == 4
    assert len(receipt["canonical_chunk_ids"]) >= 4
    assert [target["persona"] for target in receipt["targets"]] == list(
        runner.REQUIRED_PERSONAS
    )


def test_prepare_live_session_creates_only_ordered_server_owned_tasks(
    provisioned_db: Session,
) -> None:
    readiness = runner.inspect_competition_demo_database(
        provisioned_db,
        settings=_settings(),
    )
    prepared = runner.prepare_competition_demo_session(
        provisioned_db,
        settings=_settings(),
        session_id="competition-local-20260809-001",
    )

    assert [target["persona"] for target in prepared["targets"]] == list(
        runner.REQUIRED_PERSONAS
    )
    tasks = list(
        provisioned_db.scalars(
            select(GenerationTask).order_by(GenerationTask.id)
        )
    )
    assert len(tasks) == 3
    assert all(task.status == "created" for task in tasks)
    assert [
        task.generation_options["_competition_demo"]["persona"] for task in tasks
    ] == list(runner.REQUIRED_PERSONAS)
    assert all(
        task.generation_options["_competition_demo"]["session_id"]
        == "competition-local-20260809-001"
        for task in tasks
    )
    expected_binding = {
        "contract_version": "competition.knowledge-binding.v1",
        "knowledge_base_id": readiness["knowledge_base_id"],
        "knowledge_base_version": readiness["knowledge_base_version"],
        "data_scope": readiness["data_scope"],
        "index_key": readiness["index_key"],
        "index_version_id": readiness["index_version_id"],
        "index_pointer_revision": readiness["index_pointer_revision"],
        "release_id": readiness["release_id"],
        "release_revision": readiness["release_revision"],
        "release_pointer_revision": readiness["release_pointer_revision"],
    }
    assert all(prepared[key] == value for key, value in expected_binding.items() if key != "contract_version")
    assert all(
        task.generation_options["_competition_demo"]["knowledge_binding"]
        == expected_binding
        for task in tasks
    )

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_session_already_consumed",
    ):
        runner.prepare_competition_demo_session(
            provisioned_db,
            settings=_settings(),
            session_id="competition-local-20260809-001",
        )


def test_live_runner_refuses_missing_key_before_creating_any_task(
    provisioned_db: Session,
) -> None:
    before = int(
        provisioned_db.scalar(select(func.count()).select_from(GenerationTask)) or 0
    )

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_provider_key_file_required",
    ):
        runner.execute_competition_demo_live(
            provisioned_db,
            settings=_settings(),
            session_id="competition-local-20260809-001",
            provider_key_file=None,
        )

    after = int(
        provisioned_db.scalar(select(func.count()).select_from(GenerationTask)) or 0
    )
    assert after == before == 0


def test_live_runner_executes_each_persona_once_in_fixed_order(
    provisioned_db: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The offline double proves runner ordering, not Provider success."""

    key_file = tmp_path / "provider.key"
    key_file.write_text("test-only-key", encoding="utf-8")
    calls: list[tuple[str, int, int]] = []

    def fake_execute(
        _db: Session,
        *,
        settings: object,
        session_id: str,
        persona: str,
        task_id: int,
        remaining_budget_cny_micros: int,
    ) -> dict[str, object]:
        del _db, settings
        assert session_id == "competition-local-20260809-001"
        calls.append((persona, task_id, remaining_budget_cny_micros))
        item = _outcome(persona=persona, dispatches=24, cost=1_000_000)
        item["task_id"] = task_id
        return item

    monkeypatch.setattr(runner, "_execute_live_persona", fake_execute)
    result = runner.execute_competition_demo_live(
        provisioned_db,
        settings=_settings(),
        session_id="competition-local-20260809-001",
        provider_key_file=key_file,
    )

    assert [entry[0] for entry in calls] == list(runner.REQUIRED_PERSONAS)
    assert [entry[2] for entry in calls] == [30_000_000, 29_000_000, 28_000_000]
    assert result["status"] == "passed"
    assert result["formal_gate"] == "NOT_VERIFIED"


def test_live_runner_exports_three_personas_with_filesystem_safe_slugs(
    provisioned_db: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Evidence IDs use hyphen slugs without changing canonical personas."""

    session_id = "competition-local-20260813-export"
    key_file = tmp_path / "provider.key"
    key_file.write_text("test-only-key", encoding="utf-8")
    evidence_directory = tmp_path / ".competition-runtime" / "evidence"

    def fake_execute(
        _db: Session,
        *,
        settings: object,
        session_id: str,
        persona: str,
        task_id: int,
        remaining_budget_cny_micros: int,
    ) -> dict[str, object]:
        del _db, settings, remaining_budget_cny_micros
        assert session_id == "competition-local-20260813-export"
        item = _outcome(persona=persona, dispatches=24, cost=1_000_000)
        item["task_id"] = task_id
        return item

    monkeypatch.setattr(runner, "_execute_live_persona", fake_execute)
    result = runner.execute_competition_demo_live(
        provisioned_db,
        settings=_settings(),
        session_id=session_id,
        provider_key_file=key_file,
        evidence_directory=evidence_directory,
    )

    expected_slugs = {
        "beginner_student": "beginner-student",
        "backend_developer": "backend-developer",
        "knowledge_operator": "knowledge-operator",
    }
    expected_run_ids = {
        persona: f"{session_id}-{slug}"
        for persona, slug in expected_slugs.items()
    }
    assert result["status"] == "passed"
    assert len(result["evidence"]["examples"]) == 3
    encoded_result = json.dumps(result, ensure_ascii=False).encode("utf-8")
    assert json.loads(encoded_result.decode("utf-8")) == result
    receipt_paths = [item["path"] for item in result["evidence"]["examples"]]
    assert all(path == Path(path).name for path in receipt_paths)
    assert all("\\" not in path and path.isascii() for path in receipt_paths)
    assert all((evidence_directory / path).is_file() for path in receipt_paths)
    assert sorted(path.name for path in evidence_directory.glob("*.json")) == [
        *(f"{run_id}.json" for run_id in sorted(expected_run_ids.values())),
        "manifest.json",
    ]

    manifest = json.loads(
        (evidence_directory / "manifest.json").read_text(encoding="utf-8")
    )
    assert [item["session_id"] for item in manifest["examples"]] == sorted(
        expected_run_ids.values()
    )
    assert [item["path"] for item in manifest["examples"]] == [
        f"{run_id}.json" for run_id in sorted(expected_run_ids.values())
    ]
    assert sorted(receipt_paths) == [
        f"{run_id}.json" for run_id in sorted(expected_run_ids.values())
    ]
    assert sorted(item["sha256"] for item in result["evidence"]["examples"]) == sorted(
        item["sha256"] for item in manifest["examples"]
    )
    for persona, run_id in expected_run_ids.items():
        payload = json.loads(
            (evidence_directory / f"{run_id}.json").read_text(encoding="utf-8")
        )
        assert payload["run"]["session_id"] == run_id
        assert payload["profile"]["persona"] == persona


@pytest.mark.parametrize(
    "untrusted_persona",
    [
        "unknown",
        "../beginner_student",
        "beginner_student/../../escape",
        "beginner-student",
        " beginner_student",
    ],
)
def test_evidence_export_rejects_untrusted_persona_before_any_write(
    tmp_path: Path,
    untrusted_persona: str,
) -> None:
    ledger = runner.CompetitionDemoLedger(settings=_settings())
    for persona in runner.REQUIRED_PERSONAS:
        ledger.record(_outcome(persona=persona))
    result = ledger.seal()
    result["session_id"] = "competition-local-20260813-untrusted"
    result["personas"][1]["persona"] = untrusted_persona
    evidence_directory = tmp_path / ".competition-runtime" / "evidence"

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_evidence_invalid",
    ):
        runner._export_safe_competition_evidence(  # noqa: SLF001
            result,
            directory=evidence_directory,
        )

    assert evidence_directory.exists() is False


@pytest.mark.parametrize("reported_path_kind", ["outside", "missing"])
def test_evidence_export_rejects_invalid_exporter_receipt_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reported_path_kind: str,
) -> None:
    from scripts import export_competition_examples as exporter

    ledger = runner.CompetitionDemoLedger(settings=_settings())
    for persona in runner.REQUIRED_PERSONAS:
        ledger.record(_outcome(persona=persona))
    result = ledger.seal()
    result["session_id"] = "competition-local-20260813-invalid-export-path"
    evidence_directory = tmp_path / ".competition-runtime" / "evidence"
    outside_path = tmp_path / "outside.json"
    outside_path.write_text("{}", encoding="utf-8")
    reported_path = (
        outside_path
        if reported_path_kind == "outside"
        else evidence_directory / "missing.json"
    )

    def invalid_receipt(**_kwargs: object) -> dict[str, str]:
        return {"path": str(reported_path), "sha256": "a" * 64}

    monkeypatch.setattr(exporter, "export_competition_example", invalid_receipt)

    with pytest.raises(
        runner.CompetitionDemoBlocked,
        match="competition_live_evidence_invalid",
    ):
        runner._export_safe_competition_evidence(  # noqa: SLF001
            result,
            directory=evidence_directory,
        )


def test_live_runner_persists_a_failure_ledger_when_an_observed_persona_overruns_budget(
    provisioned_db: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A post-dispatch receipt over ¥30 remains a failed demo session, never PASS."""

    key_file = tmp_path / "provider.key"
    key_file.write_text("test-only-key", encoding="utf-8")
    call_count = 0

    def fake_execute(
        db: Session,
        *,
        settings: object,
        session_id: str,
        persona: str,
        task_id: int,
        remaining_budget_cny_micros: int,
    ) -> dict[str, object]:
        nonlocal call_count
        del settings, session_id, remaining_budget_cny_micros
        call_count += 1
        task = db.get(GenerationTask, task_id)
        assert task is not None
        task.provider_request_count = 24
        db.commit()
        item = _outcome(
            persona=persona,
            dispatches=24,
            cost=15_000_000 if call_count == 1 else 16_000_000,
        )
        item["task_id"] = task_id
        return item

    monkeypatch.setattr(runner, "_execute_live_persona", fake_execute)

    with pytest.raises(runner.CompetitionDemoBlocked) as raised:
        runner.execute_competition_demo_live(
            provisioned_db,
            settings=_settings(),
            session_id="competition-local-20260809-001",
            provider_key_file=key_file,
        )

    failure = raised.value.failure_ledger
    assert call_count == 2
    assert isinstance(failure, dict)
    assert failure["status"] == "failed"
    assert failure["physical_dispatches"] == 48
    assert failure["actual_cost_cny_micros"] == 31_000_000
    assert failure["cost_status"] == "observed"
    event = provisioned_db.scalar(
        select(GenerationTaskEvent)
        .where(GenerationTaskEvent.event_type == "competition_live_failed")
        .order_by(GenerationTaskEvent.id.desc())
    )
    assert event is not None
    assert event.reason_code == "competition_live_budget_exceeded"
    assert event.public_metadata["actual_cost_cny_micros"] == 31_000_000
