from __future__ import annotations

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
RUNNER_SCRIPT = BACKEND_DIR / "scripts" / "full_formal_live_acceptance.py"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.generation_budget import (
    ProviderDispatchScope,
    activate_provider_dispatch_scope,
    reset_provider_dispatch_scope,
)
from scripts import full_formal_live_acceptance as runner


def _payload() -> dict[str, object]:
    return {
        "model": runner.EXPECTED_MODEL,
        "messages": [
            {"role": "system", "content": "FULL_PROMPT_CANARY"},
            {"role": "user", "content": "GROUNDING_CANARY"},
        ],
        "max_tokens": 2200,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
    }


def _response(
    *,
    content: str = '{"ok":true}',
    reasoning_content: str | None = None,
) -> httpx.Response:
    message = {"role": "assistant", "content": content}
    if reasoning_content is not None:
        message["reasoning_content"] = reasoning_content
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": message,
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
                "prompt_tokens_details": {"cached_tokens": 12},
                "completion_tokens_details": {"reasoning_tokens": 3},
            },
        },
        request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
    )


def _scope(*, task_id: int = 17) -> ProviderDispatchScope:
    return ProviderDispatchScope(
        classification="evidence",
        agent_key="planning",
        logical_call_id=f"task:{task_id}:phase4.planning.structure.v1:initial:01",
        generation_unit_id="phase4.planning.structure.v1",
    )


def test_transport_observer_binds_task_scope_and_keeps_only_safe_metadata(monkeypatch):
    async def fake_post(_client, _url, *args, **kwargs):
        assert kwargs["json"] == _payload()
        return _response()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    records: list[dict[str, object]] = []
    observer = runner.FullLiveTransportObserver(
        task_id=17,
        session_id="full-live-test-01",
        records=records,
        hard_cap=37,
    )
    token = activate_provider_dispatch_scope(_scope())
    try:
        with observer.install():
            response = asyncio.run(
                httpx.AsyncClient().post(
                    runner.EXPECTED_CHAT_COMPLETIONS_URL,
                    json=_payload(),
                    headers={"Authorization": "Bearer SECRET_CANARY"},
                )
            )
    finally:
        reset_provider_dispatch_scope(token)

    assert response.status_code == 200
    assert len(records) == 1
    record = records[0]
    assert record["task_id"] == 17
    assert record["agent_key"] == "planning"
    assert record["generation_unit_id"] == "phase4.planning.structure.v1"
    assert record["logical_call_kind"] == "primary"
    assert record["request_sha256"] == runner.canonical_sha256(_payload())
    assert record["raw_content_sha256"] == runner.sha256_text('{"ok":true}')
    assert record["finish_reason"] == "stop"
    assert record["usage"] == {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
        "cached_tokens": 12,
        "reasoning_tokens": 3,
    }
    assert record["transport_attempt_number"] == 1
    assert record["started_at_utc"].endswith("Z")
    assert record["ended_at_utc"].endswith("Z")
    assert record["latency_ms"] >= 0
    assert record["transport_elapsed_ms"] == record["latency_ms"]
    assert record["transport_timeout_phase"] is None
    assert record["transport_timeout_class"] is None
    assert record["transport_request_started"] is True
    assert record["transport_headers_received"] is True
    assert record["transport_response_bytes_received"] > 0
    assert record["transport_safe_exception_hash"] is None
    assert record["transport_timeout_config"] == {
        "connect_seconds": 5,
        "read_seconds": 5,
        "write_seconds": 5,
        "pool_seconds": 5,
    }
    serialized = runner.canonical_json_bytes(record).decode("utf-8")
    for forbidden in (
        "FULL_PROMPT_CANARY",
        "GROUNDING_CANARY",
        "SECRET_CANARY",
        "messages",
        '"headers"',
        "Authorization",
        "Bearer",
    ):
        assert forbidden not in serialized


@pytest.mark.parametrize(
    ("scope", "expected_code"),
    [
        (None, "full_live_dispatch_scope_missing"),
        (_scope(task_id=18), "full_live_dispatch_task_mismatch"),
    ],
)
def test_transport_observer_rejects_missing_or_foreign_scope_before_dispatch(
    monkeypatch,
    scope,
    expected_code,
):
    dispatched = 0

    async def fake_post(_client, _url, *args, **kwargs):
        nonlocal dispatched
        dispatched += 1
        return _response()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    records: list[dict[str, object]] = []
    observer = runner.FullLiveTransportObserver(
        task_id=17,
        session_id="full-live-test-01",
        records=records,
        hard_cap=37,
    )
    token = activate_provider_dispatch_scope(scope) if scope is not None else None
    try:
        with observer.install(), pytest.raises(runner.FullLiveSafeError, match=expected_code):
            asyncio.run(
                httpx.AsyncClient().post(
                    runner.EXPECTED_CHAT_COMPLETIONS_URL,
                    json=_payload(),
                )
            )
    finally:
        if token is not None:
            reset_provider_dispatch_scope(token)
    assert dispatched == 0
    assert records == []


def test_transport_observer_enforces_hard_cap_before_transport(monkeypatch):
    dispatched = 0

    async def fake_post(_client, _url, *args, **kwargs):
        nonlocal dispatched
        dispatched += 1
        return _response()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    records: list[dict[str, object]] = []
    observer = runner.FullLiveTransportObserver(
        task_id=17,
        session_id="full-live-test-01",
        records=records,
        hard_cap=1,
    )
    token = activate_provider_dispatch_scope(_scope())
    try:
        with observer.install():
            asyncio.run(
                httpx.AsyncClient().post(
                    runner.EXPECTED_CHAT_COMPLETIONS_URL,
                    json=_payload(),
                )
            )
            with pytest.raises(
                runner.FullLiveSafeError,
                match="full_live_physical_dispatch_cap_exceeded",
            ):
                asyncio.run(
                    httpx.AsyncClient().post(
                        runner.EXPECTED_CHAT_COMPLETIONS_URL,
                        json=_payload(),
                    )
                )
    finally:
        reset_provider_dispatch_scope(token)
    assert dispatched == 1
    assert len(records) == 1


@pytest.mark.parametrize(
    ("exception", "safe_code", "timeout_class", "timeout_phase"),
    [
        (
            httpx.ReadTimeout(
                "RAW_TIMEOUT_MESSAGE_CANARY",
                request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
            ),
            "transport_timeout",
            "ReadTimeout",
            "read",
        ),
        (
            httpx.ConnectTimeout(
                "RAW_CONNECT_TIMEOUT_MESSAGE_CANARY",
                request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
            ),
            "transport_timeout",
            "ConnectTimeout",
            "connect",
        ),
        (
            httpx.WriteTimeout(
                "RAW_WRITE_TIMEOUT_MESSAGE_CANARY",
                request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
            ),
            "transport_timeout",
            "WriteTimeout",
            "write",
        ),
        (
            httpx.PoolTimeout(
                "RAW_POOL_TIMEOUT_MESSAGE_CANARY",
                request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
            ),
            "transport_timeout",
            "PoolTimeout",
            "pool",
        ),
        (
            httpx.ConnectError(
                "RAW_CONNECT_MESSAGE_CANARY",
                request=httpx.Request("POST", runner.EXPECTED_CHAT_COMPLETIONS_URL),
            ),
            "transport_connection_error",
            None,
            None,
        ),
    ],
)
def test_transport_observer_records_safe_transport_observability_without_message(
    monkeypatch,
    exception,
    safe_code,
    timeout_class,
    timeout_phase,
):
    async def fake_post(_client, _url, *args, **kwargs):
        raise exception

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    records: list[dict[str, object]] = []
    observer = runner.FullLiveTransportObserver(
        task_id=17,
        session_id="full-live-test-01",
        records=records,
        hard_cap=37,
    )
    token = activate_provider_dispatch_scope(_scope())
    try:
        with observer.install(), pytest.raises(type(exception)):
            asyncio.run(
                httpx.AsyncClient().post(
                    runner.EXPECTED_CHAT_COMPLETIONS_URL,
                    json=_payload(),
                )
            )
    finally:
        reset_provider_dispatch_scope(token)
    record = records[0]
    assert record["transport_error_code"] == safe_code
    assert record["transport_elapsed_ms"] == record["latency_ms"]
    assert record["transport_timeout_class"] == timeout_class
    assert record["transport_timeout_phase"] == timeout_phase
    assert record["transport_request_started"] is True
    assert record["transport_headers_received"] is False
    assert record["transport_response_bytes_received"] == 0
    assert record["transport_safe_exception_hash"] == runner.sha256_text(
        f"{exception.__class__.__module__}.{exception.__class__.__qualname__}"
    )
    assert record["transport_timeout_config"] == {
        "connect_seconds": 5,
        "read_seconds": 5,
        "write_seconds": 5,
        "pool_seconds": 5,
    }
    serialized = runner.canonical_json_bytes(records).decode("utf-8")
    assert "RAW_TIMEOUT_MESSAGE_CANARY" not in serialized
    assert "RAW_CONNECT_TIMEOUT_MESSAGE_CANARY" not in serialized
    assert "RAW_WRITE_TIMEOUT_MESSAGE_CANARY" not in serialized
    assert "RAW_POOL_TIMEOUT_MESSAGE_CANARY" not in serialized
    assert "RAW_CONNECT_MESSAGE_CANARY" not in serialized


def test_transport_observer_writes_controlled_response_observation_files(
    tmp_path,
    monkeypatch,
):
    async def fake_post(_client, _url, *args, **kwargs):
        return _response(
            content='{"result":"SECRET_CANARY"}',
            reasoning_content="SECRET_CANARY reasoning that must not be retained",
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    records: list[dict[str, object]] = []
    observer = runner.FullLiveTransportObserver(
        task_id=17,
        session_id="full-live-test-01",
        records=records,
        hard_cap=37,
        response_audit_directory=tmp_path,
        privacy_values=("SECRET_CANARY",),
    )
    token = activate_provider_dispatch_scope(_scope())
    try:
        with observer.install():
            asyncio.run(
                httpx.AsyncClient().post(
                    runner.EXPECTED_CHAT_COMPLETIONS_URL,
                    json=_payload(),
                )
            )
    finally:
        reset_provider_dispatch_scope(token)

    retained = records[0]["controlled_response_file"]
    assert retained["name"] == "full-live-test-01-response-001.json"
    assert retained["retention_mode"] == runner.CONTROLLED_RESPONSE_RETENTION_MODE
    assert retained["provider_body_size_bytes"] > 0
    assert len(retained["provider_body_sha256"]) == 64
    response_file = tmp_path / retained["name"]
    assert response_file.exists()
    retained_payload = json.loads(response_file.read_text(encoding="utf-8"))
    retained_serialized = json.dumps(retained_payload, ensure_ascii=False, sort_keys=True)
    assert retained["sha256"] == runner.sha256_file(response_file)
    assert retained_payload["provider_body_retained"] is False
    assert retained_payload["provider_body_sha256"] == retained["provider_body_sha256"]
    assert retained_payload["assistant_text"]["present"] is True
    assert retained_payload["assistant_text"]["size_bytes"] > 0
    assert retained_payload["assistant_reasoning_text"]["present"] is True
    assert retained_payload["assistant_reasoning_text"]["size_bytes"] > 0
    assert "SECRET_CANARY" not in retained_serialized
    assert '{"result":"SECRET_CANARY"}' not in retained_serialized
    assert "reasoning that must not be retained" not in retained_serialized

    second = runner.write_controlled_response_file(
        audit_directory=tmp_path,
        session_id="full-live-test-02",
        sequence=1,
        text="SECRET_CANARY",
        privacy_values=("SECRET_CANARY",),
    )
    second_payload = json.loads((tmp_path / second["name"]).read_text(encoding="utf-8"))
    assert second_payload["provider_body_retained"] is False
    assert "SECRET_CANARY" not in json.dumps(
        second_payload,
        ensure_ascii=False,
        sort_keys=True,
    )


def _source(**updates) -> dict[str, object]:
    value: dict[str, object] = {
        "content_source": "real_llm",
        "execution_mode": "live",
        "fallback_used": False,
        "seed_involved": False,
        "synthetic_trace": False,
        "provider": runner.EXPECTED_PROVIDER,
        "model": runner.EXPECTED_MODEL,
        "attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": True,
    }
    value.update(updates)
    return value


def _artifacts(**updates) -> dict[str, int]:
    value = {
        "courses": 1,
        "course_slides": 8,
        "practice_guides": 1,
        "test_items": 4,
        "learning_paths": 1,
        "review_reports": 1,
        "user_courses": 1,
        "evidence_sidecars": 1,
    }
    value.update(updates)
    return value


def _successful_call(**updates) -> dict[str, object]:
    value: dict[str, object] = {
        "sequence": 1,
        "task_id": 17,
        "agent_key": "planning",
        "generation_unit_id": "phase4.planning.structure.v1",
        "model": runner.EXPECTED_MODEL,
        "max_tokens": 2200,
        "thinking": "disabled",
        "controlled_response_file": {
            "name": "full-live-test-01-response-001.json",
            "size_bytes": 32,
            "sha256": "a" * 64,
        },
        "transport_error_code": None,
        "finish_reason": "stop",
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "total_tokens": 120,
            "cached_tokens": 12,
            "reasoning_tokens": 3,
        },
    }
    value.update(updates)
    return value


def _successful_course_generation_call(
    sequence: int = 2,
    *,
    generation_unit_id: str = "phase4.content.chapter.01.v1",
    thinking: str = "disabled",
    logical_call_kind: str = "primary",
    **updates,
) -> dict[str, object]:
    value = _successful_call(
        sequence=sequence,
        agent_key="course_generation",
        generation_unit_id=generation_unit_id,
        max_tokens=3600,
        thinking=thinking,
        logical_call_kind=logical_call_kind,
        controlled_response_file={
            "name": f"full-live-test-01-response-{sequence:03d}.json",
            "size_bytes": 32,
            "sha256": f"{sequence:x}" * 64,
        },
    )
    value.update(updates)
    return value


def _successful_quality_correction_call(
    sequence: int = 10,
    *,
    generation_unit_id: str = "phase4.assessment.item.01.v1",
    thinking: str = "disabled",
    artifact_correction: bool = True,
    **updates,
) -> dict[str, object]:
    value = _successful_call(
        sequence=sequence,
        agent_key="quality_correction",
        generation_unit_id=generation_unit_id,
        max_tokens=4096,
        thinking=thinking,
        logical_call_kind="primary",
        artifact_correction=artifact_correction,
        controlled_response_file={
            "name": f"full-live-test-01-response-{sequence:03d}.json",
            "size_bytes": 32,
            "sha256": f"{sequence:x}" * 64,
        },
    )
    value.update(updates)
    return value


def _formal_success_calls() -> list[dict[str, object]]:
    return [
        _successful_call(sequence=1),
        *[
            _successful_course_generation_call(
                sequence=index + 1,
                generation_unit_id=f"phase4.content.chapter.{index:02d}.v1",
            )
            for index in range(1, 9)
        ],
    ]


def _formal_success_stage_ledger(
    *,
    course_repair_count: int = 0,
    course_validation_observability: dict[str, object] | None = None,
) -> list[dict[str, object]]:
    stage_ledger: list[dict[str, object]] = []
    for key in runner.REQUIRED_STAGE_KEYS:
        item: dict[str, object] = {
            "agent_key": key,
            "status": "success",
            "fallback_used": False,
            "repair_count": course_repair_count if key == "course_generation" else 0,
        }
        if key == "course_generation" and course_validation_observability is not None:
            item["validation_observability"] = course_validation_observability
        stage_ledger.append(item)
    return stage_ledger


def _passing_acceptance_summary(
    *,
    session_id: str = "full-live-test-01",
    calls: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    actual_calls = calls if calls is not None else _formal_success_calls()
    repair_count = sum(
        1 for call in actual_calls if call.get("logical_call_kind") == "repair"
    )
    course_repair_count = sum(
        1
        for call in actual_calls
        if call.get("logical_call_kind") == "repair"
        and call.get("agent_key") == "course_generation"
    )
    return runner.build_acceptance_summary(
        session_id=session_id,
        candidate_commit="a" * 40,
        task={"id": 17, "status": "completed", "current_stage": "completed", "course_id": 9},
        source=_source(attempt_count=len(actual_calls), repair_count=repair_count),
        stage_ledger=_formal_success_stage_ledger(
            course_repair_count=course_repair_count
        ),
        calls=actual_calls,
        artifact_counts=_artifacts(),
        sidecar={
            "status": "available",
            "artifact_binding_count": 22,
            "receipt_count": 22,
            "receipt_physical_dispatch_count": 1,
            "receipt_transport_retry_count": 0,
            "used_subset_consumed": True,
            "consumed_subset_retrieved": True,
        },
        courseware={
            "status": "ready",
            "slide_count": 14,
            "deck_inline_citation_count": 0,
            "overlay_citation_count": 3,
            "all_citations_canonical_verified": True,
        },
    )


def _acceptance_summary_for_repair_consistency(
    *,
    calls: list[dict[str, object]],
    source_repair_count: int,
    stage_ledger: list[dict[str, object]],
) -> dict[str, object]:
    return runner.build_acceptance_summary(
        session_id="full-live-test-01",
        candidate_commit="a" * 40,
        task={"id": 17, "status": "completed", "current_stage": "completed", "course_id": 9},
        source=_source(attempt_count=len(calls), repair_count=source_repair_count),
        stage_ledger=stage_ledger,
        calls=calls,
        artifact_counts=_artifacts(),
        sidecar={
            "status": "available",
            "artifact_binding_count": 22,
            "receipt_count": 22,
            "receipt_physical_dispatch_count": 1,
            "receipt_transport_retry_count": 0,
            "used_subset_consumed": True,
            "consumed_subset_retrieved": True,
        },
        courseware={
            "status": "ready",
            "slide_count": 14,
            "deck_inline_citation_count": 0,
            "overlay_citation_count": 14,
            "all_citations_canonical_verified": True,
        },
    )


def test_failed_summary_exposes_safe_failure_facts_and_zero_artifacts():
    calls = [
        {
            "sequence": 1,
            "task_id": 17,
            "transport_error_code": "transport_timeout",
            "usage": {},
        }
    ]
    summary = runner.build_acceptance_summary(
        session_id="full-live-test-01",
        candidate_commit="a" * 40,
        task={"id": 17, "status": "failed", "current_stage": "failed", "course_id": None},
        source=_source(
            content_source="unknown",
            fallback_used=True,
            output_complete=False,
        ),
        stage_ledger=[],
        calls=calls,
        artifact_counts=_artifacts(
            courses=0,
            course_slides=0,
            practice_guides=0,
            test_items=0,
            learning_paths=0,
            review_reports=0,
            user_courses=0,
            evidence_sidecars=0,
        ),
        sidecar={"status": "not_reached"},
        courseware={"status": "not_reached"},
    )
    assert summary["result"] == "FAIL"
    assert summary["issues"] == [
        "task_not_completed",
        "course_missing",
        "fallback_observed",
        "transport_failure_observed",
    ]
    assert summary["artifact_counts"] == {
        "courses": 0,
        "course_slides": 0,
        "practice_guides": 0,
        "test_items": 0,
        "learning_paths": 0,
        "review_reports": 0,
        "user_courses": 0,
        "evidence_sidecars": 0,
    }


def test_success_summary_requires_live_source_sidecar_courseware_and_citations():
    calls = _formal_success_calls()
    summary = runner.build_acceptance_summary(
        session_id="full-live-test-01",
        candidate_commit="a" * 40,
        task={"id": 17, "status": "completed", "current_stage": "completed", "course_id": 9},
        source=_source(attempt_count=len(calls)),
        stage_ledger=[
            {"agent_key": key, "status": "success", "fallback_used": False}
            for key in runner.REQUIRED_STAGE_KEYS
        ],
        calls=calls,
        artifact_counts=_artifacts(),
        sidecar={
            "status": "available",
            "artifact_binding_count": 22,
            "receipt_count": 22,
            "receipt_physical_dispatch_count": 1,
            "receipt_transport_retry_count": 0,
            "used_subset_consumed": True,
            "consumed_subset_retrieved": True,
        },
        courseware={
            "status": "ready",
            "slide_count": 14,
            "deck_inline_citation_count": 0,
            "overlay_citation_count": 3,
            "all_citations_canonical_verified": True,
        },
    )
    assert summary["result"] == "PASS"
    assert summary["issues"] == []
    assert summary["usage"] == {
        "prompt_tokens": 900,
        "completion_tokens": 180,
        "total_tokens": 1080,
        "cached_tokens": 108,
        "reasoning_tokens": 27,
    }
    assert summary["thinking_policy"] == {
        "planning_disabled_thinking_dispatches": 1,
        "course_generation_disabled_thinking_dispatches": 8,
        "quality_correction_disabled_thinking_dispatches": 0,
        "unexpected_disabled_thinking_dispatches": 0,
        "provider_default_dispatches": 0,
        "expected_course_generation_disabled_thinking_dispatches_minimum": 8,
    }
    assert summary["budget_contract"] == {
        "formal_evidence_generation_units": 22,
        "formal_primary_logical_call_cap": 31,
        "formal_model_repair_cap": 6,
        "formal_transport_retry_allocation": 11,
        "formal_task_provider_dispatch_hard_cap": 48,
        "acceptance_logical_call_cap": 37,
        "acceptance_physical_dispatch_cap": 37,
        "acceptance_transport_retry_limit": 0,
        "acceptance_llm_max_attempts": 1,
    }
    assert summary["evidence_retention"] == {
        "controlled_response_file_count": 9,
        "response_file_mode": runner.CONTROLLED_RESPONSE_RETENTION_MODE,
        "request_retention_mode": "redacted_hash_only",
    }


def test_success_summary_allows_exact_disabled_thinking_whitelist():
    calls = _formal_success_calls()
    summary = _passing_acceptance_summary(calls=calls)

    assert summary["result"] == "PASS"
    assert summary["issues"] == []
    assert calls[1]["generation_unit_id"] == "phase4.content.chapter.01.v1"
    assert calls[8]["generation_unit_id"] == "phase4.content.chapter.08.v1"
    assert summary["thinking_policy"] == {
        "planning_disabled_thinking_dispatches": 1,
        "course_generation_disabled_thinking_dispatches": 8,
        "quality_correction_disabled_thinking_dispatches": 0,
        "unexpected_disabled_thinking_dispatches": 0,
        "provider_default_dispatches": 0,
        "expected_course_generation_disabled_thinking_dispatches_minimum": 8,
    }


@pytest.mark.parametrize(
    ("agent_key", "generation_unit_id"),
    [
        ("diagnosis", None),
        ("practice_test", "phase4.assessment.item.01.v1"),
        ("review", None),
        ("decision", None),
        ("course_generation", "phase4.content.summary.01.v1"),
        ("course_generation", "phase4.content.chapter.99.v1"),
    ],
)
def test_success_summary_rejects_unexpected_disabled_thinking(
    agent_key,
    generation_unit_id,
):
    calls = [
        *_formal_success_calls(),
        _successful_call(
            sequence=10,
            agent_key=agent_key,
            generation_unit_id=generation_unit_id,
            thinking="disabled",
            controlled_response_file={
                "name": "full-live-test-01-response-010.json",
                "size_bytes": 32,
                "sha256": "b" * 64,
            },
        ),
    ]

    summary = _passing_acceptance_summary(calls=calls)

    assert summary["result"] == "FAIL"
    assert "unexpected_disabled_thinking" in summary["issues"]
    assert summary["thinking_policy"]["unexpected_disabled_thinking_dispatches"] == 1


def test_success_summary_rejects_phase4_content_chapter_provider_default():
    calls = _formal_success_calls()
    calls[1] = _successful_course_generation_call(
        sequence=2,
        generation_unit_id="phase4.content.chapter.01.v1",
        thinking="provider_default",
    )

    summary = _passing_acceptance_summary(calls=calls)

    assert summary["result"] == "FAIL"
    assert "course_generation_thinking_not_disabled" in summary["issues"]
    assert "course_generation_disabled_thinking_incomplete" in summary["issues"]
    assert summary["thinking_policy"][
        "course_generation_disabled_thinking_dispatches"
    ] == 7
    assert summary["thinking_policy"]["provider_default_dispatches"] == 1


def test_success_summary_counts_course_generation_repair_as_disabled_thinking():
    calls = [
        *_formal_success_calls(),
        _successful_course_generation_call(
            sequence=10,
            generation_unit_id="phase4.content.chapter.01.v1",
            thinking="disabled",
            logical_call_kind="repair",
        ),
    ]

    summary = _passing_acceptance_summary(calls=calls)

    assert summary["result"] == "PASS"
    assert summary["issues"] == []
    assert summary["dispatch"]["model_repairs"] == 1
    assert summary["thinking_policy"][
        "course_generation_disabled_thinking_dispatches"
    ] == 9
    assert summary["thinking_policy"]["unexpected_disabled_thinking_dispatches"] == 0


def test_success_summary_allows_quality_correction_artifact_disabled_thinking():
    calls = [
        *_formal_success_calls(),
        _successful_quality_correction_call(sequence=10),
    ]

    summary = _passing_acceptance_summary(calls=calls)

    assert summary["result"] == "PASS"
    assert summary["issues"] == []
    assert summary["thinking_policy"][
        "quality_correction_disabled_thinking_dispatches"
    ] == 1
    assert summary["thinking_policy"]["unexpected_disabled_thinking_dispatches"] == 0


def test_success_summary_rejects_quality_correction_disabled_without_artifact_scope():
    calls = [
        *_formal_success_calls(),
        _successful_quality_correction_call(
            sequence=10,
            artifact_correction=False,
        ),
    ]

    summary = _passing_acceptance_summary(calls=calls)

    assert summary["result"] == "FAIL"
    assert "unexpected_disabled_thinking" in summary["issues"]
    assert summary["thinking_policy"][
        "quality_correction_disabled_thinking_dispatches"
    ] == 0
    assert summary["thinking_policy"]["unexpected_disabled_thinking_dispatches"] == 1


def test_summary_rejects_course_repair_invoked_without_dispatch():
    calls = _formal_success_calls()
    summary = _acceptance_summary_for_repair_consistency(
        calls=calls,
        source_repair_count=0,
        stage_ledger=_formal_success_stage_ledger(
            course_validation_observability={
                "contract_version": "phase4.rag.course_content.validation.v2",
                "generation_unit_id": "phase4.content.chapter.01.v1",
                "repair_invoked": True,
            }
        ),
    )

    assert summary["result"] == "FAIL"
    assert "course_repair_invoked_without_dispatch" in summary["issues"]


def test_summary_requires_safe_category_for_course_repair_prehttp_failure():
    calls = _formal_success_calls()
    summary = _acceptance_summary_for_repair_consistency(
        calls=calls,
        source_repair_count=0,
        stage_ledger=_formal_success_stage_ledger(
            course_validation_observability={
                "contract_version": "phase4.rag.course_content.validation.v1",
                "generation_unit_id": "phase4.content.chapter.06.v1",
                "repair_dispatch_attempted": True,
                "repair_dispatch_observed": False,
                "repair_invoked": False,
                "repair_validation": None,
                "repair_error_delta": None,
            }
        ),
    )

    assert summary["result"] == "FAIL"
    assert "course_repair_prehttp_exception_unclassified" in summary["issues"]


def test_summary_accepts_safely_classified_course_repair_prehttp_failure_shape():
    calls = _formal_success_calls()
    summary = _acceptance_summary_for_repair_consistency(
        calls=calls,
        source_repair_count=0,
        stage_ledger=_formal_success_stage_ledger(
            course_validation_observability={
                "contract_version": "phase4.rag.course_content.validation.v1",
                "generation_unit_id": "phase4.content.chapter.06.v1",
                "repair_dispatch_attempted": True,
                "repair_dispatch_observed": False,
                "repair_invoked": False,
                "repair_validation": None,
                "repair_error_delta": None,
                "pre_http_exception_class": "GroundingTransportError",
                "pre_http_exception_category": (
                    "grounding_transport_canonical_identity_mismatch"
                ),
                "pre_http_exception_location": (
                    "grounding_transport_service._assert_single_canonical_grounding"
                ),
                "pre_http_exception_message_sha256": "a" * 64,
                "last_successful_dispatch_step": (
                    "repair_budget_authorized_and_llm_chat_entered"
                ),
                "first_failed_dispatch_step": (
                    "canonical_grounding_identity_comparison"
                ),
            }
        ),
    )

    assert "course_repair_prehttp_exception_unclassified" not in summary["issues"]
    assert "course_repair_invoked_without_dispatch" not in summary["issues"]


def test_summary_rejects_course_repair_dispatch_not_accounted():
    calls = [
        *_formal_success_calls(),
        _successful_course_generation_call(
            sequence=10,
            generation_unit_id="phase4.content.chapter.01.v1",
            thinking="disabled",
            logical_call_kind="repair",
        ),
    ]
    summary = _acceptance_summary_for_repair_consistency(
        calls=calls,
        source_repair_count=1,
        stage_ledger=_formal_success_stage_ledger(course_repair_count=0),
    )

    assert summary["result"] == "FAIL"
    assert "course_repair_dispatch_not_accounted" in summary["issues"]


def test_summary_rejects_model_repair_count_mismatch():
    calls = [
        *_formal_success_calls(),
        _successful_course_generation_call(
            sequence=10,
            generation_unit_id="phase4.content.chapter.01.v1",
            thinking="disabled",
            logical_call_kind="repair",
        ),
    ]
    summary = _acceptance_summary_for_repair_consistency(
        calls=calls,
        source_repair_count=0,
        stage_ledger=_formal_success_stage_ledger(course_repair_count=1),
    )

    assert summary["result"] == "FAIL"
    assert "model_repair_count_mismatch" in summary["issues"]
    assert "course_repair_dispatch_not_accounted" not in summary["issues"]


@pytest.mark.parametrize(
    ("summary_updates", "expected_issue"),
    [
        ({"source": {"fallback_used": True}}, "fallback_observed"),
        ({"source": {"attempt_count": 38}}, "logical_request_cap_exceeded"),
        ({"stage_ledger": [{"agent_key": "planning", "status": "success", "fallback_used": True}]}, "stage_fallback_observed"),
        ({"artifact_counts": {"course_slides": 0}}, "artifact_count_mismatch"),
        ({"sidecar": {"status": "missing"}}, "sidecar_not_available"),
        ({"sidecar": {"receipt_transport_retry_count": 1}}, "sidecar_transport_retry_observed"),
        ({"sidecar": {"receipt_physical_dispatch_count": 2}}, "sidecar_receipt_dispatch_invalid"),
        ({"calls": [{"thinking": "provider_default"}]}, "planning_thinking_not_disabled"),
        ({"calls": [{"controlled_response_file": None}]}, "controlled_response_file_missing"),
    ],
)
def test_success_summary_fails_closed_for_gate_drift(summary_updates, expected_issue):
    calls = [
        {
            "sequence": 1,
            "task_id": 17,
            "agent_key": "planning",
            "model": runner.EXPECTED_MODEL,
            "max_tokens": 2200,
            "thinking": "disabled",
            "controlled_response_file": {
                "name": "full-live-test-01-response-001.json",
                "size_bytes": 32,
                "sha256": "a" * 64,
            },
            "transport_error_code": None,
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        }
    ]
    stage_ledger = [
        {"agent_key": key, "status": "success", "fallback_used": False}
        for key in runner.REQUIRED_STAGE_KEYS
    ]
    source = _source()
    artifact_counts = _artifacts()
    sidecar = {
        "status": "available",
        "artifact_binding_count": 22,
        "receipt_count": 22,
        "receipt_physical_dispatch_count": 1,
        "receipt_transport_retry_count": 0,
        "used_subset_consumed": True,
        "consumed_subset_retrieved": True,
    }
    courseware = {
        "status": "ready",
        "slide_count": 14,
        "deck_inline_citation_count": 0,
        "overlay_citation_count": 3,
        "all_citations_canonical_verified": True,
    }

    if "source" in summary_updates:
        source.update(summary_updates["source"])
    if "stage_ledger" in summary_updates:
        stage_ledger = [
            *summary_updates["stage_ledger"],
            *[
                {"agent_key": key, "status": "success", "fallback_used": False}
                for key in runner.REQUIRED_STAGE_KEYS
                if key != "planning"
            ],
        ]
    if "artifact_counts" in summary_updates:
        artifact_counts.update(summary_updates["artifact_counts"])
    if "sidecar" in summary_updates:
        sidecar.update(summary_updates["sidecar"])
    if "calls" in summary_updates:
        calls[0].update(summary_updates["calls"][0])

    summary = runner.build_acceptance_summary(
        session_id="full-live-test-01",
        candidate_commit="a" * 40,
        task={"id": 17, "status": "completed", "current_stage": "completed", "course_id": 9},
        source=source,
        stage_ledger=stage_ledger,
        calls=calls,
        artifact_counts=artifact_counts,
        sidecar=sidecar,
        courseware=courseware,
    )
    assert summary["result"] == "FAIL"
    assert expected_issue in summary["issues"]


def test_fixture_is_size_bounded_atomic_and_privacy_scanned(tmp_path):
    target = runner.write_safe_fixture(
        audit_directory=tmp_path,
        session_id="full-live-test-01",
        payload={"result": "FAIL", "safe": True},
        privacy_values=("SECRET_CANARY",),
    )
    assert json.loads(target.read_text(encoding="utf-8")) == {
        "result": "FAIL",
        "safe": True,
    }
    assert list(tmp_path.iterdir()) == [target]

    with pytest.raises(runner.FullLiveSafeError, match="full_live_fixture_privacy_scan_failed"):
        runner.write_safe_fixture(
            audit_directory=tmp_path,
            session_id="full-live-test-02",
            payload={"unsafe": "SECRET_CANARY"},
            privacy_values=("SECRET_CANARY",),
        )
    assert not (tmp_path / "full-live-test-02.json").exists()


def test_real_shaped_summary_fixture_allows_safe_metadata(tmp_path):
    summary = _passing_acceptance_summary()

    target = runner.write_safe_fixture(
        audit_directory=tmp_path,
        session_id="full-live-test-01",
        payload=summary,
        privacy_values=("SECRET_CANARY",),
    )

    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["result"] == "PASS"
    assert payload["usage"]["prompt_tokens"] == 900
    assert payload["usage"]["completion_tokens"] == 180
    assert payload["usage"]["cached_tokens"] == 108
    assert payload["usage"]["reasoning_tokens"] == 27
    assert payload["thinking_policy"] == {
        "planning_disabled_thinking_dispatches": 1,
        "course_generation_disabled_thinking_dispatches": 8,
        "quality_correction_disabled_thinking_dispatches": 0,
        "unexpected_disabled_thinking_dispatches": 0,
        "provider_default_dispatches": 0,
        "expected_course_generation_disabled_thinking_dispatches_minimum": 8,
    }
    assert payload["evidence_retention"] == {
        "controlled_response_file_count": 9,
        "response_file_mode": runner.CONTROLLED_RESPONSE_RETENTION_MODE,
        "request_retention_mode": "redacted_hash_only",
    }


def test_report_facts_are_derived_from_and_checked_against_fixture_summary(tmp_path):
    summary = _passing_acceptance_summary()

    runner.assert_report_fixture_consistency(summary)
    assert summary["report_facts"]["stage_ledger"] == summary["stage_ledger"]
    assert summary["report_facts"]["first_failed_stage"] == ""
    assert summary["report_facts"]["repair_count"] == 0
    summary["report_facts"]["source_summary"] = {"inconsistent": True}

    with pytest.raises(
        runner.FullLiveSafeError,
        match="full_live_report_fixture_inconsistent",
    ):
        runner.write_safe_fixture(
            audit_directory=tmp_path,
            session_id="full-live-test-01",
            payload=summary,
        )
    assert not (tmp_path / "full-live-test-01.json").exists()


def test_summary_fixture_preserves_safe_validation_observability(tmp_path):
    validation_observability = {
        "contract_version": "phase4.rag.course_content.validation.v1",
        "validation_status": "failed",
        "validation_error_count": 6,
        "validation_error_types": {"literal_error": 1, "string_too_long": 5},
        "validation_field_paths": [
            "intro",
            "sections.0.why_it_matters",
            "sections.2.why_it_matters",
            "examples.0.example_type",
            "examples.0.steps.2",
            "summary",
        ],
        "validation_observed_sizes": [
            {"field_path": "intro", "observed_length": 215},
            {"field_path": "sections.0.why_it_matters", "observed_length": 144},
            {"field_path": "sections.2.why_it_matters", "observed_length": 141},
            {"field_path": "examples.0.steps.2", "observed_length": 93},
            {"field_path": "summary", "observed_length": 198},
        ],
        "validation_contract_limits": [
            {"field_path": "intro", "max_length": 180},
            {"field_path": "sections.0.why_it_matters", "max_length": 140},
            {"field_path": "sections.2.why_it_matters", "max_length": 140},
            {"field_path": "examples.0.steps.2", "max_length": 90},
            {"field_path": "summary", "max_length": 160},
        ],
        "normalizer_transformations": [],
        "finish_reason": "stop",
        "assistant_content_bytes": 8192,
        "assistant_content_sha256": "b" * 64,
        "repair_eligible": True,
        "repair_invoked": False,
        "repair_decision_reason": "eligible",
    }
    summary = runner.build_acceptance_summary(
        session_id="full-live-test-01",
        candidate_commit="a" * 40,
        task={"id": 17, "status": "failed", "current_stage": "failed", "course_id": None},
        source=_source(
            content_source="unknown",
            fallback_used=True,
            output_complete=False,
        ),
        stage_ledger=[
            {
                "agent_key": "course_generation",
                "status": "failed",
                "fallback_used": False,
                "validation_observability": validation_observability,
            }
        ],
        calls=[
            _successful_course_generation_call(
                sequence=1,
                controlled_response_file={
                    "name": "full-live-test-01-response-001.json",
                    "size_bytes": 8192,
                    "sha256": "c" * 64,
                },
            )
        ],
        artifact_counts=_artifacts(
            courses=0,
            course_slides=0,
            practice_guides=0,
            test_items=0,
            learning_paths=0,
            review_reports=0,
            user_courses=0,
            evidence_sidecars=0,
        ),
        sidecar={"status": "not_reached"},
        courseware={"status": "not_reached"},
    )

    target = runner.write_safe_fixture(
        audit_directory=tmp_path,
        session_id="full-live-test-01",
        payload=summary,
        privacy_values=("SECRET_CANARY", "FIELD_TEXT_CANARY"),
    )
    payload = json.loads(target.read_text(encoding="utf-8"))

    assert payload["validation_observability"]["course_generation"] == (
        validation_observability
    )
    assert payload["stage_ledger"][0]["validation_observability"] == (
        validation_observability
    )
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for forbidden in (
        "FIELD_TEXT_CANARY",
        "messages",
        "raw_prompt",
        "grounding_context",
        "raw_response",
        "Authorization",
        "Bearer",
    ):
        assert forbidden not in serialized


@pytest.mark.parametrize(
    "payload",
    [
        {"api_key": "sk-secret-canary-1234567890"},
        {"authorization_header": "Authorization: Bearer secret-canary"},
        {"messages": [{"role": "system", "content": "FULL_PROMPT_CANARY"}]},
        {"raw_prompt": "FULL_PROMPT_CANARY"},
        {"grounding_context": "GROUNDING_CANARY"},
        {"safe": "SECRET_CANARY"},
        {"response_body": '{"ok": true}'},
    ],
)
def test_fixture_privacy_scan_rejects_true_sensitive_content(tmp_path, payload):
    with pytest.raises(runner.FullLiveSafeError, match="full_live_fixture_privacy_scan_failed"):
        runner.write_safe_fixture(
            audit_directory=tmp_path,
            session_id="full-live-test-01",
            payload=payload,
            privacy_values=("SECRET_CANARY",),
        )
    assert not (tmp_path / "full-live-test-01.json").exists()


def test_fixture_privacy_scan_allows_safe_field_name_collisions(tmp_path):
    target = runner.write_safe_fixture(
        audit_directory=tmp_path,
        session_id="full-live-test-01",
        payload={
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
                "cached_tokens": 12,
                "reasoning_tokens": 3,
            },
            "evidence_retention": {
                "response_file_mode": runner.CONTROLLED_RESPONSE_RETENTION_MODE,
                "request_retention_mode": "redacted_hash_only",
            },
        },
        privacy_values=("SECRET_CANARY",),
    )

    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["usage"]["prompt_tokens"] == 100
    assert payload["evidence_retention"]["response_file_mode"] == (
        runner.CONTROLLED_RESPONSE_RETENTION_MODE
    )


def test_safe_error_output_preserves_business_and_audit_failures():
    summary = runner.build_acceptance_summary(
        session_id="full-live-test-01",
        candidate_commit="a" * 40,
        task={"id": 17, "status": "failed", "current_stage": "failed", "course_id": None},
        source=_source(
            content_source="unknown",
            fallback_used=True,
            output_complete=False,
        ),
        stage_ledger=[],
        calls=[
            {
                "sequence": 1,
                "task_id": 17,
                "transport_error_code": "transport_timeout",
                "usage": {},
            }
        ],
        artifact_counts=_artifacts(
            courses=0,
            course_slides=0,
            practice_guides=0,
            test_items=0,
            learning_paths=0,
            review_reports=0,
            user_courses=0,
            evidence_sidecars=0,
        ),
        sidecar={"status": "not_reached"},
        courseware={"status": "not_reached"},
    )

    payload = runner.run_with_safe_errors(
        lambda: (_ for _ in ()).throw(
            runner.FullLiveAuditPersistenceError(
                "full_live_fixture_write_failed",
                summary,
            )
        )
    )

    assert payload["result"] == "FAIL"
    assert payload["status"] == "FAILED"
    assert payload["business_execution_result"] == "FAIL"
    assert payload["business_issues"] == [
        "task_not_completed",
        "course_missing",
        "fallback_observed",
        "transport_failure_observed",
    ]
    assert payload["audit_persistence_result"] == "FAIL"
    assert payload["audit_error_code"] == "full_live_fixture_write_failed"
    assert payload["runner_result"] == "FAIL"
    assert payload["gate_state"] == {
        "REAL_LLM": "NOT_VERIFIED",
        "overall_exit_gate": "FAIL",
        "phase7": "BLOCKED",
    }


def test_safe_error_guard_retains_pass_path():
    assert runner.run_with_safe_errors(lambda: {"result": "PASS", "issues": []}) == {
        "result": "PASS",
        "issues": [],
    }


def test_validate_candidate_fails_dirty_before_live_dispatch(monkeypatch, tmp_path):
    calls: list[tuple[str, ...]] = []

    def fake_git(_worktree, *arguments):
        calls.append(arguments)
        if arguments == ("rev-parse", "HEAD"):
            return "a" * 40
        if arguments == ("branch", "--show-current"):
            return runner.EXPECTED_BRANCH
        if arguments == ("status", "--porcelain"):
            return "?? unsafe.py"
        raise AssertionError(arguments)

    monkeypatch.setattr(runner, "_git_output", fake_git)
    monkeypatch.setattr(runner, "sha256_file", lambda _path: "b" * 64)

    with pytest.raises(runner.FullLiveSafeError, match="full_live_worktree_dirty"):
        runner._validate_candidate(
            worktree=tmp_path,
            expected_head="a" * 40,
            expected_runner_sha256="b" * 64,
        )
    assert ("status", "--porcelain") in calls


def test_validate_generation_budget_constants_are_frozen():
    assert runner.EXPECTED_BRANCH == "codex/phase4-7-integration-gate"
    assert runner.planning_helpers.EXPECTED_BRANCH == runner.EXPECTED_BRANCH
    assert runner.planning_helpers.ENGINEERING_BASELINE == (
        "131d20b05bcdc424a962b3272f633fbf8920ef9f"
    )
    assert runner.MAX_LOGICAL_REQUESTS == 37
    assert runner.MAX_PHYSICAL_DISPATCHES == 37
    assert runner.MAX_PRIMARY_LOGICAL_CALLS == 31
    assert runner.MAX_MODEL_REPAIRS == 6
    assert runner.FORMAL_TRANSPORT_RETRY_ALLOCATION == 11
    assert runner.FORMAL_TASK_PROVIDER_DISPATCH_HARD_CAP == 48
    runner._validate_generation_budget_constants()


def test_configure_live_uses_acceptance_cap_without_changing_formal_cap(monkeypatch, tmp_path):
    monkeypatch.setattr(
        runner.planning_helpers,
        "_configure_common_environment",
        lambda *, database_path, knowledge_base_path: None,
    )
    provider_values = {
        key: "present"
        for key in runner.planning_helpers.PROVIDER_ENV_KEYS
    }
    provider_values["LLM_PROVIDER"] = runner.EXPECTED_PROVIDER
    provider_values["OPENAI_COMPATIBLE_BASE_URL"] = runner.EXPECTED_PROVIDER_BASE_URL
    provider_values["OPENAI_COMPATIBLE_MODEL"] = runner.EXPECTED_MODEL
    provider_values["OPENAI_COMPATIBLE_API_KEY"] = "SECRET"

    touched_keys = set(runner.planning_helpers.PROVIDER_ENV_KEYS) | {
        "LLM_MAX_ATTEMPTS",
        "LLM_TASK_MAX_PROVIDER_REQUESTS",
        "LLM_TASK_MAX_SECONDS",
        "LLM_TASK_MAX_MODEL_REPAIRS",
        "LLM_STRUCTURED_MAX_MODEL_REPAIRS",
        "LLM_STRUCTURED_MAX_LOCAL_REPAIRS",
        "LLM_TIMEOUT",
        "LLM_MAX_TOKENS",
        "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED",
        "ENABLE_RAG_DEMO_SEED",
    }
    previous = {key: runner.os.environ.get(key) for key in touched_keys}
    try:
        runner._configure_live(
            database=tmp_path / "runtime.sqlite3",
            knowledge_base=tmp_path / "knowledge_base",
            provider_values=provider_values,
        )

        assert runner.FORMAL_TASK_PROVIDER_DISPATCH_HARD_CAP == 48
        assert runner.MAX_PHYSICAL_DISPATCHES == 37
        assert runner.MAX_LOGICAL_REQUESTS == 37
        assert runner.TRANSPORT_RETRY_LIMIT == 0
        assert runner.MAX_MODEL_REPAIRS == 6
        assert runner.MAX_LOCAL_REPAIRS_PER_INVOCATION == 1
        assert runner.MAX_MODEL_REPAIRS_PER_INVOCATION == 1
        assert runner.os.environ["LLM_MAX_ATTEMPTS"] == "1"
        assert runner.os.environ["LLM_TASK_MAX_PROVIDER_REQUESTS"] == "37"
        assert runner.os.environ["LLM_TASK_MAX_MODEL_REPAIRS"] == "6"
    finally:
        for key, value in previous.items():
            if value is None:
                runner.os.environ.pop(key, None)
            else:
                runner.os.environ[key] = value

    assert {key: runner.os.environ.get(key) for key in touched_keys} == previous


def test_cli_emits_one_safe_json_object_and_returns_result_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(
        runner,
        "execute_live_acceptance",
        lambda _args: {"result": "FAIL", "issues": ["task_not_completed"]},
    )
    exit_code = runner.main(["execute", "--placeholder-test-mode"])
    captured = capsys.readouterr()
    assert exit_code == 3
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "issues": ["task_not_completed"],
        "result": "FAIL",
    }
    assert captured.out.count("\n") == 1


def test_cli_guard_does_not_catch_system_exit():
    with pytest.raises(SystemExit, match="7"):
        runner.run_with_safe_errors(lambda: (_ for _ in ()).throw(SystemExit(7)))


def _assert_placeholder_process_result(
    completed: subprocess.CompletedProcess[str],
) -> dict[str, object]:
    assert completed.returncode == 5
    assert completed.stderr == ""
    assert completed.stdout.count("\n") == 1
    payload = json.loads(completed.stdout)
    assert payload["result"] == "FAIL"
    assert payload["status"] == "FAILED"
    assert payload["error_code"] == "full_live_placeholder_execution_forbidden"
    return payload


def test_isolated_direct_process_startup_uses_safe_placeholder_path():
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "backend/scripts/full_formal_live_acceptance.py",
            "execute",
            "--placeholder-test-mode",
        ],
        cwd=WORKTREE_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )

    _assert_placeholder_process_result(completed)


def test_isolated_process_startup_is_independent_of_current_directory(tmp_path):
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(RUNNER_SCRIPT),
            "execute",
            "--placeholder-test-mode",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )

    _assert_placeholder_process_result(completed)


def test_isolated_process_rejects_shadow_planning_helper_modules(tmp_path):
    canary = "SHADOW_PLANNING_HELPER_CANARY"
    (tmp_path / "planning_only_live_acceptance.py").write_text(
        f"raise RuntimeError({canary!r})\n",
        encoding="utf-8",
    )
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "planning_only_live_acceptance.py").write_text(
        f"raise RuntimeError({canary!r})\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(tmp_path)

    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            str(RUNNER_SCRIPT),
            "execute",
            "--placeholder-test-mode",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    _assert_placeholder_process_result(completed)
    assert canary not in completed.stdout
    assert canary not in completed.stderr


def test_planning_helper_identity_is_locked_to_runner_sibling_file():
    assert runner._PLANNING_HELPER_BOOTSTRAP_ERROR is None
    assert (
        Path(runner.planning_helpers.__file__).resolve()
        == Path(runner.__file__).resolve().with_name(
            "planning_only_live_acceptance.py"
        )
    )


def test_importing_runner_does_not_preload_database_or_orchestrator(tmp_path):
    runner_script_literal = json.dumps(str(RUNNER_SCRIPT))
    code = f"""
import importlib.util
import json
import sys
from pathlib import Path

runner_path = Path({runner_script_literal})
spec = importlib.util.spec_from_file_location("isolated_full_formal_runner", runner_path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
print(json.dumps({{
    "helper": str(Path(module.planning_helpers.__file__).resolve()),
    "app_db_session": "app.db.session" in sys.modules,
    "mock_orchestrator": "app.agents.mock_orchestrator" in sys.modules,
}}))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0
    assert completed.stderr == ""
    payload = json.loads(completed.stdout)
    assert payload == {
        "helper": str(
            Path(runner.__file__).resolve().with_name(
                "planning_only_live_acceptance.py"
            )
        ),
        "app_db_session": False,
        "mock_orchestrator": False,
    }
