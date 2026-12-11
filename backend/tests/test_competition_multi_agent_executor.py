"""Regression coverage for the competition-local real-provider decision hook.

The test double records a *simulated* transport dispatch through the active
Stage 4 budget.  It never builds an HTTP client or reads a provider secret.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - register all FK targets
from app.db.base import Base
from app.models.generation import AgentLog, GenerationTask, GenerationTaskCheckpoint, LearningGoal
from app.models.knowledge import CanonicalChunk, DocumentVersion, KnowledgeDocument
from app.models.multi_agent import (
    MultiAgentArbitration,
    MultiAgentCritique,
    MultiAgentProposal,
    MultiAgentTask,
    MultiAgentVote,
)
from app.models.user import UserAccount
from app.services import generation_runtime
from app.services.generation_budget import (
    GenerationBudget,
    activate_generation_budget,
    get_active_generation_budget,
    get_active_provider_dispatch_scope,
    reset_generation_budget,
)
from app.services.generation_source_service import CONTRACT_VERSION


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    with SessionLocal() as session:
        user = UserAccount(
            username="competition-multi-agent-owner",
            password_hash="x",
            role="user",
            status="active",
        )
        session.add(user)
        session.flush()
        goal = LearningGoal(
            user_id=user.id,
            raw_input="Build a grounded RAG learning path",
            topic="RAG",
            confirmed=True,
        )
        session.add(goal)
        session.flush()
        task = GenerationTask(
            user_id=user.id,
            learning_goal_id=goal.id,
            status="created",
            current_stage="target_recognition",
            generation_options={},
        )
        session.add(task)
        session.flush()
        generation_runtime.initialize_task_runtime(
            session,
            task=task,
            deadline_seconds=600,
            provider_request_limit=20,
            model_repair_limit=0,
        )
        session.commit()
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _claim(db: Session) -> generation_runtime.GenerationRuntimeGuard:
    guard = generation_runtime.claim_generation_task(
        db,
        task_id=1,
        worker_owner="competition-multi-agent-test-worker",
        lease_seconds=60,
    )
    assert guard is not None
    return guard


def _seed_review_checkpoint(
    db: Session,
    *,
    guard: generation_runtime.GenerationRuntimeGuard,
) -> dict[str, object]:
    context: dict[str, object] = {}
    for sequence, stage_code in enumerate(
        generation_runtime.GENERATION_STAGE_CODES[:-1], start=1
    ):
        context[stage_code] = {"status": "ok", "sequence": sequence}
        generation_runtime.write_stage_checkpoint(
            db,
            guard=guard,
            stage_code=stage_code,
            sequence=sequence,
            context=context,
            evidence_trace=None,
        )
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.current_stage = "decision"
    db.commit()
    return context


def _seed_verified_demo_chunk(db: Session) -> CanonicalChunk:
    document = KnowledgeDocument(
        knowledge_base_id="competition-rag-demo",
        document_key="competition-rag-guide",
        source_path="competition-rag-guide.md",
        source_format="markdown",
        data_scope="demo",
        status="active",
    )
    db.add(document)
    db.flush()
    version = DocumentVersion(
        document_id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        version_key="source-v1",
        source_version="source-v1",
        source_sha256="c" * 64,
        source_snapshot=b"# RAG\n",
        source_size_bytes=6,
        media_type="text/markdown",
        parser_contract_version="parser.v1",
        parser_name="markdown",
        parser_version="markdown-v1",
        chunk_contract_version="chunk.v1",
        parse_status="parsed",
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    db.add(version)
    db.flush()
    chunk = CanonicalChunk(
        document_version_id=version.id,
        knowledge_base_id=document.knowledge_base_id,
        knowledge_base_version="competition-rag-v1",
        data_scope="demo",
        chunk_id="knowledge://competition-rag/chunk-1",
        chunk_version="a" * 64,
        identity_version="canonical-chunk-id.v1",
        source_path=document.source_path,
        source_version="source-v1",
        parser_version="markdown-v1",
        chunk_contract_version="chunk.v1",
        sequence_no=1,
        heading_path=["RAG"],
        occurrence_index=1,
        source_locator={"line_start": 1, "line_end": 1},
        content="Grounded RAG content must cite verified canonical chunks.",
        excerpt="Grounded RAG content must cite verified canonical chunks.",
        content_sha256="b" * 64,
        metadata_payload={},
        verification_status="verified",
        verification_reasons=[],
    )
    db.add(chunk)
    db.flush()
    return chunk


def _seed_real_generation_logs(db: Session, *, task_id: int) -> None:
    for agent_key in (
        "diagnosis",
        "planning",
        "course_generation",
        "practice_test",
        "review",
    ):
        db.add(
            AgentLog(
                task_id=task_id,
                agent_key=agent_key,
                agent_name=agent_key,
                status="success",
                output_data={
                    "_agent_meta": {
                        "contract_version": CONTRACT_VERSION,
                        "stage_code": agent_key,
                        "source": "llm",
                        "execution_mode": "live",
                        "fallback_used": False,
                        "fallback_reason": "",
                        "model_provider": "openai_compatible",
                        "model_name": "competition-test-model",
                        "attempt_count": 1,
                        "retry_count": 0,
                        "repair_count": 0,
                        "output_complete": True,
                        "contributes_to_result": True,
                        "synthetic_trace": False,
                    }
                },
            )
        )
    db.commit()


def _set_predecision_repair_truth(
    db: Session,
    *,
    task_id: int,
    stage_code: str,
    stage_repair_count: object,
    task_repair_count: int,
    task_repair_limit: int = 6,
) -> GenerationTask:
    log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == task_id,
            AgentLog.agent_key == stage_code,
        )
    )
    task = db.get(GenerationTask, task_id)
    assert log is not None
    assert task is not None
    output_data = dict(log.output_data or {})
    agent_meta = dict(output_data.get("_agent_meta") or {})
    agent_meta["repair_count"] = stage_repair_count
    output_data["_agent_meta"] = agent_meta
    log.output_data = output_data
    task.model_repair_count = task_repair_count
    task.model_repair_limit = task_repair_limit
    db.commit()
    return task


@pytest.mark.parametrize("repair_count", [1, 6])
def test_predecision_generation_truth_allows_bounded_accounted_repair(
    db: Session,
    repair_count: int,
) -> None:
    from app.services.competition_multi_agent_executor import (
        _assert_predecision_generation_truth,
    )

    _seed_real_generation_logs(db, task_id=1)
    task = _set_predecision_repair_truth(
        db,
        task_id=1,
        stage_code="practice_test",
        stage_repair_count=repair_count,
        task_repair_count=repair_count,
    )

    _assert_predecision_generation_truth(db, parent=task)


@pytest.mark.parametrize(
    ("stage_repair_count", "task_repair_count", "task_repair_limit"),
    [
        (1, 0, 6),
        (0, 1, 6),
        (7, 7, 7),
    ],
)
def test_predecision_generation_truth_rejects_repair_ledger_mismatch_or_overrun(
    db: Session,
    stage_repair_count: int,
    task_repair_count: int,
    task_repair_limit: int,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        _assert_predecision_generation_truth,
    )

    _seed_real_generation_logs(db, task_id=1)
    task = _set_predecision_repair_truth(
        db,
        task_id=1,
        stage_code="practice_test",
        stage_repair_count=stage_repair_count,
        task_repair_count=task_repair_count,
        task_repair_limit=task_repair_limit,
    )

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_generation_truth_invalid",
    ):
        _assert_predecision_generation_truth(db, parent=task)


@pytest.mark.parametrize("invalid_repair_count", [None, True, -1])
def test_predecision_generation_truth_rejects_invalid_raw_repair_metadata(
    db: Session,
    invalid_repair_count: object,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        _assert_predecision_generation_truth,
    )

    _seed_real_generation_logs(db, task_id=1)
    task = _set_predecision_repair_truth(
        db,
        task_id=1,
        stage_code="practice_test",
        stage_repair_count=invalid_repair_count,
        task_repair_count=0,
    )

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_generation_truth_invalid",
    ):
        _assert_predecision_generation_truth(db, parent=task)


def _context(chunk: CanonicalChunk) -> dict[str, object]:
    return {
        "target_recognition": {"goal": "Build a RAG learning path"},
        "diagnosis": {"diagnosis_summary": "Beginner learner needs a grounded path."},
        "retrieval": {
            "knowledge_base_id": chunk.knowledge_base_id,
            "knowledge_insufficient": False,
            "fallback_used": False,
            "retrieved_chunks": [
                {
                    "chunk_id": chunk.chunk_id,
                    "chunk_version": chunk.chunk_version,
                    "content_sha256": chunk.content_sha256,
                    "excerpt": chunk.excerpt,
                }
            ],
        },
        "planning": {"course_title": "RAG Fundamentals"},
        "course_generation": {"chapter_contents": [{"title": "Grounding"}]},
        "practice_test": {"items": [{"question": "What is a citation?"}]},
        "review": {
            "can_start_learning": True,
            "quality_status": "approved",
            "review_status": "passed",
        },
    }


class _FakeProvider:
    """Server-side test double that accounts each fake dispatch through Stage 4."""

    provider_name = "openai_compatible"
    model_name = "competition-fake-model"

    def __init__(
        self,
        *,
        fallback_phase: str | None = None,
        malformed_phase: str | None = None,
        invalid_citation_phase: str | None = None,
        output_tokens: int = 3,
    ) -> None:
        self.fallback_phase = fallback_phase
        self.malformed_phase = malformed_phase
        self.invalid_citation_phase = invalid_citation_phase
        self.output_tokens = output_tokens
        self.malformed_emitted = False
        self.calls: list[object] = []
        self.observed_scopes: list[object] = []

    def invoke(self, call):  # noqa: ANN001 - structural protocol test double
        budget = get_active_generation_budget()
        assert budget is not None
        scope = get_active_provider_dispatch_scope()
        assert scope is call.dispatch_scope
        self.observed_scopes.append(scope)
        budget.before_provider_request()
        self.calls.append(call)
        if call.phase == self.fallback_phase:
            return call.response_type(
                content=json.dumps({"error": "fallback"}),
                provider=self.provider_name,
                model=self.model_name,
                usage={
                    "input_tokens": 2,
                    "output_tokens": self.output_tokens,
                    "total_tokens": 2 + self.output_tokens,
                },
                attempt_count=1,
                retry_count=0,
                fallback_used=True,
            )
        if (
            call.phase == self.malformed_phase
            and call.repair_of is None
            and not self.malformed_emitted
        ):
            self.malformed_emitted = True
            return call.response_type(
                content=json.dumps({"unexpected": "schema"}),
                provider=self.provider_name,
                model=self.model_name,
                usage={
                    "input_tokens": 2,
                    "output_tokens": self.output_tokens,
                    "total_tokens": 2 + self.output_tokens,
                },
                attempt_count=1,
                retry_count=0,
                fallback_used=False,
            )
        canonical_ref = call.allowed_evidence_refs[0]
        if call.phase == "proposal":
            payload = {
                "claim_summary": f"{call.participant_role} claim",
                "content": f"{call.participant_role} grounded proposal",
                "evidence_refs": [canonical_ref],
                "knowledge_insufficient": False,
            }
        elif call.phase == "critique":
            payload = {
                "stance": "support",
                "targeted_assertions": ["grounded claim"],
                "reason": "The proposal is supported by the canonical receipt.",
                "basis_evidence": [canonical_ref],
            }
        elif call.phase == "vote":
            payload = {
                "position": "approve",
                "reason": "Evidence and review agree.",
                "confidence": 0.9,
                "evidence_refs": [canonical_ref],
            }
        else:
            payload = {
                "verdict": "accept",
                "reason": "All three participants supplied grounded, reviewed output.",
                "rule_basis": ["competition_grounded_quorum"],
                "can_start_learning": True,
            }
        if call.phase == self.invalid_citation_phase:
            if call.phase == "proposal":
                payload["evidence_refs"] = ["canonical_chunk:999999"]
            elif call.phase == "critique":
                payload["basis_evidence"] = ["canonical_chunk:999999"]
            elif call.phase == "vote":
                payload["evidence_refs"] = ["canonical_chunk:999999"]
        return call.response_type(
            content=json.dumps(payload),
            provider=self.provider_name,
            model=self.model_name,
            usage={
                "input_tokens": 2,
                "output_tokens": self.output_tokens,
                "total_tokens": 2 + self.output_tokens,
            },
            attempt_count=1,
            retry_count=0,
            fallback_used=False,
        )


@contextmanager
def _active_runtime_budget(
    db: Session,
    *,
    guard: generation_runtime.GenerationRuntimeGuard,
    max_provider_requests: int = 20,
    max_model_repairs: int = 0,
):
    budget = GenerationBudget(
        max_provider_requests=max_provider_requests,
        max_runtime_seconds=600,
        max_model_repairs=max_model_repairs,
        initial_provider_request_count=0,
        reserve_provider_request=lambda: generation_runtime.reserve_runtime_budget(
            db,
            guard=guard,
            kind="provider_request",
        ),
        reserve_model_repair=lambda: generation_runtime.reserve_runtime_budget(
            db,
            guard=guard,
            kind="model_repair",
        ),
    )
    token = activate_generation_budget(budget)
    try:
        yield budget
    finally:
        reset_generation_budget(token)


def _pricing():
    from app.services.competition_multi_agent_executor import CompetitionProviderPricing

    return CompetitionProviderPricing(
        pricing_version="competition-test-price-v1",
        input_cny_micros_per_million_tokens=1_000_000,
        output_cny_micros_per_million_tokens=2_000_000,
    )


def test_real_provider_executor_seals_three_agent_trace_and_stage4_checkpoint(
    db: Session,
) -> None:
    from app.services.competition_multi_agent_executor import (
        load_competition_multi_agent_evidence,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider()

    with _active_runtime_budget(db, guard=guard):
        result = run_competition_multi_agent_decision(
            db,
            task_id=guard.task_id,
            runtime_guard=guard,
            checkpoint_context={**checkpoint_context, **_context(chunk)},
            provider=provider,
            pricing=_pricing(),
        )
    db.commit()

    task = db.get(MultiAgentTask, result.multi_agent_task_id)
    parent = db.get(GenerationTask, guard.task_id)
    checkpoint = db.scalar(
        select(GenerationTaskCheckpoint).where(
            GenerationTaskCheckpoint.task_id == guard.task_id,
            GenerationTaskCheckpoint.stage_code == "decision",
        )
    )
    decision_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == guard.task_id,
            AgentLog.agent_key == "decision",
        )
    )

    assert result.accepted is True
    assert result.physical_dispatches == 10
    assert result.provider_cost["actual_cost_cny_micros"] == 80
    assert len(provider.calls) == 10
    assert len(provider.observed_scopes) == 10
    assert {scope.agent_key for scope in provider.observed_scopes} == {
        "diagnosis",
        "planning",
        "review",
        "decision",
    }
    assert sum(
        scope.classification == "evidence" for scope in provider.observed_scopes
    ) == 3
    assert sum(
        scope.classification == "non_evidence"
        for scope in provider.observed_scopes
    ) == 7
    assert all(
        str(scope.logical_call_id).startswith("competition:t1:")
        for scope in provider.observed_scopes
    )
    assert len({scope.logical_call_id for scope in provider.observed_scopes}) == 10
    assert task is not None and task.state == "FINALIZED"
    assert task.data_scope == "demo"
    assert task.execution_mode == "real_provider"
    assert task.provider_role == "generation"
    assert parent is not None and parent.provider_request_count == 10
    assert len(list(db.scalars(select(MultiAgentProposal).where(MultiAgentProposal.task_id == task.id)))) == 3
    assert len(list(db.scalars(select(MultiAgentCritique).where(MultiAgentCritique.task_id == task.id)))) == 3
    assert len(list(db.scalars(select(MultiAgentVote).where(MultiAgentVote.task_id == task.id)))) == 3
    assert len(list(db.scalars(select(MultiAgentArbitration).where(MultiAgentArbitration.task_id == task.id)))) == 1
    assert checkpoint is not None
    assert checkpoint.context_payload["_multi_agent_runtime"]["state"] == "FINALIZED"
    assert decision_log is not None
    assert decision_log.output_data["_agent_meta"]["source"] == "llm"
    assert decision_log.output_data["competition_multi_agent"]["evidence_sha256"] == result.evidence_sha256
    evidence = load_competition_multi_agent_evidence(db, task_id=guard.task_id)
    assert evidence["physical_dispatches"] == 10
    assert evidence["provider_cost"] == result.provider_cost
    assert evidence["trace_sha256"] == result.trace_sha256
    assert evidence["evidence_sha256"] == result.evidence_sha256
    assert evidence["citations"] == decision_log.output_data["competition_multi_agent"][
        "evidence"
    ]
    assert evidence["decision"] == result.decision
    assert {
        row.role
        for row in db.scalars(
            select(MultiAgentProposal).where(MultiAgentProposal.task_id == task.id)
        )
    } == {"diagnosis", "planning", "review"}


@pytest.mark.parametrize(
    ("context_factory", "reason"),
    [
        (
            lambda chunk: {
                **_context(chunk),
                "retrieval": {"knowledge_insufficient": True, "retrieved_chunks": []},
            },
            "competition_multi_agent_knowledge_insufficient",
        ),
        (
            lambda chunk: {
                **_context(chunk),
                "retrieval": {**_context(chunk)["retrieval"], "fallback_used": True},
            },
            "competition_multi_agent_retrieval_fallback",
        ),
        (
            lambda chunk: {
                **_context(chunk),
                "review": {
                    **_context(chunk)["review"],
                    "quality_status": "rejected",
                    "can_start_learning": False,
                },
            },
            "competition_multi_agent_quality_gate_rejected",
        ),
        (
            lambda chunk: {
                **_context(chunk),
                "review": {
                    **_context(chunk)["review"],
                    "quality_status": "warning",
                    "can_start_learning": True,
                },
            },
            "competition_multi_agent_quality_gate_rejected",
        ),
    ],
)
def test_executor_fails_closed_before_provider_dispatch_without_verified_retrieval(
    db: Session,
    context_factory,
    reason: str,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider()

    with _active_runtime_budget(db, guard=guard):
        with pytest.raises(CompetitionMultiAgentExecutionError, match=reason):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **context_factory(chunk)},
                provider=provider,
                pricing=_pricing(),
            )

    task = db.scalar(select(MultiAgentTask).where(MultiAgentTask.generation_task_id == guard.task_id))
    assert provider.calls == []
    assert task is not None and task.state == "FAILED"


def test_executor_marks_fallback_as_failed_and_never_finalizes(
    db: Session,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider(fallback_phase="proposal")

    with _active_runtime_budget(db, guard=guard):
        with pytest.raises(
            CompetitionMultiAgentExecutionError,
            match="competition_multi_agent_provider_fallback",
        ):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **_context(chunk)},
                provider=provider,
                pricing=_pricing(),
            )

    task = db.scalar(select(MultiAgentTask).where(MultiAgentTask.generation_task_id == guard.task_id))
    assert task is not None and task.state == "FAILED"
    assert len(provider.calls) == 1
    assert db.scalar(select(MultiAgentArbitration).where(MultiAgentArbitration.task_id == task.id)) is None
    decision_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == guard.task_id,
            AgentLog.agent_key == "decision",
        )
    )
    assert decision_log is not None
    failure_trace = decision_log.output_data["competition_multi_agent"]
    assert failure_trace["physical_dispatches"] == 1
    assert failure_trace["calls"][0]["fallback_used"] is True
    assert failure_trace["provider_cost"]["actual_cost_cny_micros"] == 8
    assert decision_log.output_data["_agent_meta"]["fallback_used"] is True


def test_executor_reserves_all_ten_calls_before_any_provider_dispatch(
    db: Session,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.provider_request_count = 11
    db.commit()
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider()

    with _active_runtime_budget(db, guard=guard):
        with pytest.raises(
            CompetitionMultiAgentExecutionError,
            match="competition_multi_agent_provider_budget_insufficient",
        ):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **_context(chunk)},
                provider=provider,
                pricing=_pricing(),
            )

    assert provider.calls == []
    task = db.scalar(select(MultiAgentTask).where(MultiAgentTask.generation_task_id == guard.task_id))
    assert task is not None and task.state == "FAILED"


def test_executor_rejects_a_predictable_ten_call_cost_before_any_provider_dispatch(
    db: Session,
) -> None:
    """The fixed 10-call protocol must reserve its capped output cost up front."""

    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        CompetitionProviderPricing,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider()
    pricing = CompetitionProviderPricing(
        pricing_version="competition-test-expensive-v1",
        input_cny_micros_per_million_tokens=1_000_000,
        output_cny_micros_per_million_tokens=1_000_000,
    )

    with _active_runtime_budget(db, guard=guard):
        with pytest.raises(
            CompetitionMultiAgentExecutionError,
            match="competition_multi_agent_cost_reservation_exceeded",
        ):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **_context(chunk)},
                provider=provider,
                pricing=pricing,
                max_cost_cny_micros=10_000,
            )

    assert provider.calls == []
    task = db.scalar(
        select(MultiAgentTask).where(MultiAgentTask.generation_task_id == guard.task_id)
    )
    assert task is not None and task.state == "FAILED"


def test_cost_guard_keeps_an_observed_over_ceiling_receipt_for_failure_evidence() -> None:
    """A provider cannot turn an oversized completed response into a zero-cost failure."""

    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        CompetitionProviderCostGuard,
    )

    guard = CompetitionProviderCostGuard(
        pricing=_pricing(),
        max_cost_cny_micros=1_000_000,
    )
    reservation = guard.reserve_provider_call(
        messages=[{"role": "user", "content": "grounded competition decision"}],
        max_output_tokens=1024,
    )

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_usage_exceeds_reserved_bound",
    ):
        guard.settle_provider_call(
            reservation,
            usage={
                "usage_complete": True,
                "input_tokens": 2,
                "output_tokens": 1025,
                "total_tokens": 1027,
            },
        )

    receipt = guard.receipt()
    assert receipt["cost_status"] == "observed"
    assert receipt["physical_dispatches"] == 1
    assert receipt["actual_cost_cny_micros"] is not None


def test_executor_persists_a_failed_trace_when_a_provider_receipt_exceeds_its_bound(
    db: Session,
) -> None:
    """The response has already arrived, so the durable ledger must say failed, not PASS."""

    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        CompetitionProviderCostGuard,
        activate_competition_provider_cost_guard,
        reset_competition_provider_cost_guard,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider(output_tokens=1025)
    cost_guard = CompetitionProviderCostGuard(
        pricing=_pricing(),
        max_cost_cny_micros=1_000_000,
    )
    token = activate_competition_provider_cost_guard(cost_guard)
    try:
        with _active_runtime_budget(db, guard=guard):
            with pytest.raises(
                CompetitionMultiAgentExecutionError,
                match="competition_multi_agent_usage_exceeds_reserved_bound",
            ):
                run_competition_multi_agent_decision(
                    db,
                    task_id=guard.task_id,
                    runtime_guard=guard,
                    checkpoint_context={**checkpoint_context, **_context(chunk)},
                    provider=provider,
                    pricing=_pricing(),
                )
    finally:
        reset_competition_provider_cost_guard(token)

    task = db.scalar(
        select(MultiAgentTask).where(MultiAgentTask.generation_task_id == guard.task_id)
    )
    decision_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == guard.task_id,
            AgentLog.agent_key == "decision",
        )
    )
    assert len(provider.calls) == 1
    assert task is not None and task.state == "FAILED"
    assert decision_log is not None
    trace = decision_log.output_data["competition_multi_agent"]
    assert trace["accepted"] is False
    assert trace["physical_dispatches"] == 1
    assert trace["provider_cost"]["actual_cost_cny_micros"] is not None


def test_executor_rejects_formal_course_variant_before_any_provider_dispatch(
    db: Session,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.generation_options = {
        "generation_mode": "full",
        "course_variant": "formal",
    }
    db.commit()
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    provider = _FakeProvider()

    with _active_runtime_budget(db, guard=guard):
        with pytest.raises(
            CompetitionMultiAgentExecutionError,
            match="competition_multi_agent_demo_scope_required",
        ):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **_context(chunk)},
                provider=provider,
                pricing=_pricing(),
            )

    task = db.scalar(
        select(MultiAgentTask).where(
            MultiAgentTask.generation_task_id == guard.task_id
        )
    )
    assert provider.calls == []
    assert task is not None and task.state == "FAILED"


@pytest.mark.parametrize(
    ("provider", "reason"),
    [
        (
            _FakeProvider(malformed_phase="proposal"),
            "competition_multi_agent_schema_invalid",
        ),
        (
            _FakeProvider(invalid_citation_phase="proposal"),
            "competition_multi_agent_citation_invalid",
        ),
    ],
)
def test_executor_rejects_malformed_or_noncanonical_provider_outputs(
    db: Session,
    provider: _FakeProvider,
    reason: str,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)

    with _active_runtime_budget(db, guard=guard):
        with pytest.raises(CompetitionMultiAgentExecutionError, match=reason):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **_context(chunk)},
                provider=provider,
                pricing=_pricing(),
            )

    task = db.scalar(
        select(MultiAgentTask).where(
            MultiAgentTask.generation_task_id == guard.task_id
        )
    )
    assert task is not None and task.state == "FAILED"
    assert len(provider.calls) == 1
    assert db.scalar(
        select(MultiAgentArbitration).where(MultiAgentArbitration.task_id == task.id)
    ) is None


def test_server_gateway_installs_only_the_decision_hook(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner's gateway can inject one internal hook, never /simulate."""
    from app.services.competition_multi_agent_executor import (
        run_competition_generation_task,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    provider = _FakeProvider()
    captured: dict[str, object] = {}

    def fake_generation_runner(session: Session, **kwargs: object) -> GenerationTask:
        assert session is db
        captured.update(kwargs)
        return parent

    monkeypatch.setattr(
        "app.agents.mock_orchestrator.run_generation_task",
        fake_generation_runner,
    )

    returned = run_competition_generation_task(
        db,
        task_id=guard.task_id,
        runtime_guard=guard,
        provider=provider,
        pricing=_pricing(),
    )

    assert returned is parent
    assert captured["task_id"] == guard.task_id
    assert captured["runtime_guard"] is guard
    assert captured["strict_formal_execution"] is False
    hook = captured["competition_decision_hook"]
    assert callable(hook)
    with _active_runtime_budget(db, guard=guard):
        decision = hook(
            db,
            task=parent,
            checkpoint_context={**checkpoint_context, **_context(chunk)},
            guard=guard,
        )
    assert decision["accepted"] is True
    assert len(provider.calls) == 10


def test_openai_adapter_allows_one_local_parse_repair_without_provider_retry() -> None:
    from app.services.competition_multi_agent_executor import (
        OpenAICompatibleCompetitionProvider,
    )

    settings = SimpleNamespace(
        llm_provider="openai_compatible",
        llm_enabled=True,
        llm_max_attempts=1,
        llm_structured_max_model_repairs=0,
        llm_task_max_model_repairs=6,
        llm_structured_max_local_repairs=1,
        openai_compatible_model="competition-fake-model",
        llm_model="",
    )

    provider = OpenAICompatibleCompetitionProvider(settings=settings)

    assert provider.model_name == "competition-fake-model"


def test_openai_adapter_rejects_task_model_repair_budget_above_six() -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        OpenAICompatibleCompetitionProvider,
    )

    settings = SimpleNamespace(
        llm_provider="openai_compatible",
        llm_enabled=True,
        llm_max_attempts=1,
        llm_structured_max_model_repairs=0,
        llm_task_max_model_repairs=7,
        llm_structured_max_local_repairs=1,
        openai_compatible_model="competition-fake-model",
        llm_model="",
    )

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_repairs_forbidden",
    ):
        OpenAICompatibleCompetitionProvider(settings=settings)


@pytest.mark.parametrize("invalid_task_model_repairs", [None, -1, True])
def test_openai_adapter_rejects_invalid_task_model_repair_budget(
    invalid_task_model_repairs: object,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        OpenAICompatibleCompetitionProvider,
    )

    settings = SimpleNamespace(
        llm_provider="openai_compatible",
        llm_enabled=True,
        llm_max_attempts=1,
        llm_structured_max_model_repairs=0,
        llm_task_max_model_repairs=invalid_task_model_repairs,
        llm_structured_max_local_repairs=1,
        openai_compatible_model="competition-fake-model",
        llm_model="",
    )

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_repairs_forbidden",
    ):
        OpenAICompatibleCompetitionProvider(settings=settings)


def test_openai_adapter_requests_json_mode_and_disables_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import competition_multi_agent_executor as executor

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return '{"ok":true}'

    monkeypatch.setattr(executor, "llm_chat", fake_chat)
    monkeypatch.setattr(
        executor,
        "get_last_llm_trace",
        lambda: {
            "provider": "openai_compatible",
            "model": "competition-fake-model",
            "attempt_count": 1,
            "retry_count": 0,
            "usage_complete": True,
            "input_tokens": 10,
            "output_tokens": 5,
            "total_tokens": 15,
        },
    )
    provider = executor.OpenAICompatibleCompetitionProvider(
        settings=SimpleNamespace(
            llm_provider="openai_compatible",
            llm_enabled=True,
            llm_max_attempts=1,
            llm_structured_max_model_repairs=0,
            llm_task_max_model_repairs=0,
            llm_structured_max_local_repairs=1,
            openai_compatible_model="competition-fake-model",
            llm_model="",
        )
    )
    call = executor.CompetitionProviderCall(
        phase="proposal",
        participant_role="generator",
        participant_call_id="call-1",
        logical_call_id="logical-1",
        messages=({"role": "user", "content": "return JSON"},),
        allowed_evidence_refs=("evidence:1",),
        dispatch_scope=executor.ProviderDispatchScope(
            classification="non_evidence",
            agent_key="decision",
            logical_call_id="logical-1",
        ),
    )

    response = provider.invoke(call)

    assert response.attempt_count == 1
    assert captured["response_format"] == "json_object"
    assert captured["thinking_mode"] == "disabled_if_supported"


def test_openai_adapter_reads_usage_inside_async_dispatch_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import competition_multi_agent_executor as executor
    from app.services import llm_service

    content = '{"ok":true}'

    async def fake_chat(**_kwargs):
        llm_service._record_llm_trace(  # noqa: SLF001 - transport seam regression
            provider="openai_compatible",
            model="competition-fake-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=content,
            usage={
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
            },
        )
        return content

    monkeypatch.setattr(executor, "llm_chat", fake_chat)
    token = llm_service._LAST_LLM_TRACE.set({})  # noqa: SLF001
    try:
        provider = executor.OpenAICompatibleCompetitionProvider(
            settings=SimpleNamespace(
                llm_provider="openai_compatible",
                llm_enabled=True,
                llm_max_attempts=1,
                llm_structured_max_model_repairs=0,
                llm_task_max_model_repairs=6,
                llm_structured_max_local_repairs=1,
                openai_compatible_model="competition-fake-model",
                llm_model="",
            )
        )
        response = provider.invoke(
            executor.CompetitionProviderCall(
                phase="proposal",
                participant_role="generator",
                participant_call_id="call-usage",
                logical_call_id="logical-usage",
                messages=({"role": "user", "content": "return JSON"},),
                allowed_evidence_refs=("evidence:1",),
                dispatch_scope=executor.ProviderDispatchScope(
                    classification="non_evidence",
                    agent_key="decision",
                    logical_call_id="logical-usage",
                ),
            )
        )
    finally:
        llm_service._LAST_LLM_TRACE.reset(token)  # noqa: SLF001

    assert response.attempt_count == 1
    assert response.retry_count == 0
    assert response.usage == {
        "usage_complete": True,
        "input_tokens": 10,
        "output_tokens": 5,
        "total_tokens": 15,
    }
    assert response.finish_reason == "stop"
    assert response.output_bytes == len(content.encode("utf-8"))


@pytest.mark.parametrize("local_repair_limit", [0, 2])
def test_openai_adapter_rejects_other_local_parse_repair_limits(
    local_repair_limit: int,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        OpenAICompatibleCompetitionProvider,
    )

    settings = SimpleNamespace(
        llm_provider="openai_compatible",
        llm_enabled=True,
        llm_max_attempts=1,
        llm_structured_max_model_repairs=0,
        llm_task_max_model_repairs=0,
        llm_structured_max_local_repairs=local_repair_limit,
        openai_compatible_model="competition-fake-model",
        llm_model="",
    )

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_local_repair_limit_invalid",
    ):
        OpenAICompatibleCompetitionProvider(settings=settings)


def test_multi_agent_payload_extracts_complete_json_without_relaxing_schema() -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        _ProposalPayload,
        _parse_payload,
    )

    record: dict[str, object] = {}
    payload = _parse_payload(
        '```json\n{"claim_summary":"supported","content":"grounded",'
        '"evidence_refs":["evidence:1"],"knowledge_insufficient":false}\n```',
        _ProposalPayload,
        record=record,
    )

    assert payload.claim_summary == "supported"
    assert record["local_repair_count"] == 1
    assert record["schema_validation"]["validation_status"] == "passed"

    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_schema_invalid",
    ):
        _parse_payload(
            '```json\n{"claim_summary":"unsupported","content":"grounded",'
            '"knowledge_insufficient":false}\n```',
            _ProposalPayload,
        )


@pytest.mark.parametrize(
    ("content", "classification", "field_paths", "error_type"),
    [
        (
            '{"content":"grounded","evidence_refs":["evidence:1"]}',
            "schema_validation_error",
            ["claim_summary"],
            "missing",
        ),
        (
            '{"claim_summary":"ok","content":"grounded",'
            '"evidence_refs":["evidence:1"],"unexpected":"private"}',
            "schema_validation_error",
            ["<extra>"],
            "extra_forbidden",
        ),
        (
            '{"claim_summary":"ok","content":"grounded",'
            '"evidence_refs":["evidence:1"],"knowledge_insufficient":"no"}',
            "schema_validation_error",
            ["knowledge_insufficient"],
            "bool_type",
        ),
        (
            "not-json-private-value",
            "json_syntax_error",
            [],
            "json_invalid",
        ),
    ],
)
def test_multi_agent_payload_records_only_safe_validation_metadata(
    content: str,
    classification: str,
    field_paths: list[str],
    error_type: str,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        _ProposalPayload,
        _parse_payload,
    )

    record: dict[str, object] = {}
    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_schema_invalid",
    ):
        _parse_payload(content, _ProposalPayload, record=record)

    assert record["schema_validation"] == {
        "contract_version": "competition.multi-agent.schema-validation.v1",
        "validation_status": "failed",
        "failure_classification": classification,
        "validation_error_count": 1,
        "validation_error_types": {error_type: 1},
        "validation_field_paths": field_paths,
        "parsed_top_level_type": "object" if content.startswith("{") else "invalid",
    }
    serialized = json.dumps(record, sort_keys=True)
    assert "private" not in serialized
    assert content not in serialized


def test_multi_agent_payload_reports_length_and_enum_without_values() -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        _ProposalPayload,
        _VotePayload,
        _parse_payload,
    )

    cases = [
        (
            json.dumps(
                {
                    "claim_summary": "x" * 513,
                    "content": "grounded",
                    "evidence_refs": ["evidence:1"],
                }
            ),
            _ProposalPayload,
            "claim_summary",
            "string_too_long",
        ),
        (
            json.dumps({"position": "private-enum", "confidence": 0.5}),
            _VotePayload,
            "position",
            "literal_error",
        ),
    ]
    for content, model, path, error_type in cases:
        record: dict[str, object] = {}
        with pytest.raises(CompetitionMultiAgentExecutionError):
            _parse_payload(content, model, record=record)
        metadata = record["schema_validation"]
        assert metadata["validation_field_paths"] == [path]
        assert metadata["validation_error_types"] == {error_type: 1}
        assert "private-enum" not in json.dumps(metadata, sort_keys=True)


@pytest.mark.parametrize(
    ("phase", "model"),
    [
        ("proposal", "_ProposalPayload"),
        ("critique", "_CritiquePayload"),
        ("vote", "_VotePayload"),
        ("arbitration", "_ArbitrationPayload"),
    ],
)
def test_response_contract_is_the_enforced_pydantic_json_schema(
    phase: str,
    model: str,
) -> None:
    from app.services import competition_multi_agent_executor as executor

    schema_model = getattr(executor, model)
    assert executor._response_contract(phase) == schema_model.model_json_schema()
    assert executor._response_contract(phase)["additionalProperties"] is False


def test_executor_repairs_one_schema_invalid_logical_action_and_balances_trace(
    db: Session,
) -> None:
    from app.services.competition_multi_agent_executor import (
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.provider_request_limit = 24
    parent.model_repair_limit = 1
    db.commit()
    provider = _FakeProvider(malformed_phase="proposal")

    with _active_runtime_budget(
        db,
        guard=guard,
        max_provider_requests=24,
        max_model_repairs=1,
    ) as budget:
        result = run_competition_multi_agent_decision(
            db,
            task_id=guard.task_id,
            runtime_guard=guard,
            checkpoint_context={**checkpoint_context, **_context(chunk)},
            provider=provider,
            pricing=_pricing(),
        )

    assert result.accepted is True
    assert result.physical_dispatches == 11
    assert budget.model_repair_count == 1
    assert parent.provider_request_count == 11
    decision_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == guard.task_id,
            AgentLog.agent_key == "decision",
        )
    )
    assert decision_log is not None
    calls = decision_log.output_data["competition_multi_agent"]["calls"]
    assert len(calls) == 11
    repair_records = [record for record in calls if record["repair_of"]]
    assert len(repair_records) == 1
    assert repair_records[0]["logical_call_kind"] == "repair"
    assert repair_records[0]["repair_of"].endswith(":proposal:diagnosis:r1")
    assert calls[0]["schema_validation"]["validation_status"] == "failed"
    assert repair_records[0]["schema_validation"]["validation_status"] == "passed"
    repair_prompt = "\n".join(
        message["content"] for message in provider.calls[1].messages
    )
    assert '"unexpected"' not in repair_prompt
    assert "invalid_response" not in repair_prompt
    assert len({record["protocol_action_id"] for record in calls}) == 10
    trace = decision_log.output_data["competition_multi_agent"]
    assert trace["logical_actions"] == 10
    assert trace["repair_dispatches"] == 1
    assert trace["physical_dispatches"] == 11


def test_executor_does_not_repair_when_capacity_cannot_finish_remaining_actions(
    db: Session,
) -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
        run_competition_multi_agent_decision,
    )

    guard = _claim(db)
    checkpoint_context = _seed_review_checkpoint(db, guard=guard)
    chunk = _seed_verified_demo_chunk(db)
    _seed_real_generation_logs(db, task_id=guard.task_id)
    parent = db.get(GenerationTask, guard.task_id)
    assert parent is not None
    parent.provider_request_limit = 10
    parent.model_repair_limit = 1
    db.commit()
    provider = _FakeProvider(malformed_phase="proposal")

    with _active_runtime_budget(
        db,
        guard=guard,
        max_provider_requests=10,
        max_model_repairs=1,
    ) as budget:
        with pytest.raises(
            CompetitionMultiAgentExecutionError,
            match="competition_multi_agent_schema_invalid",
        ):
            run_competition_multi_agent_decision(
                db,
                task_id=guard.task_id,
                runtime_guard=guard,
                checkpoint_context={**checkpoint_context, **_context(chunk)},
                provider=provider,
                pricing=_pricing(),
            )

    assert len(provider.calls) == 1
    assert budget.model_repair_count == 0


@pytest.mark.parametrize(
    ("phase", "participant_role", "model_name", "expected_instruction"),
    [
        (
            "proposal",
            "diagnosis",
            "_ProposalPayload",
            "`evidence_refs` must contain 1 to 8 unique values selected from "
            "`allowed_evidence_refs`. If `allowed_evidence_refs` contains more "
            "than 8 values, select only the 1 to 8 values that most directly "
            "support this response; never copy or echo the entire allowed list.",
        ),
        (
            "critique",
            "planning",
            "_CritiquePayload",
            "`targeted_assertions` must contain 1 to 8 unique assertions, and "
            "`basis_evidence` must contain 1 to 8 unique values selected from "
            "`allowed_evidence_refs`. If `allowed_evidence_refs` contains more "
            "than 8 values, select only the 1 to 8 values that most directly "
            "support this response; never copy or echo the entire allowed list.",
        ),
        (
            "vote",
            "review",
            "_VotePayload",
            "`evidence_refs` must contain 0 to 8 unique values selected from "
            "`allowed_evidence_refs`; 0 is allowed only for an abstain vote, "
            "while every non-abstain vote must include 1 to 8 supporting "
            "references. If `allowed_evidence_refs` contains more than 8 values, "
            "select only the values that most directly support this response; "
            "never copy or echo the entire allowed list.",
        ),
        (
            "arbitration",
            "arbitrator",
            "_ArbitrationPayload",
            "`rule_basis` must contain 0 to 12 entries.",
        ),
    ],
)
def test_multi_agent_initial_and_repair_prompts_state_phase_cardinality(
    phase: str,
    participant_role: str,
    model_name: str,
    expected_instruction: str,
) -> None:
    from app.services import competition_multi_agent_executor as executor

    allowed = tuple(f"evidence:{index}" for index in range(1, 14))
    model = getattr(executor, model_name)
    call = executor._provider_call(
        task=SimpleNamespace(id=7, generation_task_id=11),
        phase=phase,
        participant_role=participant_role,
        allowed_evidence_refs=allowed,
        payload={"test": "safe"},
    )
    repair_call = executor._schema_repair_provider_call(
        call=call,
        model=model,
        validation_metadata={"validation_status": "failed"},
    )

    initial_prompt = json.loads(call.messages[-1]["content"])
    repair_prompt = json.loads(repair_call.messages[-1]["content"])
    assert initial_prompt["cardinality_instruction"] == expected_instruction
    assert repair_prompt["cardinality_instruction"] == expected_instruction
    assert initial_prompt["allowed_evidence_refs"] == list(allowed)
    assert repair_prompt["allowed_evidence_refs"] == list(allowed)
    assert len(call.allowed_evidence_refs) == 13
    assert len(repair_call.allowed_evidence_refs) == 13
    assert initial_prompt["response_schema"] == model.model_json_schema()
    assert repair_prompt["response_schema"] == model.model_json_schema()


class _ProposalEvidenceCardinalityProvider:
    provider_name = "openai_compatible"
    model_name = "competition-fake-model"

    def __init__(self, *, repair_count: int) -> None:
        self.repair_count = repair_count
        self.calls: list[object] = []

    def invoke(self, call):  # noqa: ANN001 - structural protocol test double
        budget = get_active_generation_budget()
        assert budget is not None
        assert get_active_provider_dispatch_scope() is call.dispatch_scope
        budget.before_provider_request()
        self.calls.append(call)
        selected_count = 13 if call.repair_of is None else self.repair_count
        payload = {
            "claim_summary": "grounded proposal",
            "content": "grounded content",
            "evidence_refs": list(call.allowed_evidence_refs[:selected_count]),
            "knowledge_insufficient": False,
        }
        return call.response_type(
            content=json.dumps(payload),
            provider=self.provider_name,
            model=self.model_name,
            usage={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5},
            attempt_count=1,
            retry_count=0,
            fallback_used=False,
        )


def _parse_overlong_proposal_with_one_repair(
    *,
    provider: _ProposalEvidenceCardinalityProvider,
    records: list[dict[str, object]],
):
    from app.services import competition_multi_agent_executor as executor

    allowed = tuple(f"evidence:{index}" for index in range(1, 14))
    call = executor._provider_call(
        task=SimpleNamespace(id=7, generation_task_id=11),
        phase="proposal",
        participant_role="diagnosis",
        allowed_evidence_refs=allowed,
        payload={"test": "safe"},
    )
    budget = GenerationBudget(
        max_provider_requests=24,
        max_runtime_seconds=60,
        max_model_repairs=1,
    )
    token = activate_generation_budget(budget)
    try:
        response = executor._invoke_provider(
            provider,
            call=call,
            call_records=records,
        )
        parsed = executor._parse_payload_with_one_provider_repair(
            provider=provider,
            call=call,
            response=response,
            model=executor._ProposalPayload,
            call_records=records,
        )
    finally:
        reset_generation_budget(token)
    return allowed, provider, records, budget, parsed


def test_overlong_proposal_repair_selects_eight_without_local_truncation() -> None:
    provider = _ProposalEvidenceCardinalityProvider(repair_count=8)
    records: list[dict[str, object]] = []
    allowed, provider, records, budget, (payload, accepted_call) = (
        _parse_overlong_proposal_with_one_repair(
            provider=provider,
            records=records,
        )
    )

    assert payload.evidence_refs == list(allowed[:8])
    assert accepted_call.repair_of is not None
    assert len(provider.calls) == 2
    assert all(call.allowed_evidence_refs == allowed for call in provider.calls)
    assert records[0]["schema_validation"]["validation_error_types"] == {
        "too_long": 1
    }
    assert records[1]["schema_validation"]["validation_status"] == "passed"
    assert budget.model_repair_count == 1


def test_overlong_proposal_repair_still_overlong_fails_closed() -> None:
    from app.services.competition_multi_agent_executor import (
        CompetitionMultiAgentExecutionError,
    )

    provider = _ProposalEvidenceCardinalityProvider(repair_count=13)
    records: list[dict[str, object]] = []
    with pytest.raises(
        CompetitionMultiAgentExecutionError,
        match="competition_multi_agent_schema_invalid",
    ):
        _parse_overlong_proposal_with_one_repair(
            provider=provider,
            records=records,
        )

    allowed = tuple(f"evidence:{index}" for index in range(1, 14))
    assert len(provider.calls) == 2
    assert all(call.allowed_evidence_refs == allowed for call in provider.calls)
    assert [
        record["schema_validation"]["validation_error_types"]
        for record in records
    ] == [{"too_long": 1}, {"too_long": 1}]
