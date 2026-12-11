from __future__ import annotations

import asyncio
import json
from copy import deepcopy

import httpx
import pytest

from app.core.config import Settings
from app.llm.base import LLMTimeoutError
from app.services import llm_service
from app.services.canonical_hash_service import canonical_sha256
from app.services.generation_budget import (
    GenerationBudget,
    ProviderDispatchClassificationError,
    ProviderDispatchScope,
    activate_generation_budget,
    activate_provider_dispatch_scope,
    reset_generation_budget,
    reset_provider_dispatch_scope,
)
from app.services.grounding_transport_service import (
    GroundingTransportError,
    activate_grounding_invocation,
    build_grounding_transport,
    canonical_grounding_block_count,
    get_active_grounding_invocation,
    record_observed_provider_consumption,
    reset_grounding_invocation,
)
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
)


def _transport(
    *,
    generation_unit_id: str = "phase4.content.chapter.01.v1",
    artifact_selector: str = "handout.chapter:01",
    artifact_intent: str = "formal handout chapter 01",
):
    source_path = "app/data/knowledge_base/rag_knowledge_base_demo.md"
    heading_path = ["RAG", "检索"]
    content = "检索只使用权威 Markdown 片段。"
    chunk_id = compute_chunk_id(
        source_path=source_path,
        heading_path=heading_path,
        occurrence_index=1,
        identity_version=CHUNK_IDENTITY_VERSION,
    )
    content_sha256 = compute_content_sha256(content)
    parser_version = "markdown-heading-v2"
    source_version = "source-v1"
    chunk = {
        "knowledge_base_id": "rag-demo",
        "knowledge_base_version": "2026-07-18",
        "chunk_id": chunk_id,
        "chunk_version": compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=parser_version,
            source_version=source_version,
            content_sha256=content_sha256,
        ),
        "source_path": source_path,
        "heading_path": heading_path,
        "occurrence_index": 1,
        "identity_version": CHUNK_IDENTITY_VERSION,
        "parser_version": parser_version,
        "source_version": source_version,
        "content_sha256": content_sha256,
        "content": content,
        "verification_status": "verified",
    }
    return build_grounding_transport(
        task_id=41,
        retrieval_identity_sha256="9" * 64,
        generation_unit_id=generation_unit_id,
        artifact_selector=artifact_selector,
        artifact_intent=artifact_intent,
        required_point_ids=("point.retrieval",),
        required_point_text_by_id={"point.retrieval": "检索召回与来源约束"},
        supporting_chunk_ids_by_required_point={
            "point.retrieval": (chunk_id,)
        },
        canonical_chunks=(chunk,),
    )


def _settings(*, max_attempts: int = 1) -> Settings:
    return Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="test-model",
        llm_max_attempts=max_attempts,
    )


def _messages(transport) -> list[dict[str, str]]:
    runtime = transport.runtime_grounding.model_dump(mode="json")
    return [
        {"role": "system", "content": "Return JSON."},
        {
            "role": "user",
            "content": "Generate: "
            + json.dumps({"evidence_generation": runtime}, ensure_ascii=False),
        },
    ]


def test_actual_http_payload_contains_grounding_and_balances_evidence_dispatch(monkeypatch):
    captured_payloads: list[dict] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}
                    ]
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    transport = _transport()
    messages = _messages(transport)
    budget = GenerationBudget(
        max_provider_requests=48,
        max_runtime_seconds=60,
        max_model_repairs=6,
    )
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="course_generation",
            logical_call_id="phase4.content.chapter.01.v1:initial",
            generation_unit_id="phase4.content.chapter.01.v1",
        )
    )
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix="task41:chapter01",
    )
    try:
        assert asyncio.run(
            llm_service.chat(messages=messages, settings=_settings(), raise_on_error=True)
        ) == '{"ok":true}'
        capture = get_active_grounding_invocation()
        assert capture is not None
        assert len(capture.observations) == 1
        observation = capture.observations[0]
    finally:
        reset_grounding_invocation(grounding_token)
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    assert captured_payloads[0]["messages"] == messages
    assert observation.final_request_sha256 == canonical_sha256(captured_payloads[0])
    assert observation.request_grounding_sha256 == transport.request_grounding_sha256
    assert observation.included_chunk_refs == tuple(
        ref.chunk_id for ref in transport.projection.canonical_chunk_refs
    )
    assert observation.physical_dispatch_count == 1
    ledger = budget.dispatch_ledger_snapshot()
    assert ledger.provider_request_count == ledger.evidence_dispatch_count == 1
    assert ledger.non_evidence_dispatch_count == 0
    budget.assert_dispatch_ledger_balanced()


def test_grounded_dispatch_rejects_final_request_that_omits_runtime_grounding(monkeypatch):
    called = False

    class NeverCalledClient:
        def __init__(self, *args, **kwargs):
            nonlocal called
            called = True

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", NeverCalledClient)
    grounding_token = activate_grounding_invocation(
        transport=_transport(),
        invocation_prefix="task41:missing",
    )
    try:
        with pytest.raises(
            GroundingTransportError,
            match="grounding_transport_canonical_block_count_invalid",
        ):
            asyncio.run(
                llm_service.chat(
                    messages=[{"role": "user", "content": "missing grounding"}],
                    settings=_settings(),
                    raise_on_error=True,
                )
            )
    finally:
        reset_grounding_invocation(grounding_token)

    assert called is False


def test_grounded_dispatch_rejects_duplicate_canonical_blocks_before_http(monkeypatch):
    called = False
    transport = _transport()
    runtime = transport.runtime_grounding.model_dump(mode="json")

    class NeverCalledClient:
        def __init__(self, *args, **kwargs):
            nonlocal called
            called = True

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", NeverCalledClient)
    messages = [
        {"role": "system", "content": "Return JSON."},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "evidence_generation": runtime,
                    "duplicate": {"evidence_generation": runtime},
                },
                ensure_ascii=False,
            ),
        },
    ]
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix="task41:duplicate",
    )
    try:
        assert canonical_grounding_block_count(messages) == 2
        with pytest.raises(
            GroundingTransportError,
            match="grounding_transport_canonical_block_count_invalid",
        ):
            asyncio.run(
                llm_service.chat(
                    messages=messages,
                    settings=_settings(),
                    raise_on_error=True,
                )
            )
    finally:
        reset_grounding_invocation(grounding_token)

    assert called is False


@pytest.mark.parametrize(
    "mutation",
    [
        "generation_unit_id",
        "request_grounding_sha256",
        "grounding_context_sha256",
        "canonical_chunk_refs",
        "point_chunk_bindings",
    ],
)
def test_grounded_dispatch_rejects_grounding_identity_drift_before_http(
    monkeypatch,
    mutation,
):
    called = False
    transport = _transport()
    runtime = transport.runtime_grounding.model_dump(mode="json")
    drifted = deepcopy(runtime)
    if mutation == "generation_unit_id":
        drifted["generation_unit_id"] = "phase4.content.chapter.02.v1"
    elif mutation == "request_grounding_sha256":
        drifted["request_grounding_sha256"] = "0" * 64
    elif mutation == "grounding_context_sha256":
        drifted["grounding_request"]["grounding_context_sha256"] = "0" * 64
    elif mutation == "canonical_chunk_refs":
        drifted["grounding_request"]["canonical_chunk_refs"] = []
    else:
        drifted["grounding_request"]["point_chunk_bindings"] = []

    class NeverCalledClient:
        def __init__(self, *args, **kwargs):
            nonlocal called
            called = True

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", NeverCalledClient)
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix="task41:identity-drift",
    )
    try:
        with pytest.raises(
            GroundingTransportError,
            match="grounding_transport_canonical_identity_mismatch",
        ) as exc_info:
            asyncio.run(
                llm_service.chat(
                    messages=[
                        {
                            "role": "user",
                            "content": json.dumps(
                                {"evidence_generation": drifted},
                                ensure_ascii=False,
                            ),
                        }
                    ],
                    settings=_settings(),
                    raise_on_error=True,
                )
            )
    finally:
        reset_grounding_invocation(grounding_token)

    assert called is False
    assert "检索只使用权威" not in str(exc_info.value)


@pytest.mark.parametrize(
    ("variant", "expected_error"),
    [
        ("missing", "grounding_transport_canonical_block_count_invalid"),
        ("duplicate", "grounding_transport_canonical_block_count_invalid"),
        ("generation_unit_id", "grounding_transport_canonical_identity_mismatch"),
        ("request_grounding_sha256", "grounding_transport_canonical_identity_mismatch"),
        ("canonical_chunks", "grounding_transport_canonical_identity_mismatch"),
    ],
)
def test_model_repair_grounding_mismatch_fails_before_repair_http(
    monkeypatch,
    variant,
    expected_error,
):
    captured_payloads: list[dict] = []

    class SuccessfulClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}
                    ]
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", SuccessfulClient)
    transport = _transport()
    runtime = transport.runtime_grounding.model_dump(mode="json")
    drifted = deepcopy(runtime)
    if variant == "generation_unit_id":
        drifted["generation_unit_id"] = "phase4.content.chapter.02.v1"
    elif variant == "request_grounding_sha256":
        drifted["request_grounding_sha256"] = "0" * 64
    elif variant == "canonical_chunks":
        drifted["canonical_chunks"] = []

    if variant == "missing":
        repair_messages = [{"role": "user", "content": "repair without grounding"}]
    elif variant == "duplicate":
        repair_messages = [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "evidence_generation": runtime,
                        "duplicate": {"evidence_generation": runtime},
                    },
                    ensure_ascii=False,
                ),
            }
        ]
    else:
        repair_messages = [
            {
                "role": "user",
                "content": json.dumps(
                    {"evidence_generation": drifted},
                    ensure_ascii=False,
                ),
            }
        ]

    budget = GenerationBudget(
        max_provider_requests=48,
        max_runtime_seconds=60,
        max_model_repairs=6,
    )
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="course_generation",
            logical_call_id="phase4.content.chapter.01.v1:initial",
            generation_unit_id="phase4.content.chapter.01.v1",
        )
    )
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix=f"task41:repair-mismatch:{variant}",
    )

    async def dispatch_initial_then_bad_repair():
        assert await llm_service.chat(
            messages=_messages(transport),
            settings=_settings(),
            raise_on_error=True,
        ) == '{"ok":true}'
        with pytest.raises(GroundingTransportError, match=expected_error):
            await llm_service.call_model_repair(
                llm_service.chat,
                messages=repair_messages,
                settings=_settings(),
                raise_on_error=True,
            )
        return llm_service.get_last_model_repair_status()

    try:
        status = asyncio.run(dispatch_initial_then_bad_repair())
    finally:
        reset_grounding_invocation(grounding_token)
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    assert len(captured_payloads) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 1
    assert status["repair_requested"] is True
    assert status["repair_budget_authorized"] is True
    assert status["repair_dispatch_attempted"] is True
    assert status["repair_dispatch_observed"] is False
    assert status["repair_decision_reason"] == "dispatch_exception_before_http"


def test_grounded_transport_retries_are_counted_and_capped_at_three(monkeypatch):
    attempts = 0

    class AlwaysTimeoutClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            nonlocal attempts
            attempts += 1
            request = httpx.Request("POST", str(url))
            raise httpx.ReadTimeout("offline timeout", request=request)

    async def no_backoff(**kwargs):
        return None

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", AlwaysTimeoutClient)
    monkeypatch.setattr(llm_service, "_provider_retry_backoff", no_backoff)
    transport = _transport()
    budget = GenerationBudget(
        max_provider_requests=48,
        max_runtime_seconds=60,
        max_model_repairs=6,
    )
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="course_generation",
            logical_call_id="phase4.content.chapter.01.v1:initial",
            generation_unit_id="phase4.content.chapter.01.v1",
        )
    )
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix="task41:retry-cap",
    )
    try:
        with pytest.raises(LLMTimeoutError):
            asyncio.run(
                llm_service.chat(
                    messages=_messages(transport),
                    settings=_settings(max_attempts=9),
                    raise_on_error=True,
                )
            )
        capture = get_active_grounding_invocation()
        assert capture is not None
        observation = capture.observations[0]
    finally:
        reset_grounding_invocation(grounding_token)
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    assert attempts == 3
    assert observation.physical_dispatch_count == 3
    assert observation.transport_retry_count == 2
    ledger = budget.dispatch_ledger_snapshot()
    assert ledger.provider_request_count == 3
    assert ledger.evidence_dispatch_count == 3
    assert ledger.evidence_retry_count == 2
    budget.assert_dispatch_ledger_balanced()


@pytest.mark.parametrize(
    (
        "transport",
        "scope",
        "invocation_kind",
        "expected_first_kind",
    ),
    [
        (
            _transport(),
            ProviderDispatchScope(
                classification="evidence",
                agent_key="course_generation",
                logical_call_id="chapter-01:initial",
                generation_unit_id="phase4.content.chapter.01.v1",
            ),
            "initial",
            "initial",
        ),
        (
            _transport(
                generation_unit_id="phase4.assessment.item.01.v1",
                artifact_selector="assessment.item:concept_understanding",
                artifact_intent="formal assessment item for concept_understanding",
            ),
            ProviderDispatchScope(
                classification="evidence",
                agent_key="quality_correction",
                logical_call_id="assessment-01:correction",
                generation_unit_id="phase4.assessment.item.01.v1",
                artifact_correction=True,
            ),
            "correction",
            "correction",
        ),
    ],
)
def test_model_repair_inherits_evidence_unit_and_correction_scope(
    monkeypatch,
    transport,
    scope,
    invocation_kind,
    expected_first_kind,
):
    captured_payloads: list[dict] = []

    class SuccessfulClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}
                    ]
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", SuccessfulClient)
    budget = GenerationBudget(
        max_provider_requests=48,
        max_runtime_seconds=60,
        max_model_repairs=6,
    )
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(scope)
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix=f"task41:{invocation_kind}",
        invocation_kind=invocation_kind,
    )

    async def dispatch_initial_and_repair():
        initial_kwargs = {
            "messages": _messages(transport),
            "settings": _settings(),
            "raise_on_error": True,
        }
        repair_messages = _messages(transport)
        repair_messages[0] = {"role": "system", "content": "Repair JSON only."}
        repair_kwargs = {**initial_kwargs, "messages": repair_messages}
        await llm_service.chat(**initial_kwargs)
        await llm_service.call_model_repair(llm_service.chat, **repair_kwargs)

    try:
        asyncio.run(dispatch_initial_and_repair())
        capture = get_active_grounding_invocation()
        assert capture is not None
        observations = tuple(capture.observations)
    finally:
        reset_grounding_invocation(grounding_token)
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    assert [item.invocation_kind for item in observations] == [
        expected_first_kind,
        "repair",
    ]
    assert all(item.physical_dispatch_count == 1 for item in observations)
    assert len(captured_payloads) == 2
    assert all(
        canonical_grounding_block_count(payload) == 1
        for payload in captured_payloads
    )
    assert observations[0].final_request_sha256 == canonical_sha256(
        captured_payloads[0]
    )
    assert observations[1].final_request_sha256 == canonical_sha256(
        captured_payloads[1]
    )
    assert observations[0].final_request_sha256 != observations[1].final_request_sha256
    initial_receipt = record_observed_provider_consumption(
        transport=transport,
        observation=observations[0],
        agent_key=scope.agent_key,
        invocation_mode="test_double",
        logical_attempt_index=1,
        accepted_output=None,
        outcome="rejected",
    )
    repair_receipt = record_observed_provider_consumption(
        transport=transport,
        observation=observations[1],
        agent_key=scope.agent_key,
        invocation_mode="test_double",
        logical_attempt_index=2,
        accepted_output={"ok": True},
        outcome="accepted",
        previous_receipt_sha256=initial_receipt.receipt_sha256,
    )
    assert initial_receipt.invocation_kind == expected_first_kind
    assert initial_receipt.accepted_output_sha256 is None
    assert initial_receipt.consumed_chunk_refs == tuple(
        ref.chunk_id for ref in transport.projection.canonical_chunk_refs
    )
    assert repair_receipt.invocation_kind == "repair"
    assert repair_receipt.previous_receipt_sha256 == initial_receipt.receipt_sha256
    assert repair_receipt.consumed_chunk_refs == tuple(
        ref.chunk_id for ref in transport.projection.canonical_chunk_refs
    )
    assert repair_receipt.generation_unit_id == initial_receipt.generation_unit_id
    assert (
        repair_receipt.grounding_context_sha256
        == initial_receipt.grounding_context_sha256
    )
    assert (
        repair_receipt.request_grounding_sha256
        == initial_receipt.request_grounding_sha256
    )
    assert repair_receipt.final_request_sha256 != initial_receipt.final_request_sha256
    ledger = budget.dispatch_ledger_snapshot()
    assert ledger.provider_request_count == 2
    assert ledger.evidence_dispatch_count == 2
    assert ledger.primary_logical_call_count == 1
    assert ledger.repair_logical_call_count == 1
    assert budget.model_repair_count == 1
    budget.assert_dispatch_ledger_balanced()


def test_zero_dispatch_scope_is_not_swallowed_by_llm_fallback(monkeypatch):
    post_called = False

    class NeverPostedClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            nonlocal post_called
            post_called = True
            raise AssertionError("zero-dispatch stage reached Provider")

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", NeverPostedClient)
    budget = GenerationBudget(
        max_provider_requests=48,
        max_runtime_seconds=60,
        max_model_repairs=6,
    )
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="zero_dispatch",
            agent_key="retrieval",
            logical_call_id="retrieval:forbidden",
        )
    )
    try:
        with pytest.raises(
            ProviderDispatchClassificationError,
            match="provider_dispatch_zero_stage",
        ):
            asyncio.run(
                llm_service.chat(
                    messages=[{"role": "user", "content": "forbidden"}],
                    settings=_settings(),
                    raise_on_error=False,
                )
            )
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    assert post_called is False
    assert budget.provider_request_count == 0
