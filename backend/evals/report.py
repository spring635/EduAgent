"""Stage 13 evaluation harness — reproducible reports (JSON + Markdown)."""

from __future__ import annotations

import json
import hashlib
import hmac
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from evals.config import FROZEN_CONTRACT_VERSION, FROZEN_DATE, FROZEN_METRICS
from evals.datasets import EvaluationSet
from evals.metrics import MetricResult, metrics_to_dict

UNMEASURED = "unmeasured"
TEST_EVIDENCE_SIGNATURE_ALGORITHM = "hmac-sha256-test-only"


def canonical_report_sha256(report: Mapping[str, Any]) -> str:
    """Hash a report without its self-referential checksum field."""
    unsigned = {
        key: value
        for key, value in report.items()
        if key not in {"report_sha256", "evidence_signature"}
    }
    encoded = json.dumps(
        unsigned,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def evidence_attestation_signature(report: Mapping[str, Any], signing_key: str) -> str:
    """Create a test-only HMAC over an otherwise immutable report document."""
    unsigned = {key: value for key, value in report.items() if key != "evidence_signature"}
    encoded = json.dumps(
        unsigned,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(signing_key.encode("utf-8"), encoded, hashlib.sha256).hexdigest()


def attach_test_evidence_attestation(
    report: dict[str, Any], signing_key: str
) -> dict[str, Any]:
    """Attach the only attestation accepted by the offline test importer."""
    if report.get("report_sha256") != canonical_report_sha256(report):
        raise ValueError("report_sha256 mismatch; refusing to attest mutable evidence")
    report["evidence_signature_algorithm"] = TEST_EVIDENCE_SIGNATURE_ALGORITHM
    # The algorithm is part of the checksum contract, so setting it changes the hash.
    report["report_sha256"] = canonical_report_sha256(report)
    report["evidence_signature"] = evidence_attestation_signature(report, signing_key)
    return report


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_report(
    *,
    dataset: EvaluationSet,
    split: str,
    dimension: str,
    execution_mode: str,
    provider_role: str,
    participant_authenticity: str,
    data_scope: str,
    run_id: str,
    metrics: Mapping[str, MetricResult],
    outcomes: Mapping[str, int],
    trace_id: str | None,
    report_path: str | Path,
    failed_cases: list[dict[str, Any]],
    gate_failures: list[dict[str, Any]],
    case_total: int,
    status: str,
    provenance: Mapping[str, Any],
) -> dict[str, Any]:
    """Assemble the reproducible report document (single source of truth)."""
    metric_payload = metrics_to_dict(metrics)
    report = {
        "contract_version": "eduagent.eval-report.v2",
        "config_contract_version": FROZEN_CONTRACT_VERSION,
        "config_frozen_date": FROZEN_DATE,
        "run_id": run_id,
        "dataset_id": dataset.dataset_id,
        "dataset_version": dataset.dataset_version,
        "dataset_sha256": dataset.sha256,
        "split": split,
        "dimension": dimension,
        "truth_quadrants": {
            "execution_mode": execution_mode,
            "provider_role": provider_role,
            "participant_authenticity": participant_authenticity,
            "data_scope": data_scope,
        },
        "outcomes": dict(outcomes),
        "denominator": sum(outcomes.values()),
        "case_total": case_total,
        "metrics": metric_payload,
        "failed_cases": failed_cases,
        "gate_failures": gate_failures,
        "trace_id": trace_id,
        "report_path": str(report_path),
        "status": status,
        "provenance": dict(provenance),
        "evidence_signature_algorithm": TEST_EVIDENCE_SIGNATURE_ALGORITHM,
        "generated_at": _utc_now(),
        "unmeasured_explanation": (
            "Metrics reported as 'unmeasured' lack the required evidence "
            "(real provider / human learner / formal chain) and MUST NOT be "
            "claimed as passed."
        ),
    }
    report["report_sha256"] = canonical_report_sha256(report)
    return report


def write_json_report(report: Mapping[str, Any], path: str | Path) -> Path:
    expected_hash = canonical_report_sha256(report)
    if report.get("report_sha256") != expected_hash:
        raise ValueError("report_sha256 mismatch; refusing to write mutable evidence")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return target


def _render_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return f"{value:.4f}" if isinstance(value, float) else str(value)


def render_markdown(report: Mapping[str, Any]) -> str:
    lines: list[str] = []
    tq = report["truth_quadrants"]
    lines.append(f"# Stage 13 评测报告（run {report['run_id']}）")
    lines.append("")
    lines.append(f"- 数据集：`{report['dataset_id']}` v{report['dataset_version']}")
    lines.append(f"- 数据集 SHA-256：`{report['dataset_sha256']}`")
    lines.append(f"- split：`{report['split']}`；维度：`{report['dimension']}`")
    lines.append(
        "- 真值四维："
        f"execution_mode=`{tq['execution_mode']}`，provider_role=`{tq['provider_role']}`，"
        f"participant_authenticity=`{tq['participant_authenticity']}`，"
        f"data_scope=`{tq['data_scope']}`"
    )
    lines.append(f"- 生成时间：`{report['generated_at']}`")
    lines.append("")
    lines.append("## 结果统计")
    lines.append("")
    lines.append("| outcome | 数量 |")
    lines.append("|---|---|")
    for bucket, count in sorted(report["outcomes"].items()):
        lines.append(f"| {bucket} | {count} |")
    lines.append(f"| **denominator** | **{report['denominator']}** |")
    lines.append("")
    lines.append("## 指标")
    lines.append("")
    lines.append("| 指标 | 值 | 分母 | 门禁 | 说明 |")
    lines.append("|---|---|---|---|---|")
    for name, payload in sorted(report["metrics"].items()):
        gate = payload.get("gate_passed")
        gate_text = (
            "PASS" if gate is True else ("FAIL" if gate is False else "未测量/NA")
        )
        lines.append(
            f"| {name} | {_render_value(payload['value'])} | "
            f"{payload['denominator']} | {gate_text} | {payload.get('reason', '')} |"
        )
    lines.append("")
    lines.append("## 失败案例")
    lines.append("")
    if report["failed_cases"]:
        for item in report["failed_cases"]:
            lines.append(f"- `{item.get('case_id')}`：{item.get('reason')}")
    else:
        lines.append("- （无失败案例或本运行不输出案例明细）")
    lines.append("")
    lines.append("## 不可宣称说明")
    lines.append("")
    lines.append(report["unmeasured_explanation"])
    return "\n".join(lines)


def write_markdown_report(report: Mapping[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(report), encoding="utf-8")
    return target
