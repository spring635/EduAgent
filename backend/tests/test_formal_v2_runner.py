"""Private-v2 runner contracts using synthetic data only."""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import pytest

from evals import formal_v2_runner as runner


def _manifest() -> dict[str, object]:
    return {
        "contract_version": "eduagent.formal-v2-manifest.v1",
        "dataset_id": "eval-set-v2-private",
        "dataset_version": "2",
        "split": "holdout",
        "case_count": 12,
        "dataset_manifest_sha256": "a" * 64,
        "threshold_contract_sha256": "b" * 64,
        "allowed_runner_sha256": "c" * 64,
        "producer_version": "formal-v2-producer-1",
        "dimension": "content",
        "custodian_key_id": "custodian-v2-202608",
        "custodian_public_key": base64.b64encode(b"k" * 32).decode("ascii"),
    }


def _server_reservation_receipt(
    *,
    server_key: Ed25519PrivateKey,
    candidate_sha: str,
    runner_sha256: str,
) -> dict[str, object]:
    payload = {
        "contract_version": "eduagent.formal-v2-report.v1",
        "reservation_id": "formal-v2-reservation-1",
        "anchor_id": "v2-anchor-1",
        "dataset_id": "eval-set-v2-private",
        "dataset_version": "2",
        "dataset_manifest_sha256": "a" * 64,
        "threshold_contract_sha256": "b" * 64,
        "case_count": 2,
        "dimension": "content",
        "producer_version": "formal-v2-producer-1",
        "candidate_sha": candidate_sha,
        "candidate_branch": "codex/formal-delivery-preprod",
        "session_id": "formal-accept-11111111-001",
        "runner_sha256": runner_sha256,
        "config_sha256": "c" * 64,
        "budget_limit_cny_micros": 100_000_000,
        "logical_dispatch_limit": 2,
        "physical_dispatch_limit": 2,
        "issued_at_epoch": 1_700_000_000,
        "expires_at_epoch": 4_000_000_000,
    }
    return {
        "receipt": payload,
        "signature_algorithm": "ed25519",
        "signature": base64.b64encode(
            server_key.sign(runner.canonical_json_bytes(payload))
        ).decode("ascii"),
        "public_key": runner.encode_public_key(server_key.public_key()),
    }


def test_public_manifest_never_accepts_v1_or_case_payload() -> None:
    manifest = _manifest()
    assert runner.validate_public_manifest(manifest)["dataset_id"] == "eval-set-v2-private"

    bad = dict(manifest, dataset_id="eval-set-v1")
    with pytest.raises(runner.FormalV2ContractError, match="v1"):
        runner.validate_public_manifest(bad)

    with pytest.raises(runner.FormalV2ContractError, match="private_case"):
        runner.validate_public_manifest(dict(manifest, private_cases=[]))

    without_key = dict(manifest)
    without_key.pop("custodian_public_key")
    with pytest.raises(runner.FormalV2ContractError, match="fields"):
        runner.validate_public_manifest(without_key)


def test_private_runner_exposes_no_local_receipt_or_terminal_signing_path() -> None:
    """Only the controlled server reservation/import chain may authorize v2."""

    for name in (
        "create_reservation_receipt",
        "verify_reservation_receipt",
        "create_terminal_report",
        "verify_terminal_report",
    ):
        assert not hasattr(runner, name)


def test_private_runner_verifies_server_receipt_before_read_and_emits_importable_report() -> None:
    server_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    candidate_sha = "1" * 40
    runner_sha = "d" * 64
    receipt = _server_reservation_receipt(
        server_key=server_key,
        candidate_sha=candidate_sha,
        runner_sha256=runner_sha,
    )
    reads = 0
    execution_tickets: list[str] = []

    def private_case_reader():
        nonlocal reads
        reads += 1
        return (
            {"case_ref_sha256": "e" * 64, "payload": {"private": "one"}},
            {"case_ref_sha256": "f" * 64, "payload": {"private": "two"}},
        )

    def candidate_executor(payload, execution_ticket):
        assert payload["private"] in {"one", "two"}
        execution_tickets.append(execution_ticket)
        return {
            "outcome": "passed",
            "actual_cost_cny_micros": 7,
            "logical_dispatches": 1,
            "physical_dispatches": 1,
        }

    report = runner.execute_private_holdout(
        reservation_receipt=receipt,
        execution_ticket="opaque-server-ticket",
        server_public_key=runner.encode_public_key(server_key.public_key()),
        expected_candidate_sha=candidate_sha,
        expected_runner_sha256=runner_sha,
        run_id="v2-holdout-11111111-001",
        private_case_reader=private_case_reader,
        candidate_executor=candidate_executor,
        custodian_signing_key=custodian_key,
        trace_id="v2-trace-1",
        gate_results=[{"name": "all_required", "required": True, "passed": True}],
    )

    assert reads == 1
    assert execution_tickets == ["opaque-server-ticket", "opaque-server-ticket"]
    assert set(report) == runner.FORMAL_V2_TERMINAL_REPORT_FIELDS
    assert report["outcomes"] == {
        "passed": 2,
        "failed": 0,
        "timeout": 0,
        "fallback": 0,
        "aborted": 0,
        "skipped": 0,
    }
    assert report["actual_cost_cny_micros"] == 14
    serialized = runner.canonical_json_bytes(report).decode("utf-8")
    assert '"private":"one"' not in serialized
    assert '"private":"two"' not in serialized
    verified = runner.verify_importable_terminal_report(
        report,
        reservation_receipt=receipt,
        server_public_key=runner.encode_public_key(server_key.public_key()),
        custodian_public_key=runner.encode_public_key(custodian_key.public_key()),
    )
    assert verified["report_sha256"] == report["report_sha256"]


def test_private_runner_stops_before_a_signed_dispatch_limit_is_exceeded() -> None:
    server_key = Ed25519PrivateKey.generate()
    custodian_key = Ed25519PrivateKey.generate()
    candidate_sha = "5" * 40
    receipt = _server_reservation_receipt(
        server_key=server_key,
        candidate_sha=candidate_sha,
        runner_sha256="d" * 64,
    )
    receipt["receipt"]["logical_dispatch_limit"] = 1
    receipt["receipt"]["physical_dispatch_limit"] = 1
    receipt["signature"] = base64.b64encode(
        server_key.sign(runner.canonical_json_bytes(receipt["receipt"]))
    ).decode("ascii")
    calls = 0

    def private_case_reader():
        return (
            {"case_ref_sha256": "e" * 64, "payload": {"private": "one"}},
            {"case_ref_sha256": "f" * 64, "payload": {"private": "two"}},
        )

    def candidate_executor(_payload, _ticket):
        nonlocal calls
        calls += 1
        return {
            "outcome": "passed",
            "actual_cost_cny_micros": 7,
            "logical_dispatches": 1,
            "physical_dispatches": 1,
        }

    report = runner.execute_private_holdout(
        reservation_receipt=receipt,
        execution_ticket="opaque-server-ticket",
        server_public_key=runner.encode_public_key(server_key.public_key()),
        expected_candidate_sha=candidate_sha,
        expected_runner_sha256="d" * 64,
        run_id="v2-holdout-55555555-001",
        private_case_reader=private_case_reader,
        candidate_executor=candidate_executor,
        custodian_signing_key=custodian_key,
        trace_id="v2-trace-limit",
        gate_results=[{"name": "all_required", "required": True, "passed": True}],
    )

    assert calls == 1
    assert report["outcomes"] == {
        "passed": 1,
        "failed": 0,
        "timeout": 0,
        "fallback": 0,
        "aborted": 1,
        "skipped": 0,
    }
    assert {tuple(item.items()) for item in report["gate_results"]} >= {
        (("name", "reservation_limits"), ("required", True), ("passed", False))
    }


def test_private_runner_never_reads_cases_when_the_server_receipt_is_forged() -> None:
    server_key = Ed25519PrivateKey.generate()
    receipt = _server_reservation_receipt(
        server_key=server_key,
        candidate_sha="2" * 40,
        runner_sha256="d" * 64,
    )
    receipt["signature"] = "forged"
    reads = 0

    def private_case_reader():
        nonlocal reads
        reads += 1
        return ()

    with pytest.raises(runner.FormalV2ContractError, match="signature"):
        runner.execute_private_holdout(
            reservation_receipt=receipt,
            execution_ticket="opaque-server-ticket",
            server_public_key=runner.encode_public_key(server_key.public_key()),
            expected_candidate_sha="2" * 40,
            expected_runner_sha256="d" * 64,
            run_id="v2-holdout-22222222-001",
            private_case_reader=private_case_reader,
            candidate_executor=lambda *_args: pytest.fail("must not execute"),
            custodian_signing_key=Ed25519PrivateKey.generate(),
            trace_id="v2-trace-2",
            gate_results=[{"name": "all_required", "required": True, "passed": True}],
        )
    assert reads == 0


def test_private_runner_normalizes_malformed_receipt_signature_before_private_read() -> None:
    server_key = Ed25519PrivateKey.generate()
    receipt = _server_reservation_receipt(
        server_key=server_key,
        candidate_sha="3" * 40,
        runner_sha256="d" * 64,
    )
    receipt["signature"] = "%%%"
    reads = 0

    def private_case_reader():
        nonlocal reads
        reads += 1
        return ()

    with pytest.raises(runner.FormalV2ContractError, match="signature"):
        runner.execute_private_holdout(
            reservation_receipt=receipt,
            execution_ticket="opaque-server-ticket",
            server_public_key=runner.encode_public_key(server_key.public_key()),
            expected_candidate_sha="3" * 40,
            expected_runner_sha256="d" * 64,
            run_id="v2-holdout-33333333-001",
            private_case_reader=private_case_reader,
            candidate_executor=lambda *_args: pytest.fail("must not execute"),
            custodian_signing_key=Ed25519PrivateKey.generate(),
            trace_id="v2-trace-3",
            gate_results=[{"name": "all_required", "required": True, "passed": True}],
        )
    assert reads == 0
