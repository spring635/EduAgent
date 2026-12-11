"""Two-dimensional evidence matrix generator.

Matrix axes (frozen in docs/designs/stage13-evaluation-baseline.md section 6):
- rows: execution mode full set
- columns: provider role x participant authenticity
Every combination that is not backed by evidence reports 'unmeasured';
real_provider and human_learner cells must never be fabricated as passed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from evals.config import (
    EXECUTION_MODES,
    PARTICIPANT_AUTHENTICITY,
    PROVIDER_ROLES,
)

MATRIX_CONTRACT_VERSION = "eduagent.evidence-matrix.v1"
FORMAL_PROVIDER_GATE_REF = "FORMAL_PROVIDER_GATE=FORMAL_BLOCKED"


@dataclass(frozen=True)
class MatrixCell:
    execution_mode: str
    provider_role: str
    participant_authenticity: str
    sample_count: int = 0
    passed: int = 0
    failed: int = 0
    timeout: int = 0
    fallback: int = 0
    aborted: int = 0
    status: str = "unmeasured"
    evidence_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_mode": self.execution_mode,
            "provider_role": self.provider_role,
            "participant_authenticity": self.participant_authenticity,
            "sample_count": self.sample_count,
            "passed": self.passed,
            "failed": self.failed,
            "timeout": self.timeout,
            "fallback": self.fallback,
            "aborted": self.aborted,
            "denominator": (
                self.passed + self.failed + self.timeout + self.fallback + self.aborted
            ),
            "status": self.status,
            "evidence_path": self.evidence_path,
        }


def _default_status(mode: str, role: str, participant: str) -> str:
    if mode == "real_provider":
        return "unmeasured"
    if participant == "human_learner":
        return "unmeasured"
    if participant == "simulated_student" and mode == "offline_rule":
        return "unmeasured"  # simulated students require provider evidence
    return "not_applicable"


def build_empty_matrix() -> list[MatrixCell]:
    """Full grid: every execution mode x provider role x participant authenticity."""
    cells: list[MatrixCell] = []
    for mode in sorted(EXECUTION_MODES):
        for role in sorted(PROVIDER_ROLES):
            for participant in sorted(PARTICIPANT_AUTHENTICITY):
                cells.append(
                    MatrixCell(
                        execution_mode=mode,
                        provider_role=role,
                        participant_authenticity=participant,
                        status=_default_status(mode, role, participant),
                    )
                )
    return cells


def build_matrix(
    evidence_cells: Iterable[MatrixCell] = (),
    *,
    evidence_paths: Mapping[tuple[str, str, str], str] | None = None,
) -> dict[str, Any]:
    """Merge supplied evidence cells into the full grid.

    Missing evidence stays 'unmeasured' (never invented). real_provider rows
    always carry the FORMAL_PROVIDER_GATE reference.
    """
    merged: dict[tuple[str, str, str], MatrixCell] = {
        (c.execution_mode, c.provider_role, c.participant_authenticity): c
        for c in build_empty_matrix()
    }
    for cell in evidence_cells:
        key = (cell.execution_mode, cell.provider_role, cell.participant_authenticity)
        merged[key] = cell
    paths = evidence_paths or {}
    rows: list[dict[str, Any]] = []
    for (mode, role, participant), cell in sorted(merged.items()):
        payload = cell.to_dict()
        payload["evidence_path"] = paths.get((mode, role, participant), "")
        if mode == "real_provider":
            # Never keep counts on a real_provider row: without independent
            # authorization the cell must read as pure "unmeasured".
            payload["status"] = "unmeasured"
            payload["sample_count"] = 0
            payload["passed"] = 0
            payload["failed"] = 0
            payload["timeout"] = 0
            payload["fallback"] = 0
            payload["aborted"] = 0
            payload["denominator"] = 0
            payload["gate_ref"] = FORMAL_PROVIDER_GATE_REF
        rows.append(payload)
    return {
        "contract_version": MATRIX_CONTRACT_VERSION,
        "frozen_axes": {
            "execution_modes": sorted(EXECUTION_MODES),
            "provider_roles": sorted(PROVIDER_ROLES),
            "participant_authenticity": sorted(PARTICIPANT_AUTHENTICITY),
        },
        "rows": rows,
        "unmeasured_explanation": (
            "real_provider and human_learner evidence require independent "
            "authorization / a fresh Session / human study design; cells "
            "without evidence are reported as unmeasured, never as passed."
        ),
    }


def write_matrix(matrix: Mapping[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        json.dump(matrix, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return target


def render_matrix_markdown(matrix: Mapping[str, Any]) -> str:
    lines = ["# 二维证据矩阵（执行方式 × Provider 角色 × 参与者真实性）", ""]
    lines.append(
        "说明：`real_provider` 与 `human_learner` 证据需独立授权/新 Session/"
        "真人研究设计；无证据单元格一律显示 `unmeasured`，不得伪装为通过。"
    )
    lines.append("")
    lines.append("| 执行方式 | Provider 角色 | 参与者真实性 | 样本 | 通过 | 失败 | 超时 | fallback | 中止 | 状态 | 证据路径 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for row in matrix["rows"]:
        lines.append(
            f"| {row['execution_mode']} | {row['provider_role']} | "
            f"{row['participant_authenticity']} | {row['sample_count']} | "
            f"{row['passed']} | {row['failed']} | {row['timeout']} | "
            f"{row['fallback']} | {row['aborted']} | {row['status']} | "
            f"{row.get('evidence_path', '')} |"
        )
    lines.append("")
    lines.append("## 门禁引用")
    lines.append("")
    lines.append(f"- {FORMAL_PROVIDER_GATE_REF}")
    return "\n".join(lines)


def write_matrix_markdown(matrix: Mapping[str, Any], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_matrix_markdown(matrix), encoding="utf-8")
    return target
