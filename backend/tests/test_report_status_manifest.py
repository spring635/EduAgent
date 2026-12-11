"""The remediation status manifest is the sole machine-readable gate index."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "docs" / "reports"
STATUS_PATH = REPORTS / "STATUS.json"
STATUS_ID = "stage9-14-repair-v2-status"
CURRENT_OFFLINE_REPORT_ID = "stage9-14-repair-v2-offline-evidence-20260808"
HISTORICAL_REPORT_HASH_PROTOCOL = {
    "id": "sha256:utf-8-lf-canonical-text:v1",
    "algorithm": "SHA-256",
    "encoding": "UTF-8",
    "line_endings": "LF",
    "normalization": (
        "Decode UTF-8, replace CRLF and CR with LF, preserve all other text "
        "including the final newline, then encode UTF-8."
    ),
}
GIT_SHA_RE = re.compile(r"[0-9a-f]{40}")

EXPECTED_REPORT_STATUS = {
    "stage13-evaluation-offline-acceptance": "SUPERSEDED",
    "stage14a-pptx-offline-pilot-report": "INVALIDATED",
    "stage14b-tts-pilot-report": "INVALIDATED",
    "stage14c-pbl-storm-pilot-report": "INVALIDATED",
    "stage14d-graphrag-pilot-report": "INVALIDATED",
    "stage14d-relational-gap-report": "INVALIDATED",
    "stage14-offline-acceptance": "SUPERSEDED",
    "stage9-14-remediation-baseline": "SUPERSEDED",
    "stage9-14-remediation-closure-20260807": "INVALIDATED",
    "stage9-14-remediation-reacceptance-20260807": "INVALIDATED",
}


def _canonical_text_sha256(path: Path) -> str:
    with path.open("r", encoding="utf-8", newline="") as report:
        text = report.read()
    canonical_text = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def _assert_repo_relative_existing_path(path_text: str) -> None:
    resolved = (ROOT / path_text).resolve()
    assert resolved.is_relative_to(ROOT.resolve())
    assert resolved.exists()


def test_status_manifest_is_valid_and_can_record_nonrecursive_evidence_sha() -> None:
    manifest = json.loads(STATUS_PATH.read_text(encoding="utf-8"))

    assert manifest["contract_version"] == "eduagent.report-status.v1"
    assert manifest["status_id"] == STATUS_ID
    assert GIT_SHA_RE.fullmatch(manifest["implementation_sha"])
    evidence_commit_sha = manifest["evidence_commit_sha"]
    assert evidence_commit_sha is None or GIT_SHA_RE.fullmatch(evidence_commit_sha)
    assert isinstance(manifest["evidence_commit_status"], str)
    assert manifest["evidence_commit_status"]
    assert manifest["historical_report_hash_protocol"] == HISTORICAL_REPORT_HASH_PROTOCOL
    assert manifest["formal_gates"] == {
        "REAL_LLM": "NOT_VERIFIED",
        "PHASE4_6_EXIT_GATE": "FAIL",
        "TASK7_FORMAL_GATE": "BLOCKED",
    }

    current_candidate = manifest["current_offline_candidate"]
    assert current_candidate["candidate_sha"] == manifest["implementation_sha"]
    assert current_candidate["report_id"] == CURRENT_OFFLINE_REPORT_ID
    assert current_candidate["status"] == "OFFLINE_RELEASE_CANDIDATE"
    assert current_candidate["formal_status"] == "FORMAL_NOT_ACCEPTED"
    assert isinstance(current_candidate["commands"], list)
    assert current_candidate["commands"]
    assert isinstance(current_candidate["evidence_paths"], list)
    assert current_candidate["evidence_paths"]
    for evidence_path in current_candidate["evidence_paths"]:
        _assert_repo_relative_existing_path(evidence_path)

    report_path = ROOT / current_candidate["report_path"]
    verification_log_path = ROOT / current_candidate["verification_log_path"]
    assert current_candidate["report_sha256"] == _canonical_text_sha256(report_path)
    assert current_candidate["verification_log_sha256"] == _canonical_text_sha256(
        verification_log_path
    )


def test_status_manifest_supersedes_every_invalidated_gate_report_with_hashes() -> None:
    manifest = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    reports = {entry["report_id"]: entry for entry in manifest["reports"]}

    assert len(reports) == len(manifest["reports"])
    for report_id, expected_status in EXPECTED_REPORT_STATUS.items():
        entry = reports[report_id]
        assert entry["stage"]
        # Historical entries retain the SHA that produced their own evidence;
        # a later implementation candidate must not rewrite that provenance.
        assert GIT_SHA_RE.fullmatch(entry["candidate_sha"])
        assert entry["status"] == expected_status
        assert entry["supersedes"] == []
        assert entry["superseded_by"] == STATUS_ID
        assert entry["commands"]
        assert entry["evidence_paths"]

        report_path = ROOT / entry["report_path"]
        assert report_path.is_file()
        assert report_path.resolve().is_relative_to(REPORTS.resolve())
        assert entry["report_sha256"] == _canonical_text_sha256(report_path)
        for evidence_path in entry["evidence_paths"]:
            _assert_repo_relative_existing_path(evidence_path)


def test_canonical_report_hash_normalizes_only_line_endings(tmp_path: Path) -> None:
    lf_report = tmp_path / "lf.md"
    crlf_report = tmp_path / "crlf.md"
    lf_report.write_bytes("标题\nline 2\n".encode("utf-8"))
    crlf_report.write_bytes("标题\r\nline 2\r\n".encode("utf-8"))

    assert _canonical_text_sha256(lf_report) == _canonical_text_sha256(crlf_report)


def test_status_manifest_records_conservative_replacement_gate_states() -> None:
    manifest = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    replacement = manifest["replacement_gate_states"]

    assert replacement["stage9"] == "OFFLINE_REMEDIATED / FORMAL_NOT_REACCEPTED"
    assert replacement["stage10"] == "OFFLINE_REMEDIATED / FORMAL_NOT_REACCEPTED"
    assert replacement["stage11"] == "OFFLINE_REMEDIATED / FORMAL_BLOCKED"
    assert replacement["stage12"] == "OFFLINE_REMEDIATED / FORMAL_NOT_REACCEPTED"
    assert replacement["stage13"] == (
        "OFFLINE_HARNESS_REMEDIATED / HOLDOUT_V1_TAINTED / FORMAL_BLOCKED"
    )
    assert replacement["stage13_holdout_v1"] == "TAINTED"
    assert replacement["stage14a"] == "OFFLINE_REMEDIATED / FORMAL_NOT_ACCEPTED"
    assert replacement["stage14b"] == "OFFLINE_REMEDIATED / FORMAL_NOT_ACCEPTED"
    assert replacement["stage14c"] == "OFFLINE_REMEDIATED / FORMAL_NOT_ACCEPTED"
    assert replacement["stage14d"] == "DEFERRED / INVALIDATED"
