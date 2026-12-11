"""Stage 10 Scene/Action 内容 hash 纯函数（§2.5/§3.3）。

不写库：本模块只计算 Scene 的 `content_revision_hash` 与 Action 的 `content_hash`；
持久化与回滚由 20260804_1800 迁移承接。

语义（与阶段 9 `compute_block_revision_hash` 一致）：
- 只覆盖内容身份（编排引用、payload、真值四维），治理字段（audit_status、
  formal_gate_refs、stale、validator_version、governance_revision、时间戳）不进内容 hash；
- 治理状态变化走 `governance_revision`，不改变内容 hash；
- blocks/actions 按稳定顺序排序后拼接，保证相同编排产生相同 hash。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

SCENE_HASH_ALGORITHM_VERSION = "scene.hash.v1"
ACTION_HASH_ALGORITHM_VERSION = "action.hash.v1"


def _stable_dumps(data: dict[str, Any]) -> str:
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )


def compute_action_content_hash(
    *,
    action_id: str,
    action_type: str,
    payload: dict[str, Any],
    bind_block_id: str | None,
    canonical_source_anchor: dict[str, Any] | None,
    knowledge_insufficient: bool,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
) -> str:
    """Action 内容 hash：payload 与来源继承身份（§3.3 content_hash）。"""
    data = {
        "action_id": action_id,
        "action_type": action_type,
        "payload": payload,
        "bind_block_id": bind_block_id,
        "canonical_source_anchor": canonical_source_anchor,
        "knowledge_insufficient": knowledge_insufficient,
        "execution_mode": execution_mode,
        "provider_role": provider_role,
        "data_scope": data_scope,
    }
    serialized = _stable_dumps(data)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def compute_scene_content_revision_hash(
    *,
    scene_id: str,
    course_id: int,
    position: int,
    title: str,
    scene_type: str,
    chapter_key: str | None,
    learning_objectives: list[str],
    knowledge_point_key: str | None,
    blocks: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    formal_gate_refs: list[dict[str, Any]],
    audit_status: str,
    validator_version: str,
    stale: bool,
    governance_revision: int,
    legacy: bool,
    legacy_from: str | None,
) -> str:
    """Scene 内容 hash（§2.5）。

    包含所有会改变课程展示、执行、来源或发布语义的字段。此前只覆盖
    scene_id/course_id/position/refs，标题、类型、目标和真值变化会被错误判为
    unchanged，导致旧 Action 继续执行。
    """
    sorted_blocks = sorted(
        blocks,
        key=lambda b: (b["block_id"], b["revision_hash"], b.get("role", "")),
    )
    sorted_actions = sorted(
        actions,
        key=lambda a: (a["position"], a["action_id"], a["content_hash"]),
    )
    data = {
        "scene_id": scene_id,
        "course_id": course_id,
        "position": position,
        "title": title,
        "scene_type": scene_type,
        "chapter_key": chapter_key,
        "learning_objectives": learning_objectives,
        "knowledge_point_key": knowledge_point_key,
        "blocks": sorted_blocks,
        "actions": sorted_actions,
        "execution_mode": execution_mode,
        "provider_role": provider_role,
        "data_scope": data_scope,
        "formal_gate_refs": formal_gate_refs,
        "audit_status": audit_status,
        "validator_version": validator_version,
        "stale": stale,
        "governance_revision": governance_revision,
        "legacy": legacy,
        "legacy_from": legacy_from,
    }
    serialized = _stable_dumps(data)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
