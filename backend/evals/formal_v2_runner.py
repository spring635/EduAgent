"""Private Stage-13 v2 holdout contracts.

This module intentionally contains no dataset loader and no Provider client.
The repository may validate public metadata and signed receipts, but private
cases, answer keys, observations and custody keys stay in the custodian
environment.  A caller must verify a server-issued reservation before it reads
any private case bytes.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


MANIFEST_CONTRACT_VERSION = "eduagent.formal-v2-manifest.v1"
TERMINAL_REPORT_CONTRACT_VERSION = "eduagent.formal-v2-report.v1"
SIGNATURE_ALGORITHM = "ed25519"
OUTCOME_BUCKETS = ("passed", "failed", "timeout", "fallback", "aborted", "skipped")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_RUN_ID_RE = re.compile(r"^v2-holdout-[0-9a-f]{8}-[0-9]{3}$")
_FORBIDDEN_MANIFEST_KEYS = {
    "cases",
    "private_cases",
    "case_ids",
    "answers",
    "answer_key",
    "observations",
    "negative_cases",
    "prompts",
    "outputs",
}
_PUBLIC_MANIFEST_FIELDS = {
    "contract_version",
    "dataset_id",
    "dataset_version",
    "split",
    "case_count",
    "dataset_manifest_sha256",
    "threshold_contract_sha256",
    "allowed_runner_sha256",
    "producer_version",
    "dimension",
    "custodian_key_id",
    "custodian_public_key",
}

# This is deliberately the *server import* shape rather than a convenient
# local summary.  Keeping the private runner's terminal record identical to
# the controlled import contract prevents a custodian-side adapter from
# accidentally producing an unimportable, weaker report.
FORMAL_V2_TERMINAL_REPORT_FIELDS = frozenset(
    {
        "contract_version",
        "reservation_id",
        "run_id",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "dataset_id",
        "dataset_version",
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "runner_sha256",
        "producer_version",
        "config_sha256",
        "input_sha256",
        "trace_id",
        "dimension",
        "outcomes",
        "denominator",
        "case_total",
        "gate_results",
        "actual_cost_cny_micros",
        "logical_dispatches",
        "physical_dispatches",
        "report_sha256",
        "signature",
    }
)
_SERVER_RECEIPT_FIELDS = frozenset(
    {"receipt", "signature_algorithm", "signature", "public_key"}
)
_SERVER_RECEIPT_PAYLOAD_FIELDS = frozenset(
    {
        "contract_version",
        "reservation_id",
        "anchor_id",
        "dataset_id",
        "dataset_version",
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "case_count",
        "dimension",
        "producer_version",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "runner_sha256",
        "config_sha256",
        "budget_limit_cny_micros",
        "logical_dispatch_limit",
        "physical_dispatch_limit",
        "issued_at_epoch",
        "expires_at_epoch",
    }
)
_SAFE_TRACE_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_MAX_V2_PHYSICAL_DISPATCHES = 200


class FormalV2ContractError(ValueError):
    """A public v2 record is malformed, forged, or unsafe to consume."""


def canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_sha256(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _require_sha256(value: object, *, field: str) -> str:
    normalized = str(value or "").lower()
    if not _SHA256_RE.fullmatch(normalized):
        raise FormalV2ContractError(f"{field} must be a lowercase sha256")
    return normalized


def _require_candidate_sha(value: object) -> str:
    normalized = str(value or "").lower()
    if not _GIT_SHA_RE.fullmatch(normalized):
        raise FormalV2ContractError("candidate_sha must be a full lowercase Git SHA")
    return normalized


def encode_public_key(key: Ed25519PublicKey) -> str:
    # The formal evidence importer uses RFC 4648 base64 with validation.  Do
    # not emit urlsafe substitutions here or a custodian key can verify its
    # own report yet fail at the server-side trust anchor.
    return base64.b64encode(
        key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode("ascii")


def _decode_public_key(value: str) -> Ed25519PublicKey:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        return Ed25519PublicKey.from_public_bytes(raw)
    except (ValueError, TypeError) as exc:
        raise FormalV2ContractError("custodian public key is invalid") from exc


def validate_public_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Validate metadata that is safe to retain in the repository/control DB."""

    keys = set(manifest)
    forbidden = sorted(key for key in keys if key.lower() in _FORBIDDEN_MANIFEST_KEYS)
    if forbidden:
        raise FormalV2ContractError(f"private_case data is forbidden in manifest: {forbidden}")
    if keys != _PUBLIC_MANIFEST_FIELDS:
        raise FormalV2ContractError(
            f"manifest fields must exactly match {sorted(_PUBLIC_MANIFEST_FIELDS)}"
        )
    if manifest.get("contract_version") != MANIFEST_CONTRACT_VERSION:
        raise FormalV2ContractError("unsupported formal v2 manifest contract")
    dataset_id = str(manifest.get("dataset_id") or "")
    if dataset_id == "eval-set-v1" or not dataset_id.startswith("eval-set-v2-"):
        raise FormalV2ContractError("v1 datasets are permanently forbidden; require eval-set-v2-*")
    if str(manifest.get("split") or "") != "holdout":
        raise FormalV2ContractError("formal v2 manifest split must be holdout")
    case_count = manifest.get("case_count")
    if isinstance(case_count, bool) or not isinstance(case_count, int) or case_count <= 0:
        raise FormalV2ContractError("case_count must be a positive integer")
    if not str(manifest.get("dataset_version") or "").strip():
        raise FormalV2ContractError("dataset_version is required")
    if not str(manifest.get("custodian_key_id") or "").strip():
        raise FormalV2ContractError("custodian_key_id is required")
    normalized = dict(manifest)
    for field in (
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "allowed_runner_sha256",
    ):
        normalized[field] = _require_sha256(manifest.get(field), field=field)
    if not str(manifest.get("producer_version") or "").strip():
        raise FormalV2ContractError("producer_version is required")
    if not _SAFE_TRACE_RE.fullmatch(str(manifest.get("dimension") or "")):
        raise FormalV2ContractError("dimension is invalid")
    _decode_public_key(str(manifest.get("custodian_public_key") or ""))
    return normalized


def _validate_run_identity(*, run_id: object, candidate_sha: object) -> tuple[str, str]:
    normalized_run_id = str(run_id or "")
    if not _RUN_ID_RE.fullmatch(normalized_run_id):
        raise FormalV2ContractError("run_id must be v2-holdout-<sha8>-<nnn>")
    normalized_candidate = _require_candidate_sha(candidate_sha)
    if normalized_run_id.split("-")[2] != normalized_candidate[:8]:
        raise FormalV2ContractError("run_id candidate_sha prefix mismatch")
    return normalized_run_id, normalized_candidate


def _validate_outcomes(outcomes: Mapping[str, Any], *, case_count: int) -> dict[str, int]:
    if set(outcomes) != set(OUTCOME_BUCKETS):
        raise FormalV2ContractError(f"outcomes must exactly contain {list(OUTCOME_BUCKETS)}")
    normalized: dict[str, int] = {}
    for bucket in OUTCOME_BUCKETS:
        value = outcomes.get(bucket)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise FormalV2ContractError(f"outcomes.{bucket} must be a non-negative integer")
        normalized[bucket] = value
    if sum(normalized.values()) != case_count:
        raise FormalV2ContractError("outcome denominator must equal the manifest case_count")
    return normalized


def _require_positive_int(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise FormalV2ContractError(f"{field} must be a positive integer")
    return value


def _require_nonnegative_int(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise FormalV2ContractError(f"{field} must be a non-negative integer")
    return value


def _verify_server_receipt_signature(
    receipt: Mapping[str, Any], *, server_public_key: str
) -> dict[str, Any]:
    """Verify the server receipt before touching a private v2 case.

    The HMAC execution ticket is intentionally opaque to the independent
    custodian.  Only the server's pinned Ed25519 receipt establishes that the
    ticket was durably reserved before the private reader can run.
    """

    if set(receipt) != _SERVER_RECEIPT_FIELDS:
        raise FormalV2ContractError("server reservation receipt fields are invalid")
    if receipt.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise FormalV2ContractError("server reservation receipt algorithm is invalid")
    payload = receipt.get("receipt")
    signature = receipt.get("signature")
    embedded_key = receipt.get("public_key")
    if not isinstance(payload, Mapping) or not isinstance(signature, str):
        raise FormalV2ContractError("server reservation receipt is malformed")
    if not isinstance(embedded_key, str) or embedded_key != server_public_key:
        raise FormalV2ContractError("server reservation receipt public key pin mismatch")
    normalized = {str(key): value for key, value in payload.items()}
    if set(normalized) != _SERVER_RECEIPT_PAYLOAD_FIELDS:
        raise FormalV2ContractError("server reservation receipt payload fields are invalid")
    try:
        _decode_public_key(server_public_key).verify(
            base64.b64decode(signature.encode("ascii"), validate=True),
            canonical_json_bytes(normalized),
        )
    except (InvalidSignature, ValueError, UnicodeEncodeError) as exc:
        raise FormalV2ContractError("server reservation receipt signature mismatch") from exc
    if normalized.get("contract_version") != TERMINAL_REPORT_CONTRACT_VERSION:
        raise FormalV2ContractError("server reservation receipt contract is invalid")
    _require_candidate_sha(normalized.get("candidate_sha"))
    for field in (
        "dataset_manifest_sha256",
        "threshold_contract_sha256",
        "runner_sha256",
        "config_sha256",
    ):
        _require_sha256(normalized.get(field), field=field)
    _require_positive_int(normalized.get("case_count"), field="case_count")
    _require_nonnegative_int(
        normalized.get("budget_limit_cny_micros"),
        field="budget_limit_cny_micros",
    )
    logical_limit = _require_nonnegative_int(
        normalized.get("logical_dispatch_limit"),
        field="logical_dispatch_limit",
    )
    physical_limit = _require_nonnegative_int(
        normalized.get("physical_dispatch_limit"),
        field="physical_dispatch_limit",
    )
    if physical_limit > _MAX_V2_PHYSICAL_DISPATCHES or logical_limit > physical_limit:
        raise FormalV2ContractError("server reservation receipt dispatch limits are invalid")
    issued_at = _require_nonnegative_int(
        normalized.get("issued_at_epoch"), field="issued_at_epoch"
    )
    expires_at = _require_nonnegative_int(
        normalized.get("expires_at_epoch"), field="expires_at_epoch"
    )
    if expires_at <= issued_at:
        raise FormalV2ContractError("server reservation receipt expiry is invalid")
    if not str(normalized.get("reservation_id") or "").strip():
        raise FormalV2ContractError("server reservation receipt reservation_id is missing")
    if not str(normalized.get("anchor_id") or "").strip():
        raise FormalV2ContractError("server reservation receipt anchor_id is missing")
    if not str(normalized.get("dataset_id") or "").strip():
        raise FormalV2ContractError("server reservation receipt dataset_id is missing")
    if not str(normalized.get("dataset_version") or "").strip():
        raise FormalV2ContractError("server reservation receipt dataset_version is missing")
    if not str(normalized.get("producer_version") or "").strip():
        raise FormalV2ContractError("server reservation receipt producer_version is missing")
    if not str(normalized.get("candidate_branch") or "").strip():
        raise FormalV2ContractError("server reservation receipt candidate_branch is missing")
    if not str(normalized.get("session_id") or "").strip():
        raise FormalV2ContractError("server reservation receipt session_id is missing")
    if not _SAFE_TRACE_RE.fullmatch(str(normalized.get("dimension") or "")):
        raise FormalV2ContractError("server reservation receipt dimension is invalid")
    return normalized


def validate_server_reservation_receipt(
    receipt: Mapping[str, Any],
    *,
    server_public_key: str,
    expected_candidate_sha: str,
    expected_runner_sha256: str,
) -> dict[str, Any]:
    """Validate all custodian-visible, frozen identity edges.

    This function performs no private-data read and is intentionally usable in
    a physically separate custodian environment.
    """

    payload = _verify_server_receipt_signature(receipt, server_public_key=server_public_key)
    candidate = _require_candidate_sha(expected_candidate_sha)
    runner_sha = _require_sha256(expected_runner_sha256, field="expected_runner_sha256")
    if payload["candidate_sha"] != candidate:
        raise FormalV2ContractError("server reservation receipt candidate_sha mismatch")
    if payload["runner_sha256"] != runner_sha:
        raise FormalV2ContractError("server reservation receipt runner_sha256 mismatch")
    if int(payload["expires_at_epoch"]) < int(datetime.now(UTC).timestamp()):
        raise FormalV2ContractError("server reservation receipt has expired")
    return payload


def _validate_gate_results(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or not value:
        raise FormalV2ContractError("gate_results must be a non-empty list")
    normalized: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != {"name", "required", "passed"}:
            raise FormalV2ContractError("gate_results contain unsafe fields")
        name = str(item.get("name") or "").strip()
        if not _SAFE_TRACE_RE.fullmatch(name):
            raise FormalV2ContractError("gate_results name is invalid")
        if not isinstance(item.get("required"), bool) or not isinstance(item.get("passed"), bool):
            raise FormalV2ContractError("gate_results required/passed must be booleans")
        normalized.append(
            {"name": name, "required": item["required"], "passed": item["passed"]}
        )
    if not any(item["required"] for item in normalized):
        raise FormalV2ContractError("gate_results require at least one required gate")
    return normalized


def _private_case_record(value: object) -> tuple[str, object]:
    if not isinstance(value, Mapping) or set(value) != {"case_ref_sha256", "payload"}:
        raise FormalV2ContractError("private case reader record contract is invalid")
    return _require_sha256(value.get("case_ref_sha256"), field="case_ref_sha256"), value["payload"]


def _executor_result(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping) or set(value) != {
        "outcome",
        "actual_cost_cny_micros",
        "logical_dispatches",
        "physical_dispatches",
    }:
        raise FormalV2ContractError("candidate executor result contract is invalid")
    outcome = str(value.get("outcome") or "")
    if outcome not in OUTCOME_BUCKETS:
        raise FormalV2ContractError("candidate executor outcome is invalid")
    actual_cost = _require_nonnegative_int(
        value.get("actual_cost_cny_micros"), field="actual_cost_cny_micros"
    )
    logical = _require_nonnegative_int(
        value.get("logical_dispatches"), field="logical_dispatches"
    )
    physical = _require_nonnegative_int(
        value.get("physical_dispatches"), field="physical_dispatches"
    )
    if physical < logical:
        raise FormalV2ContractError("candidate executor dispatch counters are invalid")
    return {
        "outcome": outcome,
        "actual_cost_cny_micros": actual_cost,
        "logical_dispatches": logical,
        "physical_dispatches": physical,
    }


def _make_importable_terminal_report(
    *,
    receipt: Mapping[str, Any],
    run_id: str,
    input_sha256: str,
    trace_id: str,
    outcomes: Mapping[str, int],
    gate_results: list[dict[str, object]],
    actual_cost_cny_micros: int,
    logical_dispatches: int,
    physical_dispatches: int,
    signing_key: Ed25519PrivateKey,
) -> dict[str, Any]:
    checked_run_id, checked_candidate = _validate_run_identity(
        run_id=run_id, candidate_sha=receipt["candidate_sha"]
    )
    if not _SAFE_TRACE_RE.fullmatch(trace_id):
        raise FormalV2ContractError("trace_id is invalid")
    base: dict[str, Any] = {
        "contract_version": TERMINAL_REPORT_CONTRACT_VERSION,
        "reservation_id": receipt["reservation_id"],
        "run_id": checked_run_id,
        "candidate_sha": checked_candidate,
        "candidate_branch": receipt["candidate_branch"],
        "session_id": receipt["session_id"],
        "dataset_id": receipt["dataset_id"],
        "dataset_version": receipt["dataset_version"],
        "dataset_manifest_sha256": receipt["dataset_manifest_sha256"],
        "threshold_contract_sha256": receipt["threshold_contract_sha256"],
        "runner_sha256": receipt["runner_sha256"],
        "producer_version": receipt["producer_version"],
        "config_sha256": receipt["config_sha256"],
        "input_sha256": input_sha256,
        "trace_id": trace_id,
        "dimension": receipt["dimension"],
        "outcomes": dict(outcomes),
        "denominator": receipt["case_count"],
        "case_total": receipt["case_count"],
        "gate_results": gate_results,
        "actual_cost_cny_micros": actual_cost_cny_micros,
        "logical_dispatches": logical_dispatches,
        "physical_dispatches": physical_dispatches,
    }
    report_sha = canonical_sha256(base)
    canonical = {**base, "report_sha256": report_sha}
    signature = base64.b64encode(signing_key.sign(canonical_json_bytes(canonical))).decode(
        "ascii"
    )
    report = {**canonical, "signature": signature}
    if set(report) != FORMAL_V2_TERMINAL_REPORT_FIELDS:  # defensive regression guard
        raise FormalV2ContractError("terminal report fields are invalid")
    return report


def execute_private_holdout(
    *,
    reservation_receipt: Mapping[str, Any],
    execution_ticket: str,
    server_public_key: str,
    expected_candidate_sha: str,
    expected_runner_sha256: str,
    run_id: str,
    private_case_reader: Callable[[], Iterable[Mapping[str, object]]],
    candidate_executor: Callable[[object, str], Mapping[str, object]],
    custodian_signing_key: Ed25519PrivateKey,
    trace_id: str,
    gate_results: list[dict[str, object]],
) -> dict[str, Any]:
    """Run a private v2 holdout after reservation verification only.

    ``private_case_reader`` and the executor are injected by the separate
    custodian environment.  No private case ID, answer, input or response is
    serialized into the returned report.  There is intentionally no retry;
    an executor exception becomes one ``aborted`` outcome so each frozen case
    still contributes to the six-bucket denominator.
    """

    receipt = validate_server_reservation_receipt(
        reservation_receipt,
        server_public_key=server_public_key,
        expected_candidate_sha=expected_candidate_sha,
        expected_runner_sha256=expected_runner_sha256,
    )
    opaque_ticket = str(execution_ticket or "").strip()
    if not opaque_ticket or len(opaque_ticket) > 4096:
        raise FormalV2ContractError("execution_ticket is missing or unsafe")
    if not isinstance(custodian_signing_key, Ed25519PrivateKey):
        raise FormalV2ContractError("custodian_signing_key is required")
    normalized_gates = _validate_gate_results(gate_results)
    try:
        private_cases = list(private_case_reader())
    except Exception as exc:
        raise FormalV2ContractError("private case reader failed after reservation") from exc
    if len(private_cases) != int(receipt["case_count"]):
        raise FormalV2ContractError("private case reader count differs from frozen receipt")

    case_refs: list[str] = []
    outcomes = {bucket: 0 for bucket in OUTCOME_BUCKETS}
    cost = logical = physical = 0
    limits_exceeded = False
    for raw_case in private_cases:
        case_ref, payload = _private_case_record(raw_case)
        if case_ref in case_refs:
            raise FormalV2ContractError("private case reader returned duplicate case reference")
        case_refs.append(case_ref)
        # Stop before another executor invocation after either durable dispatch
        # limit has been reached.  This preserves the frozen denominator while
        # ensuring a custodian runner cannot begin an extra provider call.
        if (
            limits_exceeded
            or logical >= int(receipt["logical_dispatch_limit"])
            or physical >= int(receipt["physical_dispatch_limit"])
        ):
            limits_exceeded = True
            outcomes["aborted"] += 1
            continue
        try:
            result = _executor_result(candidate_executor(payload, opaque_ticket))
        except Exception:
            # Never preserve an exception string: it may contain a model
            # output, case text, endpoint, or credential fragment.
            outcomes["aborted"] += 1
            continue
        outcomes[str(result["outcome"])] += 1
        cost += int(result["actual_cost_cny_micros"])
        logical += int(result["logical_dispatches"])
        physical += int(result["physical_dispatches"])
        if (
            cost > int(receipt["budget_limit_cny_micros"])
            or logical > int(receipt["logical_dispatch_limit"])
            or physical > int(receipt["physical_dispatch_limit"])
        ):
            limits_exceeded = True
    if limits_exceeded:
        normalized_gates.append(
            {"name": "reservation_limits", "required": True, "passed": False}
        )
    normalized_outcomes = _validate_outcomes(
        outcomes, case_count=int(receipt["case_count"])
    )
    input_sha = canonical_sha256({"case_ref_sha256s": case_refs})
    return _make_importable_terminal_report(
        receipt=receipt,
        run_id=run_id,
        input_sha256=input_sha,
        trace_id=trace_id,
        outcomes=normalized_outcomes,
        gate_results=normalized_gates,
        actual_cost_cny_micros=cost,
        logical_dispatches=logical,
        physical_dispatches=physical,
        signing_key=custodian_signing_key,
    )


def verify_importable_terminal_report(
    report: Mapping[str, Any],
    *,
    reservation_receipt: Mapping[str, Any],
    server_public_key: str,
    custodian_public_key: str,
) -> dict[str, Any]:
    """Verify the exact terminal shape before it crosses into the server.

    It is a custodian-side smoke guard; the server independently verifies the
    same signature and rechecks the durable reservation on import.
    """

    payload = _verify_server_receipt_signature(
        reservation_receipt, server_public_key=server_public_key
    )
    if set(report) != FORMAL_V2_TERMINAL_REPORT_FIELDS:
        raise FormalV2ContractError("terminal report fields are invalid")
    unsigned = {key: value for key, value in report.items() if key not in {"report_sha256", "signature"}}
    report_sha = canonical_sha256(unsigned)
    if report.get("report_sha256") != report_sha:
        raise FormalV2ContractError("terminal report hash mismatch")
    canonical = {**unsigned, "report_sha256": report_sha}
    try:
        _decode_public_key(custodian_public_key).verify(
            base64.b64decode(str(report.get("signature") or "").encode("ascii"), validate=True),
            canonical_json_bytes(canonical),
        )
    except (InvalidSignature, ValueError, UnicodeEncodeError) as exc:
        raise FormalV2ContractError("terminal report signature mismatch") from exc
    expected = {
        "reservation_id": payload["reservation_id"],
        "candidate_sha": payload["candidate_sha"],
        "candidate_branch": payload["candidate_branch"],
        "session_id": payload["session_id"],
        "dataset_id": payload["dataset_id"],
        "dataset_version": payload["dataset_version"],
        "dataset_manifest_sha256": payload["dataset_manifest_sha256"],
        "threshold_contract_sha256": payload["threshold_contract_sha256"],
        "runner_sha256": payload["runner_sha256"],
        "producer_version": payload["producer_version"],
        "config_sha256": payload["config_sha256"],
        "dimension": payload["dimension"],
    }
    if any(report.get(key) != value for key, value in expected.items()):
        raise FormalV2ContractError("terminal report receipt binding mismatch")
    _validate_run_identity(run_id=report.get("run_id"), candidate_sha=payload["candidate_sha"])
    if report.get("denominator") != payload["case_count"] or report.get("case_total") != payload["case_count"]:
        raise FormalV2ContractError("terminal report denominator mismatch")
    outcomes = report.get("outcomes")
    if not isinstance(outcomes, Mapping):
        raise FormalV2ContractError("terminal report outcomes are invalid")
    _validate_outcomes(outcomes, case_count=int(payload["case_count"]))
    _validate_gate_results(report.get("gate_results"))
    _require_sha256(report.get("input_sha256"), field="input_sha256")
    if not _SAFE_TRACE_RE.fullmatch(str(report.get("trace_id") or "")):
        raise FormalV2ContractError("terminal report trace_id is invalid")
    cost = _require_nonnegative_int(report.get("actual_cost_cny_micros"), field="actual_cost_cny_micros")
    logical = _require_nonnegative_int(report.get("logical_dispatches"), field="logical_dispatches")
    physical = _require_nonnegative_int(report.get("physical_dispatches"), field="physical_dispatches")
    if (
        physical < logical
        or logical > int(payload["logical_dispatch_limit"])
        or physical > int(payload["physical_dispatch_limit"])
    ):
        raise FormalV2ContractError("terminal report dispatch totals are invalid")
    if cost > int(payload["budget_limit_cny_micros"]):
        raise FormalV2ContractError("terminal report exceeds reservation budget")
    return dict(report)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FormalV2ContractError(f"cannot read JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise FormalV2ContractError("JSON root must be an object")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate private v2 holdout public contracts")
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = validate_public_manifest(_read_json(args.manifest))
    except FormalV2ContractError as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"status": "valid", "manifest_sha256": canonical_sha256(manifest)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI boundary
    raise SystemExit(main())
