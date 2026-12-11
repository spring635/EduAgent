import asyncio
from importlib import import_module

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.llm.base import LLMClientError
from app.llm.openai_compatible_client import OpenAICompatibleClient


class StructuredCourseTitle(BaseModel):
    title: str


def test_default_llm_limits_match_the_frozen_task_budget():
    settings = Settings()

    assert settings.llm_max_attempts == 3
    assert settings.llm_task_max_provider_requests == 48
    assert settings.llm_task_max_seconds == 1200
    assert settings.llm_task_max_model_repairs == 6
    assert settings.llm_structured_max_local_repairs == 1
    assert settings.llm_structured_max_model_repairs == 1
    assert settings.llm_retry_base_seconds == 1.0
    assert settings.llm_retry_max_seconds == 8.0
    assert settings.llm_retry_after_max_seconds == 10.0
    assert settings.llm_retry_jitter_seconds == 0.25


@pytest.mark.parametrize("status_code", [408, 429, 500, 502, 503, 504])
def test_retry_policy_accepts_only_the_frozen_http_statuses(status_code: int):
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(status_code, request=request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ]
            },
            request=request,
        )

    client = OpenAICompatibleClient(
        settings=Settings(
            llm_provider="openai_compatible",
            llm_base_url="https://provider.example/v1",
            llm_model="approved-model",
            llm_max_attempts=2,
            llm_retry_base_seconds=0,
            llm_retry_jitter_seconds=0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    response = client.chat([{"role": "user", "content": "retry"}])

    assert attempts == 2
    assert response.attempt_count == 2
    assert response.retry_count == 1


def test_timeout_is_retried_and_counted_as_an_actual_request():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ]
            },
            request=request,
        )

    client = OpenAICompatibleClient(
        settings=Settings(
            llm_provider="openai_compatible",
            llm_base_url="https://provider.example/v1",
            llm_model="approved-model",
            llm_max_attempts=2,
            llm_retry_base_seconds=0,
            llm_retry_jitter_seconds=0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    response = client.chat([{"role": "user", "content": "retry timeout"}])

    assert attempts == 2
    assert response.attempt_count == 2
    assert response.retry_count == 1


def test_retry_after_is_bounded_and_checkpoints_surround_backoff():
    attempts = 0
    delays: list[float] = []
    checkpoints: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "999"},
                request=request,
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ]
            },
            request=request,
        )

    client = OpenAICompatibleClient(
        settings=Settings(
            llm_provider="openai_compatible",
            llm_base_url="https://provider.example/v1",
            llm_model="approved-model",
            llm_max_attempts=2,
            llm_retry_after_max_seconds=2,
            llm_retry_jitter_seconds=0,
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=delays.append,
        checkpoint=checkpoints.append,
    )

    response = client.chat([{"role": "user", "content": "retry later"}])

    assert response.sdk_retry_disabled is True
    assert delays == [2]
    assert checkpoints == [
        "before_provider_request",
        "before_backoff",
        "after_backoff",
        "before_retry",
        "before_provider_request",
    ]


def test_openai_compatible_client_counts_actual_retryable_http_requests():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, headers={"Retry-After": "0"}, request=request)
        return httpx.Response(
            200,
            json={
                "model": "approved-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": '{"title":"RAG"}'},
                        "finish_reason": "stop",
                    }
                ],
            },
            request=request,
        )

    settings = Settings(
        llm_provider="openai_compatible",
        llm_base_url="https://provider.example/v1",
        llm_api_key="test-key",
        llm_model="approved-model",
        llm_max_attempts=3,
        llm_retry_base_seconds=0,
        llm_retry_jitter_seconds=0,
    )
    client = OpenAICompatibleClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    response = client.chat([{"role": "user", "content": "return json"}])

    assert attempts == 3
    assert response.attempt_count == 3
    assert response.retry_count == 2
    assert response.provider == "openai_compatible"
    assert response.model == "approved-model"


@pytest.mark.parametrize("status_code", [401, 403, 422])
def test_non_retryable_http_status_is_attempted_once(status_code: int):
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status_code, request=request)

    settings = Settings(
        llm_provider="openai_compatible",
        llm_base_url="https://provider.example/v1",
        llm_api_key="test-key",
        llm_model="approved-model",
        llm_max_attempts=3,
        llm_retry_base_seconds=0,
        llm_retry_jitter_seconds=0,
    )
    client = OpenAICompatibleClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(LLMClientError) as exc_info:
        client.chat([{"role": "user", "content": "return json"}])

    assert attempts == 1
    assert exc_info.value.attempt_count == 1
    assert exc_info.value.retry_count == 0
    assert "provider.example" not in str(exc_info.value)


def test_truncated_provider_response_is_marked_partial_and_incomplete():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "approved-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": '{"title":"RAG"'},
                        "finish_reason": "length",
                    }
                ],
            },
            request=request,
        )

    client = OpenAICompatibleClient(
        settings=Settings(
            llm_provider="openai_compatible",
            llm_base_url="https://provider.example/v1",
            llm_api_key="test-key",
            llm_model="approved-model",
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    response = client.chat([{"role": "user", "content": "return json"}])

    assert response.partial_output is True
    assert response.partial_recovered is False
    assert response.output_complete is False


def test_structural_repair_never_invents_missing_substantive_fields():
    service = import_module("app.services.llm_service")

    result = service.parse_and_validate_structured_output(
        "```json\n{}\n```",
        schema=StructuredCourseTitle,
        finish_reason="stop",
        allow_model_repair=False,
    )

    assert result.value is None
    assert result.local_repair_count == 1
    assert result.model_repair_count == 0
    assert result.output_complete is False
    assert result.fallback_reason == "schema_validation_failed"


def test_schema_mismatch_uses_at_most_one_budgeted_model_repair():
    service = import_module("app.services.llm_service")
    budget_module = import_module("app.services.generation_budget")
    repairs: list[str] = []
    budget = budget_module.GenerationBudget(
        max_provider_requests=10,
        max_runtime_seconds=30,
        max_model_repairs=1,
    )
    token = budget_module.activate_generation_budget(budget)
    try:
        result = service.parse_and_validate_structured_output(
            '{"summary":"missing title"}',
            schema=StructuredCourseTitle,
            finish_reason="stop",
            allow_model_repair=True,
            model_repair=lambda text: repairs.append(text) or '{"title":"RAG"}',
        )
    finally:
        budget_module.reset_generation_budget(token)

    assert result.value == {"title": "RAG"}
    assert result.local_repair_count == 0
    assert result.model_repair_count == 1
    assert result.repair_count == 1
    assert result.output_complete is True
    assert result.fallback_reason is None
    assert len(repairs) == 1
    assert budget.model_repair_count == 1


def test_partial_output_is_only_complete_after_full_schema_recovery():
    service = import_module("app.services.llm_service")

    result = service.parse_and_validate_structured_output(
        '{"title":"RA',
        schema=StructuredCourseTitle,
        finish_reason="length",
        allow_model_repair=True,
        model_repair=lambda text: '{"title":"RAG"}',
    )

    assert result.value == {"title": "RAG"}
    assert result.partial_output is True
    assert result.partial_recovered is True
    assert result.output_complete is True
    assert result.model_repair_count == 1


def test_invalid_model_repair_remains_incomplete_and_is_not_retried():
    service = import_module("app.services.llm_service")
    repairs = 0

    def invalid_repair(text: str) -> str:
        nonlocal repairs
        repairs += 1
        return '{"summary":"still missing title"}'

    result = service.parse_and_validate_structured_output(
        "not-json",
        schema=StructuredCourseTitle,
        finish_reason="length",
        allow_model_repair=True,
        model_repair=invalid_repair,
    )

    assert result.value is None
    assert result.model_repair_count == 1
    assert result.output_complete is False
    assert result.partial_recovered is False
    assert result.fallback_reason == "schema_validation_failed"
    assert repairs == 1


def test_structured_validation_applies_stage_normalization_before_schema():
    service = import_module("app.services.llm_service")

    result = service.parse_and_validate_structured_output(
        '{"name":"RAG"}',
        schema=StructuredCourseTitle,
        normalizer=lambda value: {"title": value["name"]},
        allow_model_repair=False,
    )

    assert result.value == {"title": "RAG"}
    assert result.output_complete is True


def test_model_repair_call_consumes_budget_and_marks_trace(monkeypatch):
    service = import_module("app.services.llm_service")
    budget_module = import_module("app.services.generation_budget")

    class SuccessfulAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": '{"title":"RAG"}',
                            },
                            "finish_reason": "stop",
                        }
                    ]
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(service.httpx, "AsyncClient", SuccessfulAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="approved-model",
        llm_max_attempts=1,
    )
    budget = budget_module.GenerationBudget(
        max_provider_requests=2,
        max_runtime_seconds=30,
        max_model_repairs=1,
    )
    traces: list[dict[str, object]] = []
    budget_token = budget_module.activate_generation_budget(budget)
    trace_token = service.activate_llm_trace_collection(traces)

    async def repair_chat(**kwargs):
        return await service.LLMService(settings=settings).chat(**kwargs)

    try:
        response = asyncio.run(
            service.call_model_repair(
                repair_chat,
                messages=[{"role": "user", "content": "repair"}],
                max_tokens=64,
                temperature=0,
                response_format="json_object",
                raise_on_error=True,
            )
        )
    finally:
        service.reset_llm_trace_collection(trace_token)
        budget_module.reset_generation_budget(budget_token)

    assert response == '{"title":"RAG"}'
    assert budget.model_repair_count == 1
    assert budget.provider_request_count == 1
    assert traces[0]["repair_count"] == 1


def test_generation_budget_checks_requests_repairs_and_cancellation():
    budget_module = import_module("app.services.generation_budget")
    cancelled = False
    budget = budget_module.GenerationBudget(
        max_provider_requests=2,
        max_runtime_seconds=5,
        max_model_repairs=1,
        clock=lambda: 10.0,
        is_cancelled=lambda: cancelled,
    )

    budget.before_provider_request()
    budget.before_provider_request()
    with pytest.raises(budget_module.GenerationBudgetExceeded, match="provider_requests"):
        budget.before_provider_request()

    repair_budget = budget_module.GenerationBudget(
        max_provider_requests=10,
        max_runtime_seconds=5,
        max_model_repairs=1,
        clock=lambda: 10.0,
        is_cancelled=lambda: cancelled,
    )
    repair_budget.before_model_repair()
    with pytest.raises(budget_module.GenerationBudgetExceeded, match="model_repairs"):
        repair_budget.before_model_repair()

    cancelled = True
    with pytest.raises(budget_module.GenerationCancelled):
        repair_budget.checkpoint("before_retry")


def test_generation_budget_enforces_total_runtime():
    budget_module = import_module("app.services.generation_budget")
    readings = iter([10.0, 14.9, 15.1])
    budget = budget_module.GenerationBudget(
        max_provider_requests=10,
        max_runtime_seconds=5,
        max_model_repairs=2,
        clock=lambda: next(readings),
        is_cancelled=lambda: False,
    )

    budget.checkpoint("within_budget")
    with pytest.raises(budget_module.GenerationBudgetExceeded, match="runtime"):
        budget.checkpoint("after_deadline")


def test_agent_trace_aggregation_uses_actual_request_and_repair_counts():
    orchestrator = import_module("app.agents.mock_orchestrator")

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 2,
                "retry_count": 1,
                "repair_count": 0,
                "partial_output": True,
                "partial_recovered": True,
                "output_complete": True,
            },
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 1,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
            },
        ]
    )

    assert aggregate == {
        "provider": "openai_compatible",
        "model": "approved-model",
        "attempt_count": 3,
        "retry_count": 1,
        "repair_count": 1,
        "local_repair_count": 0,
        "partial_output": True,
        "partial_recovered": True,
        "output_complete": True,
        "formal_usage_traces": [
            {
                "attempt_count": 2,
                "usage_complete": False,
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
            },
            {
                "attempt_count": 1,
                "usage_complete": False,
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
            },
        ],
        "usage_complete": False,
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "validation_observability": {},
    }


def test_agent_trace_aggregation_keeps_local_parse_repair_separate_from_model_repair():
    orchestrator = import_module("app.agents.mock_orchestrator")

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "local_repair_count": 0,
                "output_complete": True,
            },
            {
                "attempt_count": 0,
                "retry_count": 0,
                "repair_count": 0,
                "local_repair_count": 1,
                "output_complete": True,
            },
        ]
    )

    assert aggregate["attempt_count"] == 1
    assert aggregate["retry_count"] == 0
    assert aggregate["repair_count"] == 0
    assert aggregate["local_repair_count"] == 1


def test_agent_trace_aggregation_preserves_only_safe_formal_usage_envelopes():
    orchestrator = import_module("app.agents.mock_orchestrator")

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "provider-not-persisted-in-usage-envelope",
                "model": "model-not-persisted-in-usage-envelope",
                "attempt_count": 1,
                "usage_complete": True,
                "input_tokens": 12,
                "output_tokens": 8,
                "total_tokens": 20,
                "content": "must not be copied to AgentLog usage evidence",
            },
            {
                "attempt_count": 1,
                "usage_complete": False,
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
                "content": "nor this response body",
            },
        ]
    )

    assert aggregate["formal_usage_traces"] == [
        {
            "attempt_count": 1,
            "usage_complete": True,
            "input_tokens": 12,
            "output_tokens": 8,
            "total_tokens": 20,
        },
        {
            "attempt_count": 1,
            "usage_complete": False,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        },
    ]
    assert aggregate["usage_complete"] is False
    assert aggregate["input_tokens"] is None
    assert "content" not in repr(aggregate["formal_usage_traces"])


def test_agent_trace_aggregation_preserves_safe_validation_observability():
    orchestrator = import_module("app.agents.mock_orchestrator")

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": False,
                "structured_output_metadata": {
                    "validation_status": "failed",
                    "validation_error_count": 6,
                    "validation_field_paths": ["intro"],
                    "repair_eligible": True,
                    "repair_invoked": True,
                    "repair_decision_reason": "invoked",
                },
            },
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 1,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
                "structured_output_metadata": {
                    "validation_status": "passed",
                    "validation_error_count": 0,
                    "repair_eligible": False,
                    "repair_invoked": False,
                    "repair_decision_reason": "not_needed",
                },
            },
        ]
    )

    assert aggregate["validation_observability"] == {
        "validation_status": "failed",
        "validation_error_count": 6,
        "validation_field_paths": ["intro"],
        "repair_eligible": True,
        "repair_invoked": True,
        "repair_decision_reason": "invoked",
    }


def test_failed_trace_aggregation_keeps_usage_and_safe_structured_observability():
    orchestrator = import_module("app.agents.mock_orchestrator")

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "local_repair_count": 0,
                "partial_output": True,
                "partial_recovered": False,
                "output_complete": False,
                "usage_complete": True,
                "input_tokens": 931,
                "output_tokens": 303,
                "total_tokens": 1234,
                "structured_output_metadata": {
                    "contract_version": "structured.output.validation.v1",
                    "assistant_content_bytes": 512,
                    "assistant_content_sha256": "a" * 64,
                    "finish_reason": "stop",
                    "validation_status": "failed",
                    "failure_classification": "schema_validation_error",
                    "validation_error_count": 1,
                    "validation_error_types": {"missing": 1},
                    "validation_field_paths": ["modules.0.chapters"],
                    "fallback_reason": "schema_validation_failed",
                    "local_repair_count": 0,
                },
            }
        ]
    )

    assert aggregate["usage_complete"] is True
    assert aggregate["input_tokens"] == 931
    assert aggregate["output_tokens"] == 303
    assert aggregate["total_tokens"] == 1234
    assert aggregate["validation_observability"]["failure_classification"] == (
        "schema_validation_error"
    )
    assert aggregate["validation_observability"]["validation_field_paths"] == [
        "modules.0.chapters"
    ]
    assert "response" not in repr(aggregate)


def test_course_validation_observability_selects_latest_failed_repair():
    orchestrator = import_module("app.agents.mock_orchestrator")

    def metadata(
        unit: str,
        *,
        status: str,
        fields: list[str],
        repair_applied: bool = False,
    ) -> dict[str, object]:
        return {
            "contract_version": "phase4.rag.course_content.validation.v2",
            "generation_unit_id": unit,
            "assistant_content_sha256": f"{unit}:{status}",
            "assistant_content_bytes": 100,
            "finish_reason": "stop",
            "validation_status": status,
            "validation_error_count": len(fields),
            "validation_error_types": {"string_too_long": len(fields)}
            if fields
            else {},
            "validation_field_paths": fields,
            "validation_observed_sizes": [],
            "validation_contract_limits": [],
            "normalizer_transformations": [],
            "repair_eligible": bool(fields),
            "repair_requested": bool(fields),
            "repair_budget_authorized": True,
            "repair_dispatch_attempted": True,
            "repair_dispatch_observed": True,
            "repair_response_received": True,
            "repair_response_valid": repair_applied,
            "repair_applied": repair_applied,
            "repair_decision_reason": "repair_applied"
            if repair_applied
            else "repair_response_invalid",
        }

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "repair_count": 0,
                "structured_output_metadata": metadata(
                    "phase4.content.chapter.02.v1",
                    status="failed",
                    fields=["summary"],
                ),
            },
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "repair_count": 1,
                "structured_output_metadata": metadata(
                    "phase4.content.chapter.02.v1",
                    status="passed",
                    fields=[],
                    repair_applied=True,
                ),
            },
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "repair_count": 0,
                "structured_output_metadata": metadata(
                    "phase4.content.chapter.07.v1",
                    status="failed",
                    fields=["examples.0.code"],
                ),
            },
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "repair_count": 1,
                "structured_output_metadata": metadata(
                    "phase4.content.chapter.07.v1",
                    status="failed",
                    fields=["examples.0.code"],
                ),
            },
        ]
    )

    observability = aggregate["validation_observability"]
    assert observability["generation_unit_id"] == "phase4.content.chapter.07.v1"
    assert observability["repair_validation"]["validation_status"] == "failed"
    assert observability["repair_error_delta"]["persisted_field_paths"] == [
        "examples.0.code"
    ]
    assert observability["repair_decision_reason"] == "repair_response_invalid"


def test_course_validation_observability_preserves_latest_successful_repair_pair():
    orchestrator = import_module("app.agents.mock_orchestrator")

    aggregate = orchestrator._aggregate_llm_traces(
        [
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "repair_count": 0,
                "structured_output_metadata": {
                    "contract_version": "phase4.rag.course_content.validation.v2",
                    "generation_unit_id": "phase4.content.chapter.03.v1",
                    "validation_status": "failed",
                    "validation_error_count": 1,
                    "validation_field_paths": ["summary"],
                    "repair_eligible": True,
                    "repair_requested": True,
                    "repair_decision_reason": "requested",
                },
            },
            {
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "repair_count": 1,
                "structured_output_metadata": {
                    "contract_version": "phase4.rag.course_content.validation.v2",
                    "generation_unit_id": "phase4.content.chapter.03.v1",
                    "validation_status": "passed",
                    "validation_error_count": 0,
                    "validation_field_paths": [],
                    "repair_requested": True,
                    "repair_budget_authorized": True,
                    "repair_dispatch_attempted": True,
                    "repair_dispatch_observed": True,
                    "repair_response_received": True,
                    "repair_response_valid": True,
                    "repair_applied": True,
                    "repair_decision_reason": "repair_applied",
                },
            },
        ]
    )

    observability = aggregate["validation_observability"]
    assert observability["generation_unit_id"] == "phase4.content.chapter.03.v1"
    assert observability["primary_validation"]["validation_status"] == "failed"
    assert observability["repair_validation"]["validation_status"] == "passed"
    assert observability["repair_error_delta"]["fixed_field_paths"] == ["summary"]


def test_orchestrator_activates_one_shared_budget_for_the_whole_task(monkeypatch):
    budget_module = import_module("app.services.generation_budget")
    orchestrator = import_module("app.agents.mock_orchestrator")
    settings = Settings(
        llm_task_max_provider_requests=7,
        llm_task_max_seconds=33,
        llm_task_max_model_repairs=2,
    )
    monkeypatch.setattr(orchestrator, "get_settings", lambda: settings)

    with orchestrator._generation_budget_context(object(), task_id=42) as budget:
        assert budget_module.get_active_generation_budget() is budget
        assert budget.max_provider_requests == 7
        assert budget.max_runtime_seconds == 33
        assert budget.max_model_repairs == 2
        budget.before_provider_request()
        assert budget_module.get_active_generation_budget() is budget

    assert budget_module.get_active_generation_budget() is None
