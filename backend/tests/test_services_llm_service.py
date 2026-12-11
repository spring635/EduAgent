import asyncio
import json
import logging

import httpx
import pytest

from app.core.config import Settings
from app.llm.base import (
    FALLBACK_LLM_EMPTY_RESPONSE,
    FALLBACK_LLM_UNAVAILABLE,
    LLMClientError,
)
from app.services import llm_service
from app.services.llm_service import (
    LLMService,
    build_json_prompt,
    safe_json_loads,
)


def test_llm_service_returns_none_when_provider_is_none():
    settings = Settings(llm_provider="none")

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "hello"}],
        )
    )

    assert result is None


def test_llm_service_returns_none_when_messages_are_invalid():
    settings = Settings(
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        ollama_model="local-model",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "", "content": ""}],
        )
    )

    assert result is None


def test_llm_service_calls_ollama_openai_compatible_endpoint(monkeypatch):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            captured["trust_env"] = kwargs.get("trust_env")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            captured["url"] = url
            captured["payload"] = json
            captured["headers"] = headers
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": "pong"}}
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    settings = Settings(
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        ollama_model="local-model",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "ping"}],
            temperature=0.1,
            max_tokens=64,
            response_format="json_object",
        )
    )

    assert result == "pong"
    assert captured["trust_env"] is False
    assert captured["url"] == "http://localhost:11434/v1/chat/completions"
    assert captured["headers"] == {"Content-Type": "application/json"}
    assert captured["payload"] == {
        "model": "local-model",
        "messages": [{"role": "user", "content": "ping"}],
        "temperature": 0.1,
        "max_tokens": 64,
        "stream": False,
        "response_format": {"type": "json_object"},
    }


def test_llm_service_returns_none_when_ollama_is_unavailable(monkeypatch):
    class FailingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            request = httpx.Request("POST", url)
            raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FailingAsyncClient)
    settings = Settings(
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        ollama_model="local-model",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "ping"}],
        )
    )

    assert result is None


def test_llm_service_can_raise_unavailable_reason(monkeypatch):
    class FailingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            request = httpx.Request("POST", url)
            raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FailingAsyncClient)
    settings = Settings(
        llm_provider="ollama",
        ollama_base_url="http://localhost:11434",
        ollama_model="local-model",
    )

    with pytest.raises(LLMClientError) as exc_info:
        asyncio.run(
            LLMService(settings=settings).chat(
                [{"role": "user", "content": "ping"}],
                raise_on_error=True,
            )
        )

    assert exc_info.value.fallback_reason == "llm_unavailable"


def test_llm_service_propagates_full_live_observer_safety_gate(monkeypatch):
    class SafetyGateAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            raise RuntimeError("full_live_response_privacy_scan_failed")

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", SafetyGateAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_api_key="secret-key-must-not-log",
        openai_compatible_model="deepseek-v4-flash",
    )

    with pytest.raises(RuntimeError, match="full_live_response_privacy_scan_failed"):
        asyncio.run(
            LLMService(settings=settings).chat(
                [{"role": "user", "content": "return json"}],
                max_tokens=64,
            )
        )



def test_llm_service_sends_bearer_token_for_openai_compatible(monkeypatch):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            captured["url"] = url
            captured["authorization"] = headers.get("Authorization")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": "ok"}}
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example",
        openai_compatible_api_key="test-key",
        openai_compatible_model="test-model",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "hello"}],
        )
    )

    assert result == "ok"
    assert captured["url"] == "https://provider.example/v1/chat/completions"
    assert captured["authorization"] == "Bearer test-key"


def test_llm_service_calls_deepseek_endpoint_without_forcing_v1(monkeypatch):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            captured["url"] = url
            captured["payload"] = json
            captured["headers"] = headers
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": '{"ok": true}'}}
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_api_key="test-key",
        openai_compatible_model="deepseek-v4-flash",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "return json"}],
            temperature=0.0,
            max_tokens=128,
            response_format="json_object",
        )
    )

    assert result == '{"ok": true}'
    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["headers"] == {
        "Content-Type": "application/json",
        "Authorization": "Bearer test-key",
    }
    assert captured["payload"] == {
        "model": "deepseek-v4-flash",
        "messages": [{"role": "user", "content": "return json"}],
        "temperature": 0.0,
        "max_tokens": 128,
        "stream": False,
        "response_format": {"type": "json_object"},
    }


@pytest.mark.parametrize(
    "base_url",
    ["https://api.deepseek.com", "https://api.deepseek.com/v1"],
)
def test_llm_service_can_disable_thinking_for_official_deepseek_v4(
    monkeypatch,
    base_url,
):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            captured["payload"] = json
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": '{"ok": true}'}}
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url=base_url,
        openai_compatible_api_key="test-key",
        openai_compatible_model="deepseek-v4-flash",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "return json"}],
            response_format="json_object",
            thinking_mode="disabled_if_supported",
        )
    )

    assert result == '{"ok": true}'
    assert captured["payload"]["thinking"] == {"type": "disabled"}
    assert list(captured["payload"]).count("thinking") == 1


@pytest.mark.parametrize(
    ("base_url", "model"),
    [
        ("https://provider.example/v1", "deepseek-v4-flash"),
        ("https://api.deepseek.com", "provider-model"),
    ],
)
def test_llm_service_does_not_send_deepseek_thinking_to_unsupported_target(
    monkeypatch,
    base_url,
    model,
):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            captured["payload"] = json
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "ok"}}]},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url=base_url,
        openai_compatible_api_key="test-key",
        openai_compatible_model=model,
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "hello"}],
            thinking_mode="disabled_if_supported",
        )
    )

    assert result == "ok"
    assert "thinking" not in captured["payload"]


def test_llm_service_respects_deepseek_v1_base_url(monkeypatch):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            captured["url"] = url
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": '{"ok": true}'}}
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="deepseek-v4-flash",
    )

    result = asyncio.run(
        LLMService(settings=settings).chat(
            [{"role": "user", "content": "return json"}],
        )
    )

    assert result == '{"ok": true}'
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"


def test_llm_service_logs_safe_codes_without_provider_body_or_prompt_on_failure(
    monkeypatch,
    caplog,
):
    provider_marker = "LLM_PROVIDER_HTTP_BODY_CANARY"
    prompt_marker = "LLM_REQUEST_PROMPT_CANARY"

    class FailingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            response = httpx.Response(
                500,
                text=provider_marker,
                request=httpx.Request("POST", url),
            )
            raise httpx.HTTPStatusError(
                "server error",
                request=response.request,
                response=response,
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FailingAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_api_key="secret-key-must-not-log",
        openai_compatible_model="deepseek-v4-flash",
        llm_timeout_seconds=180,
    )

    with caplog.at_level(logging.WARNING, logger="app.services.llm_service"):
        result = asyncio.run(
            LLMService(settings=settings).chat(
                [{"role": "user", "content": prompt_marker}],
                temperature=0.1,
                max_tokens=4096,
                response_format="json_object",
            )
        )

    assert result is None
    record = next(
        item for item in caplog.records if item.message == "LLM service chat call failed"
    )
    assert record.provider == "openai_compatible"
    assert record.model == "deepseek-v4-flash"
    assert record.max_tokens == 4096
    assert record.temperature == 0.1
    assert record.timeout == 180
    assert record.response_format == "json_object"
    assert record.error_code == FALLBACK_LLM_UNAVAILABLE
    assert not hasattr(record, "raw_response_excerpt")
    logged = caplog.text + repr(record.__dict__)
    assert provider_marker not in logged
    assert prompt_marker not in logged
    assert "secret-key-must-not-log" not in caplog.text


def test_llm_service_does_not_log_malformed_provider_body_or_prompt(monkeypatch, caplog):
    provider_marker = "LLM_MALFORMED_PROVIDER_BODY_CANARY"
    prompt_marker = "LLM_MALFORMED_REQUEST_PROMPT_CANARY"
    traces: list[dict[str, object]] = []

    class MalformedBodyAsyncClient:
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
                                "content": {"private": provider_marker},
                            }
                        }
                    ]
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", MalformedBodyAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_api_key="secret-key-must-not-log",
        openai_compatible_model="deepseek-v4-flash",
    )
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        with caplog.at_level(logging.WARNING, logger="app.services.llm_service"):
            result = asyncio.run(
                LLMService(settings=settings).chat(
                    [{"role": "user", "content": prompt_marker}],
                    response_format="json_object",
                )
            )
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result is None
    record = next(
        item
        for item in caplog.records
        if item.message == "LLM service response content is empty"
    )
    assert record.error_code == FALLBACK_LLM_EMPTY_RESPONSE
    assert not hasattr(record, "raw_response_excerpt")
    observed = (
        caplog.text
        + repr(record.__dict__)
        + json.dumps(traces, ensure_ascii=False)
    )
    assert provider_marker not in observed
    assert prompt_marker not in observed
    assert "secret-key-must-not-log" not in observed


def test_build_json_prompt_adds_json_only_constraints():
    prompt = build_json_prompt("请识别目标")

    assert "请识别目标" in prompt
    assert "JSON" in prompt
    assert "markdown" in prompt


def test_safe_json_loads_parses_plain_and_markdown_json():
    assert safe_json_loads('{"topic": "RAG"}') == {"topic": "RAG"}

    fenced = """
模型输出如下：
```json
{"topic": "FastAPI", "confidence": 0.8}
```
"""

    assert safe_json_loads(fenced) == {"topic": "FastAPI", "confidence": 0.8}


def test_safe_json_loads_returns_none_on_invalid_json():
    assert safe_json_loads("not json") is None


def test_llm_service_collects_retry_trace_across_asyncio_boundary(monkeypatch):
    attempts = 0

    class RetryingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(
                    503,
                    headers={"Retry-After": "0"},
                    request=httpx.Request("POST", url),
                )
            return httpx.Response(
                200,
                json={
                    "model": "approved-model",
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", RetryingAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="approved-model",
        llm_max_attempts=2,
        llm_retry_base_seconds=0,
        llm_retry_jitter_seconds=0,
    )
    traces: list[dict[str, object]] = []
    finish_reasons: dict[str, str | None] = {}
    token = llm_service.activate_llm_trace_collection(traces)

    async def call_and_read_trace() -> str | None:
        content = await LLMService(settings=settings).chat(
            [{"role": "user", "content": "retry"}],
            raise_on_error=True,
        )
        finish_reasons["matching"] = llm_service.llm_finish_reason_for_content(content)
        finish_reasons["stale"] = llm_service.llm_finish_reason_for_content(
            "stale-content"
        )
        return content

    try:
        result = asyncio.run(call_and_read_trace())
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result == "ok"
    assert attempts == 2
    assert len(traces) == 1
    assert traces[0]["attempt_count"] == 2
    assert traces[0]["retry_count"] == 1
    assert traces[0]["provider"] == "openai_compatible"
    assert traces[0]["model"] == "approved-model"
    assert traces[0]["sdk_retry_disabled"] is True
    assert finish_reasons == {"matching": "stop", "stale": None}


def test_llm_service_propagates_shared_task_budget_exhaustion(monkeypatch):
    from app.services.generation_budget import (
        GenerationBudget,
        GenerationBudgetExceeded,
        activate_generation_budget,
        reset_generation_budget,
    )

    requests = 0

    class SuccessfulAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            nonlocal requests
            requests += 1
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
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", SuccessfulAsyncClient)
    service = LLMService(
        settings=Settings(
            llm_provider="openai_compatible",
            openai_compatible_base_url="https://provider.example/v1",
            openai_compatible_api_key="test-key",
            openai_compatible_model="approved-model",
            llm_max_attempts=1,
        )
    )
    budget = GenerationBudget(
        max_provider_requests=1,
        max_runtime_seconds=30,
        max_model_repairs=1,
    )
    token = activate_generation_budget(budget)

    async def call_twice() -> None:
        assert await service.chat(
            [{"role": "user", "content": "first"}],
            raise_on_error=True,
        ) == "ok"
        await service.chat(
            [{"role": "user", "content": "second"}],
            raise_on_error=True,
        )

    try:
        with pytest.raises(
            GenerationBudgetExceeded,
            match="provider_requests_budget_exceeded",
        ):
            asyncio.run(call_twice())
    finally:
        reset_generation_budget(token)

    assert requests == 1
    assert budget.provider_request_count == 1


def test_llm_service_records_provider_attempt_before_raising_empty_response(monkeypatch):
    requests = 0

    class EmptyResponseAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            nonlocal requests
            requests += 1
            return httpx.Response(
                200,
                json={
                    "model": "approved-model",
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": None},
                            "finish_reason": "stop",
                        }
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", EmptyResponseAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="approved-model",
        llm_max_attempts=1,
    )
    traces: list[dict[str, object]] = []
    token = llm_service.activate_llm_trace_collection(traces)

    try:
        with pytest.raises(llm_service.LLMEmptyResponseError):
            asyncio.run(
                LLMService(settings=settings).chat(
                    [{"role": "user", "content": "return empty content"}],
                    raise_on_error=True,
                )
            )
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert requests == 1
    assert len(traces) == 1
    assert traces[0]["attempt_count"] == requests
    assert traces[0]["retry_count"] == 0
    assert traces[0]["error_code"] == "llm_empty_response"
    assert traces[0]["partial_output"] is True
    assert traces[0]["output_complete"] is False


def test_empty_response_error_retains_only_safe_transport_truncation(monkeypatch):
    class TruncatedEmptyResponseAsyncClient:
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
                    "model": "approved-model",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "PRIVATE_REASONING_MARKER",
                            },
                            "finish_reason": "length",
                        }
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(
        llm_service.httpx,
        "AsyncClient",
        TruncatedEmptyResponseAsyncClient,
    )
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="approved-model",
        llm_max_attempts=1,
    )

    with pytest.raises(llm_service.LLMEmptyResponseError) as exc_info:
        asyncio.run(
            LLMService(settings=settings).chat(
                [{"role": "user", "content": "return compact JSON"}],
                raise_on_error=True,
            )
        )

    error = exc_info.value
    assert error.finish_reason == "length"
    assert error.partial_output is True
    assert "PRIVATE_REASONING_MARKER" not in str(error)
    assert "PRIVATE_REASONING_MARKER" not in repr(vars(error))


def test_llm_service_records_actual_attempt_when_retry_backoff_is_cancelled(monkeypatch):
    from app.services.generation_budget import (
        GenerationBudget,
        GenerationCancelled,
        activate_generation_budget,
        reset_generation_budget,
    )

    requests = 0

    class RetryableAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None):
            nonlocal requests
            requests += 1
            return httpx.Response(
                503,
                headers={"Retry-After": "0"},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", RetryableAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="approved-model",
        llm_max_attempts=2,
        llm_retry_base_seconds=0,
        llm_retry_jitter_seconds=0,
    )
    budget = GenerationBudget(
        max_provider_requests=2,
        max_runtime_seconds=30,
        max_model_repairs=1,
        is_cancelled=lambda: requests >= 1,
    )
    traces: list[dict[str, object]] = []
    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)

    try:
        with pytest.raises(GenerationCancelled):
            asyncio.run(
                LLMService(settings=settings).chat(
                    [{"role": "user", "content": "retry then cancel"}],
                    raise_on_error=True,
                )
            )
    finally:
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert requests == 1
    assert budget.provider_request_count == requests
    assert len(traces) == 1
    assert traces[0]["attempt_count"] == requests
    assert traces[0]["retry_count"] == 0
    assert traces[0]["last_status_code"] == 503
    assert traces[0]["error_code"] == "generation_cancelled"
    assert traces[0]["output_complete"] is False


def test_structured_schema_failure_is_distinct_from_transport_retry():
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    result = llm_service.parse_and_validate_structured_output(
        '{"summary":"missing title"}',
        schema=RequiredTitle,
        finish_reason="stop",
        allow_model_repair=False,
    )

    assert result.value is None
    assert result.retry_count == 0
    assert result.local_repair_count == 0
    assert result.model_repair_count == 0
    assert result.partial_output is True
    assert result.output_complete is False
    assert result.fallback_reason == "schema_validation_failed"
    assert result.failure is not None
    assert result.failure.classification == "schema_validation_error"
    assert result.failure.error_count == 1
    assert result.failure.issues[0].field_path == ("title",)
    assert result.failure.issues[0].error_type == "missing"


def test_structured_raw_contract_validator_rejects_values_before_model_defaults():
    from pydantic import BaseModel

    class DefaultedTitle(BaseModel):
        title: str = "silently-defaulted"

    def require_provider_title(value):
        if isinstance(value, dict) and "title" not in value:
            return (
                llm_service.StructuredOutputIssue(
                    field_path=("title",),
                    error_type="missing",
                ),
            )
        return ()

    result = llm_service.parse_and_validate_structured_output(
        "{}",
        schema=DefaultedTitle,
        raw_contract_validator=require_provider_title,
    )

    assert result.value is None
    assert result.failure is not None
    assert result.failure.classification == "schema_validation_error"
    assert result.failure.issues == (
        llm_service.StructuredOutputIssue(
            field_path=("title",),
            error_type="missing",
        ),
    )


def test_structured_empty_and_truncated_json_are_partial_outputs():
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    empty = llm_service.parse_and_validate_structured_output(
        "",
        schema=RequiredTitle,
        finish_reason="stop",
        allow_model_repair=False,
    )
    truncated = llm_service.parse_and_validate_structured_output(
        '{"title":',
        schema=RequiredTitle,
        finish_reason="stop",
        allow_model_repair=False,
    )

    assert empty.partial_output is True
    assert empty.output_complete is False
    assert empty.fallback_reason == "llm_invalid_json"
    assert empty.failure is not None
    assert empty.failure.classification == "json_syntax_error"
    assert truncated.partial_output is True
    assert truncated.output_complete is False
    assert truncated.fallback_reason == "llm_invalid_json"
    assert truncated.failure is not None
    assert truncated.failure.classification == "truncation"


def test_structured_output_local_repair_extracts_complete_json_without_model_call():
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    settings = Settings(llm_structured_max_local_repairs=1)
    result = llm_service.parse_and_validate_structured_output(
        'analysis omitted\n```json\n{"title":"grounded course"}\n```',
        schema=RequiredTitle,
        finish_reason="stop",
        allow_model_repair=False,
        settings=settings,
    )

    assert result.value == {"title": "grounded course"}
    assert result.local_repair_count == 1
    assert result.model_repair_count == 0
    assert result.retry_count == 0
    assert result.output_complete is True


def test_structured_output_local_repair_never_fills_missing_schema_fields():
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    settings = Settings(llm_structured_max_local_repairs=1)
    result = llm_service.parse_and_validate_structured_output(
        '```json\n{"summary":"missing title"}\n```',
        schema=RequiredTitle,
        finish_reason="stop",
        allow_model_repair=False,
        settings=settings,
    )

    assert result.value is None
    assert result.local_repair_count == 1
    assert result.model_repair_count == 0
    assert result.fallback_reason == "schema_validation_failed"


def test_finish_reason_length_is_classified_as_truncation_even_for_valid_json():
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    result = llm_service.parse_and_validate_structured_output(
        '{"title":"complete-looking"}',
        schema=RequiredTitle,
        finish_reason="length",
        allow_model_repair=False,
    )

    assert result.value is None
    assert result.failure is not None
    assert result.failure.classification == "truncation"
    assert result.failure.error_count == 0


def test_schema_partial_result_updates_provider_trace_for_agent_aggregation():
    from datetime import datetime, timezone
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    traces: list[dict[str, object]] = []
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        llm_service._record_llm_trace(
            provider="test-provider",
            model="test-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content='{"summary":"missing title"}',
        )
        result = llm_service.parse_and_validate_structured_output(
            '{"summary":"missing title"}',
            schema=RequiredTitle,
            finish_reason="stop",
            allow_model_repair=False,
        )
        llm_service.record_structured_output_result(result)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert len(traces) == 1
    assert traces[0]["partial_output"] is True
    assert traces[0]["partial_recovered"] is False
    assert traces[0]["output_complete"] is False
    assert traces[0]["error_code"] == "schema_validation_failed"


def test_structured_failure_trace_records_only_safe_validation_metadata():
    from datetime import datetime, timezone
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    response_marker = "PRIVATE_RESPONSE_VALUE_MUST_NOT_BE_RETAINED"
    raw = '{"summary":"' + response_marker + '"}'
    traces: list[dict[str, object]] = []
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        llm_service._record_llm_trace(
            provider="test-provider",
            model="test-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=raw,
            usage={
                "prompt_tokens": 17,
                "completion_tokens": 9,
                "total_tokens": 26,
            },
        )
        result = llm_service.parse_and_validate_structured_output(
            raw,
            schema=RequiredTitle,
            finish_reason="stop",
            allow_model_repair=False,
        )
        llm_service.record_structured_output_result(result)
    finally:
        llm_service.reset_llm_trace_collection(token)

    metadata = traces[0]["structured_output_metadata"]
    assert metadata == {
        "contract_version": "structured.output.validation.v1",
        "assistant_content_bytes": len(raw.encode("utf-8")),
        "assistant_content_sha256": traces[0]["output_sha256"],
        "finish_reason": "stop",
        "validation_status": "failed",
        "failure_classification": "schema_validation_error",
        "validation_error_count": 1,
        "validation_error_types": {"missing": 1},
        "validation_field_paths": ["title"],
        "fallback_reason": "schema_validation_failed",
        "local_repair_count": 0,
    }
    assert traces[0]["usage_complete"] is True
    assert traces[0]["input_tokens"] == 17
    assert traces[0]["output_tokens"] == 9
    assert response_marker not in repr(metadata)
    assert "summary" not in repr(metadata)
    assert "content" not in metadata


def test_llm_trace_records_only_safe_provider_usage(monkeypatch):
    """A formal-cost ledger may use token counts, never response content."""

    traces: list[dict[str, object]] = []
    prompt_marker = "FORMAL_USAGE_PROMPT_MUST_NOT_BE_RETAINED"
    response_marker = "FORMAL_USAGE_RESPONSE_MUST_NOT_BE_RETAINED"

    class UsageAsyncClient:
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
                                "content": response_marker,
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 11,
                        "completion_tokens": 7,
                        "total_tokens": 18,
                    },
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", UsageAsyncClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example.invalid",
        openai_compatible_api_key="secret-key-must-not-log",
        openai_compatible_model="formal-model",
    )
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = asyncio.run(
            LLMService(settings=settings).chat(
                [{"role": "user", "content": prompt_marker}],
            )
        )
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result == response_marker
    assert len(traces) == 1
    assert traces[0]["usage_complete"] is True
    assert traces[0]["input_tokens"] == 11
    assert traces[0]["output_tokens"] == 7
    assert traces[0]["total_tokens"] == 18
    assert prompt_marker not in repr(traces[0])
    assert response_marker not in repr(traces[0])


def test_local_json_extraction_does_not_increment_provider_repair_count():
    from pydantic import BaseModel

    class RequiredTitle(BaseModel):
        title: str

    traces: list[dict[str, object]] = [
        {
            "provider": "test-provider",
            "model": "test-model",
            "attempt_count": 1,
            "retry_count": 0,
            "repair_count": 0,
            "partial_output": True,
            "partial_recovered": False,
            "output_complete": False,
            "error_code": "llm_invalid_json",
        },
        {
            "provider": "test-provider",
            "model": "test-model",
            "attempt_count": 1,
            "retry_count": 0,
            "repair_count": 1,
            "partial_output": False,
            "partial_recovered": False,
            "output_complete": True,
            "error_code": None,
        },
    ]
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = llm_service.parse_and_validate_structured_output(
            'Provider prose before {"summary":"missing title"} after',
            schema=RequiredTitle,
            finish_reason="length",
            allow_model_repair=False,
        )
        llm_service.record_structured_output_result(result)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result.local_repair_count == 1
    assert len(traces) == 3
    assert traces[-1]["attempt_count"] == 0
    assert traces[-1]["repair_count"] == 0
    assert traces[-1]["local_repair_count"] == 1
    assert sum(int(trace["repair_count"]) for trace in traces) == 1
