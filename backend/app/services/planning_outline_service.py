"""Frozen-outline anchor contract (Phase 1.1, decision B plan-first).

A confirmed plan is frozen on the learning goal as
``{"contract_version": "goal.frozen_outline.v1", "outline_hash": ...,
"confirmed_at": ..., "plan": {...}}``.  The outline hash covers the
normalized chapter anchors (chapter_goal / key_points / difficulty /
estimated_minutes per Plan 1.1) so downstream stages can verify programmatically
that generation runs against exactly the outline the user confirmed.

This module is intentionally dependency-light so both the API/service layer
and the orchestrator can import it without import cycles.
"""

from __future__ import annotations

from typing import Any

from app.services.canonical_hash_service import canonical_sha256

__all__ = [
    "FROZEN_OUTLINE_CONTRACT_VERSION",
    "frozen_outline_entry",
    "outline_hash_for_plan",
    "plan_chapter_anchors",
]

FROZEN_OUTLINE_CONTRACT_VERSION = "goal.frozen_outline.v1"


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _safe_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed


def plan_chapter_anchors(planning: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize a planning output into ordered chapter anchors.

    Mirrors the orchestrator's chapter-reference extraction so a frozen
    outline can be verified byte-stably at replay time; a drift-guard test
    keeps the two implementations equal.
    """

    modules = planning.get("modules")
    if not isinstance(modules, list):
        return []

    references: list[dict[str, Any]] = []
    order = 0
    for module_index, module in enumerate(modules, start=1):
        if not isinstance(module, dict):
            continue
        module_title = str(module.get("module_title") or "课程模块")
        normalized_module_index = _safe_int(module.get("module_index"), module_index)
        chapters = module.get("chapters")
        if not isinstance(chapters, list):
            continue
        for chapter_index, chapter in enumerate(chapters, start=1):
            if not isinstance(chapter, dict):
                continue
            order += 1
            normalized_chapter_index = _safe_int(chapter.get("chapter_index"), chapter_index)
            references.append(
                {
                    "order": order,
                    "module_index": normalized_module_index,
                    "chapter_index": normalized_chapter_index,
                    "chapter_id": str(
                        chapter.get("chapter_id")
                        or f"chapter-{normalized_module_index}-{normalized_chapter_index}"
                    ),
                    "module_title": module_title,
                    "chapter_title": str(chapter.get("chapter_title") or "章节内容"),
                    "chapter_goal": str(chapter.get("chapter_goal") or "完成本章学习目标"),
                    "key_points": _string_list(chapter.get("key_points")),
                    "difficulty": str(chapter.get("difficulty") or "入门"),
                    "estimated_minutes": _safe_int(chapter.get("estimated_minutes"), 45),
                }
            )
    return references


def outline_hash_for_plan(planning: dict[str, Any]) -> str:
    """Stable hash over the plan's normalized chapter anchors."""

    return canonical_sha256(plan_chapter_anchors(planning))


def frozen_outline_entry(
    *,
    plan: dict[str, Any],
    confirmed_at: str,
) -> dict[str, Any]:
    """Build the persisted ``goal.plan_outline`` payload."""

    return {
        "contract_version": FROZEN_OUTLINE_CONTRACT_VERSION,
        "outline_hash": outline_hash_for_plan(plan),
        "confirmed_at": confirmed_at,
        "plan": plan,
    }
