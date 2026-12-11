from pathlib import Path
from types import SimpleNamespace

import hashlib
import pytest

from scripts import run_retrieval_evaluation as runner


def test_candidate_development_is_reserved_before_evaluate_and_write(
    tmp_path,
    monkeypatch,
):
    dataset_path = tmp_path / "retrieval-eval-v2.json"
    freeze_path = tmp_path / "retrieval-eval-v2.freeze.json"
    state_path = tmp_path / "retrieval-eval-v2.state.json"
    baseline_path = tmp_path / "retrieval-eval-v2-keyword-baseline.json"
    output_path = tmp_path / "evidence" / "development-attempt-1.json"
    baseline_path.write_text("frozen baseline", encoding="utf-8")
    events = []
    dataset = SimpleNamespace(
        dataset_id="retrieval-eval-v2",
        evaluation_definition_sha256="f" * 64,
    )

    monkeypatch.setattr(
        runner,
        "parse_args",
        lambda: SimpleNamespace(
            dataset=dataset_path,
            freeze=freeze_path,
            state=state_path,
            knowledge_root=None,
            kind="candidate",
            split="development",
            baseline_report=baseline_path,
            output=output_path,
        ),
    )
    monkeypatch.setattr(
        runner,
        "MarkdownKnowledgeBase",
        lambda root_path=None: object(),
    )
    monkeypatch.setattr(
        runner,
        "load_evaluation_dataset",
        lambda *args, **kwargs: dataset,
    )
    monkeypatch.setattr(
        runner,
        "load_keyword_baseline_bundle",
        lambda *args, **kwargs: {"splits": {"development": {}}},
    )
    adapter = SimpleNamespace(
        candidate_signature="sha256:" + "1" * 64,
        index_build_seconds=1.0,
        close=lambda: events.append("close"),
    )
    monkeypatch.setattr(runner, "load_adapter", lambda spec: adapter)

    def reserve(*args, **kwargs):
        assert kwargs["baseline_split"] == {}
        assert kwargs["index_build_seconds"] == 1.0
        assert kwargs["freeze_path"] == freeze_path
        events.append("reserve")
        return {
            "contract_version": "knowledge.retrieval-eval-state.v2",
            "development_reservation": "reservation-1",
            "active_development_attempt": 1,
        }

    def evaluate(*args, **kwargs):
        assert events == ["reserve"]
        events.append("evaluate")
        return {"status": "FAIL", "split": "development"}

    def write(*args, **kwargs):
        assert events == ["reserve", "evaluate"]
        events.append("write")

    def record(*args, **kwargs):
        assert events == ["reserve", "evaluate", "write"]
        assert kwargs["reservation_id"] == "reservation-1"
        assert kwargs["baseline_split"] == {}
        assert kwargs["index_build_seconds"] == 1.0
        assert kwargs["report_path"] == output_path.resolve()
        events.append("record")

    monkeypatch.setattr(runner, "reserve_development", reserve)
    monkeypatch.setattr(runner, "evaluate_split", evaluate)
    monkeypatch.setattr(runner, "write_json", write)
    monkeypatch.setattr(runner, "record_evaluation_state", record)

    assert runner.main() == 2
    assert events == ["reserve", "evaluate", "write", "record", "close"]


def test_candidate_holdout_passes_freeze_and_state_cas_to_reservation(
    tmp_path,
    monkeypatch,
):
    dataset_path = tmp_path / "retrieval-eval-v2.json"
    freeze_path = tmp_path / "retrieval-eval-v2.freeze.json"
    state_path = tmp_path / "retrieval-eval-v2.state.json"
    baseline_path = tmp_path / "retrieval-eval-v2-keyword-baseline.json"
    output_path = tmp_path / "evidence" / "holdout-once.json"
    baseline_path.write_text("frozen baseline", encoding="utf-8")
    state_path.write_bytes(b'{"frozen":"state"}\n')
    expected_state_sha256 = hashlib.sha256(state_path.read_bytes()).hexdigest()
    dataset = SimpleNamespace(
        dataset_id="retrieval-eval-v2",
        evaluation_definition_sha256="f" * 64,
    )
    events = []

    monkeypatch.setattr(
        runner,
        "parse_args",
        lambda: SimpleNamespace(
            dataset=dataset_path,
            freeze=freeze_path,
            state=state_path,
            knowledge_root=None,
            kind="candidate",
            split="holdout",
            baseline_report=baseline_path,
            output=output_path,
        ),
    )
    monkeypatch.setattr(
        runner,
        "MarkdownKnowledgeBase",
        lambda root_path=None: object(),
    )
    monkeypatch.setattr(
        runner,
        "load_evaluation_dataset",
        lambda *args, **kwargs: dataset,
    )
    holdout_baseline = {"split": "holdout"}
    monkeypatch.setattr(
        runner,
        "load_keyword_baseline_bundle",
        lambda *args, **kwargs: {"splits": {"holdout": holdout_baseline}},
    )
    adapter = SimpleNamespace(
        candidate_signature="sha256:" + "1" * 64,
        index_build_seconds=1.0,
        close=lambda: events.append("close"),
    )
    monkeypatch.setattr(runner, "load_adapter", lambda spec: adapter)

    def reserve(*args, **kwargs):
        assert kwargs["freeze_path"] == freeze_path
        assert kwargs["expected_state_sha256"] == expected_state_sha256
        assert kwargs["baseline_split"] is holdout_baseline
        events.append("reserve")
        return {
            "contract_version": "knowledge.retrieval-eval-state.v2",
            "holdout_reservation": "reservation-1",
            "active_development_attempt": 1,
        }

    def evaluate(*args, **kwargs):
        events.append("evaluate")
        return {"status": "PASS", "split": "holdout"}

    monkeypatch.setattr(runner, "reserve_holdout", reserve)
    monkeypatch.setattr(runner, "evaluate_split", evaluate)
    monkeypatch.setattr(
        runner,
        "write_json",
        lambda *args, **kwargs: events.append("write"),
    )
    monkeypatch.setattr(
        runner,
        "record_evaluation_state",
        lambda *args, **kwargs: events.append("record"),
    )

    assert runner.main() == 0
    assert events == ["reserve", "evaluate", "write", "record", "close"]


def test_development_calibration_receipt_is_opt_in_and_written_after_state(
    tmp_path,
    monkeypatch,
):
    dataset_path = tmp_path / "retrieval-eval-v2.json"
    freeze_path = tmp_path / "retrieval-eval-v2.freeze.json"
    state_path = tmp_path / "retrieval-eval-v2.state.json"
    baseline_path = tmp_path / "retrieval-eval-v2-keyword-baseline.json"
    output_path = tmp_path / "evidence" / "development-attempt-1.json"
    receipt_path = tmp_path / "evidence" / "development-calibration.json"
    baseline_path.write_text("frozen baseline", encoding="utf-8")
    events = []
    dataset = SimpleNamespace(
        dataset_id="retrieval-eval-v2",
        dataset_version="2",
        sha256="d" * 64,
        evaluation_definition_sha256="f" * 64,
    )

    monkeypatch.setattr(
        runner,
        "parse_args",
        lambda: SimpleNamespace(
            dataset=dataset_path,
            freeze=freeze_path,
            state=state_path,
            knowledge_root=None,
            kind="candidate",
            split="development",
            baseline_report=baseline_path,
            development_calibration_receipt=receipt_path,
            output=output_path,
        ),
    )
    monkeypatch.setattr(
        runner,
        "MarkdownKnowledgeBase",
        lambda root_path=None: object(),
    )
    monkeypatch.setattr(
        runner,
        "load_evaluation_dataset",
        lambda *args, **kwargs: dataset,
    )
    monkeypatch.setattr(
        runner,
        "load_keyword_baseline_bundle",
        lambda *args, **kwargs: {"splits": {"development": {}}},
    )
    adapter = SimpleNamespace(
        candidate_signature="sha256:" + "1" * 64,
        index_build_seconds=1.0,
        close=lambda: events.append("close"),
    )
    monkeypatch.setattr(runner, "load_adapter", lambda spec: adapter)
    monkeypatch.setattr(
        runner,
        "reserve_development",
        lambda *args, **kwargs: {
            "contract_version": "knowledge.retrieval-eval-state.v2",
            "development_reservation": "reservation-1",
            "active_development_attempt": 1,
        },
    )

    def evaluate(*args, **kwargs):
        diagnostics = kwargs["calibration_diagnostics"]
        diagnostics.append({"case_id": "visible-case-id"})
        events.append("evaluate")
        return {"status": "FAIL", "split": "development"}

    def write(path, value):
        assert events == ["evaluate"]
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("{}\n", encoding="utf-8")
        events.append("write")

    def record(*args, **kwargs):
        assert events == ["evaluate", "write", "build-receipt", "write-receipt"]
        events.append("record")

    def build(**kwargs):
        assert events == ["evaluate", "write"]
        assert kwargs["diagnostics"] == [{"case_id": "visible-case-id"}]
        assert len(kwargs["source_report_raw_sha256"]) == 64
        events.append("build-receipt")
        return {"contract_version": "test"}

    def write_receipt(path, receipt):
        assert events == ["evaluate", "write", "build-receipt"]
        assert path == receipt_path
        assert receipt == {"contract_version": "test"}
        events.append("write-receipt")

    monkeypatch.setattr(runner, "evaluate_split", evaluate)
    monkeypatch.setattr(runner, "write_json", write)
    monkeypatch.setattr(runner, "record_evaluation_state", record)
    monkeypatch.setattr(
        runner,
        "build_development_calibration_receipt",
        build,
    )
    monkeypatch.setattr(
        runner,
        "write_development_calibration_receipt",
        write_receipt,
    )

    assert runner.main() == 2
    assert events == [
        "evaluate",
        "write",
        "build-receipt",
        "write-receipt",
        "record",
        "close",
    ]


def test_calibration_receipt_cannot_be_requested_for_holdout_or_reused(tmp_path):
    receipt_path = tmp_path / "development-calibration.json"
    with pytest.raises(SystemExit, match="requires candidate --split development"):
        runner._validate_development_calibration_receipt_request(
            kind="candidate",
            split="holdout",
            output_path=tmp_path / "holdout.json",
            state_path=tmp_path / "retrieval-eval-v2.state.json",
            receipt_path=receipt_path,
        )
    receipt_path.write_text("{}\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="already exists"):
        runner._validate_development_calibration_receipt_request(
            kind="candidate",
            split="development",
            output_path=tmp_path / "development.json",
            state_path=tmp_path / "retrieval-eval-v2.state.json",
            receipt_path=receipt_path,
        )


def test_versioned_paths_must_share_dataset_identity(tmp_path):
    with pytest.raises(SystemExit, match="filenames must share"):
        runner._validate_versioned_paths(
            dataset_path=tmp_path / "retrieval-eval-v2.json",
            freeze_path=tmp_path / "retrieval-eval-v1.freeze.json",
            state_path=tmp_path / "retrieval-eval-v2.state.json",
            dataset_id="retrieval-eval-v2",
        )

    other = tmp_path / "other"
    with pytest.raises(SystemExit, match="one version directory"):
        runner._validate_versioned_paths(
            dataset_path=tmp_path / "retrieval-eval-v2.json",
            freeze_path=tmp_path / "retrieval-eval-v2.freeze.json",
            state_path=other / "retrieval-eval-v2.state.json",
            dataset_id="retrieval-eval-v2",
        )
