import json
from copy import deepcopy

import pytest

from app.agents.decision_agent import DecisionAgent
from app.agents.decision_agent import DecisionAgentError
from app.agents.decision_agent import DecisionMissingRequiredMaterialsError
from app.agents.decision_agent import arbitrate_generation_decision
from app.agents.decision_agent import parse_decision_response
from app.services import llm_service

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


def _decision_metadata_for_payload(payload: dict[str, object]) -> dict[str, object]:
    traces: list[dict[str, object]] = [{"attempt_count": 1, "repair_count": 0}]
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        try:
            parse_decision_response(json.dumps(payload, ensure_ascii=False))
        except DecisionAgentError:
            pass
    finally:
        llm_service.reset_llm_trace_collection(token)
    return traces[0]["structured_output_metadata"]


@pytest.mark.parametrize(
    ("decision", "evidence", "expected_status", "expected_type"),
    [
        (None, [], "failed", "null"),
        ("", [], "failed", "string"),
        ("   ", [], "failed", "string"),
        (["not a decision"], [], "failed", "list"),
        ({"invalid": True}, [], "failed", "object"),
    ],
)
def test_decision_contract_observability_records_blank_and_type_failures(
    decision: object,
    evidence: list[object],
    expected_status: str,
    expected_type: str,
):
    payload = deepcopy(_minimal_llm_decision())
    dispute: dict[str, object] = {"topic": "contract", "evidence": evidence}
    dispute["decision"] = decision
    payload["disputes"] = [dispute]

    metadata = _decision_metadata_for_payload(payload)

    assert metadata["validation_status"] == expected_status
    assert metadata["repair_supported"] is True
    assert metadata["repair_eligible"] is False
    assert metadata["repair_requested"] is False
    assert metadata["repair_budget_authorized"] is False
    assert metadata["repair_dispatch_attempted"] is False
    assert metadata["repair_dispatch_observed"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "not_requested"
    record = metadata["decision_shape"]["disputes"][0]
    assert record["decision_before_type"] == expected_type
    assert record["normalizer_transformations"] == []
    assert record["topic_present"] is True
    assert record["topic_type"] == "string"
    assert record["evidence_present"] is True
    assert record["evidence_type"] == "list"
    assert metadata["decision_shape"]["metadata_utf8_bytes"] <= metadata[
        "decision_shape"
    ]["metadata_utf8_cap"]


def test_decision_contract_observability_records_overlong_decision_shape():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "contract",
            "severity": "medium",
            "decision": "x" * 81,
            "participants": ["planning"],
            "opinions": {"planning": "recorded opinion"},
            "evidence": ["recorded evidence"],
        }
    ]

    metadata = _decision_metadata_for_payload(payload)

    assert metadata["validation_status"] == "passed"
    assert metadata["decision_shape"]["disputes"][0]["decision_before_length"] == 81


def test_decision_contract_observability_records_missing_decision_transition():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [{"topic": "contract", "evidence": ["safe-id"]}]

    metadata = _decision_metadata_for_payload(payload)

    record = metadata["decision_shape"]["disputes"][0]
    assert metadata["validation_status"] == "failed"
    assert record["decision_raw_type"] == "missing"
    assert record["normalizer_created_field"] is False
    assert record["normalizer_transformations"] == []
    assert metadata["repair_decision_reason"] == "not_requested"


def test_decision_contract_observability_records_normal_valid_output():
    metadata = _decision_metadata_for_payload(_minimal_llm_decision())

    assert metadata["validation_status"] == "passed"
    assert metadata["decision_shape"]["disputes"] == []


def test_decision_contract_observability_records_resolution_alias_without_content():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "contract",
            "severity": "medium",
            "resolution": "use the recorded resolution",
            "participants": ["planning"],
            "opinions": {"planning": "recorded opinion"},
            "evidence": ["recorded evidence"],
        }
    ]

    metadata = _decision_metadata_for_payload(payload)

    assert metadata["validation_status"] == "passed"
    record = metadata["decision_shape"]["disputes"][0]
    assert record["decision_source_field"] == "resolution"
    assert record["normalizer_transformations"] == ["copy_alias:resolution"]


def test_decision_contract_observability_never_retains_dispute_text():
    canary = "FullLive-Decision-Only!"
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": canary,
            "decision": canary,
            "evidence": [canary],
        }
    ]

    metadata = _decision_metadata_for_payload(payload)

    assert canary not in json.dumps(metadata, ensure_ascii=False, sort_keys=True)


@pytest.mark.parametrize(
    ("field", "value", "remove"),
    [
        ("scores", None, True),
        ("scores", [], False),
        ("disputes", None, True),
        ("votes", None, True),
        ("votes", [], False),
    ],
)
def test_parse_decision_response_requires_explicit_nonempty_scores_and_votes(
    field: str,
    value: object,
    remove: bool,
):
    payload = deepcopy(_minimal_llm_decision())
    if remove:
        payload.pop(field)
    else:
        payload[field] = value

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


@pytest.mark.parametrize(
    "mutation",
    [
        ("scores", 0, "agent_key"),
        ("votes", 0, "vote_label"),
        ("arbitration", None, "final_action"),
        (None, None, "collaboration_summary"),
    ],
)
def test_parse_decision_response_rejects_blank_semantic_fields(
    mutation: tuple[str | None, int | None, str],
):
    container, index, field = mutation
    payload = deepcopy(_minimal_llm_decision())
    if container is None:
        payload[field] = "   "
    elif index is None:
        payload[container][field] = "   "
    else:
        payload[container][index][field] = "   "

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


def test_parse_decision_response_rejects_blank_score_rationale_without_fabrication():
    payload = deepcopy(_minimal_llm_decision())
    payload["scores"][0]["rationale"] = "   "

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))
    assert exc_info.value.validation_metadata["field_paths"] == [
        "scores.0.rationale"
    ]


def test_parse_decision_response_rejects_blank_vote_reason_without_fabrication():
    payload = deepcopy(_minimal_llm_decision())
    payload["votes"][0]["reason"] = "   "

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))
    assert exc_info.value.validation_metadata["field_paths"] == ["votes.0.reason"]


def test_parse_decision_response_rejects_blank_vote_reason_without_valid_vote():
    payload = deepcopy(_minimal_llm_decision())
    payload["votes"][0]["vote"] = "unknown_vote"
    payload["votes"][0]["reason"] = "   "

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rule_basis", ["   "]),
        ("evidence", ["   "]),
    ],
)
def test_parse_decision_response_rejects_explicit_blank_arbitration_evidence(
    field: str,
    value: object,
):
    payload = deepcopy(_minimal_llm_decision())
    payload["arbitration"][field] = value

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


def test_parse_decision_response_rejects_missing_arbitration_evidence_without_derivation():
    payload = deepcopy(_minimal_llm_decision())
    payload["arbitration"].pop("rule_basis")
    payload["arbitration"].pop("evidence")

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))
    assert exc_info.value.validation_metadata["field_paths"] == [
        "arbitration.rule_basis"
    ]


def test_parse_decision_response_rejects_blank_arbitration_reason_without_derivation():
    payload = deepcopy(_minimal_llm_decision())
    payload["arbitration"]["reason"] = "   "

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))
    assert exc_info.value.validation_metadata["field_paths"] == ["arbitration.reason"]


def test_parse_decision_response_rejects_blank_arbitration_reason_without_basis():
    payload = deepcopy(_minimal_llm_decision())
    payload["arbitration"]["reason"] = "   "
    payload["arbitration"]["rule_basis"] = []
    payload["arbitration"]["evidence"] = []

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


def test_parse_decision_response_rejects_blank_dispute_participants_and_evidence():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "课程质量",
            "severity": "medium",
            "participants": ["   "],
            "opinions": {"planning": "需要补充证据。"},
            "decision": "修订后通过。",
            "evidence": ["   "],
        }
    ]

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


def test_parse_decision_response_rejects_blank_dispute_topic_without_fabrication():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "   ",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {
                "planning": "课程结构可以通过。",
                "review": "建议保留风险提示。",
            },
            "decision": "保留风险提示后通过。",
            "evidence": ["审核和规划意见均已记录。"],
        }
    ]

    with pytest.raises(DecisionMissingRequiredMaterialsError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert exc_info.value.missing_fields == ["disputes.*.topic"]


def test_parse_decision_response_rejects_missing_dispute_topic_and_severity():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "   ",
            "participants": ["planning", "review"],
            "opinions": {
                "planning": "课程结构可以通过。",
                "review": "建议保留风险提示。",
            },
            "decision": "保留风险提示后通过。",
            "evidence": ["审核和规划意见均已记录。"],
        }
    ]

    with pytest.raises(DecisionMissingRequiredMaterialsError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert exc_info.value.missing_fields == [
        "disputes.*.topic",
        "disputes.*.severity",
    ]


def test_parse_decision_response_rejects_blank_dispute_decision_without_fabrication():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "证据覆盖",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {
                "planning": "课程结构可以通过。",
                "review": "建议保留风险提示。",
            },
            "decision": "   ",
            "evidence": ["审核和规划意见均已记录。"],
        }
    ]

    with pytest.raises(DecisionMissingRequiredMaterialsError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert exc_info.value.missing_fields == ["disputes.*.decision"]


def test_parse_decision_response_rejects_blank_dispute_topic_without_context():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "   ",
            "severity": "medium",
            "participants": [],
            "opinions": {},
            "decision": "保留风险提示后通过。",
            "evidence": [],
        }
    ]

    with pytest.raises(DecisionAgentError):
        parse_decision_response(json.dumps(payload, ensure_ascii=False))


def test_parse_decision_response_rejects_missing_dispute_evidence_without_deriving_from_opinions():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "证据覆盖",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {
                "planning": "课程结构已经覆盖章节目标。",
                "review": "引用覆盖仍需补充。",
            },
            "decision": "保留风险提示后通过。",
            "evidence": [],
        }
    ]

    with pytest.raises(DecisionMissingRequiredMaterialsError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert exc_info.value.missing_fields == ["disputes.*.evidence"]


@pytest.mark.parametrize(
    ("alias", "value", "expected"),
    [
        ("supporting_evidence", "审核记录指出引用覆盖不足。", ["审核记录指出引用覆盖不足。"]),
        (
            "evidenceBasis",
            ["assessment.coverage=0.75", "review.status=warning"],
            ["assessment.coverage=0.75", "review.status=warning"],
        ),
    ],
)
def test_parse_decision_response_accepts_dispute_evidence_aliases(
    alias: str,
    value: object,
    expected: list[str],
):
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "测评覆盖",
            "severity": "medium",
            "participants": ["assessment", "review"],
            "opinions": {
                "assessment": "已生成基础测评。",
                "review": "完整章节尚未全部覆盖。",
            },
            "decision": "补齐缺失章节测评。",
            alias: value,
        }
    ]

    parsed = parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert parsed["disputes"][0]["evidence"] == expected


def test_parse_decision_response_combines_multiple_existing_evidence_sources():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "测评覆盖",
            "severity": "medium",
            "participants": ["assessment", "review"],
            "opinions": {
                "assessment": "已生成基础测评。",
                "review": "完整章节尚未全部覆盖。",
            },
            "decision": "补齐缺失章节测评。",
            "supporting_evidence": ["assessment.coverage=0.75"],
            "references": ["review.status=warning", "assessment.coverage=0.75"],
        }
    ]

    parsed = parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert parsed["disputes"][0]["evidence"] == [
        "assessment.coverage=0.75",
        "review.status=warning",
    ]


def test_parse_decision_response_fails_closed_when_dispute_has_no_real_evidence_source():
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "无依据争议",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {
                "planning": "结构已完成。",
                "review": "仍需证据。",
            },
            "decision": "等待证据。",
            "evidence": [],
        }
    ]

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert exc_info.value.missing_fields == ["disputes.*.evidence"]
    assert exc_info.value.validation_metadata["reason_code"] == (
        "decision_missing_required_materials"
    )


@pytest.mark.parametrize(
    "placeholder_fields",
    (
        {"evidence": ["暂无"]},
        {"evidence": [], "signals": "none"},
        {"evidence": []},
        {"evidence": ["暂无/待补充"]},
        {"evidence": ["none / n/a"]},
        {"evidence": ["暂无\n待补充"]},
        {"evidence": ["暂无（待补充）"]},
        {"evidence": ["(none)/(n/a)"]},
    ),
)
def test_parse_decision_response_rejects_placeholder_dispute_evidence(
    placeholder_fields: dict[str, object],
):
    payload = deepcopy(_minimal_llm_decision())
    payload["disputes"] = [
        {
            "topic": "无依据争议",
            "severity": "medium",
            "participants": ["planning", "review"],
            "opinions": {
                "planning": "结构已完成。",
                "review": "仍需证据。",
            },
            "decision": "等待证据。",
            **placeholder_fields,
        }
    ]

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert exc_info.value.missing_fields == ["disputes.*.evidence"]
    assert exc_info.value.validation_metadata["reason_code"] == (
        "decision_missing_required_materials"
    )


def test_decision_agent_marks_failed_dispute_contract_as_unresolved_rule_fallback():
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
    assert result["fallback_used"] is True
    assert result["fallback_reason"] == "decision_missing_required_materials"
    assert result["decision_status"] == "unresolved"
    assert result["evidence_status"] == "incomplete"
    assert result["missing_fields"] == [
        "disputes.*.opinions",
        "disputes.*.evidence",
    ]


def test_decision_agent_repairs_missing_dispute_materials_once_without_echoing_provider_output():
    provider_only_marker = "FULL_LIVE_DECISION_PRIVACY_CANARY_2b0c6b"
    incomplete = deepcopy(_minimal_llm_decision())
    incomplete["disputes"] = [
        {
            "topic": provider_only_marker,
            "severity": "medium",
            "participants": ["planning"],
            "opinions": {"planning": "需要形成结论。"},
            "decision": "",
            "evidence": ["review.status=warning"],
        }
    ]
    repaired = _minimal_llm_decision()
    calls: list[list[dict[str, str]]] = []
    responses = iter((incomplete, repaired))

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return json.dumps(next(responses), ensure_ascii=False)

    result = DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
        {"formal_generation": True}
    )

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    repair_prompt = calls[1][-1]["content"]
    assert "disputes.*.decision" in repair_prompt
    assert provider_only_marker not in repair_prompt


def test_decision_agent_formal_generation_hard_fails_after_one_invalid_repair():
    incomplete = deepcopy(_minimal_llm_decision())
    incomplete["disputes"] = [
        {
            "topic": "证据覆盖",
            "severity": "medium",
            "participants": ["planning"],
            "opinions": {"planning": "需要形成结论。"},
            "decision": "",
            "evidence": ["review.status=warning"],
        }
    ]
    calls = 0

    async def fake_chat(**_kwargs):
        nonlocal calls
        calls += 1
        return json.dumps(incomplete, ensure_ascii=False)

    with pytest.raises(DecisionMissingRequiredMaterialsError) as exc_info:
        DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
            {"formal_generation": True}
        )

    assert calls == 2
    assert exc_info.value.fallback_reason == "decision_missing_required_materials"
    metadata = exc_info.value.validation_metadata
    assert metadata["repair_requested"] is True
    assert metadata["repair_response_received"] is True
    assert metadata["repair_response_valid"] is False
    assert metadata["repair_decision_reason"] == "repair_response_invalid"


def test_decision_agent_formal_generation_hard_fails_when_repair_dispatch_raises():
    incomplete = deepcopy(_minimal_llm_decision())
    incomplete["disputes"] = [
        {
            "topic": "证据覆盖",
            "severity": "medium",
            "participants": ["planning"],
            "opinions": {"planning": "需要形成结论。"},
            "decision": "",
            "evidence": ["review.status=warning"],
        }
    ]
    provider_only_marker = "FULL_LIVE_DECISION_REPAIR_CANARY_b192"
    calls = 0

    async def fake_chat(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return json.dumps(incomplete, ensure_ascii=False)
        raise RuntimeError(provider_only_marker)

    with pytest.raises(DecisionMissingRequiredMaterialsError) as exc_info:
        DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
            {"formal_generation": True}
        )

    assert calls == 2
    assert exc_info.value.fallback_reason == "decision_missing_required_materials"
    metadata = exc_info.value.validation_metadata
    assert metadata["repair_dispatch_attempted"] is True
    assert metadata["repair_response_received"] is False
    assert metadata["repair_response_valid"] is False
    assert metadata["repair_decision_reason"] == "dispatch_exception_before_http"
    assert provider_only_marker not in json.dumps(metadata, ensure_ascii=False)


def test_rule_decision_uses_existing_retrieval_state_instead_of_empty_evidence():
    result = arbitrate_generation_decision(
        {
            "knowledge_retrieval_result": {
                "knowledge_insufficient": True,
                "missing_points": [
                    "暂无/待补充",
                    "none / n/a",
                    "暂无\n待补充",
                    "暂无（待补充）",
                    "(none)/(n/a)",
                ],
            }
        }
    )

    dispute = next(
        item for item in result["disputes"] if item["topic"] == "知识依据是否足够"
    )
    assert dispute["evidence"] == [
        "knowledge_retrieval_result.knowledge_insufficient=true"
    ]
    assert all(
        item["evidence"] and all(value.strip() for value in item["evidence"])
        for item in result["disputes"]
    )


def test_rule_decision_preserves_low_audit_knowledge_coverage_dispute():
    result = arbitrate_generation_decision(
        {
            "knowledge_retrieval_result": {},
            "audit_result": {
                "knowledge_source_coverage": 0.1,
                "difficulty_match": 0.9,
                "risk_level": "low",
            },
        }
    )

    dispute = next(
        item for item in result["disputes"] if item["topic"] == "知识依据是否足够"
    )
    assert dispute["evidence"] == [
        "audit_result.knowledge_source_coverage=0.1"
    ]
    assert result["arbitration"]["final_action"] != "approve_learning"


def test_llm_failure_fallback_never_returns_empty_dispute_evidence():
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

    result = DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
        {
            "knowledge_retrieval_result": {
                "knowledge_insufficient": True,
                "missing_points": [],
            }
        }
    )

    assert result["source"] == "rule_fallback"
    assert result["fallback_used"] is True
    assert result["decision_status"] == "unresolved"
    assert result["evidence_status"] == "incomplete"
    assert all(
        dispute["evidence"]
        and all(value.strip() for value in dispute["evidence"])
        for dispute in result["disputes"]
    )


def test_decision_agent_records_scores_votes_dispute_and_arbitration_for_high_risk():
    result = arbitrate_generation_decision(
        {
            "raw_learning_goal": "学习 RAG 应用开发并完成知识库问答 Demo",
            "goal_recognition_result": {
                "topic": "RAG 应用开发",
                "domain": "AI 应用开发",
            },
            "profile_diagnosis_result": {
                "recommended_difficulty": "入门",
                "weaknesses": ["向量检索", "Prompt 组装"],
            },
            "knowledge_retrieval_result": {
                "knowledge_coverage": 0.42,
                "knowledge_insufficient": True,
                "missing_points": ["Embedding"],
            },
            "course_generation_result": {
                "chapter_contents": [
                    {"chapter_title": "RAG 基础", "content_type": "full"},
                    {"chapter_title": "向量检索", "content_type": "summary"},
                    {"chapter_title": "Prompt 组装", "content_type": "summary"},
                ]
            },
            "assessment_result": {
                "assessment_coverage": {
                    "full_chapters": 3,
                    "covered_chapters": 1,
                    "summary_chapters": 2,
                }
            },
            "audit_result": {
                "audit_status": "failed",
                "risk_level": "high",
                "issues": [
                    {
                        "issue_type": "assessment_coverage_incomplete",
                        "severity": "high",
                        "description": "练习测评未覆盖所有完整章节。",
                        "suggestion": "逐章生成测评。",
                    }
                ],
                "knowledge_source_coverage": 0.42,
                "difficulty_match": 0.48,
                "should_regenerate": True,
            },
            "review_status": "rejected",
            "risk_level": "high",
        }
    )

    assert result["source"] == "rules"
    assert result["scores"]
    assert result["votes"]
    assert result["disputes"]
    assert result["arbitration"]["final_action"] == "revise_before_learning"
    assert result["arbitration"]["can_start_learning"] is False
    assert any(
        dispute["topic"] == "知识依据是否足够"
        for dispute in result["disputes"]
    )
    assert any(vote["agent_key"] == "review" for vote in result["votes"])
    assert result["collaboration_summary"]
    parsed = parse_decision_response(json.dumps(result, ensure_ascii=False))
    assert parsed["source"] == "llm"
    assert parsed["fallback_used"] is False
    with pytest.raises(DecisionAgentError):
        parse_decision_response(
            json.dumps(result, ensure_ascii=False),
            finish_reason="length",
        )


def test_parse_decision_response_normalizes_compatible_aliases():
    payload = {
        "decision": {
            "agentScores": [
                {
                    "agentKey": "review",
                    "agentName": "质量审核 Agent",
                    "dimensionScores": {"knowledge": "72%"},
                    "score": "72%",
                    "reason": "知识依据不足，需要修正后再学习。",
                }
            ],
            "conflicts": [],
            "agentVotes": [
                {
                    "agentKey": "review",
                    "agentName": "质量审核 Agent",
                    "vote": "revise_before_learning",
                    "label": "修正后再学",
                    "rationale": "知识依据不足。",
                    "confidence": "75%",
                }
            ],
            "arbitration": {
                "finalAction": "revise_before_learning",
                "actionLabel": "修正后再学",
                "rationale": "审核指出知识依据不足。",
                "ruleBasis": "质量审核未通过",
                "evidence": "知识覆盖不足",
                "qualityStatus": "rejected",
                "canStartLearning": "false",
            },
            "collaborationSummary": "审核与决策一致要求修正。",
        }
    }

    parsed = parse_decision_response(json.dumps(payload, ensure_ascii=False))

    assert parsed["source"] == "llm"
    assert parsed["fallback_used"] is False
    assert parsed["scores"][0]["agent_key"] == "review"
    assert parsed["scores"][0]["dimensions"] == {"knowledge": 0.72}
    assert parsed["scores"][0]["overall_score"] == 0.72
    assert parsed["votes"][0]["vote"] == "revise"
    assert parsed["votes"][0]["vote_label"] == "修正后再学"
    assert parsed["votes"][0]["confidence"] == 0.75
    assert parsed["arbitration"]["rule_basis"] == ["质量审核未通过"]
    assert parsed["arbitration"]["evidence"] == ["知识覆盖不足"]
    assert parsed["arbitration"]["can_start_learning"] is False
    assert parsed["collaboration_summary"] == "审核与决策一致要求修正。"


def test_parse_decision_response_rejects_run32_short_decision_shape_without_backfill():
    # 审查修复（阶段 3 遗留）：agent_name 缺失时用 agent_key 回填（合同桥接）。
    # 短形状（无 dimensions）仍被拒绝——失败点从 scores.0.agent_name 前移到
    # scores.0.dimensions（dimensions 非空语义校验，fail-closed 保持）。
    payload = {
        "scores": [
            {
                "agentKey": "review",
                "score": "68%",
                "reason": "审核指出知识依据和覆盖仍有风险。",
            }
        ],
        "disputes": [],
        "votes": [
            {
                "agentKey": "review",
                "vote": "revise",
                "reason": "审核未完全通过，需要先修正。",
                "confidence": "74%",
            }
        ],
        "arbitration": {
            "finalAction": "revise_before_learning",
            "rationale": "审核未完全通过，需要先修正后再学习。",
            "qualityStatus": "rejected",
            "canStartLearning": "false",
        },
        "collaborationSummary": "审核与决策一致要求修正后再学习。",
    }

    with pytest.raises(DecisionAgentError) as exc_info:
        parse_decision_response(json.dumps(payload, ensure_ascii=False))
    assert exc_info.value.validation_metadata["field_paths"] == [
        "scores.0.dimensions"
    ]


def test_parse_decision_response_backfills_agent_name_from_agent_key():
    """审查修复（阶段 3 遗留）：scores/votes 缺 agent_name 时用 agent_key 回填。"""
    payload = {
        "scores": [
            {
                "agentKey": "review",
                "score": "0.68",
                "dimensions": {"knowledge": 0.6, "risk": 0.7},
                "reason": "审核指出知识依据和覆盖仍有风险。",
            }
        ],
        "disputes": [],
        "votes": [
            {
                "agentKey": "review",
                "vote": "revise",
                "label": "修正",
                "reason": "审核未完全通过，需要先修正。",
                "confidence": "0.74",
            }
        ],
        "arbitration": {
            "finalAction": "revise_before_learning",
            "actionLabel": "修正后再学习",
            "rationale": "审核未完全通过，需要先修正后再学习。",
            "qualityStatus": "rejected",
            "canStartLearning": "false",
            "ruleBasis": ["quality gate"],
            "evidence": ["知识覆盖不足"],
        },
        "collaborationSummary": "审核与决策一致要求修正后再学习。",
    }

    parsed = parse_decision_response(json.dumps(payload, ensure_ascii=False))
    assert parsed["scores"][0]["agent_name"] == "review"
    assert parsed["votes"][0]["agent_name"] == "review"


def test_decision_semantic_failure_records_field_paths_in_safe_trace_metadata():
    traces = [
        {
            "provider": "openai_compatible",
            "model": "deepseek-v4-flash",
            "attempt_count": 1,
            "retry_count": 0,
            "repair_count": 0,
            "partial_output": False,
            "partial_recovered": False,
            "output_complete": True,
            "finish_reason": "stop",
            "last_status_code": 200,
            "sdk_retry_disabled": True,
            "started_at": None,
            "ended_at": None,
            "error_code": None,
            "output_sha256": None,
        }
    ]
    payload = deepcopy(_minimal_llm_decision())
    payload["arbitration"]["final_action"] = "   "
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        with pytest.raises(DecisionAgentError):
            parse_decision_response(json.dumps(payload, ensure_ascii=False))
    finally:
        llm_service.reset_llm_trace_collection(token)

    metadata = traces[0]["structured_output_metadata"]
    assert metadata["contract_version"] == "decision.validation.v1"
    assert metadata["validation_status"] == "failed"
    assert metadata["field_paths"] == ["arbitration.final_action"]
    assert metadata["error_types"] == {"blank": 1}
    assert metadata["assistant_content_bytes"] > 0
    assert len(metadata["assistant_content_sha256"]) == 64
    serialized = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
    assert "arbitration" in serialized
    assert "各 Agent 结论一致" not in serialized


def test_decision_schema_failure_records_safe_trace_metadata():
    traces = [
        {
            "provider": "openai_compatible",
            "model": "deepseek-v4-flash",
            "attempt_count": 1,
            "retry_count": 0,
            "repair_count": 0,
            "partial_output": False,
            "partial_recovered": False,
            "output_complete": True,
            "finish_reason": "stop",
            "last_status_code": 200,
            "sdk_retry_disabled": True,
            "started_at": None,
            "ended_at": None,
            "error_code": None,
            "output_sha256": None,
        }
    ]
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        with pytest.raises(DecisionAgentError):
            parse_decision_response('{"scores": []}')
    finally:
        llm_service.reset_llm_trace_collection(token)

    metadata = traces[0]["structured_output_metadata"]
    assert metadata["contract_version"] == "decision.validation.v1"
    assert metadata["validation_status"] == "failed"
    assert metadata["fallback_reason"] == "schema_validation_failed"
    assert metadata["field_paths"] == ["disputes", "votes"]
    assert metadata["error_types"] == {"missing": 2}
    assert metadata["assistant_content_bytes"] > 0
    assert len(metadata["assistant_content_sha256"]) == 64
    assert "scores" not in metadata


def test_decision_agent_llm_prompt_uses_compact_context_without_full_artifacts():
    captured: dict[str, object] = {}
    long_marker = "FULL_COURSE_BODY_SHOULD_NOT_APPEAR"

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_minimal_llm_decision(), ensure_ascii=False)

    result = DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
        {
            "raw_learning_goal": (
                "学习 RAG FULL_LIVE_GOAL_PRIVACY_CANARY_abcdef123456 "
                + ("目标" * 200)
            ),
            "goal_recognition_result": {
                "topic": "RAG 应用开发",
                "domain": "AI 应用开发",
                "target_depth": "项目实操",
            },
            "profile_diagnosis_result": {
                "recommended_difficulty": "入门到中级",
                "weaknesses": ["向量检索", "Prompt 组装", "部署"],
            },
            "knowledge_retrieval_result": {
                "retrieved_chunks": [{"chunk_id": "c1"}, {"chunk_id": "c2"}],
                "supported_required_points": ["RAG", "检索"],
            },
            "course_planning_result": {
                "source": "llm",
                "modules": [{"module_title": "基础"}],
                "course_summary": long_marker,
            },
            "course_generation_result": {
                "source": "llm",
                "generation_mode": "formal",
                "chapter_contents": [
                    {
                        "chapter_title": "RAG 基础",
                        "body": long_marker + ("正文" * 400),
                    }
                ],
                "content_generation_stats": {"full_chapters": 8},
            },
            "assessment_result": {
                "assessment": {"source": "llm", "fallback_used": False},
                "assessment_coverage": {
                    "full_chapters": 8,
                    "covered_chapters": 8,
                    "summary_chapters": 0,
                },
                "assessment_generation_stats": {"assessment_resource_calls": 5},
            },
            "audit_result": {
                "audit_status": "pass",
                "risk_level": "low",
                "issues": [],
                "difficulty_match": 0.9,
                "topic_alignment": 0.9,
                "should_regenerate": False,
            },
            "review_status": "approved",
            "risk_level": "low",
            "quality_status": "passed",
            "quality_message": "可以开始学习。",
            "can_start_learning": True,
        }
    )

    user_prompt = captured["messages"][1]["content"]
    assert result["source"] == "llm"
    assert "input_summary" in user_prompt
    assert "rule_reference" in user_prompt
    assert long_marker not in user_prompt
    assert "FULL_LIVE_GOAL_PRIVACY_CANARY" not in user_prompt
    assert "[redacted]" in user_prompt
    assert len(user_prompt) < 6000


def test_decision_agent_propagates_full_live_safety_gate():
    async def fake_chat(**kwargs):
        raise RuntimeError("full_live_response_privacy_scan_failed")

    with pytest.raises(RuntimeError, match="full_live_response_privacy_scan_failed"):
        DecisionAgent(llm_chat=fake_chat, use_llm=True).decide(
            {
                "raw_learning_goal": "学习 RAG",
                "goal_recognition_result": {"topic": "RAG"},
                "profile_diagnosis_result": {},
                "knowledge_retrieval_result": {},
                "course_planning_result": {},
                "course_generation_result": {},
                "assessment_result": {},
                "audit_result": {},
            }
        )
