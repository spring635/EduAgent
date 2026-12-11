from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts import finalize_retrieval_eval_v7_holdout as finalizer
from scripts import run_retrieval_eval_v7_holdout_once as holdout_once


def _not_run_freeze() -> dict[str, object]:
    return {
        "holdout_result": {
            "status": "NOT_RUN",
            "consumed": False,
            "candidate_signature_at_execution": None,
            "report_path": None,
        },
        "version_disposition": {
            "status": "DEVELOPMENT_PASS_FROZEN",
            "development": "PASS",
            "candidate": "FROZEN",
            "holdout": {
                "status": "NOT_RUN",
                "reservation_created": False,
                "execution_started": False,
                "report_created": False,
                "consumed": False,
            },
        },
    }


def _terminal(status: str = "PASS") -> dict[str, object]:
    return {
        "status": status,
        "candidate_signature": "sha256:" + "a" * 64,
        "evaluation_definition_sha256": "b" * 64,
        "development_attempt_number": 2,
        "reservation_id": "c" * 64,
        "report_path": "evidence/retrieval-eval-v7-holdout-once.json",
        "report_raw_sha256": "d" * 64,
        "report_canonical_json_sha256": "e" * 64,
        "state_path": "retrieval-eval-v7.state.json",
        "state_sha256": "f" * 64,
        "state_canonical_json_sha256": "0" * 64,
        "pre_holdout_gate_receipt_path": (
            "evidence/retrieval-eval-v7-pre-holdout-gates.json"
        ),
        "pre_holdout_gate_receipt_raw_sha256": "1" * 64,
        "pre_holdout_gate_receipt_canonical_json_sha256": "2" * 64,
        "failed_gates": [] if status == "PASS" else ["no_answer_strict_abstention"],
        "gate_count": 22,
        "passed_gate_count": 22 if status == "PASS" else 21,
        "metrics": {
            "no_answer_strict_abstention_count": 6 if status == "PASS" else 5,
            "no_answer_count": 6,
            "answerable_not_insufficient_count": 24,
            "answerable_count": 24,
            "runtime_network_dispatch_count": 0,
            "external_call_count": 0,
            "external_cost_usd": 0.0,
            "fallback_count": 0,
            "index_build_seconds": 0.2,
            "latency_p95_ms": 100.0,
        },
    }


def test_holdout_absence_guard_refuses_any_prior_state_or_artifact(tmp_path: Path):
    freeze = _not_run_freeze()
    state = {
        "dataset_id": "retrieval-eval-v7",
        "development_status": "PASS",
    }
    output = tmp_path / "retrieval-eval-v7-holdout-once.json"

    holdout_once._validate_holdout_not_run(
        state=state,
        freeze=freeze,
        output=output,
    )

    consumed_state = dict(state)
    consumed_state["holdout_status"] = "RESERVED"
    with pytest.raises(
        holdout_once.HoldoutPreflightError,
        match="v7_holdout_state_already_consumed",
    ):
        holdout_once._validate_holdout_not_run(
            state=consumed_state,
            freeze=freeze,
            output=output,
        )

    output.write_text("{}\n", encoding="utf-8")
    with pytest.raises(
        holdout_once.HoldoutPreflightError,
        match="v7_holdout_report_already_exists",
    ):
        holdout_once._validate_holdout_not_run(
            state=state,
            freeze=freeze,
            output=output,
        )


def test_gate_receipt_is_required_before_preflight_can_authorize(tmp_path: Path):
    with pytest.raises(
        holdout_once.HoldoutPreflightError,
        match="v7_pre_holdout_gate_receipt_missing",
    ):
        holdout_once._validate_gate_receipt(
            path=tmp_path / "missing-pre-holdout-gates.json",
            dataset={"dataset_id": "retrieval-eval-v7"},
            freeze={"development_result": {}},
            development_report={},
            development_state_raw_sha256="0" * 64,
            candidate_commit="1" * 40,
            candidate_signature="sha256:" + "a" * 64,
            root_protection={},
        )


def test_gate_receipt_schema_binds_the_development_freeze_without_holdout_truth(
    tmp_path: Path,
):
    freeze = json.loads(holdout_once.FREEZE_PATH.read_text(encoding="utf-8"))
    dataset = json.loads(holdout_once.DATASET_PATH.read_text(encoding="utf-8"))
    report = json.loads(
        holdout_once.DEVELOPMENT_REPORT_PATH.read_text(encoding="utf-8")
    )
    pre_holdout = finalizer._pre_holdout_freeze_view(freeze)
    development = pre_holdout["development_result"]
    candidate = development["candidate_freeze"]
    root_receipt = {
        "learning_center_vue_sha256": holdout_once.PROTECTED_ROOT_FILES[
            "frontend/src/views/user/LearningCenter.vue"
        ],
        "subsequent_development_plan_sha256": holdout_once.PROTECTED_ROOT_FILES[
            "后续开发计划.md"
        ],
        "subsequent_development_implementation_plan_sha256": (
            holdout_once.PROTECTED_ROOT_FILES["后续开发实施方案.md"]
        ),
        "backups_untouched": True,
    }
    receipt = {
        "contract_version": "knowledge.retrieval-eval-pre-holdout-gate-receipt.v1",
        "overall_status": "PASS",
        "evaluation": {
            "dataset_id": "retrieval-eval-v7",
            "dataset_version": "7",
            "dataset_sha256": holdout_once._sha256_file(holdout_once.DATASET_PATH),
            "baseline_path": holdout_once.BASELINE_PATH.name,
            "baseline_sha256": holdout_once._sha256_file(holdout_once.BASELINE_PATH),
            "evaluation_definition_sha256": development[
                "evaluation_definition_sha256"
            ],
        },
        "candidate": {
            "commit": candidate["candidate_implementation_commit"],
            "signature": development["candidate_signature_at_execution"],
            "implementation_diff_from_commit": 0,
            "implementation_change_after_candidate_freeze_allowed": False,
        },
        "frozen_identity": candidate,
        "development_freeze": {
            "freeze_path": holdout_once.FREEZE_PATH.name,
            "freeze_raw_sha256": holdout_once._canonical_file_sha256(pre_holdout),
            "freeze_canonical_json_sha256": holdout_once.canonical_sha256(
                pre_holdout
            ),
            "state_path": holdout_once.STATE_PATH.name,
            "state_raw_sha256": development["state_sha256"],
            "state_canonical_json_sha256": development[
                "state_canonical_json_sha256"
            ],
            "development_attempt": 2,
            "development_report_path": (
                "evidence/retrieval-eval-v7-development-attempt-02.json"
            ),
            "development_report_raw_sha256": holdout_once._sha256_file(
                holdout_once.DEVELOPMENT_REPORT_PATH
            ),
            "development_report_canonical_json_sha256": holdout_once.canonical_sha256(
                report
            ),
            "development_status": "PASS",
            "development_case_count": 180,
            "development_answerable_not_false_insufficient": "144/144",
            "development_no_answer_strict_abstention": "36/36",
            "development_gate_count": 22,
            "development_passed_gate_count": 22,
        },
        "holdout_precondition": {
            "status": "NOT_RUN",
            "consumed": False,
            "reservation_exists": False,
            "report_exists": False,
            "one_time_execution_authorized_after_this_receipt": True,
        },
        "gates": [
            {"id": gate_id, "result": "PASS"}
            for gate_id in sorted(holdout_once.EXPECTED_GATE_IDS)
        ],
        "protected_root_tree": root_receipt,
    }
    path = tmp_path / "retrieval-eval-v7-pre-holdout-gates.json"
    path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")

    holdout_once._validate_gate_receipt(
        path=path,
        dataset=dataset,
        freeze=pre_holdout,
        development_report=report,
        development_state_raw_sha256=development["state_sha256"],
        candidate_commit=candidate["candidate_implementation_commit"],
        candidate_signature=development["candidate_signature_at_execution"],
        root_protection={"receipt": root_receipt},
        pre_holdout_freeze=pre_holdout,
    )


def test_final_freeze_is_append_only_and_keeps_terminal_pass_decision():
    freeze = _not_run_freeze()
    original = copy.deepcopy(freeze)

    finalized = finalizer._build_final_freeze(
        freeze=freeze,
        terminal=_terminal("PASS"),
    )

    assert freeze == original
    assert finalized["holdout_result"]["status"] == "PASS"
    assert finalized["holdout_result"]["consumed"] is True
    assert finalized["holdout_result"]["no_answer_strict_abstention"] == "6/6"
    assert finalized["holdout_result"]["answerable_not_false_insufficient"] == "24/24"
    assert finalized["holdout_result"]["programmatic_gate_count"] == 22
    assert finalized["holdout_result"]["programmatic_passed_gate_count"] == 22
    assert finalized["version_disposition"] == {
        "status": "HOLDOUT_PASS",
        "development": "PASS",
        "candidate": "FROZEN",
        "stage6_offline_status": "OFFLINE_PASS",
        "stage7_offline_development": "ALLOWED",
        "holdout": {
            "status": "PASS",
            "consumed": True,
            "reservation_id": "c" * 64,
            "report_path": "evidence/retrieval-eval-v7-holdout-once.json",
        },
    }


def test_finalizer_dry_run_and_check_never_call_atomic_writer(monkeypatch):
    freeze = _not_run_freeze()
    state = {"state": "terminal"}
    report = {"report": "terminal"}
    paths = {
        "dataset": Path("dataset"),
        "freeze": Path("freeze"),
        "state": Path("state"),
        "baseline": Path("baseline"),
        "gate_receipt": Path("receipt"),
        "report": Path("report"),
    }
    writes: list[tuple[Path, object]] = []

    monkeypatch.setattr(finalizer, "_resolve_paths", lambda _args: paths)
    monkeypatch.setattr(
        finalizer,
        "_read_json",
        lambda path: freeze if path == paths["freeze"] else state,
    )
    monkeypatch.setattr(finalizer, "_read_json_required", lambda *_: report)
    monkeypatch.setattr(
        finalizer,
        "_validate_terminal_inputs",
        lambda **_kwargs: _terminal("PASS"),
    )
    monkeypatch.setattr(
        finalizer,
        "_write_json_atomically",
        lambda path, value: writes.append((path, value)),
    )

    dry_args = argparse.Namespace(dry_run=True, write=False, check=False)
    dry = finalizer.finalize_or_check(dry_args)
    assert dry["status"] == "READY_TO_FINALIZE"
    assert writes == []

    checks: list[tuple[object, object, Path]] = []
    monkeypatch.setattr(
        finalizer,
        "_validate_already_finalized",
        lambda **kwargs: checks.append(
            (kwargs["current"], kwargs["expected"], kwargs["freeze_path"])
        ),
    )
    check_args = argparse.Namespace(dry_run=False, write=False, check=True)
    checked = finalizer.finalize_or_check(check_args)
    assert checked["status"] == "PASS"
    assert writes == []
    assert checks and checks[0][2] == paths["freeze"]


def test_finalizer_write_is_blocked_before_terminal_report_exists(
    tmp_path: Path, monkeypatch
):
    freeze_path = tmp_path / "retrieval-eval-v7.freeze.json"
    state_path = tmp_path / "retrieval-eval-v7.state.json"
    dataset_path = tmp_path / "retrieval-eval-v7.json"
    baseline_path = tmp_path / "retrieval-eval-v7-keyword-baseline.json"
    receipt_path = tmp_path / "retrieval-eval-v7-pre-holdout-gates.json"
    report_path = tmp_path / "retrieval-eval-v7-holdout-once.json"
    freeze_path.write_text('{"holdout_result": {}}\n', encoding="utf-8")
    state_path.write_text("{}\n", encoding="utf-8")
    dataset_path.write_text("{}\n", encoding="utf-8")
    baseline_path.write_text("{}\n", encoding="utf-8")
    receipt_path.write_text("{}\n", encoding="utf-8")
    before = freeze_path.read_bytes()
    paths = {
        "dataset": dataset_path,
        "freeze": freeze_path,
        "state": state_path,
        "baseline": baseline_path,
        "gate_receipt": receipt_path,
        "report": report_path,
    }
    monkeypatch.setattr(finalizer, "_resolve_paths", lambda _args: paths)

    args = argparse.Namespace(dry_run=False, write=True, check=False)
    with pytest.raises(
        finalizer.HoldoutFinalizationError,
        match="v7_holdout_report_missing",
    ):
        finalizer.finalize_or_check(args)
    assert freeze_path.read_bytes() == before
    assert not report_path.exists()


def test_terminal_finalizer_requires_state_and_report_hash_agreement(
    tmp_path: Path, monkeypatch
):
    dataset_path = tmp_path / "retrieval-eval-v7.json"
    baseline_path = tmp_path / "retrieval-eval-v7-keyword-baseline.json"
    state_path = tmp_path / "retrieval-eval-v7.state.json"
    gate_receipt_path = tmp_path / "receipt.json"
    report_path = tmp_path / "evidence" / "retrieval-eval-v7-holdout-once.json"
    report_path.parent.mkdir()
    dataset_path.write_text('{"dataset":"v7"}\n', encoding="utf-8")
    baseline_path.write_text('{"baseline":"v7"}\n', encoding="utf-8")
    gate_receipt_path.write_text('{"receipt":"v7"}\n', encoding="utf-8")
    dataset_sha256 = hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    baseline_sha256 = hashlib.sha256(baseline_path.read_bytes()).hexdigest()
    signature = "sha256:" + "a" * 64
    definition = "b" * 64
    reservation = "c" * 64
    report = {
        "contract_version": "knowledge.retrieval-eval-report.v1",
        "evaluation_kind": "candidate",
        "dataset_id": "retrieval-eval-v7",
        "dataset_version": "7",
        "dataset_sha256": dataset_sha256,
        "split": "holdout",
        "status": "PASS",
        "candidate_signature": signature,
        "evaluation_definition_sha256": definition,
        "development_attempt_number": 2,
        "evaluation_reservation": reservation,
        "baseline_sha256": baseline_sha256,
        "gates": [{"name": "all", "passed": True}],
        "metrics": {
            "case_count": 30,
            "answerable_count": 24,
            "answerable_not_insufficient_count": 24,
            "no_answer_count": 6,
            "no_answer_strict_abstention_count": 6,
            "runtime_network_dispatch_count": 0,
            "external_call_count": 0,
            "external_cost_usd": 0.0,
            "fallback_count": 0,
            "index_build_seconds": 0.2,
            "latency_p95_ms": 100.0,
        },
    }
    report_path.write_text(json.dumps(report), encoding="utf-8")
    report_raw_sha256 = hashlib.sha256(report_path.read_bytes()).hexdigest()
    report_canonical_sha256 = finalizer.canonical_sha256(report)
    state = {
        "contract_version": "knowledge.retrieval-eval-state.v2",
        "dataset_id": "retrieval-eval-v7",
        "dataset_version": "7",
        "dataset_sha256": dataset_sha256,
        "development_status": "PASS",
        "candidate_signature": signature,
        "evaluation_definition_sha256": definition,
        "holdout": {
            "status": "PASS",
            "candidate_signature": signature,
            "development_attempt_number": 2,
            "reservation_id": reservation,
            "baseline_sha256": baseline_sha256,
            "report_path": "evidence/retrieval-eval-v7-holdout-once.json",
            "report_raw_sha256": report_raw_sha256,
            "report_canonical_json_sha256": report_canonical_sha256,
            "report_sha256": report_canonical_sha256,
        },
        "holdout_status": "PASS",
        "holdout_reservation": reservation,
        "holdout_report_sha256": report_canonical_sha256,
    }
    state_path.write_text(json.dumps(state), encoding="utf-8")
    freeze = {
        "development_result": {
            "status": "PASS",
            "holdout_status": "NOT_RUN",
            "development_attempt_number": 2,
            "report_path": "evidence/retrieval-eval-v7-development-attempt-02.json",
            "state_path": state_path.name,
            "state_sha256": "d" * 64,
            "candidate_signature_at_execution": signature,
            "evaluation_definition_sha256": definition,
            "candidate_freeze": {
                "candidate_implementation_commit": "e" * 40,
                "candidate_implementation_files_sha256": {},
            },
        }
    }
    paths = {
        "dataset": dataset_path,
        "freeze": tmp_path / "retrieval-eval-v7.freeze.json",
        "state": state_path,
        "baseline": baseline_path,
        "gate_receipt": gate_receipt_path,
        "report": report_path,
    }
    monkeypatch.setattr(finalizer, "DATA_DIR", tmp_path)
    monkeypatch.setattr(finalizer, "STATE_PATH", state_path)
    monkeypatch.setattr(finalizer, "_assert_candidate_still_frozen", lambda *_: None)
    monkeypatch.setattr(finalizer, "_verify_root_protection", lambda: {})
    monkeypatch.setattr(
        finalizer,
        "_validate_gate_receipt_for_terminal",
        lambda **_kwargs: None,
    )

    terminal = finalizer._validate_terminal_inputs(
        paths=paths,
        freeze=freeze,
        state=state,
        report=report,
        supplied_candidate_commit=None,
    )
    assert terminal["status"] == "PASS"
    assert terminal["report_raw_sha256"] == report_raw_sha256
    assert terminal["report_canonical_json_sha256"] == report_canonical_sha256
    assert terminal["state_sha256"] == hashlib.sha256(state_path.read_bytes()).hexdigest()

    state["holdout"]["report_raw_sha256"] = "0" * 64
    with pytest.raises(
        finalizer.HoldoutFinalizationError,
        match="v7_terminal_state_report_binding_invalid",
    ):
        finalizer._validate_terminal_inputs(
            paths=paths,
            freeze=freeze,
            state=state,
            report=report,
            supplied_candidate_commit=None,
        )


def test_offline_runner_environment_forces_no_provider_or_model_download():
    environment = holdout_once._offline_runner_environment()
    assert environment["HF_HUB_OFFLINE"] == "1"
    assert environment["TRANSFORMERS_OFFLINE"] == "1"
    assert environment["LLM_PROVIDER"] == "none"
    assert environment["TUTOR_PROVIDER"] == "none"
    assert environment["VOICE_PROVIDER"] == "none"
