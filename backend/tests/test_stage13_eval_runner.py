"""Stage 13: offline runner behaviour — dry-run, development run, holdout
single-use and observation completeness (evals/runner.py)."""

from __future__ import annotations

import json
import os
import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from evals.datasets import default_dataset_paths

BACKEND = Path(__file__).resolve().parents[1]
DATASET_PATH, FREEZE_PATH, STATE_PATH = default_dataset_paths()
TEST_SIGNING_KEY = "stage13-test-signing-key"


def _run_runner(
    *args: str,
    cwd: Path = BACKEND,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    child_env = os.environ.copy()
    if env:
        child_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "evals.runner", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        env=child_env,
    )


def _write_observations(tmp_path: Path, observations: list[dict], name: str = "obs.json") -> Path:
    """写入带 provenance 的观测文件（审查 #8 P0 修复：观测必须由运行生成并记录来源）。"""
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.observation.v1",
                "generated_by": "test-harness",
                "run_id": f"test-{name}",
                "captured_at": "2026-08-07T00:00:00Z",
                "observations": observations,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _write_development_dataset(
    tmp_path: Path, *, case_count: int = 1
) -> tuple[Path, Path, Path]:
    """A one-case development-only fixture; it never opens the v1 holdout."""
    from evals.datasets import dataset_sha256

    dataset = {
        "contract_version": "eduagent.eval-set.v1",
        "dataset_id": "stage13-test-dataset",
        "dataset_version": "1",
        "data_scope": "test",
        "synthetic": True,
        "human_authored": False,
        "canonical_selectors": {
            "selector-1": {"heading_path": ["RAG", "retrieval"]}
        },
        "cases": [
            {
                "case_id": "dev-case-1",
                "persona": "beginner",
                "split": "development",
                "group": "rag_boundary",
                "difficulty": "beginner",
                "query": "what is retrieval",
                "query_tags": ["retrieval"],
                "expected_answer_points": ["retrieval locates evidence"],
                "knowledge_points": ["rag-basics"],
                "acceptable_citation_selectors": ["selector-1"],
                "expected_knowledge_insufficient": False,
                "data_scope": "test",
                "lineage": {"fixture": "stage13"},
            }
        ],
    }
    if case_count == 2:
        dataset["cases"].append(
            {
                "case_id": "dev-case-2",
                "persona": "beginner",
                "split": "development",
                "group": "rag_boundary",
                "difficulty": "beginner",
                "query": "why cite evidence",
                "query_tags": ["citation"],
                "expected_answer_points": ["citations support claims"],
                "knowledge_points": ["citation"],
                "acceptable_citation_selectors": ["selector-1"],
                "expected_knowledge_insufficient": False,
                "data_scope": "test",
                "lineage": {"fixture": "stage13"},
            }
        )
    elif case_count != 1:
        raise ValueError("test fixture supports one or two development cases")
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text(
        json.dumps(
            {
                "dataset_version": "1",
                "dataset_sha256": dataset_sha256(dataset),
            }
        ),
        encoding="utf-8",
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.eval-set.state.v1",
                "dataset_id": "stage13-test-dataset",
                "dataset_version": "1",
                "consumption": {},
            }
        ),
        encoding="utf-8",
    )
    return dataset_path, freeze_path, state_path


def _fixture_args(
    dataset_path: Path,
    freeze_path: Path,
    state_path: Path,
    output_path: Path,
    *,
    run_id: str,
) -> list[str]:
    candidate_sha = subprocess.run(
        ["git", "-C", str(BACKEND), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return [
        "--dataset",
        str(dataset_path),
        "--freeze",
        str(freeze_path),
        "--state",
        str(state_path),
        "--dimension",
        "retrieval",
        "--split",
        "development",
        "--output",
        str(output_path),
        "--run-id",
        run_id,
        "--candidate-sha",
        candidate_sha,
    ]


def _test_env() -> dict[str, str]:
    return {
        "EDUAGENT_EVAL_TEST_MODE": "1",
        "EDUAGENT_EVAL_TEST_SIGNING_KEY": TEST_SIGNING_KEY,
    }


def _write_signed_observations(
    tmp_path: Path,
    *,
    dataset_path: Path,
    freeze_path: Path,
    run_id: str,
    observations: list[dict],
    name: str,
) -> Path:
    from evals import runner
    from evals.datasets import load_evaluation_set

    dataset = load_evaluation_set(dataset_path)
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    candidate_sha = subprocess.run(
        ["git", "-C", str(BACKEND), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    payload = {
        "contract_version": "eduagent.observation.v2",
        "producer": {"name": "eduagent.eval.test-harness", "version": "v1"},
        "run_id": run_id,
        "candidate_sha256": candidate_sha,
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "freeze_sha256": runner.canonical_json_sha256(freeze),
        "config_sha256": runner.frozen_config_sha256(),
        "input_sha256": runner._split_input_sha256(dataset.split_cases("development")),
        "trace_id": f"trace-{run_id}",
        "captured_at": "2026-08-08T00:00:00Z",
        "signature_algorithm": "hmac-sha256-test-only",
        "observations": observations,
    }
    payload["output_sha256"] = runner.canonical_json_sha256(observations)
    payload["signature"] = runner.observation_signature(payload, TEST_SIGNING_KEY)
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_duplicate_observation_case_ids_are_rejected_before_reporting(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    run_id = "test-duplicate-observations"
    obs = _write_signed_observations(
        tmp_path,
        dataset_path=dataset,
        freeze_path=freeze,
        run_id=run_id,
        observations=[
            {"case_id": "dev-case-1", "returned_selectors": ["selector-1"]},
            {"case_id": "dev-case-1", "returned_selectors": ["selector-1"]},
        ],
        name="duplicate.json",
    )
    out = tmp_path / "report.json"

    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id=run_id),
        "--observations",
        str(obs),
        env=_test_env(),
    )

    assert result.returncode == 2
    assert "duplicate" in result.stderr.lower()
    assert not out.exists()
    state_data = json.loads(state.read_text(encoding="utf-8"))
    assert state_data["consumption"]["development"]["reservations"][run_id]["status"] == "FAILED"


def test_gate_failure_writes_evidence_and_returns_exit_one(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    run_id = "test-gate-failure"
    obs = _write_signed_observations(
        tmp_path,
        dataset_path=dataset,
        freeze_path=freeze,
        run_id=run_id,
        observations=[{"case_id": "dev-case-1", "returned_selectors": ["not-canonical"]}],
        name="failing.json",
    )
    out = tmp_path / "report.json"

    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id=run_id),
        "--observations",
        str(obs),
        env=_test_env(),
    )

    assert result.returncode == 1
    assert out.exists()


def test_self_check_cannot_emit_a_quality_report(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    out = tmp_path / "report.json"

    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id="test-harness-smoke"),
        "--self-check",
    )

    assert result.returncode == 2
    assert "harness" in result.stderr.lower() or "self-check" in result.stderr.lower()
    assert not out.exists()


def test_explicit_self_check_is_disabled_even_without_output(tmp_path):
    """A retired quality self-check must not be repurposed as a smoke success."""
    dataset, freeze, state = _write_development_dataset(tmp_path)

    result = _run_runner(
        "--dataset",
        str(dataset),
        "--freeze",
        str(freeze),
        "--state",
        str(state),
        "--dimension",
        "retrieval",
        "--self-check",
    )

    assert result.returncode == 2
    assert "self-check" in result.stderr.lower()


def test_precomputed_observations_require_test_environment(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    run_id = "test-no-test-env"
    obs = _write_signed_observations(
        tmp_path,
        dataset_path=dataset,
        freeze_path=freeze,
        run_id=run_id,
        observations=[{"case_id": "dev-case-1", "returned_selectors": ["selector-1"]}],
        name="test-env.json",
    )
    out = tmp_path / "report.json"

    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id=run_id),
        "--observations",
        str(obs),
        env={
            "EDUAGENT_EVAL_TEST_MODE": "",
            "EDUAGENT_EVAL_TEST_SIGNING_KEY": "",
        },
    )

    assert result.returncode == 2
    assert "test environment" in result.stderr.lower()
    assert not out.exists()


def test_legacy_observation_contract_is_rejected(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    obs = _write_observations(
        tmp_path,
        [{"case_id": "dev-case-1", "returned_selectors": ["selector-1"]}],
        name="legacy-observation.json",
    )
    out = tmp_path / "report.json"
    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id="test-legacy-contract"),
        "--observations",
        str(obs),
        env=_test_env(),
    )
    assert result.returncode == 2
    assert "contract_version" in result.stderr
    assert not out.exists()


def test_harness_smoke_has_no_quality_artifact(tmp_path):
    dataset, freeze, _state = _write_development_dataset(tmp_path)
    result = _run_runner(
        "--dataset",
        str(dataset),
        "--freeze",
        str(freeze),
        "--dimension",
        "retrieval",
        "--split",
        "development",
        "--harness-smoke",
    )
    assert result.returncode == 0, result.stderr
    assert "harness-smoke ok" in result.stdout


def test_dry_run_uses_custom_development_fixture_only(tmp_path):
    dataset, freeze, _state = _write_development_dataset(tmp_path)
    result = _run_runner(
        "--dataset",
        str(dataset),
        "--freeze",
        str(freeze),
        "--dimension",
        "retrieval",
        "--split",
        "development",
        "--dry-run",
    )
    assert result.returncode == 0, result.stderr
    assert "cases=1" in result.stdout


def test_mutable_run_requires_an_explicit_temp_state(tmp_path):
    dataset, freeze, _state = _write_development_dataset(tmp_path)
    out = tmp_path / "report.json"
    result = _run_runner(
        "--dataset",
        str(dataset),
        "--freeze",
        str(freeze),
        "--dimension",
        "retrieval",
        "--split",
        "development",
        "--output",
        str(out),
        "--candidate-sha",
        subprocess.run(
            ["git", "-C", str(BACKEND), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip(),
    )
    assert result.returncode == 2
    assert "--state is required" in result.stderr
    assert not out.exists()


def test_missing_observation_case_marks_reservation_failed(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path, case_count=2)
    run_id = "test-missing-case"
    obs = _write_signed_observations(
        tmp_path,
        dataset_path=dataset,
        freeze_path=freeze,
        run_id=run_id,
        observations=[{"case_id": "dev-case-1", "returned_selectors": ["selector-1"]}],
        name="missing-case.json",
    )
    out = tmp_path / "report.json"
    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id=run_id),
        "--observations",
        str(obs),
        env=_test_env(),
    )
    assert result.returncode == 2
    assert "missing" in result.stderr
    state_data = json.loads(state.read_text(encoding="utf-8"))
    assert state_data["consumption"]["development"]["reservations"][run_id]["status"] == "FAILED"


def test_signed_perfect_observations_produce_hashed_completed_report(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    run_id = "test-perfect-observations"
    obs = _write_signed_observations(
        tmp_path,
        dataset_path=dataset,
        freeze_path=freeze,
        run_id=run_id,
        observations=[{"case_id": "dev-case-1", "returned_selectors": ["selector-1"]}],
        name="perfect.json",
    )
    out = tmp_path / "report.json"
    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id=run_id),
        "--observations",
        str(obs),
        env=_test_env(),
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["contract_version"] == "eduagent.eval-report.v2"
    assert report["status"] == "completed"
    assert report["case_total"] == report["denominator"] == 1
    assert report["trace_id"] == f"trace-{run_id}"
    assert report["provenance"]["observation_mode"] == "test_only_precomputed"
    assert report["report_sha256"]
    assert report["evidence_signature_algorithm"] == "hmac-sha256-test-only"
    assert report["evidence_signature"]
    state_data = json.loads(state.read_text(encoding="utf-8"))
    reservation = state_data["consumption"]["development"]["reservations"][run_id]
    assert reservation["status"] == "COMPLETED"
    assert reservation["candidate_sha256"] == subprocess.run(
        ["git", "-C", str(BACKEND), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_custom_run_does_not_modify_the_tracked_v1_state(tmp_path):
    before = hashlib.sha256(STATE_PATH.read_bytes()).hexdigest()
    dataset, freeze, state = _write_development_dataset(tmp_path)
    run_id = "test-isolated-state"
    obs = _write_signed_observations(
        tmp_path,
        dataset_path=dataset,
        freeze_path=freeze,
        run_id=run_id,
        observations=[{"case_id": "dev-case-1", "returned_selectors": ["selector-1"]}],
        name="isolated-state.json",
    )
    out = tmp_path / "report.json"
    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id=run_id),
        "--observations",
        str(obs),
        env=_test_env(),
    )
    assert result.returncode == 0, result.stderr
    assert hashlib.sha256(STATE_PATH.read_bytes()).hexdigest() == before


def test_real_provider_claim_is_rejected_before_observation_loading(tmp_path):
    dataset, freeze, state = _write_development_dataset(tmp_path)
    out = tmp_path / "report.json"
    result = _run_runner(
        *_fixture_args(dataset, freeze, state, out, run_id="test-real-provider"),
        "--execution-mode",
        "real_provider",
    )
    assert result.returncode == 2
    assert "offline runner requires" in result.stderr
    assert not out.exists()


def test_v1_holdout_is_rejected_before_dataset_or_observation_open(tmp_path):
    out = tmp_path / "holdout-report.json"
    result = _run_runner(
        "--dimension",
        "retrieval",
        "--split",
        "holdout",
        "--output",
        str(out),
    )
    assert result.returncode == 2
    assert "TAINTED" in result.stderr
    assert not out.exists()


def test_v1_development_dataset_is_retired_without_opening_combined_file(tmp_path):
    result = _run_runner(
        "--dimension",
        "retrieval",
        "--split",
        "development",
        "--dry-run",
    )
    assert result.returncode == 2
    assert "co-locates a TAINTED holdout" in result.stderr
