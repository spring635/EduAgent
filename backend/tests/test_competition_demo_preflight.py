"""Zero-dispatch checks for the local competition launch path."""

from __future__ import annotations

from types import SimpleNamespace

from scripts import competition_demo_preflight as preflight


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        app_env="competition_local",
        llm_provider="none",
        openai_compatible_base_url="",
        openai_compatible_model="",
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
        llm_structured_max_local_repairs=1,
        llm_structured_max_model_repairs=0,
        llm_task_max_provider_requests=24,
        competition_demo_budget_cny_micros=30_000_000,
        competition_demo_max_physical_dispatches=72,
        competition_demo_pricing_version="contest-provider-20260809",
        competition_demo_input_cny_micros_per_million_tokens=1_000_000,
        competition_demo_output_cny_micros_per_million_tokens=2_000_000,
    )


def test_preflight_never_calls_the_provider_and_records_local_checks() -> None:
    calls = {"resource": 0, "port": 0}

    def verify_resources() -> dict[str, object]:
        calls["resource"] += 1
        return {"resource_manifest_sha256": "a" * 64, "document_count": 4}

    def verify_port() -> None:
        calls["port"] += 1

    result = preflight.run_competition_demo_preflight(
        _settings(),
        verify_resources=verify_resources,
        verify_port=verify_port,
    )

    assert calls == {"resource": 1, "port": 1}
    assert result["status"] == "ready"
    assert result["provider_dispatches"] == 0
    assert result["resource_manifest_sha256"] == "a" * 64
    assert result["formal_gate"] == "NOT_VERIFIED"
