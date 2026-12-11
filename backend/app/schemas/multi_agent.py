"""Stage 11B 真实多智能体争议决策协议合同。

合同版本：`proposal.v1` / `critique.v1` / `vote.v1` / `arbitration.v1` /
`dispute.v1` / `revision.v1`（离线冻结；正式接入依赖阶段 3、4、6、9）。

设计依据：docs/designs/stage11-multi-agent-dispute-schema-v1.md；
参考模式（仅借鉴设计不迁移代码）：OpenMAIC Roundtable Debate、DeepTutor
ask_user 暂停、ChatDev human-in-the-loop，详见设计文档 §2 与许可证说明。

核心约束：
- 全部 `extra="forbid"`，未知字段整体拒绝；未知版本返回 UNKNOWN_VERSION 语义；
- 真值四维正交继承：execution_mode / provider_role / data_scope / formal_gate_refs；
- 每位正式参与者持有独立 participant_call_id（独立调用身份）与独立输出；
- Critique 只能基于对方 Proposal 与来源证据形成，不允许只改写最终结论；
- Vote 保存立场、理由、置信度、引用与参与者独立调用身份；
- Arbitration 只消费已验证的 Proposal/Critique/Vote/证据；缺证据保持 unresolved；
- 轮数与预算有硬上限（MAX_COLLABORATION_ROUNDS / 每轮调用上限）；
- 用户干预（accept/modify/regenerate）形成新 revision，不修改正在执行的调用；
- 本模块不包含真实调用执行逻辑（真实多 Agent 保持 FORMAL_BLOCKED）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
)

from app.schemas.typed_block import DataScope, ExecutionMode, FormalGateRef, ProviderRole

# ---------------------------------------------------------------------------
# 合同版本（六类）
# ---------------------------------------------------------------------------

PROPOSAL_CONTRACT_VERSION = "proposal.v1"
PROPOSAL_VALIDATOR_VERSION = "proposal.v1.validator.1"
CRITIQUE_CONTRACT_VERSION = "critique.v1"
CRITIQUE_VALIDATOR_VERSION = "critique.v1.validator.1"
VOTE_CONTRACT_VERSION = "vote.v1"
VOTE_VALIDATOR_VERSION = "vote.v1.validator.1"
ARBITRATION_CONTRACT_VERSION = "arbitration.v1"
ARBITRATION_VALIDATOR_VERSION = "arbitration.v1.validator.1"
DISPUTE_CONTRACT_VERSION = "dispute.v1"
DISPUTE_VALIDATOR_VERSION = "dispute.v1.validator.1"
REVISION_CONTRACT_VERSION = "revision.v1"
REVISION_VALIDATOR_VERSION = "revision.v1.validator.1"

# 协作协议整体版本（状态机与预算规则）
MULTI_AGENT_PROTOCOL_VERSION = "multi-agent.dispute.v1"

# 未知版本语义：拒绝且不得降级为已知版本处理
UNKNOWN_VERSION_REJECT = "contract_version_unknown"

# ---------------------------------------------------------------------------
# 硬上限（预算 / 轮数；调用方必须遵守，服务层另行强制）
# ---------------------------------------------------------------------------

# 协作最大轮数（提案→反驳→投票→仲裁 为一轮；超过即终止为 unresolved）
MAX_COLLABORATION_ROUNDS = 3
# 每个角色每轮最多 1 次独立调用（生成提案 / 反驳 / 投票各一次）
MAX_CALLS_PER_ROLE_PER_ROUND = 1
# 仲裁输入校验失败时允许的最多重算次数（超出保持 unresolved）
MAX_ARBITRATION_REPAIR_ATTEMPTS = 1

# ---------------------------------------------------------------------------
# 枚举
# ---------------------------------------------------------------------------

# 参与者角色（正式参与者持有独立调用身份；arbitrator/user 为治理角色）
ParticipantRole = Literal[
    "diagnosis",
    "retrieval",
    "planning",
    "generation",
    "assessment",
    "review",
    "arbitrator",
    "user",
]

ProposalStatus = Literal["draft", "submitted", "withdrawn", "accepted", "rejected"]
CritiqueStance = Literal["support", "oppose", "partial"]
VoteValue = Literal[
    "approve",
    "warning",
    "revise",
    "remediate",
    "advance",
    "hold_preview",
    "abstain",
]
ArbitrationVerdict = Literal[
    "accept",
    "revise",
    "regenerate",
    "hold",
    "unresolved",
]
DisputeSeverity = Literal["low", "medium", "high"]
DisputeStatus = Literal["open", "resolved", "unresolved", "escalated"]
RevisionKind = Literal["accept", "modify", "regenerate", "publish", "reject"]

# 协作任务状态机（持久化于 multi_agent_task / checkpoint）
CollaborationState = Literal[
    "NOT_STARTED",
    "PROPOSING",
    "CRITIQUING",
    "VOTING",
    "ARBITRATING",
    "REVISION",
    "FINALIZED",
    "UNRESOLVED",
    "CANCELED",
    "FAILED",
]

# 参与者真实性形态（11A 口径延续）
CollaborationMode = Literal[
    "rule_derived",
    "single_llm_synthesis",
    "mock",
    "multi_agent_independent",
    "unknown",
]


# ---------------------------------------------------------------------------
# 受限字符串
# ---------------------------------------------------------------------------

StableId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    ),
]
CallId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=8, max_length=128),
]
EvidenceRef = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=512),
]
RevisionHash = Annotated[
    str,
    StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$"),
]
BoundedText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
]
ShortText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=512),
]


# ---------------------------------------------------------------------------
# 真值四维（每份协议产物继承）
# ---------------------------------------------------------------------------


class TruthQuad(BaseModel):
    """真值四维（执行方式 / Provider 角色 / 数据作用域 / 正式门禁引用）。"""

    model_config = ConfigDict(extra="forbid")

    execution_mode: ExecutionMode = "offline_rule"
    provider_role: ProviderRole = "none"
    data_scope: DataScope = "demo"
    formal_gate_refs: list[FormalGateRef] = Field(default_factory=list)


def require_known_version(version: str, expected: str) -> None:
    """未知版本语义：版本不匹配整体拒绝（不静默按已知版本处理）。"""
    if version != expected:
        raise ValueError(UNKNOWN_VERSION_REJECT)


# ---------------------------------------------------------------------------
# proposal.v1：独立参与者输出
# ---------------------------------------------------------------------------


class Proposal(BaseModel):
    """`proposal.v1`：一位参与者在某轮提交的独立提案。

    - role 为正式参与者（diagnosis/retrieval/planning/generation/assessment/review）；
    - participant_call_id 为该参与者本次独立调用身份（唯一）；
    - evidence_refs 引用 canonical chunk / 证据，不得为空（无证据保持知识不足，
      不允许空证据伪装为有依据）；
    - truth 四维必须显式提供（缺省视为未标记，由校验拒绝）。
    """

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["proposal.v1"] = "proposal.v1"
    proposal_id: StableId
    round: int = Field(ge=1, le=MAX_COLLABORATION_ROUNDS)
    role: ParticipantRole
    participant_call_id: CallId
    claim_summary: ShortText
    content: BoundedText
    evidence_refs: list[EvidenceRef] = Field(min_length=1)
    knowledge_insufficient: bool = False
    content_hash: RevisionHash
    submitted_at: datetime
    truth: TruthQuad

    @field_validator("role")
    @classmethod
    def _reject_governance_role(cls, value: str) -> str:
        if value in ("arbitrator", "user"):
            raise ValueError("arbitrator/user cannot submit a proposal")
        return value


# ---------------------------------------------------------------------------
# critique.v1：基于对方输出与来源证据的反驳
# ---------------------------------------------------------------------------


class Critique(BaseModel):
    """`critique.v1`：参与者对 Proposal 的立场与反驳。

    - 只能基于目标 Proposal 与来源证据（target_proposal_id + basis_evidence）；
    - 不允许只改写最终结论（必须给出针对具体断言的 stance 与 reason）。
    """

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["critique.v1"] = "critique.v1"
    critique_id: StableId
    round: int = Field(ge=1, le=MAX_COLLABORATION_ROUNDS)
    target_proposal_id: StableId
    critic_role: ParticipantRole
    participant_call_id: CallId
    stance: CritiqueStance
    targeted_assertions: list[ShortText] = Field(min_length=1)
    reason: BoundedText
    basis_evidence: list[EvidenceRef] = Field(min_length=1)
    content_hash: RevisionHash
    created_at: datetime
    truth: TruthQuad


# ---------------------------------------------------------------------------
# vote.v1：立场、理由、置信度、引用与独立调用身份
# ---------------------------------------------------------------------------


class Vote(BaseModel):
    """`vote.v1`：参与者投票（含 abstain 缺席投票）。

    - participant_call_id 为该参与者本次投票的独立调用身份；
    - confidence ∈ [0,1]；abstain 时 reason 可空。
    """

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["vote.v1"] = "vote.v1"
    vote_id: StableId
    round: int = Field(ge=1, le=MAX_COLLABORATION_ROUNDS)
    dispute_id: StableId | None = None
    voter_role: ParticipantRole
    participant_call_id: CallId
    position: VoteValue
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=512),
    ] = ""
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    created_at: datetime
    truth: TruthQuad

    @field_validator("reason")
    @classmethod
    def _reason_required_unless_abstain(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("position") != "abstain" and not value:
            raise ValueError("vote reason required unless abstain")
        return value


# ---------------------------------------------------------------------------
# dispute.v1：争议记录（结构化）
# ---------------------------------------------------------------------------


class Dispute(BaseModel):
    """`dispute.v1`：一条结构化争议（主题/严重度/参与者/意见/证据）。"""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["dispute.v1"] = "dispute.v1"
    dispute_id: StableId
    round: int = Field(ge=1, le=MAX_COLLABORATION_ROUNDS)
    topic: ShortText
    severity: DisputeSeverity
    participants: list[ParticipantRole] = Field(min_length=2)
    opinions: dict[str, str] = Field(min_length=1)
    evidence: list[EvidenceRef] = Field(min_length=1)
    status: DisputeStatus = "open"
    created_at: datetime

    @field_validator("opinions")
    @classmethod
    def _opinions_keyed_by_participant(cls, value: dict[str, str], info: object) -> dict[str, str]:
        participants = getattr(info, "data", {}).get("participants", [])
        for participant in participants:
            if participant not in value:
                raise ValueError("every dispute participant must have an opinion")
        return value


# ---------------------------------------------------------------------------
# arbitration.v1：只消费已验证输入，缺证据 unresolved
# ---------------------------------------------------------------------------


class Arbitration(BaseModel):
    """`arbitration.v1`：仲裁结论。

    - consumed_* 记录本仲裁消费的 Proposal/Critique/Vote 身份；
    - 缺证据（consumed 为空或 input_complete=False）时必须保持 unresolved；
    - 仲裁不能覆盖 canonical 来源、质量门或知识不足状态。
    """

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["arbitration.v1"] = "arbitration.v1"
    arbitration_id: StableId
    round: int = Field(ge=1, le=MAX_COLLABORATION_ROUNDS)
    consumed_proposal_ids: list[StableId] = Field(min_length=1)
    consumed_critique_ids: list[StableId] = Field(default_factory=list)
    consumed_vote_ids: list[StableId] = Field(min_length=1)
    input_complete: bool
    verdict: ArbitrationVerdict
    reason: BoundedText
    rule_basis: list[ShortText] = Field(default_factory=list)
    can_start_learning: bool = False
    created_at: datetime
    truth: TruthQuad

    @field_validator("verdict")
    @classmethod
    def _unresolved_when_input_incomplete(cls, value: str, info: object) -> str:
        input_complete = getattr(info, "data", {}).get("input_complete")
        if input_complete is False and value != "unresolved":
            raise ValueError("incomplete arbitration input must keep verdict unresolved")
        return value


# ---------------------------------------------------------------------------
# revision.v1：用户干预 / Agent 修订链
# ---------------------------------------------------------------------------


class Revision(BaseModel):
    """`revision.v1`：一次修订（用户接受/修改/重生成 或 Agent 修订）。

    - lineage 为父 revision 链（append-only，不得原地改写）；
    - user_intervention=True 表示由用户显式干预触发；
    - 修订不修改正在执行的调用，只形成新 revision。
    """

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["revision.v1"] = "revision.v1"
    revision_id: StableId
    parent_revision_ids: list[StableId] = Field(default_factory=list)
    round: int = Field(ge=1, le=MAX_COLLABORATION_ROUNDS)
    kind: RevisionKind
    changed_target: ShortText
    source: Literal["user_intervention", "agent_revision", "arbitration", "regenerate"]
    content_hash: RevisionHash
    user_intervention: bool = False
    created_at: datetime
    truth: TruthQuad
