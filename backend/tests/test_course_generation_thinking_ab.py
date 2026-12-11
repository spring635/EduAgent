import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
WORKTREE_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.course_content_agent import generate_course_content_by_rules
from app.core.config import Settings
from app.services.generation_budget import ProviderDispatchScope
from scripts import course_generation_thinking_ab as runner


def _settings() -> Settings:
    return Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url=runner.EXPECTED_PROVIDER_BASE_URL,
        openai_compatible_api_key="dk-test-secret-1234567890",
        openai_compatible_model=runner.EXPECTED_MODEL,
        llm_temperature=0.1,
        llm_max_tokens=4096,
        llm_max_attempts=3,
    )


def _material() -> runner.DiagnosticMaterial:
    return runner.build_diagnostic_material(runner.load_fixture())


def _valid_response_payload() -> dict[str, object]:
    material = _material()
    response = generate_course_content_by_rules(material.request.model_dump(mode="json"))
    response["source"] = "llm"
    response["fallback_used"] = False
    return response


def _provider_response(content: dict[str, object] | None = None) -> httpx.Response:
    body = json.dumps(content or _valid_response_payload(), ensure_ascii=False)
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": body},
                }
            ],
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 1200,
                "total_tokens": 2200,
                "prompt_tokens_details": {"cached_tokens": 100},
                "completion_tokens_details": {"reasoning_tokens": 80},
            },
        },
        request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
    )


def _provider_env_file(tmp_path: Path) -> Path:
    target = tmp_path / "provider.env"
    target.write_text(
        "\n".join(
            [
                "LLM_PROVIDER=openai_compatible",
                f"OPENAI_COMPATIBLE_BASE_URL={runner.EXPECTED_PROVIDER_BASE_URL}",
                f"OPENAI_COMPATIBLE_MODEL={runner.EXPECTED_MODEL}",
                "OPENAI_COMPATIBLE_API_KEY=dk-subprocess-secret-1234567890",
                "LLM_TEMPERATURE=0.1",
                "LLM_MAX_TOKENS=4096",
            ]
        ),
        encoding="utf-8",
    )
    return target


def test_ab_request_projection_is_identical_except_thinking():
    material = _material()
    settings = _settings()

    request_summary = runner.build_group_request_summaries(
        material=material,
        settings=settings,
    )
    a_payload = runner.provider_payload_for_group(
        material=material,
        group="A",
        settings=settings,
    )
    b_payload = runner.provider_payload_for_group(
        material=material,
        group="B",
        settings=settings,
    )

    assert request_summary["identical_excluding_thinking"] is True
    assert request_summary["groups"]["A"]["thinking_mode"] == "provider_default"
    assert request_summary["groups"]["B"]["thinking_mode"] == "disabled_if_supported"
    assert "thinking" not in a_payload
    assert b_payload["thinking"] == {"type": "disabled"}
    assert (
        request_summary["groups"]["A"]["request_hash_excluding_thinking"]
        == request_summary["groups"]["B"]["request_hash_excluding_thinking"]
    )
    assert a_payload["messages"] == b_payload["messages"]
    assert a_payload["max_tokens"] == b_payload["max_tokens"] == 3600
    assert a_payload["temperature"] == b_payload["temperature"] == 0.1
    assert a_payload["stream"] is b_payload["stream"] is False


def test_preflight_reports_zero_artifacts_cost_and_safe_identities(tmp_path):
    summary = runner.build_preflight_summary(
        session_id="unit-preflight",
        tmp_root=tmp_path / "tmp",
        audit_root=tmp_path / "audit",
        settings=_settings(),
    )

    assert summary["result"] == "PASS"
    assert summary["formal_artifacts"] == "none"
    assert summary["database"] == "NOT_REQUIRED"
    assert summary["database_empty"] == "NOT_REQUIRED"
    assert summary["session_directories"]["audit_empty"] is True
    assert summary["provider_called"] is False
    assert summary["http_dispatches"] == 0
    assert summary["only_changed_variable"] == "thinking"
    assert summary["dispatch_cap"] == 2
    assert summary["repair"] == 0
    assert summary["retry"] == 0
    assert summary["cost"]["conservative_worst_case_cost_cny"] == "2.02"
    assert summary["cost"]["recommended_authorization_cap_cny"] == "2.02"
    assert summary["cost"]["price_source"] == runner.PRICE_SOURCE_URL
    assert summary["credential"] == "present_not_printed"
    assert isinstance(summary["formal_orchestrator_loaded"], bool)


def test_execute_uses_fake_transport_once_per_group_and_no_repair_or_retry(
    tmp_path,
    monkeypatch,
):
    captured_payloads: list[dict[str, object]] = []

    async def fake_post(_client, url, *args, **kwargs):
        assert url == runner.EXPECTED_CHAT_COMPLETIONS_URL
        captured_payloads.append(kwargs["json"])
        return _provider_response()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    result = runner.execute_diagnostic(
        session_id="unit-execute",
        fixture_path=runner.DEFAULT_FIXTURE_PATH,
        audit_directory=tmp_path / "audit",
        settings=_settings(),
    )

    assert len(captured_payloads) == 2
    assert result["http_dispatches"] == 2
    assert result["dispatch_cap"] == 2
    assert result["repair"] == 0
    assert result["retry"] == 0
    assert [record["group"] for record in result["records"]] == ["A", "B"]
    assert [record["thinking"] for record in result["records"]] == [
        "provider_default",
        "disabled",
    ]
    assert result["evaluations"]["A"]["schema_status"] == "valid"
    assert result["evaluations"]["B"]["schema_status"] == "valid"
    assert result["evaluations"]["A"]["quality"]["status"] == "pass"
    assert result["evaluations"]["B"]["quality"]["status"] == "pass"
    assert runner.get_active_provider_dispatch_scope() is None


def test_third_dispatch_is_rejected_before_transport(monkeypatch):
    dispatched = 0
    material = _material()
    payload = runner.provider_payload_for_group(
        material=material,
        group="A",
        settings=_settings(),
    )

    async def fake_post(_client, _url, *args, **kwargs):
        nonlocal dispatched
        dispatched += 1
        return _provider_response()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    records: list[dict[str, object]] = []
    observer = runner.ThinkingABTransportObserver(
        session_id="unit-cap",
        records=records,
        hard_cap=2,
    )
    scope = ProviderDispatchScope(
        classification="evidence",
        agent_key="course_generation",
        logical_call_id="unit-cap",
        generation_unit_id=runner.GENERATION_UNIT_ID,
        logical_call_kind="primary",
    )

    async def post_once():
        async with httpx.AsyncClient() as client:
            return await client.post(
                runner.EXPECTED_CHAT_COMPLETIONS_URL,
                json=payload,
            )

    with observer.install(), runner.provider_dispatch_context(scope):
        asyncio.run(post_once())
        asyncio.run(post_once())
        with pytest.raises(
            runner.ThinkingABSafeError,
            match="thinking_ab_physical_dispatch_cap_exceeded",
        ):
            asyncio.run(post_once())

    assert dispatched == 2
    assert len(records) == 2


def test_evaluation_reuses_production_schema_and_reports_output_scale():
    material = _material()
    valid = json.dumps(_valid_response_payload(), ensure_ascii=False)
    invalid = '{"chapter_title":"RAG"}'

    valid_result = runner.evaluate_assistant_content(valid, request=material.request)
    invalid_result = runner.evaluate_assistant_content(invalid, request=material.request)

    assert valid_result["json_parse_status"] == "valid"
    assert valid_result["schema_status"] == "valid"
    assert valid_result["required_fields_complete"] is True
    assert valid_result["output_metrics"]["estimated_tokens"] < 1800
    assert valid_result["output_metrics"]["under_offline_gate"] is True
    assert invalid_result["schema_status"] == "invalid"
    assert invalid_result["required_fields_complete"] is False


def test_privacy_scan_allows_safe_usage_and_rejects_sensitive_fields():
    runner.assert_safe_payload(
        {
            "usage": {
                "prompt_tokens": 1,
                "completion_tokens": 2,
                "total_tokens": 3,
                "cached_tokens": 0,
                "reasoning_tokens": 0,
            },
            "response_file_mode": "controlled_raw_provider_response_body",
            "request_retention_mode": "redacted_hash_only",
        }
    )

    with pytest.raises(runner.ThinkingABSafeError):
        runner.assert_safe_payload({"messages": [{"role": "system", "content": "x"}]})
    with pytest.raises(runner.ThinkingABSafeError):
        runner.assert_safe_payload({"credential": "dk-real-secret-1234567890"})
    with pytest.raises(runner.ThinkingABSafeError):
        runner.assert_safe_payload(
            {"safe": "contains SECRET_CANARY"},
            privacy_values=("SECRET_CANARY",),
        )


def test_python_i_preflight_starts_from_unrelated_cwd_with_shadow_module(tmp_path):
    shadow_cwd = tmp_path / "shadow-cwd"
    shadow_app = shadow_cwd / "app"
    shadow_app.mkdir(parents=True)
    (shadow_app / "__init__.py").write_text(
        "raise RuntimeError('shadow app loaded')",
        encoding="utf-8",
    )
    provider_env = _provider_env_file(tmp_path)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    # This is the separate Provider-configuration zero-dispatch preflight.
    # It must load its explicit temporary configuration even when the broader
    # offline suite deliberately sets LLM_PROVIDER=none.
    env.pop("LLM_PROVIDER", None)

    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(runner.Path(__file__).resolve().parents[1] / "scripts" / "course_generation_thinking_ab.py"),
            "preflight",
            "--session-id",
            "subprocess-preflight",
            "--tmp-root",
            str(tmp_path / "tmp"),
            "--audit-root",
            str(tmp_path / "audit"),
            "--provider-env",
            str(provider_env),
        ],
        cwd=shadow_cwd,
        env=env,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stderr == ""
    lines = completed.stdout.splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["result"] == "PASS"
    assert payload["provider_called"] is False
    assert payload["http_dispatches"] == 0
    assert payload["formal_orchestrator_loaded"] is False


def test_execute_cli_without_live_authorization_is_zero_dispatch(tmp_path):
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(runner.Path(__file__).resolve().parents[1] / "scripts" / "course_generation_thinking_ab.py"),
            "execute",
            "--session-id",
            "subprocess-execute-blocked",
            "--audit-root",
            str(tmp_path / "audit"),
        ],
        cwd=tmp_path,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )

    assert completed.returncode != 0
    assert completed.stderr == ""
    payload = json.loads(completed.stdout)
    assert payload == {
        "error_code": "thinking_ab_execute_requires_live_authorization",
        "http_dispatches": 0,
        "provider_called": False,
        "result": "FAIL",
        "status": "AB_BLOCKED",
    }


def test_provider_env_loader_does_not_override_existing_environment(tmp_path, monkeypatch):
    provider_env = _provider_env_file(tmp_path)
    monkeypatch.setenv("OPENAI_COMPATIBLE_MODEL", runner.EXPECTED_MODEL)

    result = runner.load_provider_env(provider_env)

    assert result["exists"] is True
    assert os.environ["OPENAI_COMPATIBLE_MODEL"] == runner.EXPECTED_MODEL
    assert "OPENAI_COMPATIBLE_API_KEY" in result["loaded_keys"]
