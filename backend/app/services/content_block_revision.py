"""Stage 9 Block 级局部更新与 revision 纯函数（§3.6/交付物 5；最终冻结稿）。

不写库：本模块只计算 revision hash 与局部更新后的新块/修订记录；
持久化与回滚策略由 20260803_1700 迁移（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01 授权）承接。

最终冻结（相对草案的修正）：
- `revision_hash` 覆盖 schema version、内容、KnowledgePoint 与来源身份（含真值四维中的生产方式），
  排除审核/gate/stale/时间戳/展示标签/legacy 元数据等治理字段；
- 治理状态变化（audit/gate/stale）通过 `governance_revision` 递增表达，不改变内容 hash；
- body 更新必须重新 model_validate（body 为判别联合，禁止 model_copy 绕过新 validator）；
- 正文变化后 audit_status 重置为 pending、清空旧 formal_gate_refs、governance_revision 递增，
  重新执行来源、validator 与发布判断。
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.schemas.typed_block import TypedContentBlock

REVISION_ALGORITHM_VERSION = "typed.block.revision.v1"

# 内容身份字段集：revision_hash 覆盖 schema version、内容、KnowledgePoint 与来源身份。
# 治理字段（audit_status、formal_gate_refs、stale、validator_version、governance_revision、
# legacy 元数据、display_hint、knowledge_tags、created_at/updated_at、revision_hash）不进内容 hash。
HASH_INCLUDE_FIELDS: frozenset[str] = frozenset(
    {
        "body",
        "block_id",
        "block_type",
        "block_category",
        "course_id",
        "schema_version",
        "position",
        "title",
        "difficulty",
        "knowledge_point_key",
        "knowledge_point_id",
        "knowledge_point_version",
        "canonical_source_anchor",
        "inherits_from",
        "execution_mode",
        "provider_role",
        "data_scope",
    }
)


def compute_block_revision_hash(block: TypedContentBlock) -> str:
    """计算 Block 的 SHA-256 内容哈希（§3.6 revision_hash；最终冻结稿）。

    只覆盖 `HASH_INCLUDE_FIELDS`（内容 + KnowledgePoint + 来源身份 + 生产方式）：
    审核、gate、stale、时间戳、展示标签等状态变化不会误改内容 hash。
    """
    data = block.model_dump(
        mode="json",
        include=set(HASH_INCLUDE_FIELDS),
    )
    serialized = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def create_local_update(
    block: TypedContentBlock,
    *,
    new_body: dict[str, Any],
    operator: str,
    updated_at: datetime | None = None,
) -> tuple[TypedContentBlock, dict[str, Any]]:
    """Block 级局部更新（§6 实施顺序 6 / 交付物 5；最终冻结稿）。

    返回 (新块, 修订记录)：
    - 新块通过完整重新 model_validate（body 走判别联合结构化校验）；
    - audit_status 重置为 pending、formal_gate_refs 清空、governance_revision 递增
      （正文变化后必须重新审核与门禁判断；治理变化不改变内容 hash）；
    - stale 保留（来源漂移状态与正文无关，由来源 resolver 另行评估）；
    - block_id / knowledge 连接 / 真值四维保持不变。
    """
    before_hash = compute_block_revision_hash(block)
    # 单次取值：新块与修订记录共享同一时间戳，避免审计失真
    now = updated_at or datetime.now(timezone.utc)

    new_payload = block.model_dump(mode="json")
    new_payload.update(
        {
            "body": copy.deepcopy(new_body),
            "audit_status": "pending",  # 正文变化：重置审核
            "formal_gate_refs": [],  # 正文变化：清空旧门禁引用，重新执行发布判断
            "governance_revision": block.governance_revision + 1,  # 治理版本递增
            "revision_hash": None,  # 由下方重算
            "updated_at": now,
        }
    )
    # 重新 model_validate：body 判别联合、legacy/来源/格式校验全部重跑
    new_block = TypedContentBlock.model_validate(new_payload)

    after_hash = compute_block_revision_hash(new_block)
    new_block = new_block.model_copy(update={"revision_hash": after_hash})

    revision_record = {
        "algorithm_version": REVISION_ALGORITHM_VERSION,
        "block_id": block.block_id,
        "before_hash": before_hash,
        "after_hash": after_hash,
        "operator": operator,
        "updated_at": now.isoformat(),
        "audit_reset": True,
        "gate_refs_cleared": True,
        "governance_revision": new_block.governance_revision,
    }
    return new_block, revision_record
