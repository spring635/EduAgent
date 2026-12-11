import json
import asyncio

import httpx
import pytest

from app.core.config import Settings, get_settings
from app.llm.base import LLMProviderDisabledError, NullLLMClient
from app.llm.client import LLMClient, LLMClientError, LLMTimeoutError
from app.llm.factory import get_llm_client
from app.llm.ollama_client import OllamaClient
from app.llm.openai_compatible_client import OpenAICompatibleClient


def test_llm_client_chat_calls_openai_compatible_endpoint():
    captured_request: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_request["url"] = str(request.url)
        captured_request["authorization"] = request.headers.get("Authorization")
        captured_request["payload"] = request.read()
        return httpx.Response(
            200,
            json={
                "model": "configured-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "  pong  "},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"total_tokens": 8},
            },
        )

    settings = Settings(
        llm_provider="ollama",
        llm_base_url="http://llm.local/v1/",
        llm_api_key="test-api-key",
        llm_model="configured-model",
        llm_timeout_seconds=3,
        llm_max_tokens=128,
        llm_temperature=0.1,
        llm_num_ctx=2048,
    )
    client = LLMClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    response = client.chat(
        [{"role": "user", "content": "ping"}],
    )

    assert response.content == "pong"
    assert response.model == "configured-model"
    assert response.finish_reason == "stop"
    assert response.usage == {"total_tokens": 8}
    assert captured_request["url"] == "http://llm.local/v1/chat/completions"
    assert captured_request["authorization"] == "Bearer test-api-key"

    payload_bytes = captured_request["payload"]
    assert isinstance(payload_bytes, bytes)
    payload = json.loads(payload_bytes)
    assert payload == {
        "model": "configured-model",
        "messages": [{"role": "user", "content": "ping"}],
        "stream": False,
        "max_tokens": 128,
        "temperature": 0.1,
        "num_ctx": 2048,
    }


def test_llm_client_chat_text_returns_plain_text():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "hello"}}
                ],
            },
        )

    settings = Settings(
        llm_provider="ollama",
        llm_base_url="http://llm.local/v1",
        llm_api_key="test-api-key",
        llm_model="configured-model",
    )
    client = LLMClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert client.chat_text([{"role": "user", "content": "hi"}]) == "hello"


def test_llm_client_async_requests_ignore_environment_proxy(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: dict[str, object] = {}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            captured["trust_env"] = kwargs.get("trust_env")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json=None, headers=None, timeout=None):
            captured["url"] = url
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"role": "assistant", "content": "hello"}}
                    ],
                },
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    settings = Settings(
        llm_provider="ollama",
        llm_base_url="http://localhost:11434/v1",
        llm_api_key="ollama",
        llm_model="configured-model",
    )
    client = LLMClient(settings=settings)

    result = asyncio.run(client.achat_text([{"role": "user", "content": "hi"}]))

    assert result == "hello"
    assert captured["trust_env"] is False
    assert captured["url"] == "http://localhost:11434/v1/chat/completions"


def test_llm_client_raises_timeout_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("request timed out", request=request)

    settings = Settings(
        llm_provider="ollama",
        llm_base_url="http://llm.local/v1",
        llm_api_key="test-api-key",
        llm_model="configured-model",
    )
    client = LLMClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(LLMTimeoutError):
        client.chat([{"role": "user", "content": "hi"}])


def test_llm_client_requires_model_configuration():
    def unexpected_handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("request should not be sent without model configuration")

    settings = Settings(
        llm_provider="ollama",
        llm_base_url="http://llm.local/v1",
        llm_model="",
    )
    client = LLMClient(
        settings=settings,
        http_client=httpx.Client(transport=httpx.MockTransport(unexpected_handler)),
    )

    with pytest.raises(LLMClientError, match="LLM_MODEL"):
        client.chat([{"role": "user", "content": "hi"}])


def test_llm_settings_parse_env_style_values():
    settings = Settings(
        llm_provider="OLLAMA",
        llm_base_url="http://localhost:11434/v1/",
        llm_api_key="ollama",
        llm_model="deepseek-r1:8b-llama-distill-q4_K_M",
        llm_timeout_seconds="120",
        llm_max_tokens="1024",
        llm_temperature="0.2",
        llm_num_ctx="4096",
    )

    assert settings.llm_provider == "ollama"
    assert settings.llm_base_url == "http://localhost:11434/v1"
    assert settings.llm_api_key == "ollama"
    assert settings.llm_model == "deepseek-r1:8b-llama-distill-q4_K_M"
    assert settings.llm_timeout_seconds == 120
    assert settings.llm_max_tokens == 1024
    assert settings.llm_temperature == 0.2
    assert settings.llm_num_ctx == 4096


def test_empty_provider_disables_factory_without_request(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LLM_PROVIDER", "")
    monkeypatch.setenv("LLM_BASE_URL", "http://legacy.local/v1")
    monkeypatch.setenv("LLM_MODEL", "legacy-model")
    get_settings.cache_clear()

    settings = get_settings()
    client = get_llm_client(settings=settings)

    assert settings.llm_provider == "none"
    assert settings.llm_enabled is False
    assert isinstance(client, NullLLMClient)
    with pytest.raises(LLMProviderDisabledError):
        client.chat([{"role": "user", "content": "hi"}])

    get_settings.cache_clear()


def test_none_provider_disables_factory_without_request(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("LLM_BASE_URL", "http://legacy.local/v1")
    monkeypatch.setenv("LLM_MODEL", "legacy-model")
    get_settings.cache_clear()

    settings = get_settings()
    client = get_llm_client(settings=settings)

    assert settings.llm_provider == "none"
    assert settings.llm_enabled is False
    assert isinstance(client, NullLLMClient)

    get_settings.cache_clear()


def test_ollama_env_prefers_provider_specific_values(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://legacy.local/v1")
    monkeypatch.setenv("LLM_MODEL", "legacy-model")
    monkeypatch.setenv("LLM_API_KEY", "legacy-key")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.local/v1/")
    monkeypatch.setenv("OLLAMA_MODEL", "deepseek-r1:8b-llama-distill-q4_K_M")
    monkeypatch.setenv("OLLAMA_API_KEY", "ollama-key")
    get_settings.cache_clear()

    settings = get_settings()
    client = get_llm_client(settings=settings)

    assert settings.llm_base_url == "http://ollama.local/v1"
    assert settings.llm_model == "deepseek-r1:8b-llama-distill-q4_K_M"
    assert settings.llm_api_key == "ollama-key"
    assert isinstance(client, OllamaClient)

    get_settings.cache_clear()


def test_ollama_env_defaults_model_when_no_model_is_set(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.llm_model == "deepseek-r1:8b-llama-distill-q4_K_M"
    assert settings.llm_base_url == "http://localhost:11434/v1"
    assert settings.ollama_base_url == "http://localhost:11434"

    get_settings.cache_clear()


def test_openai_compatible_env_prefers_provider_specific_values(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_BASE_URL", "http://legacy.local/v1")
    monkeypatch.setenv("LLM_MODEL", "legacy-model")
    monkeypatch.setenv("LLM_API_KEY", "legacy-key")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "http://cloud.local/v1/")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "cloud-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "cloud-key")
    get_settings.cache_clear()

    settings = get_settings()
    client = get_llm_client(settings=settings)

    assert settings.llm_base_url == "http://cloud.local/v1"
    assert settings.llm_model == "cloud-model"
    assert settings.llm_api_key == "cloud-key"
    assert isinstance(client, OpenAICompatibleClient)

    get_settings.cache_clear()


def test_deepseek_openai_compatible_env_keeps_bare_base_url(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "deepseek-v4-flash")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "cloud-key")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.llm_base_url == "https://api.deepseek.com"
    assert settings.openai_compatible_base_url == "https://api.deepseek.com"
    assert settings.llm_model == "deepseek-v4-flash"

    get_settings.cache_clear()


def test_non_deepseek_openai_compatible_env_defaults_to_v1(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_BASE_URL", "https://provider.example")
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", "provider-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "cloud-key")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.llm_base_url == "https://provider.example/v1"
    assert settings.openai_compatible_base_url == "https://provider.example"

    get_settings.cache_clear()


def test_success_response_exposes_actual_request_trace_and_completeness():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "trace-model",
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "complete"},
                        "finish_reason": "stop",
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
            llm_model="trace-model",
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    response = client.chat([{"role": "user", "content": "hello"}])

    assert response.attempt_count == 1
    assert response.retry_count == 0
    assert response.repair_count == 0
    assert response.partial_output is False
    assert response.partial_recovered is False
    assert response.output_complete is True


def test_invalid_provider_json_failure_keeps_actual_request_trace():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not-json", request=request)

    client = OpenAICompatibleClient(
        settings=Settings(
            llm_provider="openai_compatible",
            llm_base_url="https://provider.example/v1",
            llm_api_key="test-key",
            llm_model="trace-model",
        ),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    with pytest.raises(LLMClientError) as exc_info:
        client.chat([{"role": "user", "content": "return json"}])

    assert exc_info.value.attempt_count == 1
    assert exc_info.value.retry_count == 0
    assert exc_info.value.provider == "openai_compatible"
    assert exc_info.value.model == "trace-model"
    assert exc_info.value.sdk_retry_disabled is True
