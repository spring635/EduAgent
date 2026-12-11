"""Stage 11A decision 真值标签测试。

覆盖（docs/designs/stage11a-truth-label-matrix.md §3.1-3.2）：
- 规则路径 arbitrate_generation_decision：execution_mode=offline_rule、
  provider_role=none、collaboration_mode=rule_derived、data_scope 继承、
  truth_label 非空；source 保持 rules（向后兼容）；
- 单 LLM 综合成功：execution_mode=real_provider、provider_role=generation、
  collaboration_mode=single_llm_synthesis；
- LLM 普通异常兜底：execution_mode=fallback、collaboration_mode=rule_derived；
- LLM 合同失败兜底（rule_fallback）：execution_mode=fallback；
- 旧数据兼容：缺新字段的 dict 经 DecisionResponse.model_validate 以默认值补齐。

运行：python -m pytest tests/test_decision_truth_label.py -q
"""

from __future__ import annotations

import json
from copy import deepcopy

from app.agents.decision_agent import DecisionAgent, arbitrate_generation_decision
from app.schemas.decision import DecisionResponse


def _minimal_llm_decision() -> dict[str, object]:
    return {
        "scores": [
            {
                "agent_key": "planning",
                "agent_name": "规划 Agent",
                "dimensions": {"structure": 0.8},
                "overall_score": 0.8,
                "rationale": "结构完整。",
            }
        ],
        "disputes": [],
        "votes": [
            {
                "agent_key": "planning",
                "agent_name": "规划 Agent",
                "vote": "approve",
                "vote_label": "通过",
                "reason": "结构完整。",
                "confidence": 0.8,
            }
        ],
        "arbitration": {
            "final_action": "start_learning",
            "action_label": "开始学习",
            "reason": "各 Agent 结论一致。",
            "rule_basis": ["质量通过"],
            "evidence": ["规划结构完整"],
            "quality_status": "passed",
            "can_start_learning": True,
        },
        "collaboration_summary": "规划与审核结论一致。",
    }


def test_rule_path_truth_labels() -> None:
    result = arbitrate_generation_decision(
        {"raw_learning_goal": "理解 RAG 并跑通最小 Demo"}
    )
    # 向后兼容：source 不变
    assert result["source"] == "rules"
    # 11A 真值四维 + 协同形态
    assert result["execution_mode"] == "offline_rule"
    assert result["provider_role"] == "none"
    assert result["collaboration_mode"] == "rule_derived"
    assert result["data_scope"] == "demo"  # 默认 demo
    assert result["truth_label"] == "规则推导·协同决策记录"
    assert result["formal_gate_refs"] == []
    assert result["fallback_used"] is False


def test_rule_path_inherits_data_scope() -> None:
    result = arbitrate_generation_decision(
        {"raw_learning_goal": "x", "data_scope": "formal"}
    )
    assert result["data_scope"] == "formal"


def test_llm_success_path_truth_labels() -> None:
    payload = deepcopy(_minimal_llm_decision())

    async def fake_chat(**_kwargs):
        return json.dumps(payload, ensure_ascii=False)

    result = DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
        {"raw_learning_goal": "x", "data_scope": "formal"}
    )
    assert result["source"] == "llm"
    assert result["execution_mode"] == "real_provider"
    assert result["provider_role"] == "generation"
    assert result["collaboration_mode"] == "single_llm_synthesis"
    assert result["data_scope"] == "formal"
    assert result["formal_gate_refs"] == ["REAL_LLM"]
    assert result["truth_label"] == "单模型综合·协同决策记录"


def test_llm_plain_failure_falls_back_to_fallback_label() -> None:
    async def fake_chat(**_kwargs):
        raise RuntimeError("transport down")

    result = DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
        {"raw_learning_goal": "x"}
    )
    assert result["source"] == "fallback"
    assert result["execution_mode"] == "fallback"
    assert result["provider_role"] == "none"
    assert result["collaboration_mode"] == "rule_derived"
    assert result["fallback_used"] is True
    assert result["truth_label"] == "规则推导·异常兜底"


def test_llm_contract_failure_rule_fallback_label() -> None:
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "无依据争议",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {},
            "decision": "等待证据。",
            "evidence": [],
        }
    ]

    async def fake_chat(**_kwargs):
        return json.dumps(payload, ensure_ascii=False)

    result = DecisionAgent(llm_chat=fake_chat, use_llm=True).decide({})
    assert result["source"] == "rule_fallback"
    assert result["execution_mode"] == "fallback"
    assert result["collaboration_mode"] == "rule_derived"
    assert result["decision_status"] == "unresolved"
    assert result["truth_label"] == "规则推导·合同失败兜底"


def test_legacy_output_without_truth_fields_is_readable() -> None:
    """旧 AgentLog 中的 decision dict 缺新字段：默认值补齐，不抛错。"""
    legacy = deepcopy(_minimal_llm_decision())
    legacy["source"] = "rules"
    parsed = DecisionResponse.model_validate(legacy)
    assert parsed.execution_mode == "offline_rule"
    assert parsed.provider_role == "none"
    assert parsed.data_scope == "demo"
    assert parsed.collaboration_mode == "rule_derived"
    assert parsed.formal_gate_refs == []
    assert parsed.truth_label == ""
