"""Regression coverage for the server-only formal generation boundary.

These tests deliberately stop before an LLM client is built.  They prove that
formal acceptance cannot reuse the demo/seed/mock path merely by changing
client-visible task JSON.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def _formal_task(*, options: dict[str, object] | None = None):
    return SimpleNamespace(
        id=91,
        status="created",
        provider_request_count=0,
        model_repair_count=0,
        generation_options={
            "generation_mode": "full",
            "course_variant": "formal",
            "is_preview": False,
            "_task_meta": {
                "execution_mode": "live",
                "profile_source": "diagnosed",
            },
            **(options or {}),
        },
    )


def _real_settings():
    return SimpleNamespace(
        llm_enabled=True,
        llm_provider="openai-compatible",
        llm_base_url="https://provider.example.invalid",
        llm_model="formal-model",
        llm_max_attempts=1,
        llm_structured_max_model_repairs=0,
        formal_generation_pricing_version="test-price-v1",
        formal_generation_input_cny_micros_per_million_tokens=1_000_000,
        formal_generation_output_cny_micros_per_million_tokens=2_000_000,
    )


def test_formal_generation_rejects_missing_real_provider_before_executor() -> None:
    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        assert_formal_generation_task_preconditions,
    )

    disabled = SimpleNamespace(
        llm_enabled=False,
        llm_provider="none",
        llm_base_url="",
        llm_model="",
        llm_max_attempts=1,
        llm_structured_max_model_repairs=0,
    )
    with pytest.raises(FormalGenerationRejected, match="formal_provider_unavailable"):
        assert_formal_generation_task_preconditions(_formal_task(), settings=disabled)


@pytest.mark.parametrize(
    "options",
    [
        {"source_preview_course_id": 12},
        {"_task_meta": {"execution_mode": "test_double", "profile_source": "diagnosed"}},
        {"_task_meta": {"execution_mode": "live", "profile_source": "seed"}},
        {"is_preview": True},
    ],
)
def test_formal_generation_rejects_demo_seed_and_test_double_markers(options) -> None:
    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        assert_formal_generation_task_preconditions,
    )

    with pytest.raises(FormalGenerationRejected):
        assert_formal_generation_task_preconditions(
            _formal_task(options=options), settings=_real_settings()
        )


def test_formal_completion_rejects_any_fallback_or_non_real_provider_stage() -> None:
    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        assert_formal_generation_completion,
    )

    summary = {
        "content_source": "real_llm",
        "execution_mode": "live",
        "output_complete": True,
        "fallback_used": False,
        "seed_involved": False,
        "synthetic_trace": False,
        "source_breakdown": {
            "profile_diagnosis": {
                "source": "llm",
                "execution_mode": "live",
                "fallback_used": False,
                "final_attempt_count": 1,
                "provider": "openai-compatible",
                "model": "formal-model",
                "output_complete": True,
                "synthetic_trace": False,
            },
            "planning": {
                "source": "llm",
                "execution_mode": "live",
                "fallback_used": True,
                "final_attempt_count": 1,
                "provider": "openai-compatible",
                "model": "formal-model",
                "output_complete": True,
                "synthetic_trace": False,
            },
        },
    }
    with pytest.raises(FormalGenerationRejected, match="formal_generation_fallback_observed"):
        assert_formal_generation_completion(summary)


@pytest.mark.parametrize(
    ("override", "error"),
    [
        ({"llm_max_attempts": 2}, "formal_provider_retry_configuration_forbidden"),
        (
            {"llm_structured_max_model_repairs": 1},
            "formal_provider_repair_configuration_forbidden",
        ),
    ],
)
def test_formal_generation_rejects_retry_and_model_repair_configuration(
    override, error
) -> None:
    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        assert_formal_generation_task_preconditions,
    )

    values = vars(_real_settings()).copy()
    values.update(override)
    with pytest.raises(FormalGenerationRejected, match=error):
        assert_formal_generation_task_preconditions(
            _formal_task(), settings=SimpleNamespace(**values)
        )


def test_server_only_entry_invokes_strict_orchestrator_without_provider_dispatch(monkeypatch) -> None:
    from app.models.generation import GenerationTask
    from app.services import formal_generation_service

    task = _formal_task()
    task.status = "running"

    class FakeDb:
        def get(self, model, key):
            assert model is GenerationTask
            assert key == task.id
            return task

    captured = {}

    def fake_executor(
        db,
        *,
        task_id,
        runtime_guard,
        strict_formal_execution,
        formal_reservation_id,
        formal_persona,
        formal_knowledge_target,
    ):
        captured.update(
            db=db,
            task_id=task_id,
            runtime_guard=runtime_guard,
            strict_formal_execution=strict_formal_execution,
            formal_reservation_id=formal_reservation_id,
            formal_persona=formal_persona,
            formal_knowledge_target=formal_knowledge_target,
        )
        return task

    monkeypatch.setattr(formal_generation_service, "get_settings", _real_settings)
    monkeypatch.setattr(formal_generation_service, "_run_generation_task", fake_executor)
    monkeypatch.setattr(
        formal_generation_service,
        "assert_formal_generation_task_preconditions",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        formal_generation_service,
        "resolve_formal_generation_knowledge_target_for_dispatch",
        lambda _db, *, task, reservation_id, persona, runtime_guard: object(),
    )

    assert formal_generation_service.run_formal_generation_task(
        FakeDb(),
        task_id=task.id,
        reservation_id="formal-reservation-001",
        persona="beginner",
        runtime_guard="server-lease",
    ) is task
    assert captured == {
        "db": captured["db"],
        "task_id": task.id,
        "runtime_guard": "server-lease",
        "strict_formal_execution": True,
        "formal_reservation_id": "formal-reservation-001",
        "formal_persona": "beginner",
        "formal_knowledge_target": captured["formal_knowledge_target"],
    }


def test_server_only_entry_refuses_an_unbound_formal_knowledge_target(monkeypatch) -> None:
    """A client-created formal task cannot select the default KB implicitly."""

    from app.models.generation import GenerationTask
    from app.services import formal_generation_service
    from app.services.formal_generation_service import FormalGenerationRejected

    task = _formal_task()
    task.status = "running"

    class FakeDb:
        def get(self, model, key):
            assert model is GenerationTask
            assert key == task.id
            return task

    monkeypatch.setattr(formal_generation_service, "get_settings", _real_settings)

    with pytest.raises(
        FormalGenerationRejected, match="formal_generation_runtime_guard_invalid"
    ):
        formal_generation_service.run_formal_generation_task(
            FakeDb(),
            task_id=task.id,
            reservation_id="formal-reservation-001",
            persona="beginner",
            runtime_guard="server-lease",
        )


def test_formal_provider_cost_reads_server_agent_log_usage_only() -> None:
    from app.services.formal_generation_service import collect_formal_provider_cost
    from app.services.generation_source_service import REQUIRED_LLM_STAGES

    def meta(stage_code: str) -> dict[str, object]:
        return {
            "stage_code": stage_code,
            "source": "llm",
            "execution_mode": "live",
            "fallback_used": False,
            "synthetic_trace": False,
            "attempt_count": 1,
            "formal_usage_traces": [
                {
                    "attempt_count": 1,
                    "usage_complete": True,
                    "input_tokens": 2,
                    "output_tokens": 3,
                    "total_tokens": 5,
                }
            ],
        }

    class FakeDb:
        def scalars(self, statement):
            del statement
            return [
                SimpleNamespace(output_data={"_agent_meta": meta(stage_code)})
                for stage_code in REQUIRED_LLM_STAGES
            ]

    receipt = collect_formal_provider_cost(
        FakeDb(), task_id=91, settings=_real_settings()
    )
    assert receipt["physical_dispatches"] == len(REQUIRED_LLM_STAGES)
    assert receipt["input_tokens"] == 2 * len(REQUIRED_LLM_STAGES)
    assert receipt["output_tokens"] == 3 * len(REQUIRED_LLM_STAGES)
    assert receipt["actual_cost_cny_micros"] == 8 * len(REQUIRED_LLM_STAGES)


def test_formal_provider_cost_rejects_unaccounted_persisted_dispatches() -> None:
    """A safe usage receipt may not price fewer calls than the task ledger."""

    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        collect_formal_provider_cost,
    )
    from app.services.generation_source_service import REQUIRED_LLM_STAGES

    def meta(stage_code: str) -> dict[str, object]:
        return {
            "stage_code": stage_code,
            "source": "llm",
            "execution_mode": "live",
            "fallback_used": False,
            "synthetic_trace": False,
            "attempt_count": 1,
            "formal_usage_traces": [
                {
                    "attempt_count": 1,
                    "usage_complete": True,
                    "input_tokens": 2,
                    "output_tokens": 3,
                    "total_tokens": 5,
                }
            ],
        }

    class FakeDb:
        def scalars(self, statement):
            del statement
            return [
                SimpleNamespace(output_data={"_agent_meta": meta(stage_code)})
                for stage_code in REQUIRED_LLM_STAGES
            ]

    with pytest.raises(
        FormalGenerationRejected, match="formal_provider_usage_dispatch_mismatch"
    ):
        collect_formal_provider_cost(
            FakeDb(),
            task_id=91,
            settings=_real_settings(),
            expected_physical_dispatches=len(REQUIRED_LLM_STAGES) + 1,
        )


def test_persisted_formal_receipt_requires_exact_logical_physical_and_price_delta() -> None:
    """Post-seal consumers must not trust a partial or zero-cost aggregate."""

    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        verify_persisted_formal_provider_receipt,
    )
    from app.services.generation_source_service import REQUIRED_LLM_STAGES

    source_breakdown = {
        stage: {
            "source": "llm",
            "execution_mode": "live",
            "fallback_used": False,
            "synthetic_trace": False,
            "output_complete": True,
            "final_attempt_count": 1,
            "provider": "openai-compatible",
            "model": "formal-model",
        }
        for stage in REQUIRED_LLM_STAGES
    }
    task = SimpleNamespace(
        provider_request_count=1,
        model_repair_count=0,
        generation_options={
            "_task_meta": {
                "content_source": "real_llm",
                "execution_mode": "live",
                "output_complete": True,
                "fallback_used": False,
                "seed_involved": False,
                "synthetic_trace": False,
                "source_breakdown": source_breakdown,
                "formal_provider_dispatch_ledger": {
                    "initial_provider_request_count": 0,
                    "final_provider_request_count": 1,
                    "logical_dispatches": 1,
                    "physical_dispatches": 1,
                },
                "formal_provider_cost": {
                    "pricing_version": "formal-test-pricing.v1",
                    "input_cny_micros_per_million_tokens": 50_000_000,
                    "output_cny_micros_per_million_tokens": 50_000_000,
                    "input_tokens": 1,
                    "output_tokens": 1,
                    "physical_dispatches": 1,
                    "actual_cost_cny_micros": 100,
                    "usage_sha256": "a" * 64,
                },
            }
        },
    )
    receipt = verify_persisted_formal_provider_receipt(
        task,
        initial_provider_request_count=0,
        initial_model_repair_count=0,
    )
    assert receipt["logical_dispatches"] == 1
    assert receipt["physical_dispatches"] == 1
    assert receipt["actual_cost_cny_micros"] == 100

    task.generation_options["_task_meta"]["formal_provider_dispatch_ledger"][
        "logical_dispatches"
    ] = 0
    with pytest.raises(
        FormalGenerationRejected, match="formal_provider_receipt_dispatch_or_cost_mismatch"
    ):
        verify_persisted_formal_provider_receipt(
            task,
            initial_provider_request_count=0,
            initial_model_repair_count=0,
        )


def test_only_protected_formal_environment_routes_full_task_to_strict_gateway() -> None:
    from app.services.formal_generation_service import requires_formal_generation_gateway

    assert requires_formal_generation_gateway(
        _formal_task(), settings=SimpleNamespace(app_env="formal")
    )
    assert not requires_formal_generation_gateway(
        _formal_task(), settings=SimpleNamespace(app_env="development")
    )
