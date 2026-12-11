from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


DecisionSource = Literal["rules", "llm", "fallback", "rule_fallback"]
DecisionStatus = Literal["not_applicable", "resolved", "unresolved"]
EvidenceStatus = Literal["complete", "incomplete"]
DecisionVoteValue = Literal[
    "approve",
    "warning",
    "revise",
    "remediate",
    "advance",
    "hold_preview",
]
DecisionSeverity = Literal["low", "medium", "high"]
# 11A: 协同决策形态标识。rule_derived = 规则推导（非独立辩论）；
# single_llm_synthesis = 单一 LLM 综合；mock = Mock 数据；
# multi_agent_independent = 真实多 Agent 独立辩论（本阶段不存在，11B 后才可出现）。
CollaborationMode = Literal[
    "rule_derived",
    "single_llm_synthesis",
    "mock",
    "multi_agent_independent",
    "unknown",
]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    raw_learning_goal: str = Field(default="", max_length=2000)
    goal_recognition_result: dict[str, Any] = Field(default_factory=dict)
    profile_diagnosis_result: dict[str, Any] = Field(default_factory=dict)
    knowledge_retrieval_result: dict[str, Any] = Field(default_factory=dict)
    course_planning_result: dict[str, Any] = Field(default_factory=dict)
    course_generation_result: dict[str, Any] = Field(default_factory=dict)
    assessment_result: dict[str, Any] = Field(default_factory=dict)
    audit_result: dict[str, Any] = Field(default_factory=dict)
    review_status: str = Field(default="", max_length=64)
    risk_level: str = Field(default="", max_length=32)
    quality_status: str = Field(default="", max_length=64)
    quality_message: str = Field(default="", max_length=600)
    can_start_learning: bool | None = None
    quality_correction: dict[str, Any] = Field(default_factory=dict)
    # 11A: 数据作用域由编排层从生成任务继承（formal/demo/test）。
    data_scope: str = Field(default="demo", max_length=16)

    @field_validator("raw_learning_goal")
    @classmethod
    def normalize_raw_learning_goal(cls, value: str) -> str:
        return " ".join(str(value or "").strip().split())


class AgentDecisionScore(BaseModel):
    agent_key: str
    agent_name: str
    dimensions: dict[str, float] = Field(default_factory=dict)
    overall_score: float = Field(ge=0.0, le=1.0)
    rationale: str


class DecisionDispute(BaseModel):
    topic: str
    severity: DecisionSeverity
    participants: list[str] = Field(default_factory=list)
    opinions: dict[str, str] = Field(default_factory=dict)
    decision: str
    evidence: list[str] = Field(default_factory=list)


class DecisionVote(BaseModel):
    agent_key: str
    agent_name: str
    vote: DecisionVoteValue
    vote_label: str
    reason: str
    confidence: float = Field(ge=0.0, le=1.0)


class DecisionArbitration(BaseModel):
    final_action: str
    action_label: str
    reason: str
    rule_basis: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    quality_status: str
    can_start_learning: bool


class DecisionResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    scores: list[AgentDecisionScore] = Field(default_factory=list)
    disputes: list[DecisionDispute] = Field(default_factory=list)
    votes: list[DecisionVote] = Field(default_factory=list)
    arbitration: DecisionArbitration
    collaboration_summary: str
    source: DecisionSource = "rules"
    fallback_used: bool = False
    fallback_reason: str = ""
    error_message: str = ""
    decision_status: DecisionStatus = "not_applicable"
    evidence_status: EvidenceStatus = "complete"
    missing_fields: list[str] = Field(default_factory=list)
    # 11A: 真值四维（执行方式 / Provider 角色 / 数据作用域 / 正式门禁引用）
    # + 协同形态与人类可读标签。全部带默认值，旧 AgentLog 数据可读（向前兼容）。
    execution_mode: str = Field(default="offline_rule", max_length=32)
    provider_role: str = Field(default="none", max_length=16)
    data_scope: str = Field(default="demo", max_length=16)
    collaboration_mode: CollaborationMode = "rule_derived"
    formal_gate_refs: list[str] = Field(default_factory=list)
    truth_label: str = Field(default="", max_length=64)
