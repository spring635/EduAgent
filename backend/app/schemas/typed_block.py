"""Stage 9 Typed Block 内容合同 `typed.block.v1`（最终冻结稿）。

冻结依据：docs/designs/stage9-typed-block-content-contract-schema-v1.md（FROZEN v1 最终稿，2026-08-03）。
本模块只定义合同与校验，不包含 Scene/Action/Web Player（阶段 10）、PPTX/TTS、管理端与真实多智能体。
整改授权：EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01（合同冻结 + 20260803_1650/1700 迁移授权）。

最终冻结要点（相对草案的修正）：
- `body` 使用可生成 OpenAPI 的判别联合（discriminator=block_type）；
- 移除矛盾的 `provider_role/provider_roles` 双写，只保留单值 `provider_role`；
- `ExecutionMode` 增加显式 `unknown`：Legacy 无法证明生产方式时不得伪标
  `human_authored/offline_rule`，统一使用 `unknown`（真值另见 `legacy_production_mode`）；
- `revision_hash` 只覆盖内容、KnowledgePoint 与来源身份；审核、gate、stale、时间戳、
  展示标签等进入独立治理版本 `governance_revision`，避免状态变化误改内容 hash；
- required knowledge/assessment 块绑定确定的 `knowledge_point_id` + `knowledge_point_version`；
- 可选表现块必须继承 canonical 来源或已审核 Block revision（`inherits_from`）；
- legacy 投影可保留 quiz/答案/解释语义（required_assessment），但一律不可正式发布。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.typed_block_bodies import BLOCK_BODY_MODELS, BodyUnion

TYPED_BLOCK_CONTRACT_VERSION = "typed.block.v1"
TYPED_BLOCK_VALIDATOR_VERSION = "typed.block.v1.validator.3"

# ---------------------------------------------------------------------------
# 枚举（与既有 knowledge.py 常量保持一致；真值四维正交表达）
# ---------------------------------------------------------------------------

ExecutionMode = Literal[
    "real_provider",
    "offline_rule",
    "seed",
    "mock",
    "fallback",
    "human_authored",
    "unknown",
]
ProviderRole = Literal[
    "generation",
    "embedding",
    "reranker",
    "parser",
    "media",
    "none",
]
DataScope = Literal["formal", "demo", "test"]
DifficultyMarker = Literal["foundational", "intermediate", "advanced"]
AuditStatus = Literal["pending", "passed", "warning", "rejected"]

# 正式门禁 status 枚举（整改冻结；PASS 之外一律 fail closed）
FormalGateStatus = Literal["PASS", "FAIL", "BLOCKED", "NOT_VERIFIED", "UNKNOWN"]
# 必需的全局正式门禁集（正式发布必需全部 PASS；现有系统无法证明时 fail closed）
REQUIRED_GLOBAL_GATES: frozenset[str] = frozenset({"REAL_LLM", "quality_gate"})
# required_assessment 块必需的门禁集（独立 Assessment 与 Audit 的真实 PASS Artifact）
REQUIRED_ASSESSMENT_GATES: frozenset[str] = frozenset({"assessment.v1", "audit.v1"})

BlockCategory = Literal[
    "required_knowledge",
    "required_assessment",
    "optional_presentation",
    "knowledge_gap",
]

BlockType = Literal[
    "paragraph",
    "concept",
    "example",
    "steps",
    "code",
    "summary",
    "quiz",
    "diagram",
    "concept_map",
    "knowledge_gap",
]

# block_type -> block_category 推导表（二者必须一致）
BLOCK_CATEGORY_BY_TYPE: dict[str, BlockCategory] = {
    "paragraph": "required_knowledge",
    "concept": "required_knowledge",
    "example": "required_knowledge",
    "steps": "required_knowledge",
    "code": "required_knowledge",
    "summary": "required_knowledge",
    "quiz": "required_assessment",
    "diagram": "optional_presentation",
    "concept_map": "optional_presentation",
    "knowledge_gap": "knowledge_gap",
}

# 正式发布禁止的执行方式（§9 决议 7/最终冻结：offline_rule 与 seed/mock/fallback 同规则；
# unknown 无法证明生产方式，同样禁止正式发布）
FORMAL_PUBLISH_FORBIDDEN_EXECUTION_MODES: frozenset[str] = frozenset(
    {"seed", "mock", "fallback", "offline_rule", "unknown"}
)

# ---------------------------------------------------------------------------
# 受限字符串（§9 决议 6/12）
# ---------------------------------------------------------------------------

# 收紧的 block_id：小写字母数字段，段间单个连字符，不以连字符开头/结尾
BoundedBlockId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    ),
]
BoundedTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=200),
]

# 示例：每个键段禁止含冒号，由模型校验拆分后逐段匹配白名单字符集
_KNOWLEDGE_POINT_KEY_RE = re.compile(r"^[a-z0-9_-]+:[a-z0-9_-]+$")
_KNOWLEDGE_POINT_SEGMENT_RE = re.compile(r"^[a-z0-9_-]+$")


def parse_knowledge_point_key(key: str) -> tuple[str, str]:
    """解析 `namespace:knowledge_key`；禁止裸字符串拼接查询（§9 决议 12）。"""
    if not _KNOWLEDGE_POINT_KEY_RE.match(key):
        raise ValueError(
            "knowledge_point_key must match 'namespace:knowledge_key' with [a-z0-9_-] segments"
        )
    parts = key.split(":", maxsplit=1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError("knowledge_point_key must be 'namespace:knowledge_key'")
    if not _KNOWLEDGE_POINT_SEGMENT_RE.match(parts[0]) or not _KNOWLEDGE_POINT_SEGMENT_RE.match(parts[1]):
        raise ValueError("knowledge_point_key segments must match [a-z0-9_-]")
    return parts[0], parts[1]


# ---------------------------------------------------------------------------
# 子模型
# ---------------------------------------------------------------------------


class CanonicalSourceAnchor(BaseModel):
    """§3.4 canonical source anchor（引用既有 DocumentVersion/CanonicalChunk/IndexVersion）。"""

    model_config = ConfigDict(extra="forbid")

    document_version_id: int = Field(ge=1)
    canonical_chunk_id: int = Field(ge=1)
    index_version_id: int | None = Field(default=None, ge=1)


class BlockRevisionRef(BaseModel):
    """可选表现块继承来源：引用已审核 Block 的稳定身份 + 内容 revision hash。

    持久化（20260803_1700）落地后由服务器解析并校验目标 revision 已审核；
    未落地前 resolver 无法证明 → fail closed（blocker）。
    """

    model_config = ConfigDict(extra="forbid")

    block_id: BoundedBlockId
    revision_hash: str = Field(
        min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$"
    )


class FormalGateRef(BaseModel):
    """§3.5 正式门禁引用（独立于执行方式/Provider 角色，不得互相推断）。

    整改：status 冻结为 FormalGateStatus；携带真实 Artifact 的 ID/hash/session
    供只读 resolver 校验（无法解析时 fail closed）。
    同一 Artifact（artifact_id）不得证明多个独立门禁（合同校验层强制）。
    """

    model_config = ConfigDict(extra="forbid")

    gate: str = Field(min_length=1, max_length=64)
    status: FormalGateStatus
    artifact_id: int | None = Field(default=None, ge=1)
    artifact_hash: str | None = Field(
        default=None, min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$"
    )
    session_id: str | None = Field(default=None, min_length=1, max_length=128)


# ---------------------------------------------------------------------------
# 主合同
# ---------------------------------------------------------------------------


class TypedContentBlock(BaseModel):
    """`typed.block.v1` 合同主体（§3 字段族；最终冻结稿）。"""

    model_config = ConfigDict(extra="forbid")

    # 合同与身份
    # 运行时入站须先读取版本再执行未知版本路由：只有明确的
    # optional_presentation 可以保留为可降级投影；required/knowledge_gap
    # 一律在模型校验阶段拒绝。不能用 Literal 抢先抹掉该合同语义。
    schema_version: str = Field(
        default=TYPED_BLOCK_CONTRACT_VERSION,
        min_length=1,
        max_length=64,
    )
    block_id: BoundedBlockId
    block_type: BlockType
    block_category: BlockCategory
    course_id: int = Field(ge=1)
    position: int = Field(ge=1)
    title: BoundedTitle

    # 内容：body 为按 block_type 判别的结构化联合（extra=forbid；OpenAPI oneOf）
    body: BodyUnion
    difficulty: DifficultyMarker
    display_hint: str | None = Field(default=None, max_length=240)

    # 知识连接：required 非 legacy 块必须同时绑定确定 KnowledgePoint 的
    # key（稳定引用）、id 与 version（确定版本）；可选表现块可用 inherits_from 继承来源
    knowledge_point_key: str | None = None
    knowledge_point_id: int | None = Field(default=None, ge=1)
    knowledge_point_version: int | None = Field(default=None, ge=1)
    canonical_source_anchor: CanonicalSourceAnchor | None = None
    inherits_from: BlockRevisionRef | None = None
    # §3.3 展示标签（非真值引用）：列表 ≤8，每标签 1..40 字符（运行时强制）
    knowledge_tags: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    ] = Field(default_factory=list, max_length=8)

    # 真值四维（正交表达；无 provider_roles 双写）
    execution_mode: ExecutionMode
    provider_role: ProviderRole
    data_scope: DataScope
    formal_gate_refs: list[FormalGateRef] = Field(default_factory=list)

    # 状态与审核
    audit_status: AuditStatus = "pending"
    validator_version: str = TYPED_BLOCK_VALIDATOR_VERSION
    stale: bool = False
    # 治理版本：审核/gate/stale/时间戳等状态变化 +1，独立于内容 revision_hash
    governance_revision: int = Field(default=0, ge=0)
    # revision_hash 为内容 SHA-256（只覆盖内容/KP/来源身份，见 content_block_revision.py）；物化前允许 None
    revision_hash: str | None = Field(
        default=None, min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$"
    )
    legacy: bool = False
    legacy_from: str | None = None
    # legacy 只读投影的真实生产方式：无法从既有数据证明时为 legacy_unknown/unverified（禁止伪写 offline_rule）
    legacy_production_mode: Literal["legacy_unknown", "unverified"] | None = None

    created_at: datetime | None = None
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def validate_block(self) -> "TypedContentBlock":
        _validate_block(self)
        return self


def _validate_block(block: TypedContentBlock) -> None:
    """合同级纯函数校验（§4 validator 规则；最终冻结稿）。"""
    # 分类一致性
    expected_category = BLOCK_CATEGORY_BY_TYPE.get(block.block_type)
    if expected_category != block.block_category:
        raise ValueError(
            f"block_category {block.block_category!r} does not match block_type "
            f"{block.block_type!r} (expected {expected_category!r})"
        )

    version_verdict, version_reasons = check_unknown_version(
        block.schema_version, block.block_category
    )
    if version_verdict == "reject":
        raise ValueError(version_reasons[0])

    # body 判别联合：body.block_type 必须与顶层 block_type 一致
    body_model = BLOCK_BODY_MODELS.get(block.block_type)
    if body_model is None:
        raise ValueError(f"unknown block_type {block.block_type!r} has no body schema")
    if block.body.block_type != block.block_type:
        raise ValueError(
            f"body.block_type {block.body.block_type!r} != block.block_type {block.block_type!r}"
        )

    # 非 legacy quiz 块必须有确定答案（answer_index 非 None；legacy 投影可空仅展示语义）
    if block.block_type == "quiz" and not block.legacy and block.body.answer_index is None:
        raise ValueError("non-legacy quiz block must set answer_index")

    # 必需知识块必须有 canonical source anchor（legacy 只读投影豁免）
    if (
        block.block_category == "required_knowledge"
        and block.canonical_source_anchor is None
        and not block.legacy
    ):
        raise ValueError("required_knowledge block must carry canonical_source_anchor")

    # 审查 #9（P0）修复：必需测评块（非 legacy）同样必须有 canonical source anchor。
    # 此前 required_assessment 可无锚点发布——测评题必须能溯源到知识库 chunk。
    if (
        block.block_category == "required_assessment"
        and block.canonical_source_anchor is None
        and not block.legacy
    ):
        raise ValueError(
            "required_assessment block must carry canonical_source_anchor"
        )

    # 非 legacy 的必需知识/测评块必须绑定确定 KnowledgePoint（key + id + version）
    if (
        block.block_category in ("required_knowledge", "required_assessment")
        and not block.legacy
    ):
        if block.knowledge_point_key is None:
            raise ValueError(f"{block.block_category} block must carry knowledge_point_key")
        if block.knowledge_point_id is None:
            raise ValueError(f"{block.block_category} block must carry knowledge_point_id")
        if block.knowledge_point_version is None:
            raise ValueError(
                f"{block.block_category} block must carry knowledge_point_version"
            )

    # 可选表现块（非 legacy）：必须继承 canonical 来源或已审核 Block revision
    if (
        block.block_category == "optional_presentation"
        and not block.legacy
        and block.canonical_source_anchor is None
        and block.inherits_from is None
    ):
        raise ValueError(
            "optional_presentation block must inherit canonical_source_anchor "
            "or an approved Block revision (inherits_from)"
        )

    # knowledge_gap 不得作为正式发布内容（不承载新事实）
    if block.block_category == "knowledge_gap":
        if block.canonical_source_anchor is not None:
            raise ValueError("knowledge_gap block must not carry canonical_source_anchor")
        if block.inherits_from is not None:
            raise ValueError("knowledge_gap block must not carry inherits_from")
        if block.data_scope == "formal":
            raise ValueError("knowledge_gap block must not use data_scope=formal")

    # knowledge_point_key 格式与字符集
    if block.knowledge_point_key is not None:
        parse_knowledge_point_key(block.knowledge_point_key)

    # legacy 一致性（legacy 可保留 quiz/答案/解释语义，但一律不可正式发布）
    if block.legacy and not block.legacy_from:
        raise ValueError("legacy block must set legacy_from")
    if not block.legacy and block.legacy_from is not None:
        raise ValueError("non-legacy block must not set legacy_from")
    if block.legacy and block.block_category == "knowledge_gap":
        raise ValueError("legacy projection must not be knowledge_gap")
    if block.legacy and block.canonical_source_anchor is not None:
        raise ValueError("legacy projection must not carry canonical_source_anchor")
    if block.legacy and block.inherits_from is not None:
        raise ValueError("legacy projection must not carry inherits_from")
    # A newly materialized legacy projection can preserve the known source label
    # of a real LLM. It remains a non-formal compatibility view, so the label is
    # only valid for generated content with explicitly unverified provenance.
    if block.legacy and block.execution_mode == "real_provider":
        if block.provider_role != "generation":
            raise ValueError(
                "legacy real_provider projection must use provider_role='generation'"
            )
        if block.legacy_production_mode != "unverified":
            raise ValueError(
                "legacy real_provider projection must use legacy_production_mode='unverified'"
            )
    # Legacy compatibility rows may be demo or test data, never formal truth.
    if block.legacy and block.data_scope == "formal":
        raise ValueError("legacy projection must not use data_scope=formal")
    # legacy 生产方式：legacy 块必须显式 legacy_production_mode，且不得伪写执行方式来源
    if block.legacy and block.legacy_production_mode is None:
        raise ValueError("legacy projection must set legacy_production_mode")
    if not block.legacy and block.legacy_production_mode is not None:
        raise ValueError("non-legacy block must not set legacy_production_mode")

    # 同一 Artifact 不得证明多个独立门禁（防同一 ReviewReport/任务兼任多门禁）
    seen_artifacts: set[int] = set()
    seen_gates: set[str] = set()
    for ref in block.formal_gate_refs:
        if ref.gate in seen_gates:
            raise ValueError(f"duplicate gate ref {ref.gate!r}")
        seen_gates.add(ref.gate)
        if ref.artifact_id is not None:
            if ref.artifact_id in seen_artifacts:
                raise ValueError(
                    f"artifact_id {ref.artifact_id} reused across multiple gates"
                )
            seen_artifacts.add(ref.artifact_id)


# ---------------------------------------------------------------------------
# 发布门禁（§6 fail closed；最终冻结稿）
# ---------------------------------------------------------------------------

GateResolver = Callable[[FormalGateRef], bool]
SourceResolver = Callable[[TypedContentBlock], list[str]]


def _gate_resolver_unproven(ref: FormalGateRef) -> bool:
    """默认 resolver：现有系统无法证明任何 Artifact → 一律返回 False（fail closed）。"""
    return False


def _source_resolver_unproven(block: TypedContentBlock) -> list[str]:
    """默认来源 resolver：无法证明任何来源 → fail closed（blocker）。"""
    return ["source resolver not provided (cannot prove source identity)"]


def _check_gate_refs(
    block: TypedContentBlock,
    resolver: GateResolver | None,
) -> list[str]:
    """校验 formal_gate_refs：必需 gate 集、status=PASS、Artifact 可解析。

    - 全局必需 gate（REAL_LLM、quality_gate）：正式发布时缺失/非 PASS/无法解析 → blocker。
    - required_assessment 块：额外要求 assessment.v1 与 audit.v1 均为 PASS 且可解析。
    - 未知 gate、重复冲突、status != PASS → fail closed。
    """
    reasons: list[str] = []
    resolve = resolver if resolver is not None else _gate_resolver_unproven

    required = set(REQUIRED_GLOBAL_GATES)
    if block.block_category == "required_assessment":
        required |= REQUIRED_ASSESSMENT_GATES

    seen: dict[str, FormalGateStatus] = {}
    for ref in block.formal_gate_refs:
        if ref.gate in seen:
            reasons.append(f"duplicate gate ref {ref.gate!r}")
            continue
        seen[ref.gate] = ref.status
        if ref.status != "PASS":
            reasons.append(f"gate {ref.gate!r} status={ref.status!r} (need PASS)")
            continue
        # 必需 gate 必须可解析到真实 Artifact（ID/hash/session 任一证明）
        if ref.gate in required and not resolve(ref):
            reasons.append(f"gate {ref.gate!r} artifact cannot be resolved")

    for gate in sorted(required - set(seen)):
        reasons.append(f"required gate {gate!r} missing")

    # 未知 gate（不在已知枚举集）：fail closed
    known_gates = REQUIRED_GLOBAL_GATES | REQUIRED_ASSESSMENT_GATES
    for gate in seen:
        if gate not in known_gates:
            reasons.append(f"unknown gate {gate!r}")

    return reasons


def can_publish_formal(
    block: TypedContentBlock,
    *,
    gate_resolver: GateResolver | None = None,
    source_resolver: SourceResolver | None = None,
    required_goals: list[str] | None = None,
) -> tuple[bool, list[str]]:
    """§6 发布门禁（最终冻结稿）：返回 (是否可发布为正式真实内容, 拒绝原因列表)。

    gate_resolver：只读 resolver（验证 FormalGateRef 指向真实 Artifact）；None 时无法证明 → fail closed。
    source_resolver：权威来源 resolver（验证 canonical_source_anchor/inherits_from/KP 绑定）；
    None 时无法证明来源 → fail closed（发布判定必须调用权威来源 resolver）。
    required_goals：课程级必需教学目标（KP keys）；遗漏或仅被 knowledge_gap 覆盖 → 整课阻断（单块视角见 check_course_goal_coverage）。
    """
    reasons: list[str] = []
    source_resolve = source_resolver if source_resolver is not None else _source_resolver_unproven

    # 可选表现的未知版本可被读取侧显式降级，但不可能成为正式可发布内容；
    # 必需/knowledge_gap 的未知版本已经在模型入站阶段拒绝，此处保留纵深防御。
    version_verdict, version_reasons = check_unknown_version(
        block.schema_version, block.block_category
    )
    if version_verdict != "ok":
        reasons.extend(version_reasons)

    # 未知必需 Block 拒绝发布；未知可选表现块才允许显式降级（由渲染层处理）
    if block.legacy:
        reasons.append("legacy projection must not be published as formal content")
    if block.block_category == "knowledge_gap":
        reasons.append("knowledge_gap block must not be published as formal content")

    # 必需知识块：无来源、来源无法证明、stale、审核失败阻止发布
    if block.block_category == "required_knowledge":
        if block.canonical_source_anchor is None:
            reasons.append("required_knowledge block lacks canonical_source_anchor")
        if block.stale:
            reasons.append("required_knowledge block is stale")
        if block.audit_status != "passed":
            reasons.append(f"required_knowledge block audit_status={block.audit_status!r} (need passed)")
        reasons.extend(f"source: {b}" for b in source_resolve(block))

    # 必需测评块：audit passed + 必需 gate 全部 PASS 且可解析
    if block.block_category == "required_assessment":
        if block.audit_status != "passed":
            reasons.append(f"required_assessment block audit_status={block.audit_status!r} (need passed)")
        # 审查 #9（P0）修复：测评块必须携带 canonical 来源锚点（fail-closed）
        if block.canonical_source_anchor is None and not block.legacy:
            reasons.append(
                "required_assessment block lacks canonical_source_anchor"
            )
        reasons.extend(f"source: {b}" for b in source_resolve(block))

    # 可选表现块：必须能证明来源继承（anchor 或 inherits_from）
    if block.block_category == "optional_presentation":
        if block.canonical_source_anchor is None and block.inherits_from is None:
            reasons.append(
                "optional_presentation block lacks canonical_source_anchor and inherits_from"
            )
        reasons.extend(f"source: {b}" for b in source_resolve(block))

    # 正式门禁：必需 gate 集 PASS + Artifact 可解析（fail closed）
    reasons.extend(_check_gate_refs(block, gate_resolver))

    # validator 版本过期 / 时间证据缺失：正式发布 fail closed
    if block.validator_version != TYPED_BLOCK_VALIDATOR_VERSION:
        reasons.append(
            f"validator_version={block.validator_version!r} is outdated (need {TYPED_BLOCK_VALIDATOR_VERSION!r})"
        )
    if not block.legacy and block.revision_hash is None:
        reasons.append("revision_hash missing (content evidence required for formal publish)")

    # 生产方式与数据作用域
    if block.execution_mode in FORMAL_PUBLISH_FORBIDDEN_EXECUTION_MODES:
        reasons.append(f"execution_mode={block.execution_mode!r} forbidden for formal publish")
    if block.data_scope != "formal":
        reasons.append(f"data_scope={block.data_scope!r} (need formal)")

    # 课程级必需教学目标覆盖（单块视角：该块无法证明目标被非 gap 块覆盖时不单独放行）
    if required_goals and block.knowledge_point_key is not None:
        if block.block_category == "knowledge_gap" and block.knowledge_point_key in required_goals:
            reasons.append(f"knowledge_gap block covers required goal {block.knowledge_point_key!r}")
    elif required_goals and block.block_category != "knowledge_gap":
        reasons.append("required_goals provided but block lacks knowledge_point_key to prove coverage")

    return (len(reasons) == 0, reasons)


def check_course_goal_coverage(
    blocks: list[TypedContentBlock],
    required_goals: list[str],
) -> tuple[bool, list[str]]:
    """课程级必需教学目标覆盖门禁（§二.5）。

    每个必需目标必须被至少一个非 gap 块（knowledge_point_key 匹配）覆盖；
    目标缺失或仅被 knowledge_gap 块'覆盖' → 整课正式发布阻断。
    """
    reasons: list[str] = []
    covered: set[str] = set()
    for block in blocks:
        if block.block_category == "knowledge_gap":
            continue
        if block.knowledge_point_key is not None and block.knowledge_point_key in required_goals:
            covered.add(block.knowledge_point_key)
    for goal in required_goals:
        if goal not in covered:
            reasons.append(f"required teaching goal {goal!r} not covered by any non-gap block")
    return (len(reasons) == 0, reasons)


def check_unknown_version(
    schema_version: str, block_category: BlockCategory
) -> tuple[str, list[str]]:
    """§4.5 版本语义：返回 (verdict, reasons)。

    verdict：
      - "ok"：合同版本已知，可继续。
      - "reject"：未知版本且为必需块（知识/测评），必须拒绝发布（publishable=false）。
      - "degrade"：仅未知且明确为 optional_presentation 的块可显式安全降级。
    """
    if schema_version == TYPED_BLOCK_CONTRACT_VERSION:
        return ("ok", [])
    if block_category == "optional_presentation":
        return (
            "degrade",
            [
                f"unknown schema_version {schema_version!r}; explicit optional_presentation may degrade"
            ],
        )
    return (
        "reject",
        [f"unknown schema_version {schema_version!r} for non-optional block"],
    )
