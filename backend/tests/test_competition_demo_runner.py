"""Fail-closed contracts for the local competition demonstration runner.

These tests never instantiate an LLM client or read a provider secret value.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from scripts import competition_demo_runner as runner


def _settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "app_env": "competition_local",
        "llm_provider": "none",
        "openai_compatible_base_url": "",
        "openai_compatible_model": "",
        "knowledge_retrieval_mode": "keyword",
        "knowledge_base_id": "eduagent-competition-rag-demo",
        "knowledge_data_scope": "demo",
        "knowledge_index_key": "competition-keyword-v1",
        "embedding_provider": "none",
        "tts_enabled": False,
        "tts_provider": "none",
        "voice_provider": "none",
        "tutor_provider": "none",
        "llm_max_attempts": 1,
        "llm_task_max_model_repairs": 6,
        "llm_structured_max_model_repairs": 0,
        "llm_structured_max_local_repairs": 1,
        "llm_task_max_provider_requests": 24,
        "llm_max_tokens": 4096,
        "competition_demo_budget_cny_micros": 30_000_000,
        "competition_demo_max_physical_dispatches": 72,
        "competition_demo_pricing_version": "contest-provider-20260809",
        "competition_demo_input_cny_micros_per_million_tokens": 1_000_000,
        "competition_demo_output_cny_micros_per_million_tokens": 2_000_000,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_competition_local_settings_accept_zero_dispatch_preflight() -> None:
    result = runner.validate_competition_demo_settings(_settings())

    assert result["mode"] == "preflight"
    assert result["provider_dispatches"] == 0
    assert result["formal_gate"] == "NOT_VERIFIED"


def test_competition_local_settings_allow_six_bounded_agent_repairs() -> None:
    settings = _settings(
        llm_task_max_model_repairs=6,
        llm_task_max_provider_requests=24,
        competition_demo_max_physical_dispatches=72,
    )

    result = runner.validate_competition_demo_settings(settings)

    assert result["physical_dispatch_limit"] == 72


def test_settings_accept_bounded_competition_live_completion_budget() -> None:
    settings = Settings(
        app_env="competition_local",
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
        competition_demo_budget_cny_micros=30_000_000,
        competition_demo_max_physical_dispatches=72,
    )

    assert settings.llm_task_max_model_repairs == 6
    assert settings.llm_task_max_provider_requests == 24
    assert settings.competition_demo_max_physical_dispatches == 72


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("app_env", "competition", "competition_local_app_env_required"),
        ("knowledge_retrieval_mode", "hybrid", "competition_local_keyword_required"),
        ("knowledge_base_id", "eduagent-rag-demo", "competition_local_knowledge_base_required"),
        ("knowledge_data_scope", "formal", "competition_local_knowledge_scope_required"),
        ("knowledge_index_key", "canonical-keyword", "competition_local_knowledge_index_required"),
        ("embedding_provider", "local_bge", "competition_local_embedding_disabled"),
        ("tts_enabled", True, "competition_local_tts_disabled"),
        ("voice_provider", "mock", "competition_local_voice_disabled"),
        ("tutor_provider", "ollama", "competition_local_tutor_disabled"),
        ("llm_max_attempts", 2, "competition_local_retries_forbidden"),
        (
            "llm_task_max_model_repairs",
            5,
            "competition_local_task_model_repair_limit_invalid",
        ),
        (
            "llm_structured_max_model_repairs",
            1,
            "competition_local_model_repairs_forbidden",
        ),
        (
            "llm_structured_max_local_repairs",
            0,
            "competition_local_local_repair_required",
        ),
        (
            "llm_structured_max_local_repairs",
            2,
            "competition_local_local_repair_limit_invalid",
        ),
    ],
)
def test_competition_local_settings_fail_closed(
    field: str,
    value: object,
    reason: str,
) -> None:
    with pytest.raises(runner.CompetitionDemoBlocked, match=reason):
        runner.validate_competition_demo_settings(_settings(**{field: value}))


def test_settings_lock_competition_local_to_the_demo_runtime_contract() -> None:
    settings = Settings(
        app_env="competition_local",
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
        competition_demo_budget_cny_micros=30_000_000,
        competition_demo_max_physical_dispatches=72,
    )

    assert settings.competition_demo_budget_cny_micros == 30_000_000
    assert settings.competition_demo_max_physical_dispatches == 72

    with pytest.raises(ValueError, match="competition_local_knowledge_scope_required"):
        Settings(
            app_env="competition_local",
            knowledge_retrieval_mode="keyword",
            knowledge_base_id="eduagent-competition-rag-demo",
            knowledge_data_scope="formal",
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
            competition_demo_budget_cny_micros=30_000_000,
            competition_demo_max_physical_dispatches=72,
        )


def test_live_mode_requires_file_backed_openai_compatible_provider(
    tmp_path: Path,
) -> None:
    secret_path = tmp_path / "provider_api_key"
    secret_path.write_text("not-exported", encoding="utf-8")
    settings = _settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_model="contest-model",
    )

    result = runner.validate_competition_demo_settings(
        settings,
        live=True,
        provider_key_file=secret_path,
    )

    assert result["mode"] == "live"
    assert result["provider_dispatches"] == 0
    assert result["provider_key_file_configured"] is True
    assert "not-exported" not in str(result)


@pytest.mark.parametrize(
    ("provider", "key_file", "reason"),
    [
        ("none", "provider_api_key", "competition_live_openai_compatible_required"),
        (
            "ollama",
            "provider_api_key",
            "competition_live_openai_compatible_required",
        ),
        ("openai_compatible", "missing", "competition_live_provider_key_file_required"),
    ],
)
def test_live_mode_fails_closed_for_missing_provider_contract(
    tmp_path: Path,
    provider: str,
    key_file: str,
    reason: str,
) -> None:
    if key_file != "missing":
        (tmp_path / key_file).write_text("not-exported", encoding="utf-8")
    settings = _settings(
        llm_provider=provider,
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_model="contest-model",
    )

    with pytest.raises(runner.CompetitionDemoBlocked, match=reason):
        runner.validate_competition_demo_settings(
            settings,
            live=True,
            provider_key_file=tmp_path / key_file,
        )
