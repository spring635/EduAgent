from __future__ import annotations

import pytest

from app.services.canonical_hash_service import canonical_sha256
from app.services.grounding_transport_service import (
    GroundingTransportError,
    build_grounded_provider_request,
    build_grounding_transport,
    canonical_grounding_block_count,
    execute_grounded_rule_fallback,
    record_provider_consumption,
)
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
)


RETRIEVAL_SHA = "9" * 64


def _canonical_chunk(*, heading: str, content: str) -> dict[str, object]:
    source_path = "app/data/knowledge_base/rag_knowledge_base_demo.md"
    heading_path = ["RAG", heading]
    chunk_id = compute_chunk_id(
        source_path=source_path,
        heading_path=heading_path,
        occurrence_index=1,
        identity_version=CHUNK_IDENTITY_VERSION,
    )
    content_sha256 = compute_content_sha256(content)
    parser_version = "markdown-heading-v2"
    source_version = "source-v1"
    return {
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


def _transport():
    retrieval = _canonical_chunk(heading="检索", content="检索先召回候选片段。")
    generation = _canonical_chunk(heading="生成", content="生成只使用请求中的权威片段。")
    excluded = _canonical_chunk(heading="评估", content="这个候选没有支持当前知识点。")
    transport = build_grounding_transport(
        task_id=41,
        retrieval_identity_sha256=RETRIEVAL_SHA,
        generation_unit_id="phase4.content.chapter.01.v1",
        artifact_selector="handout.chapter:01",
        artifact_intent="formal handout chapter 01",
        required_point_ids=("point.retrieval", "point.generation", "point.missing"),
        required_point_text_by_id={
            "point.retrieval": "说明候选检索",
            "point.generation": "说明有依据的生成",
            "point.missing": "说明当前资料没有覆盖的知识点",
        },
        supporting_chunk_ids_by_required_point={
            "point.retrieval": (str(retrieval["chunk_id"]),),
            "point.generation": (str(generation["chunk_id"]),),
        },
        canonical_chunks=(retrieval, generation, excluded),
    )
    return transport, retrieval, generation, excluded


def test_projection_is_recomputable_and_runtime_grounding_contains_only_supporting_chunks():
    transport, retrieval, generation, excluded = _transport()

    assert transport.request_grounding_sha256 == canonical_sha256(transport.projection)
    assert tuple(
        (point.required_point_id, point.text)
        for point in transport.projection.required_points
    ) == tuple(
        (point.required_point_id, point.text)
        for point in transport.runtime_grounding.required_points
    )
    assert transport.projection.missing_point_ids == ("point.missing",)
    assert {ref.chunk_id for ref in transport.projection.canonical_chunk_refs} == {
        retrieval["chunk_id"],
        generation["chunk_id"],
    }
    runtime = transport.runtime_grounding.model_dump(mode="json")
    assert runtime["artifact_selector"] == "handout.chapter:01"
    assert runtime["required_points"][0]["text"] == "说明候选检索"
    assert runtime["canonical_chunks"][0]["content"] in {
        retrieval["content"],
        generation["content"],
    }
    assert str(excluded["chunk_id"]) not in str(runtime)
    assert transport.projection.grounding_context_sha256 == canonical_sha256(
        transport.grounding_context
    )


def test_canonical_grounding_is_in_final_provider_request_and_receipt_matches_it():
    transport, retrieval, _, excluded = _transport()
    request = build_grounded_provider_request(
        base_payload={
            "model": "test-double",
            "messages": [{"role": "user", "content": "生成第一章"}],
        },
        transport=transport,
    )

    payload = request.to_payload()
    assert payload["evidence_generation"] == transport.runtime_grounding.model_dump(
        mode="json"
    )
    assert canonical_grounding_block_count(payload) == 1
    assert payload["evidence_generation"]["grounding_request"] == (
        transport.projection.model_dump(mode="json")
    )
    assert request.request_grounding_sha256 == canonical_sha256(transport.projection)
    assert request.final_request_sha256 == canonical_sha256(payload)

    receipt = record_provider_consumption(
        request=request,
        agent_key="course_generation",
        invocation_id="invocation-01",
        invocation_mode="test_double",
        invocation_kind="initial",
        logical_attempt_index=1,
        accepted_output={"chapter": "第一章"},
        consumed_chunk_refs=(str(retrieval["chunk_id"]),),
        outcome="accepted",
        physical_dispatch_count=1,
        transport_retry_count=0,
    )

    assert receipt.request_grounding_sha256 == transport.request_grounding_sha256
    assert receipt.final_request_sha256 == request.final_request_sha256
    assert receipt.consumed_chunk_refs == (retrieval["chunk_id"],)
    assert receipt.receipt_sha256 == canonical_sha256(receipt.hash_material())
    assert "contributes_to_artifact" not in receipt.__dataclass_fields__
    with pytest.raises(Exception):
        receipt.outcome = "failed"

    with pytest.raises(GroundingTransportError, match="not present in request"):
        record_provider_consumption(
            request=request,
            agent_key="course_generation",
            invocation_id="invocation-02",
            invocation_mode="live",
            invocation_kind="initial",
            logical_attempt_index=1,
            accepted_output={"chapter": "错误"},
            consumed_chunk_refs=(str(excluded["chunk_id"]),),
            outcome="accepted",
            physical_dispatch_count=1,
            transport_retry_count=0,
        )


def test_grounded_request_builder_rejects_nested_existing_grounding_block():
    transport, _, _, _ = _transport()
    runtime = transport.runtime_grounding.model_dump(mode="json")

    with pytest.raises(
        GroundingTransportError,
        match="grounding_transport_base_request_contains_canonical_block",
    ):
        build_grounded_provider_request(
            base_payload={
                "model": "test-double",
                "messages": [
                    {
                        "role": "user",
                        "content": {"nested": {"evidence_generation": runtime}},
                    }
                ],
            },
            transport=transport,
        )


def test_rule_fallback_must_explicitly_read_grounding_or_all_points_remain_missing():
    transport, retrieval, _, _ = _transport()

    unread = execute_grounded_rule_fallback(
        transport=transport,
        agent_key="course_generation",
        invocation_id="rule-unread",
        invocation_kind="fallback",
        logical_attempt_index=2,
        rule=lambda reader: {"chapter": "规则结果"},
    )
    assert unread.receipt.physical_dispatch_count == 0
    assert unread.receipt.consumed_chunk_refs == ()
    assert unread.receipt.outcome == "missing"
    assert unread.missing_point_ids == transport.projection.required_point_ids

    def grounded_rule(reader):
        chunks = reader.read_required_point("point.retrieval")
        return {"chapter": chunks[0].content}

    read = execute_grounded_rule_fallback(
        transport=transport,
        agent_key="course_generation",
        invocation_id="rule-read",
        invocation_kind="fallback",
        logical_attempt_index=2,
        rule=grounded_rule,
    )
    assert read.receipt.consumed_chunk_refs == (retrieval["chunk_id"],)
    assert read.receipt.outcome == "accepted"
    assert read.missing_point_ids == ("point.generation", "point.missing")


def test_transport_rejects_content_that_does_not_match_canonical_content_hash():
    chunk = _canonical_chunk(heading="检索", content="权威内容")
    chunk["content"] = "被篡改的输入"

    with pytest.raises(GroundingTransportError, match="content hash"):
        build_grounding_transport(
            task_id=41,
            retrieval_identity_sha256=RETRIEVAL_SHA,
            generation_unit_id="phase4.content.chapter.01.v1",
            artifact_selector="handout.chapter:01",
            artifact_intent="formal handout chapter 01",
            required_point_ids=("point.retrieval",),
            required_point_text_by_id={"point.retrieval": "说明检索"},
            supporting_chunk_ids_by_required_point={
                "point.retrieval": (str(chunk["chunk_id"]),),
            },
            canonical_chunks=(chunk,),
        )


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("identity_version", "forged-identity-v9", "identity version"),
        ("parser_version", "forged-parser-v9", "parser version"),
    ],
)
def test_transport_rejects_self_consistent_but_non_authoritative_versions(
    field,
    value,
    reason,
):
    chunk = _canonical_chunk(heading="authority", content="canonical content")
    chunk[field] = value
    chunk["chunk_id"] = compute_chunk_id(
        source_path=str(chunk["source_path"]),
        heading_path=chunk["heading_path"],
        occurrence_index=int(chunk["occurrence_index"]),
        identity_version=str(chunk["identity_version"]),
    )
    chunk["chunk_version"] = compute_chunk_version(
        chunk_id=str(chunk["chunk_id"]),
        parser_version=str(chunk["parser_version"]),
        source_version=str(chunk["source_version"]),
        content_sha256=str(chunk["content_sha256"]),
    )

    with pytest.raises(GroundingTransportError, match=reason):
        build_grounding_transport(
            task_id=41,
            retrieval_identity_sha256=RETRIEVAL_SHA,
            generation_unit_id="phase4.content.chapter.01.v1",
            artifact_selector="handout.chapter:01",
            artifact_intent="formal handout chapter 01",
            required_point_ids=("point.retrieval",),
            required_point_text_by_id={"point.retrieval": "retrieval authority"},
            supporting_chunk_ids_by_required_point={
                "point.retrieval": (str(chunk["chunk_id"]),),
            },
            canonical_chunks=(chunk,),
        )


def test_empty_required_points_create_empty_not_eligible_grounding_without_fabrication():
    transport = build_grounding_transport(
        task_id=41,
        retrieval_identity_sha256=RETRIEVAL_SHA,
        generation_unit_id="phase4.content.chapter.01.v1",
        artifact_selector="handout.chapter:01",
        artifact_intent="formal handout chapter 01",
        required_point_ids=(),
        required_point_text_by_id={},
        supporting_chunk_ids_by_required_point={},
        canonical_chunks=(),
    )

    assert transport.projection.required_point_ids == ()
    assert transport.projection.required_points == ()
    assert transport.projection.missing_point_ids == ()
    assert transport.projection.canonical_chunk_refs == ()
    assert transport.runtime_grounding.required_points == ()
    assert "formal handout chapter 01" not in str(
        transport.projection.model_dump(mode="json")
    )
