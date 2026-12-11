import hashlib
import json
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from importlib import import_module

import pytest
from pydantic import ValidationError

from app.agents.mock_orchestrator import _attach_knowledge_references_to_chapter_refs
from app.schemas.knowledge_evidence import EvidenceCitation
from app.services.evidence_validator import EvidenceValidator
from app.services.knowledge_evidence_identity import compute_chunk_version
from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.markdown_knowledge_service import PARSER_VERSION


def _required_point_policy():
    try:
        return import_module("app.services.knowledge_term_policy")
    except ModuleNotFoundError:
        pytest.fail("required-point policy module is missing")


def test_required_point_policy_exposes_frozen_thresholds():
    policy = _required_point_policy()

    assert policy.GENERIC_DOMAIN_TOKENS == frozenset({"rag"})
    assert policy.MIN_REQUIRED_ANCHOR_COVERAGE == 1.0
    assert policy.MIN_TOKEN_LENGTH == 2
    assert policy.MIN_QUERY_COVERAGE == 0.15
    assert policy.MIN_CHUNK_SCORE == 1.0


def test_standalone_generic_point_requires_exact_token_match():
    policy = _required_point_policy()

    assert policy.point_supported_by_blob("RAG", "RAG retrieves evidence") is True
    assert policy.point_supported_by_blob("RAG", "TRAGEDY is unrelated") is False


def test_specific_anchors_exclude_generic_tokens_and_require_all_anchors():
    policy = _required_point_policy()

    assert policy.specific_anchors("RAG FastAPI 引用") == ("fastapi", "引用")
    assert (
        policy.point_supported_by_blob(
            "RAG FastAPI 引用",
            "FastAPI returns a response without citation evidence.",
        )
        is False
    )
    assert (
        policy.point_supported_by_blob(
            "RAG FastAPI 引用",
            "FastAPI 返回引用证据。",
        )
        is True
    )


def test_chunk_supports_target_points_uses_evidence_blob_only():
    policy = _required_point_policy()

    assert (
        policy.chunk_supports_target_points(
            ["量子纠错", "RAG"],
            "量子纠错通过冗余编码恢复错误。",
        )
        is True
    )
    assert policy.chunk_supports_target_points(["量子纠错"], "RAG 基础。") is False


def test_classify_required_points_builds_traceable_id_mapping_from_evidence_text():
    policy = _required_point_policy()
    chunks = [
        {
            "chunk_id": "knowledge://rag.md#rag",
            "heading": "量子纠错",
            "knowledge_tags": ["量子纠错"],
            "content": "RAG 将检索结果交给生成模型。",
            "excerpt": "RAG 将检索结果交给生成模型。",
        },
        {
            "chunk_id": "knowledge://quantum.md#actual",
            "heading": "RAG",
            "knowledge_tags": ["RAG"],
            "content": "量子纠错通过冗余编码恢复错误。",
            "excerpt": "量子纠错通过冗余编码恢复错误。",
        },
        {
            "heading": "量子纠错",
            "content": "量子纠错但没有可追溯 ID。",
        },
    ]

    classification = policy.classify_required_points(["RAG", "量子纠错"], chunks)

    assert classification.supported_required_points == ("RAG", "量子纠错")
    assert classification.missing_required_points == ()
    assert classification.supporting_chunk_ids_by_required_point == {
        "RAG": ("knowledge://rag.md#rag",),
        "量子纠错": ("knowledge://quantum.md#actual",),
    }


def _verified_markdown_chunk(tmp_path):
    source = "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n"
    source_path = tmp_path / "rag.md"
    source_path.write_text(source, encoding="utf-8")
    normalized = "\n".join(
        line.rstrip()
        for line in source.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    )
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "contract_version": "phase6.evidence.v1",
                "knowledge_base_id": "test-rag-kb",
                "manifest_version": "test-rag-kb-v1",
                "parser_version": PARSER_VERSION,
                "sources": [
                    {
                        "source_path": "rag.md",
                        "source_version": "rag-source-v1",
                        "source_sha256": hashlib.sha256(
                            normalized.encode("utf-8")
                        ).hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    knowledge_base = MarkdownKnowledgeBase(root_path=tmp_path)
    chunk = knowledge_base.search(query="retrieved evidence", top_k=1).retrieved_chunks[0]
    return knowledge_base, chunk


def _forge_bundle_excerpt(bundle, forged_excerpt):
    forged = bundle.model_dump(mode="json")
    snapshot = forged["used_chunks"][0]
    snapshot["excerpt"] = forged_excerpt
    snapshot_payload = dict(snapshot)
    snapshot_payload.pop("snapshot_sha256")
    snapshot["snapshot_sha256"] = _canonical_test_sha256(snapshot_payload)
    bundle_payload = dict(forged)
    bundle_payload.pop("bundle_sha256")
    forged["bundle_sha256"] = _canonical_test_sha256(bundle_payload)
    return forged


def _duplicate_bundle_snapshot(bundle):
    duplicated = bundle.model_dump(mode="json")
    duplicate = json.loads(json.dumps(duplicated["used_chunks"][0]))
    duplicated["used_chunks"].append(duplicate)
    bundle_payload = dict(duplicated)
    bundle_payload.pop("bundle_sha256")
    duplicated["bundle_sha256"] = _canonical_test_sha256(bundle_payload)
    return duplicated


def _append_forged_verified_sibling(bundle, *, same_chunk_id):
    forged = bundle.model_dump(mode="json")
    sibling = json.loads(json.dumps(forged["used_chunks"][0]))
    if not same_chunk_id:
        sibling["chunk_id"] = "knowledge://rag.md#forged-verified-sibling"
    sibling["content"] = "Forged sibling content that is internally consistent."
    sibling["excerpt"] = sibling["content"]
    sibling["content_sha256"] = compute_content_sha256(sibling["content"])
    sibling["chunk_version"] = compute_chunk_version(
        chunk_id=sibling["chunk_id"],
        parser_version=sibling["parser_version"],
        source_version=sibling["source_version"],
        content_sha256=sibling["content_sha256"],
    )
    sibling["verification_status"] = "verified"
    sibling["verification_reasons"] = []
    sibling_payload = dict(sibling)
    sibling_payload.pop("snapshot_sha256")
    sibling["snapshot_sha256"] = _canonical_test_sha256(sibling_payload)
    forged["used_chunks"].append(sibling)
    bundle_payload = dict(forged)
    bundle_payload.pop("bundle_sha256")
    forged["bundle_sha256"] = _canonical_test_sha256(bundle_payload)
    return forged


def _append_unverified_sibling(bundle):
    forged = _append_forged_verified_sibling(bundle, same_chunk_id=False)
    sibling = forged["used_chunks"][-1]
    sibling["verification_status"] = "unverified"
    sibling["verification_reasons"] = ["historical_untrusted"]
    sibling_payload = dict(sibling)
    sibling_payload.pop("snapshot_sha256")
    sibling["snapshot_sha256"] = _canonical_test_sha256(sibling_payload)
    bundle_payload = dict(forged)
    bundle_payload.pop("bundle_sha256")
    forged["bundle_sha256"] = _canonical_test_sha256(bundle_payload)
    return forged


def _forge_bundle_snapshot_field(bundle, field, value):
    forged = bundle.model_dump(mode="json")
    snapshot = forged["used_chunks"][0]
    snapshot[field] = value
    snapshot_payload = dict(snapshot)
    snapshot_payload.pop("snapshot_sha256")
    snapshot["snapshot_sha256"] = _canonical_test_sha256(snapshot_payload)
    bundle_payload = dict(forged)
    bundle_payload.pop("bundle_sha256")
    forged["bundle_sha256"] = _canonical_test_sha256(bundle_payload)
    return forged


def _canonical_test_sha256(value):
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class _FixedKnowledgeBase:
    def __init__(self, chunk):
        self.chunk = chunk

    def resolve_locator(self, locator):
        return self.chunk

    def resolve_selector(self, selector):
        return self.chunk


def _chunk(*, chunk_id: str, heading: str, content: str) -> dict:
    return {
        "chunk_id": chunk_id,
        "chunk_version": "a" * 64,
        "source_path": "rag.md",
        "source_version": "rag-v1",
        "document_title": "RAG",
        "heading": heading,
        "heading_path": ["RAG", heading],
        "occurrence_index": 1,
        "parser_version": "markdown-heading-v2",
        "content_sha256": "b" * 64,
        "knowledge_tags": ["RAG", heading],
        "excerpt": content,
        "content": content,
        "score": 4.0,
        "verification_status": "verified",
        "verification_reasons": [],
    }


def test_verified_markdown_chunk_remains_verified(tmp_path):
    knowledge_base, chunk = _verified_markdown_chunk(tmp_path)

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(chunk)

    assert snapshot.verification_status == "verified"
    assert snapshot.verification_reasons == ()


def test_snapshot_rejects_forged_chunk_id(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    forged = canonical.to_dict()
    forged["chunk_id"] = "knowledge://rag.md#forged"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(forged)

    assert snapshot.verification_status == "unverified"
    assert "chunk_id_mismatch" in snapshot.verification_reasons


def test_snapshot_recomputes_identity_of_injected_authority(tmp_path):
    _, canonical = _verified_markdown_chunk(tmp_path)
    forged_chunk_id = "knowledge://rag.md#authority-forged"
    forged = replace(
        canonical,
        chunk_id=forged_chunk_id,
        chunk_version=compute_chunk_version(
            chunk_id=forged_chunk_id,
            parser_version=canonical.parser_version,
            source_version=canonical.source_version,
            content_sha256=canonical.content_sha256,
        ),
    )

    snapshot = EvidenceValidator(
        knowledge_base=_FixedKnowledgeBase(forged)
    ).snapshot_chunk(forged)

    assert snapshot.verification_status == "unverified"
    assert "canonical_chunk_identity_invalid" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


def test_historical_citation_recomputes_identity_of_injected_authority(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    ).model_dump(mode="json")
    forged_chunk_id = "knowledge://rag.md#authority-forged"
    forged_version = compute_chunk_version(
        chunk_id=forged_chunk_id,
        parser_version=canonical.parser_version,
        source_version=canonical.source_version,
        content_sha256=canonical.content_sha256,
    )
    snapshot = bundle["used_chunks"][0]
    snapshot["chunk_id"] = forged_chunk_id
    snapshot["chunk_version"] = forged_version
    snapshot_payload = dict(snapshot)
    snapshot_payload.pop("snapshot_sha256")
    snapshot["snapshot_sha256"] = _canonical_test_sha256(snapshot_payload)
    bundle_payload = dict(bundle)
    bundle_payload.pop("bundle_sha256")
    bundle["bundle_sha256"] = _canonical_test_sha256(bundle_payload)
    forged_authority = replace(
        canonical,
        chunk_id=forged_chunk_id,
        chunk_version=forged_version,
    )

    citation = EvidenceValidator(
        knowledge_base=_FixedKnowledgeBase(forged_authority)
    ).verify_citation(
        {
            "chunk_id": forged_chunk_id,
            "chunk_version": forged_version,
            "title": canonical.heading,
            "source_path": canonical.source_path,
        },
        evidence_bundle=bundle,
    )

    assert citation.verification_status == "unverified"
    assert "canonical_chunk_identity_invalid" in citation.verification_reasons


def test_snapshot_rejects_forged_content_hash(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    forged = canonical.to_dict()
    forged["content_sha256"] = "f" * 64

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(forged)

    assert snapshot.verification_status == "unverified"
    assert "content_hash_mismatch" in snapshot.verification_reasons


def test_snapshot_rejects_forged_chunk_version(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    forged = canonical.to_dict()
    forged["chunk_version"] = "f" * 64

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(forged)

    assert snapshot.verification_status == "unverified"
    assert "chunk_version_mismatch" in snapshot.verification_reasons


def test_snapshot_rejects_jointly_forged_content_hash_and_version(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    forged = canonical.to_dict()
    forged["content"] = "A forged passage with self-consistent metadata."
    forged["excerpt"] = forged["content"]
    forged["content_sha256"] = compute_content_sha256(forged["content"])
    forged["chunk_version"] = compute_chunk_version(
        chunk_id=forged["chunk_id"],
        parser_version=forged["parser_version"],
        source_version=forged["source_version"],
        content_sha256=forged["content_sha256"],
    )

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(forged)

    assert snapshot.verification_status == "unverified"
    assert "content_hash_mismatch" in snapshot.verification_reasons


def test_snapshot_rejects_explicit_empty_content_with_canonical_claims(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["content"] = ""
    supplied["excerpt"] = canonical.excerpt
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert snapshot.content != canonical.content
    assert snapshot.content_sha256 == compute_content_sha256("")
    assert "content_missing_or_empty" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


def test_snapshot_preserves_nonempty_whitespace_content_while_rejecting_claim(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["content"] = "   \n  "
    supplied["content_sha256"] = compute_content_sha256(supplied["content"])
    supplied["chunk_version"] = compute_chunk_version(
        chunk_id=supplied["chunk_id"],
        parser_version=supplied["parser_version"],
        source_version=supplied["source_version"],
        content_sha256=supplied["content_sha256"],
    )
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.content == "   \n  "
    assert snapshot.content_sha256 == compute_content_sha256("   \n  ")
    assert snapshot.chunk_version == supplied["chunk_version"]
    assert snapshot.verification_status == "unverified"
    assert "content_missing_or_empty" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


def test_snapshot_rejects_missing_content_with_canonical_claims(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied.pop("content")
    supplied["excerpt"] = canonical.excerpt
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert snapshot.content != canonical.content
    assert snapshot.content_sha256 == compute_content_sha256("")
    assert "content_missing_or_empty" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


def test_snapshot_handles_nonnumeric_occurrence_index_as_unresolved(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["occurrence_index"] = "not-a-number"
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert snapshot.occurrence_index == 1
    assert "occurrence_index_invalid" in snapshot.verification_reasons
    assert "canonical_chunk_unresolved" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


@pytest.mark.parametrize("occurrence_index", [0, -1])
def test_snapshot_handles_nonpositive_occurrence_index_as_unresolved(
    tmp_path,
    occurrence_index,
):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["occurrence_index"] = occurrence_index
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert snapshot.occurrence_index == 1
    assert "occurrence_index_invalid" in snapshot.verification_reasons
    assert "canonical_chunk_unresolved" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


@pytest.mark.parametrize("occurrence_index", [1.5, True])
def test_snapshot_rejects_nonintegral_or_boolean_occurrence_index(
    tmp_path,
    occurrence_index,
):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["occurrence_index"] = occurrence_index
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert snapshot.occurrence_index == 1
    assert "occurrence_index_invalid" in snapshot.verification_reasons
    assert "canonical_chunk_unresolved" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


@pytest.mark.parametrize(
    "occurrence_index",
    [Decimal("1.5"), Fraction(3, 2), Decimal("Infinity")],
)
def test_snapshot_rejects_nonintegral_generic_numeric_occurrence_index(
    tmp_path,
    occurrence_index,
):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["occurrence_index"] = occurrence_index
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert snapshot.occurrence_index == 1
    assert "occurrence_index_invalid" in snapshot.verification_reasons
    assert "canonical_chunk_unresolved" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


def test_upstream_verified_claim_cannot_override_canonical_validation(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    forged = canonical.to_dict()
    forged["source_version"] = "forged-source-v9"
    forged["chunk_version"] = compute_chunk_version(
        chunk_id=forged["chunk_id"],
        parser_version=forged["parser_version"],
        source_version=forged["source_version"],
        content_sha256=forged["content_sha256"],
    )
    forged["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(forged)

    assert snapshot.verification_status == "unverified"
    assert "source_version_mismatch" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


def test_upstream_verified_claim_adds_no_reason_when_canonical_validation_passes(
    tmp_path,
):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["verification_reasons"] = ["verification_claim_invalid"]

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "verified"
    assert "verification_claim_invalid" not in snapshot.verification_reasons


def test_verified_snapshot_discards_contradictory_upstream_reasons(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["verification_reasons"] = ["contradictory_upstream_failure"]

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "verified"
    assert snapshot.verification_reasons == tuple(canonical.verification_reasons)


def test_snapshot_rejects_authority_verified_with_failure_reasons(tmp_path):
    _, canonical = _verified_markdown_chunk(tmp_path)
    contradictory_authority = replace(
        canonical,
        verification_reasons=["authority_failure"],
    )

    snapshot = EvidenceValidator(
        knowledge_base=_FixedKnowledgeBase(contradictory_authority)
    ).snapshot_chunk(contradictory_authority)

    assert snapshot.verification_status == "unverified"
    assert "canonical_verification_reasons_present" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


@pytest.mark.parametrize("heading_path", [123, object()])
def test_snapshot_handles_malformed_heading_path_without_crashing(tmp_path, heading_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["heading_path"] = heading_path
    supplied["verification_status"] = "verified"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    assert "canonical_chunk_unresolved" in snapshot.verification_reasons
    assert "verification_claim_invalid" in snapshot.verification_reasons


@pytest.mark.parametrize(
    ("raw_reasons", "expected_reason"),
    [("legacy_reason", "legacy_reason"), (123, None)],
)
def test_snapshot_safely_normalizes_malformed_verification_reasons(
    raw_reasons,
    expected_reason,
):
    supplied = {
        "chunk_id": "knowledge://legacy.md#old-id",
        "source_path": "legacy.md",
        "document_title": "Legacy",
        "heading": "Legacy",
        "heading_path": ["Legacy"],
        "occurrence_index": 1,
        "content": "Legacy evidence.",
        "excerpt": "Legacy evidence.",
        "verification_reasons": raw_reasons,
    }

    snapshot = EvidenceValidator().snapshot_chunk(supplied)

    assert snapshot.verification_status == "unverified"
    if expected_reason is None:
        assert "123" not in snapshot.verification_reasons
    else:
        assert expected_reason in snapshot.verification_reasons


def test_verified_snapshot_uses_recomputed_content_and_version(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied["content"] = f"{canonical.content}  \r\n"

    snapshot = EvidenceValidator(knowledge_base=knowledge_base).snapshot_chunk(supplied)

    assert snapshot.verification_status == "verified"
    assert snapshot.content == canonical.content
    assert snapshot.content_sha256 == compute_content_sha256(canonical.content)
    assert snapshot.chunk_version == canonical.chunk_version


def test_verified_citation_uses_canonical_markdown_content_and_provenance(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    supplied = canonical.to_dict()
    supplied.update(
        {
            "source_path": "./rag.md",
            "document_title": "Forged title",
            "heading": "Forged heading",
            "excerpt": "Forged excerpt",
        }
    )
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": "test-rag-kb",
            "knowledge_base_version": "test-rag-kb-v1",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[supplied],
    )

    snapshot = bundle.used_chunks[0]
    citation = validator.verify_citation(
        {
            "chunk_id": snapshot.chunk_id,
            "chunk_version": snapshot.chunk_version,
            "title": "Forged citation title",
            "source_path": "./rag.md",
        },
        evidence_bundle=bundle,
    )

    assert snapshot.document_title == canonical.document_title
    assert snapshot.heading == canonical.heading
    assert snapshot.excerpt == canonical.excerpt
    assert snapshot.source_path == canonical.source_path
    assert citation.verification_status == "verified"
    assert citation.title == canonical.heading
    assert citation.source_path == canonical.source_path


def test_unverified_input_is_not_returned_as_verified_citation(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": "test-rag-kb",
            "knowledge_base_version": "test-rag-kb-v1",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    snapshot = bundle.used_chunks[0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot.chunk_id,
            "chunk_version": snapshot.chunk_version,
            "title": snapshot.heading,
            "source_path": snapshot.source_path,
            "verification_status": "unverified",
        },
        evidence_bundle=bundle,
    )

    assert citation.verification_status == "unverified"
    assert "evidence_unverified" in citation.verification_reasons


def test_citation_rejects_present_invalid_verification_status(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    snapshot = bundle.used_chunks[0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot.chunk_id,
            "chunk_version": snapshot.chunk_version,
            "title": snapshot.heading,
            "source_path": snapshot.source_path,
            "verification_status": "unknown",
        },
        evidence_bundle=bundle,
    )

    assert citation.verification_status == "unverified"
    assert "verification_status_invalid" in citation.verification_reasons


def test_historical_citation_rejects_self_consistent_forged_excerpt(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": "test-rag-kb",
            "knowledge_base_version": "test-rag-kb-v1",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    forged_bundle = _forge_bundle_excerpt(bundle, "Forged historical excerpt.")
    snapshot = forged_bundle["used_chunks"][0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot["chunk_id"],
            "chunk_version": snapshot["chunk_version"],
            "title": snapshot["heading"],
            "source_path": snapshot["source_path"],
        },
        evidence_bundle=forged_bundle,
    )

    assert citation.verification_status == "unverified"
    assert "canonical_excerpt_mismatch" in citation.verification_reasons


def test_citation_rejects_bundle_knowledge_base_provenance_mismatch(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": "forged-kb",
            "knowledge_base_version": "forged-kb-v9",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    snapshot = bundle.used_chunks[0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot.chunk_id,
            "chunk_version": snapshot.chunk_version,
            "title": snapshot.heading,
            "source_path": snapshot.source_path,
        },
        evidence_bundle=bundle,
    )

    assert citation.verification_status == "unverified"
    assert "knowledge_base_id_mismatch" in citation.verification_reasons
    assert "knowledge_base_version_mismatch" in citation.verification_reasons


def test_citation_rejects_verified_manifest_with_reasons(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "manifest_reasons": ["forged_manifest_reason"],
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    snapshot = bundle.used_chunks[0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot.chunk_id,
            "chunk_version": snapshot.chunk_version,
            "title": snapshot.heading,
            "source_path": snapshot.source_path,
        },
        evidence_bundle=bundle,
    )

    assert citation.verification_status == "unverified"
    assert "manifest_reasons_present" in citation.verification_reasons


def test_citation_rejects_duplicate_chunk_identity_and_version(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    duplicated_bundle = _duplicate_bundle_snapshot(bundle)
    snapshot = duplicated_bundle["used_chunks"][0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot["chunk_id"],
            "chunk_version": snapshot["chunk_version"],
            "title": snapshot["heading"],
            "source_path": snapshot["source_path"],
        },
        evidence_bundle=duplicated_bundle,
    )

    assert citation.verification_status == "unverified"
    assert "ambiguous_chunk_identity" in citation.verification_reasons


@pytest.mark.parametrize("same_chunk_id", [True, False], ids=["same-id", "different-id"])
def test_citation_rejects_any_invalid_verified_sibling(tmp_path, same_chunk_id):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    forged_bundle = _append_forged_verified_sibling(
        bundle,
        same_chunk_id=same_chunk_id,
    )
    canonical_snapshot = forged_bundle["used_chunks"][0]

    citation = validator.verify_citation(
        {
            "chunk_id": canonical_snapshot["chunk_id"],
            "chunk_version": canonical_snapshot["chunk_version"],
            "title": canonical_snapshot["heading"],
            "source_path": canonical_snapshot["source_path"],
        },
        evidence_bundle=forged_bundle,
    )

    assert citation.verification_status == "unverified"
    if same_chunk_id:
        assert "ambiguous_chunk_identity" in citation.verification_reasons
    assert "bundle_contains_invalid_verified_snapshot" in citation.verification_reasons


def test_unverified_sibling_does_not_gain_trust_or_poison_canonical_citation(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    historical_bundle = _append_unverified_sibling(bundle)
    canonical_snapshot = historical_bundle["used_chunks"][0]

    citation = validator.verify_citation(
        {
            "chunk_id": canonical_snapshot["chunk_id"],
            "chunk_version": canonical_snapshot["chunk_version"],
            "title": canonical_snapshot["heading"],
            "source_path": canonical_snapshot["source_path"],
        },
        evidence_bundle=historical_bundle,
    )

    assert citation.verification_status == "verified"
    assert "bundle_contains_invalid_verified_snapshot" not in citation.verification_reasons


def test_citation_verified_claim_obeys_authoritative_iff(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    snapshot = bundle.used_chunks[0]
    base = {
        "chunk_id": snapshot.chunk_id,
        "chunk_version": snapshot.chunk_version,
        "title": snapshot.heading,
        "source_path": snapshot.source_path,
    }

    valid_claim = validator.verify_citation(
        {**base, "verification_status": "verified"}, evidence_bundle=bundle
    )
    failed_claim = validator.verify_citation(
        {**base, "chunk_version": "c" * 64, "verification_status": "verified"},
        evidence_bundle=bundle,
    )
    absent_claim = validator.verify_citation(base, evidence_bundle=bundle)
    unverified_claim = validator.verify_citation(
        {**base, "verification_status": "unverified"}, evidence_bundle=bundle
    )

    assert valid_claim.verification_status == "verified"
    assert "verification_claim_invalid" not in valid_claim.verification_reasons
    assert failed_claim.verification_status == "unverified"
    assert "verification_claim_invalid" in failed_claim.verification_reasons
    assert "verification_claim_invalid" not in absent_claim.verification_reasons
    assert "verification_claim_invalid" not in unverified_claim.verification_reasons


def test_citation_rejects_raw_boolean_occurrence_before_model_coercion(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    ).model_dump(mode="json")
    snapshot = bundle["used_chunks"][0]
    snapshot["occurrence_index"] = True

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot["chunk_id"],
            "chunk_version": snapshot["chunk_version"],
            "title": snapshot["heading"],
            "source_path": snapshot["source_path"],
        },
        evidence_bundle=bundle,
    )

    assert citation.verification_status == "unverified"
    assert "occurrence_index_invalid" in citation.verification_reasons


@pytest.mark.parametrize(
    ("field", "value", "expected_reason"),
    [
        ("source_path", "./rag.md", "canonical_source_path_mismatch"),
        ("document_title", "Forged document", "canonical_document_title_mismatch"),
        ("heading", "Forged heading", "canonical_heading_mismatch"),
        (
            "heading_path",
            [" RAG ", "Grounding"],
            "canonical_heading_path_mismatch",
        ),
    ],
)
def test_historical_citation_rejects_forged_canonical_display_metadata(
    tmp_path,
    field,
    value,
    expected_reason,
):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    forged_bundle = _forge_bundle_snapshot_field(bundle, field, value)
    snapshot = forged_bundle["used_chunks"][0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot["chunk_id"],
            "chunk_version": snapshot["chunk_version"],
            "title": canonical.heading,
            "source_path": canonical.source_path,
        },
        evidence_bundle=forged_bundle,
    )

    assert citation.verification_status == "unverified"
    assert expected_reason in citation.verification_reasons


def test_historical_citation_rejects_verified_snapshot_with_failure_reasons(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    )
    forged_bundle = _forge_bundle_snapshot_field(
        bundle,
        "verification_reasons",
        ["historical_failure"],
    )
    snapshot = forged_bundle["used_chunks"][0]

    citation = validator.verify_citation(
        {
            "chunk_id": snapshot["chunk_id"],
            "chunk_version": snapshot["chunk_version"],
            "title": snapshot["heading"],
            "source_path": snapshot["source_path"],
        },
        evidence_bundle=forged_bundle,
    )

    assert citation.verification_status == "unverified"
    assert "snapshot_verification_reasons_present" in citation.verification_reasons


def test_evidence_citation_rejects_unknown_verification_status():
    with pytest.raises(ValidationError):
        EvidenceCitation(
            chunk_id="knowledge://rag.md#logical",
            chunk_version="a" * 64,
            title="Grounding",
            source_path="rag.md",
            verification_status="unknown",
        )


def test_evidence_validator_selects_only_relevant_chunks_without_arbitrary_fallback():
    validator = EvidenceValidator()
    generic_chunk = _chunk(
        chunk_id="knowledge://rag.md#generic",
        heading="RAG 基础",
        content="RAG 将检索结果交给生成模型。",
    )

    selected = validator.select_used_chunks(
        reference={
            "chapter_title": "量子纠错编码",
            "chapter_goal": "理解量子纠错码",
            "key_points": ["表面码", "逻辑量子比特"],
        },
        retrieved_chunks=[generic_chunk],
    )

    assert selected == []


def test_evidence_validator_rejects_generic_chunk_with_matching_metadata():
    validator = EvidenceValidator()
    generic_chunk = _chunk(
        chunk_id="knowledge://rag.md#metadata-collision",
        heading="量子纠错与表面码",
        content="RAG 将检索结果交给生成模型。",
    )

    selected = validator.select_used_chunks(
        reference={
            "chapter_title": "量子纠错与表面码",
            "chapter_goal": "理解量子纠错",
            "key_points": ["量子纠错"],
        },
        retrieved_chunks=[generic_chunk],
    )

    assert selected == []


def test_evidence_validator_generic_point_cannot_qualify_when_specific_point_exists():
    validator = EvidenceValidator()
    generic_chunk = _chunk(
        chunk_id="knowledge://rag.md#generic",
        heading="RAG 基础",
        content="RAG 将检索结果交给生成模型。",
    )

    selected = validator.select_used_chunks(
        reference={"key_points": ["RAG", "量子纠错"]},
        retrieved_chunks=[generic_chunk],
    )

    assert selected == []


def test_evidence_validator_selects_real_point_evidence_over_metadata_collision():
    validator = EvidenceValidator()
    metadata_collision = _chunk(
        chunk_id="knowledge://rag.md#metadata-collision",
        heading="量子纠错原理与实现",
        content="RAG 将检索结果交给生成模型。",
    )
    actual_evidence = _chunk(
        chunk_id="knowledge://quantum.md#actual",
        heading="错误恢复",
        content="量子纠错通过冗余编码检测并恢复量子错误。",
    )

    selected = validator.select_used_chunks(
        reference={
            "chapter_title": "量子纠错原理与实现",
            "chapter_goal": "理解量子纠错",
            "key_points": ["量子纠错"],
        },
        retrieved_chunks=[metadata_collision, actual_evidence],
        limit=1,
    )

    assert [chunk["chunk_id"] for chunk in selected] == [
        actual_evidence["chunk_id"]
    ]


def test_evidence_validator_duplicate_id_candidate_must_support_point_itself():
    validator = EvidenceValidator()
    shared_chunk_id = "knowledge://quantum.md#duplicate"
    actual_evidence = _chunk(
        chunk_id=shared_chunk_id,
        heading="错误恢复",
        content="量子纠错通过冗余编码检测并恢复量子错误。",
    )
    metadata_collision = _chunk(
        chunk_id=shared_chunk_id,
        heading="量子纠错原理与实现",
        content="RAG 将检索结果交给生成模型。",
    )

    selected = validator.select_used_chunks(
        reference={
            "chapter_title": "量子纠错原理与实现",
            "chapter_goal": "理解量子纠错",
            "key_points": ["量子纠错"],
        },
        retrieved_chunks=[actual_evidence, metadata_collision],
        limit=1,
    )

    assert selected == [actual_evidence]


def test_evidence_validator_selected_chunks_are_traceable_to_current_point_mapping():
    try:
        from app.services.knowledge_term_policy import classify_required_points
    except ModuleNotFoundError:
        pytest.fail("required-point policy module is missing")

    validator = EvidenceValidator()
    actual_evidence = _chunk(
        chunk_id="knowledge://quantum.md#actual",
        heading="错误恢复",
        content="量子纠错通过冗余编码检测并恢复量子错误。",
    )
    points = ["量子纠错"]

    selected = validator.select_used_chunks(
        reference={"key_points": points},
        retrieved_chunks=[actual_evidence],
    )
    classification = classify_required_points(points, selected)
    mapped_ids = {
        chunk_id
        for chunk_ids in classification.supporting_chunk_ids_by_required_point.values()
        for chunk_id in chunk_ids
    }

    assert selected
    assert {chunk["chunk_id"] for chunk in selected} <= mapped_ids


def test_evidence_validator_rejects_supporting_chunk_without_traceable_id():
    validator = EvidenceValidator()
    untraceable = _chunk(
        chunk_id="knowledge://quantum.md#temporary",
        heading="错误恢复",
        content="量子纠错通过冗余编码检测并恢复量子错误。",
    )
    untraceable.pop("chunk_id")

    selected = validator.select_used_chunks(
        reference={"key_points": ["量子纠错"]},
        retrieved_chunks=[untraceable],
    )

    assert selected == []


def test_evidence_validator_used_chunks_are_copies_from_retrieved_chunks():
    validator = EvidenceValidator()
    retrieved = [
        _chunk(
            chunk_id="knowledge://quantum.md#actual",
            heading="错误恢复",
            content="量子纠错通过冗余编码检测并恢复量子错误。",
        )
    ]

    selected = validator.select_used_chunks(
        reference={"key_points": ["量子纠错"]},
        retrieved_chunks=retrieved,
    )

    assert selected
    used_ids = {chunk["chunk_id"] for chunk in selected}
    retrieved_ids = {chunk["chunk_id"] for chunk in retrieved}
    assert used_ids <= retrieved_ids
    assert selected[0] is not retrieved[0]


def test_evidence_regression_chapter_attachment_never_restores_chunks_slice_fallback():
    generic_chunk = _chunk(
        chunk_id="knowledge://rag.md#generic",
        heading="RAG 基础",
        content="RAG 将检索结果交给生成模型。",
    )

    attached = _attach_knowledge_references_to_chapter_refs(
        [
            {
                "chapter_title": "量子纠错编码",
                "chapter_goal": "理解量子纠错码",
                "key_points": ["表面码", "逻辑量子比特"],
            }
        ],
        retrieval={
            "retrieved_chunks": [generic_chunk],
            "knowledge_insufficient": False,
        },
    )

    assert attached[0]["used_chunk_ids"] == []
    assert attached[0]["knowledge_references"] == []
    assert attached[0]["knowledge_insufficient"] is True


def test_evidence_validator_recomputes_chunk_version_in_snapshot(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    chunk = canonical.to_dict()

    snapshot = validator.snapshot_chunk(chunk)

    assert snapshot.chunk_id == chunk["chunk_id"]
    assert snapshot.chunk_version == chunk["chunk_version"]
    assert snapshot.content == chunk["content"]
    assert snapshot.snapshot_sha256

    with pytest.raises(ValidationError):
        snapshot.content = "tampered"


def test_evidence_validator_only_verifies_citation_against_matching_snapshot(tmp_path):
    knowledge_base, canonical = _verified_markdown_chunk(tmp_path)
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    chunk = canonical.to_dict()
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "manifest_reasons": [],
            "query": "grounding",
            "query_tags": ["RAG"],
            "knowledge_insufficient": False,
            "insufficiency_reasons": [],
        },
        used_chunks=[chunk],
    )

    verified = validator.verify_citation(
        {
            "chunk_id": chunk["chunk_id"],
            "chunk_version": chunk["chunk_version"],
            "title": chunk["heading"],
            "source_path": chunk["source_path"],
        },
        evidence_bundle=bundle,
    )
    mismatched = validator.verify_citation(
        {
            "chunk_id": chunk["chunk_id"],
            "chunk_version": "c" * 64,
            "title": chunk["heading"],
            "source_path": chunk["source_path"],
        },
        evidence_bundle=bundle,
    )

    assert verified.verification_status == "verified"
    assert mismatched.verification_status == "unverified"
    assert "chunk_version_mismatch" in mismatched.verification_reasons

    tampered_bundle = bundle.model_dump(mode="json")
    tampered_bundle["used_chunks"][0]["content"] = "Tampered after capture."
    tampered = validator.verify_citation(
        {
            "chunk_id": chunk["chunk_id"],
            "chunk_version": chunk["chunk_version"],
            "title": chunk["heading"],
            "source_path": chunk["source_path"],
        },
        evidence_bundle=tampered_bundle,
    )

    assert tampered.verification_status == "unverified"
    assert {
        "content_hash_mismatch",
        "snapshot_integrity_mismatch",
        "bundle_integrity_mismatch",
    } <= set(tampered.verification_reasons)


def test_development_legacy_evidence_is_snapshotted_unverified_without_crashing():
    validator = EvidenceValidator()
    legacy_chunk = {
        "chunk_id": "knowledge://legacy.md#old-id",
        "source_path": "legacy.md",
        "document_title": "Legacy RAG",
        "heading": "Old grounding",
        "excerpt": "Legacy evidence without version metadata.",
    }

    bundle = validator.build_bundle(
        retrieval={
            "query": "legacy grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[legacy_chunk],
    )
    snapshot = bundle.used_chunks[0]
    citation = validator.verify_citation(
        {
            "chunk_id": legacy_chunk["chunk_id"],
            "title": legacy_chunk["heading"],
            "source_path": legacy_chunk["source_path"],
        },
        evidence_bundle=bundle,
    )

    assert snapshot.verification_status == "unverified"
    assert "evidence_metadata_incomplete" in snapshot.verification_reasons
    assert len(snapshot.chunk_version) == 64
    assert len(snapshot.content_sha256) == 64
    assert citation.verification_status == "unverified"
    assert "chunk_version_missing_or_invalid" in citation.verification_reasons
