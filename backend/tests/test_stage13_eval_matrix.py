"""Stage 13: two-dimensional evidence matrix — full grid, unmeasured
defaults, real_provider gate refs and evidence-cell merging."""

from __future__ import annotations

from evals.config import EXECUTION_MODES, PARTICIPANT_AUTHENTICITY, PROVIDER_ROLES
from evals.matrix import (
    FORMAL_PROVIDER_GATE_REF,
    MatrixCell,
    build_empty_matrix,
    build_matrix,
    write_matrix,
)


def test_full_grid_size():
    cells = build_empty_matrix()
    expected = len(EXECUTION_MODES) * len(PROVIDER_ROLES) * len(PARTICIPANT_AUTHENTICITY)
    assert len(cells) == expected == 6 * 6 * 3 == 108


def test_unmeasured_defaults():
    matrix = build_matrix()
    rows = matrix["rows"]
    assert len(rows) == 108
    for row in rows:
        if row["execution_mode"] == "real_provider":
            assert row["status"] == "unmeasured"
            assert row["gate_ref"] == FORMAL_PROVIDER_GATE_REF
        if row["participant_authenticity"] == "human_learner":
            assert row["status"] == "unmeasured"


def test_evidence_cell_merges_and_keeps_grid():
    evidence = [
        MatrixCell(
            execution_mode="offline_rule",
            provider_role="none",
            participant_authenticity="fixed_sample",
            sample_count=60,
            passed=58,
            failed=2,
            status="PASS",
        )
    ]
    matrix = build_matrix(
        evidence,
        evidence_paths={("offline_rule", "none", "fixed_sample"): "evidence/report.json"},
    )
    rows = matrix["rows"]
    assert len(rows) == 108
    target = next(
        r
        for r in rows
        if r["execution_mode"] == "offline_rule"
        and r["provider_role"] == "none"
        and r["participant_authenticity"] == "fixed_sample"
    )
    assert target["sample_count"] == 60
    assert target["status"] == "PASS"
    assert target["evidence_path"] == "evidence/report.json"
    assert target["denominator"] == 60


def test_real_provider_cannot_pass(tmp_path):
    evidence = [
        MatrixCell(
            execution_mode="real_provider",
            provider_role="generation",
            participant_authenticity="fixed_sample",
            sample_count=10,
            passed=10,
            status="PASS",
        )
    ]
    matrix = build_matrix(evidence)
    rows = matrix["rows"]
    target = next(
        r
        for r in rows
        if r["execution_mode"] == "real_provider"
        and r["provider_role"] == "generation"
    )
    # even with fabricated evidence, real_provider stays unmeasured
    assert target["status"] == "unmeasured"
    assert target["gate_ref"] == FORMAL_PROVIDER_GATE_REF


def test_fallback_and_human_authored_enter_matrix_not_merged_into_generation():
    matrix = build_matrix()
    modes = {row["execution_mode"] for row in matrix["rows"]}
    assert {"fallback", "human_authored", "seed", "mock", "offline_rule"} <= modes
    # every combination is reported separately; no cell claims "real generation"
    for row in matrix["rows"]:
        assert row["status"] in ("unmeasured", "not_applicable", "PASS", "FAIL")


def test_write_matrix_json(tmp_path):
    matrix = build_matrix()
    out = tmp_path / "matrix.json"
    write_matrix(matrix, out)
    import json

    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["contract_version"] == "eduagent.evidence-matrix.v1"
    assert len(loaded["rows"]) == 108
