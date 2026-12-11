"""Integrity contract for the public, synthetic competition development cases.

These fixtures are deliberately not an answer key, benchmark result, Provider
trace, or formal-evaluation artifact.  Keeping the contract in a lightweight
test makes their public-material boundary and three-persona coverage auditable.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RESOURCE_ROOT = REPOSITORY_ROOT / "docs" / "competition" / "resources" / "rag-main-sample-v1"
CASE_PATH = RESOURCE_ROOT / "synthetic_profiles" / "development_cases" / "competition-rag-dev-v1.json"
SOURCE_MANIFEST_PATH = RESOURCE_ROOT / "SOURCE_MANIFEST.json"
PROFILE_PATH = RESOURCE_ROOT / "synthetic_profiles" / "profiles.json"
SUBMISSION_ROOT = REPOSITORY_ROOT / "docs" / "competition" / "submission-v1"
SUBMISSION_MANIFEST_PATH = SUBMISSION_ROOT / "submission-manifest.json"

EXPECTED_PROFILE_IDS = {
    "beginner_student": "competition-rag-beginner-v1",
    "backend_developer": "competition-rag-backend-v1",
    "knowledge_operator": "competition-rag-operator-v1",
}
ALLOWED_RETRIEVAL_BEHAVIORS = {
    "grounded_resources",
    "knowledge_insufficient",
    "review_reject",
}
FORBIDDEN_FIELD_FRAGMENTS = (
    "answer",
    "response",
    "provider_output",
    "private_key",
    "api_key",
    "secret",
    "password",
    "formal_metric",
)


def _load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _all_mapping_keys(value: object) -> list[str]:
    if isinstance(value, dict):
        keys = list(value)
        for nested in value.values():
            keys.extend(_all_mapping_keys(nested))
        return keys
    if isinstance(value, list):
        keys: list[str] = []
        for nested in value:
            keys.extend(_all_mapping_keys(nested))
        return keys
    return []


def test_public_development_cases_cover_three_synthetic_personas_without_answer_keys() -> None:
    payload = _load_json(CASE_PATH)
    profiles = _load_json(PROFILE_PATH)

    assert payload["contract_version"] == "eduagent.competition.public-development-cases.v1"
    assert payload["data_classification"] == "synthetic_only"
    assert payload["visibility"] == "public_development_only"
    assert payload["not_benchmark"] is True
    assert payload["not_formal"] is True
    assert payload["metric_status"] == "not_measured"

    cases = payload["cases"]
    allowed_source_documents = set(payload["source_documents"])
    assert len(cases) == 60
    assert len({case["case_id"] for case in cases}) == 60
    assert Counter(case["persona"] for case in cases) == {
        "beginner_student": 20,
        "backend_developer": 20,
        "knowledge_operator": 20,
    }
    assert {profile["profile_id"] for profile in profiles["profiles"]} == set(EXPECTED_PROFILE_IDS.values())

    for case in cases:
        assert case["profile_id"] == EXPECTED_PROFILE_IDS[case["persona"]]
        assert case["synthetic_fixture"] is True
        assert case["public_development_only"] is True
        assert case["not_benchmark"] is True
        assert case["not_formal"] is True
        assert case["metric_status"] == "not_measured"
        assert case["input"]
        assert case["expected_retrieval"]["behavior"] in ALLOWED_RETRIEVAL_BEHAVIORS
        assert case["expected_retrieval"]["canonical_evidence_policy"] == "required_when_grounded"
        assert set(case["expected_retrieval"]["expected_source_documents"]).issubset(allowed_source_documents)
        assert case["expected_resources"]["four_resource_types"] == [
            "讲义",
            "实操指南",
            "分阶测试",
            "学习路径",
        ]
        assert case["review_constraints"]["no_fallback_or_seed"] is True
        assert case["review_constraints"]["no_formal_claim"] is True
        assert case["review_constraints"]["no_invented_citation"] is True

        if case["expected_retrieval"]["behavior"] == "grounded_resources":
            assert case["expected_retrieval"]["expected_source_documents"]
            assert case["expected_resources"]["behavior"] == "generate_grounded_resources"
        elif case["expected_retrieval"]["behavior"] == "knowledge_insufficient":
            assert case["expected_retrieval"]["knowledge_insufficient"] is True
            assert case["expected_resources"]["behavior"] == "withhold_unsupported_resources"
        else:
            assert case["expected_retrieval"]["review_rejection_expected"] is True
            assert case["expected_resources"]["behavior"] == "withhold_unsupported_resources"

    all_keys = {key.lower() for key in _all_mapping_keys(payload)}
    for forbidden_fragment in FORBIDDEN_FIELD_FRAGMENTS:
        assert not any(forbidden_fragment in key for key in all_keys)


def test_public_development_case_file_is_hashed_by_the_source_manifest() -> None:
    manifest = _load_json(SOURCE_MANIFEST_PATH)
    relative_path = "synthetic_profiles/development_cases/competition-rag-dev-v1.json"
    matching_entries = [
        entry
        for entry in manifest["synthetic_data"]
        if entry.get("path") == relative_path
    ]
    assert len(matching_entries) == 1

    actual_hash = hashlib.sha256(CASE_PATH.read_bytes()).hexdigest()
    assert matching_entries[0]["local_sha256"] == actual_hash
    assert matching_entries[0]["contains_real_personal_data"] is False
    assert matching_entries[0]["not_benchmark"] is True
    assert matching_entries[0]["not_formal"] is True


def test_submission_index_uses_the_single_canonical_public_case_file() -> None:
    manifest = _load_json(SUBMISSION_MANIFEST_PATH)
    expected_relative_path = (
        "../resources/rag-main-sample-v1/synthetic_profiles/development_cases/"
        "competition-rag-dev-v1.json"
    )
    expected_hash = hashlib.sha256(CASE_PATH.read_bytes()).hexdigest()

    case_index = manifest["public_development_cases"]
    assert case_index == {
        "status": "present_public_development_only",
        "canonical_path": expected_relative_path,
        "sha256": expected_hash,
        "case_count": 60,
        "cases_per_persona": 20,
        "data_classification": "synthetic_only",
        "benchmark_status": "not_benchmark",
        "formal_status": "not_formal",
        "metric_status": "not_measured",
        "duplicate_submission_copy": "forbidden",
    }
    assert expected_relative_path in manifest["present_entries"]
    assert "test-data/cases/competition-rag-dev-v1.json" not in manifest[
        "planned_entries_not_yet_created"
    ]

    cases_readme = (SUBMISSION_ROOT / "test-data" / "cases" / "README.md").read_text(
        encoding="utf-8"
    )
    assert "待创建" not in cases_readme
    assert "not a benchmark" not in cases_readme.lower()
    assert "不是 benchmark、holdout 或 formal 证据" in (
        SUBMISSION_ROOT / "test-data" / "README.md"
    ).read_text(encoding="utf-8")
