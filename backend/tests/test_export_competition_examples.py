"""Sanitisation rules for versioned competition evidence examples."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import export_competition_examples as exporter


def _example() -> dict[str, object]:
    return {
        "run": {
            "session_id": "competition-local-abc123",
            "content_source": "real_llm",
            "execution_mode": "live",
            "data_scope": "demo",
            "formal_gate": "NOT_VERIFIED",
            "provider_dispatches": 15,
            "actual_cost_cny_micros": 1_234_567,
        },
        "profile": {
            "profile_id": "competition-rag-beginner-v1",
            "persona": "beginner_student",
            "synthetic_fixture": True,
        },
        "knowledge": {
            "knowledge_base_id": "eduagent-competition-rag-demo",
            "canonical_chunk_ids": ["chunk-1", "chunk-2"],
        },
        "multi_agent": {
            "state": "FINALIZED",
            "execution_mode": "real_provider",
            "provider_role": "generation",
            "decision_summary": "reviewed evidence-grounded course plan",
        },
        "resources": {
            "lecture": {"title": "RAG 基础"},
            "practice": {"title": "最小 FastAPI 服务"},
            "assessment": {"title": "分阶测试"},
            "learning_path": {"title": "学习路径"},
        },
        "feedback": {"projection_status": "projected", "recommendation": "复习检索评估"},
        "metrics": {
            "hallucination_rate": "not_measured",
            "difficulty_match_rate": "not_measured",
            "core_knowledge_coverage_rate": "not_measured",
        },
    }


def test_export_writes_redacted_canonical_example_and_manifest(tmp_path: Path) -> None:
    output = exporter.export_competition_example(
        output_dir=tmp_path,
        example=_example(),
    )

    written = json.loads((tmp_path / "competition-local-abc123.json").read_text(encoding="utf-8"))
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert written["run"]["formal_gate"] == "NOT_VERIFIED"
    assert written["profile"]["synthetic_fixture"] is True
    assert output["sha256"] == manifest["examples"][0]["sha256"]
    assert "raw_prompt" not in json.dumps(written, ensure_ascii=False)


@pytest.mark.parametrize(
    ("path", "value", "reason"),
    [
        (("run", "content_source"), "rule_fallback", "competition_example_not_real_llm"),
        (("run", "formal_gate"), "PASS", "competition_example_formal_gate_invalid"),
        (("multi_agent", "execution_mode"), "offline_rule", "competition_example_multi_agent_not_real_provider"),
        (("metrics", "hallucination_rate"), "4%", "competition_example_unmeasured_metric_required"),
    ],
)
def test_export_rejects_misleading_claims(
    tmp_path: Path,
    path: tuple[str, str],
    value: object,
    reason: str,
) -> None:
    example = _example()
    example[path[0]][path[1]] = value  # type: ignore[index]

    with pytest.raises(exporter.CompetitionExampleRejected, match=reason):
        exporter.export_competition_example(output_dir=tmp_path, example=example)


def test_export_rejects_sensitive_or_raw_provider_fields(tmp_path: Path) -> None:
    example = _example()
    example["raw_prompt"] = "do not persist"

    with pytest.raises(exporter.CompetitionExampleRejected, match="competition_example_sensitive_field"):
        exporter.export_competition_example(output_dir=tmp_path, example=example)
