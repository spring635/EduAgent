"""Stage 9 Typed Block 服务层：课程内容块的只读投影与序列化（§5.1/退出门禁 1）。

本层不写库、不迁移；将既有 course_slide / practice_guide / course_test_item 数据
投影为 `typed.block.v1` 视图，并附加发布门禁结果（publishable / publish_blockers）。

最终冻结（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
- 补齐 slide / practice / test 三类只读投影；
- 生产方式 legacy_unknown/unknown（禁止伪写 offline_rule/human_authored）；
- 支持课程级必需教学目标覆盖门禁 + 课程级 publishable/blockers；
- 发布判定必须调用权威来源 resolver（can_publish_formal 的 source_resolver 接线）。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.typed_block import (
    DataScope,
    TypedContentBlock,
    can_publish_formal,
    check_course_goal_coverage,
)
from app.services.typed_block_adapter import (
    adapt_course_slide_to_legacy_block,
    adapt_practice_guide_to_legacy_blocks,
    adapt_test_item_to_legacy_block,
)

CONTENT_BLOCKS_API_CONTRACT_VERSION = "typed.block.read.v1"


class BlockProjection(BaseModel):
    """API 序列化单元：Block + 发布门禁投影（不污染 TypedContentBlock 合同本身）。"""

    model_config = ConfigDict(extra="forbid")

    block: TypedContentBlock
    publishable: bool
    publish_blockers: list[str] = Field(default_factory=list)


class ContentBlocksResponse(BaseModel):
    """`GET /courses/{course_id}/content-blocks` 响应合同。"""

    model_config = ConfigDict(extra="forbid")

    contract_version: str = CONTENT_BLOCKS_API_CONTRACT_VERSION
    course_id: int = Field(ge=1)
    data_scope: DataScope
    blocks: list[BlockProjection]
    # 课程级必需教学目标覆盖门禁结果
    required_goals: list[str] = Field(default_factory=list)
    goals_covered: bool = True
    goal_blockers: list[str] = Field(default_factory=list)
    # 课程级正式发布判定：全部 Block 可发布且教学目标覆盖达标
    course_publishable: bool = False
    course_publish_blockers: list[str] = Field(default_factory=list)


def _project_block(block: TypedContentBlock, gate_resolver=None, source_resolver=None) -> BlockProjection:
    publishable, blockers = can_publish_formal(
        block,
        gate_resolver=gate_resolver,
        source_resolver=source_resolver,
    )
    return BlockProjection(block=block, publishable=publishable, publish_blockers=blockers)


def project_legacy_slide(
    *,
    course_id: int,
    slide_no: int,
    title: str,
    layout_type: str | None = None,
    difficulty_marker: str | None = None,
    knowledge_tags: list[str] | None = None,
    generation_source: str | None = None,
    provider_role: str = "none",
    content_md: str | None = None,
    gate_resolver=None,
    source_resolver=None,
) -> BlockProjection:
    """将一条旧 `course_slide` 投影为 Block 投影（legacy 视图，不可发布 formal）。"""
    block = adapt_course_slide_to_legacy_block(
        course_id=course_id,
        slide_no=slide_no,
        title=title,
        layout_type=layout_type,
        difficulty_marker=difficulty_marker,
        knowledge_tags=knowledge_tags,
        generation_source=generation_source,
        provider_role=provider_role,
        content_md=content_md,
    )
    return _project_block(block, gate_resolver=gate_resolver, source_resolver=source_resolver)


def project_practice_guide(
    *,
    course_id: int,
    guide: dict,
    generation_source: str | None = None,
    provider_role: str = "none",
    gate_resolver=None,
    source_resolver=None,
) -> list[BlockProjection]:
    """将一条 `practice_guide` 投影为 Block 投影列表（legacy，不可发布）。"""
    blocks = adapt_practice_guide_to_legacy_blocks(
        course_id=course_id,
        guide=guide,
        generation_source=generation_source,
        provider_role=provider_role,
    )
    return [
        _project_block(b, gate_resolver=gate_resolver, source_resolver=source_resolver)
        for b in blocks
    ]


def project_test_item(
    *,
    course_id: int,
    item: dict,
    generation_source: str | None = None,
    provider_role: str = "none",
    gate_resolver=None,
    source_resolver=None,
) -> BlockProjection:
    """将一条 `course_test_item` 投影为 Block 投影（legacy，不可发布）。"""
    block = adapt_test_item_to_legacy_block(
        course_id=course_id,
        item=item,
        generation_source=generation_source,
        provider_role=provider_role,
    )
    return _project_block(block, gate_resolver=gate_resolver, source_resolver=source_resolver)


def build_content_blocks_response(
    *,
    course_id: int,
    slides: list[dict],
    data_scope: DataScope = "demo",
    practice: list[dict] | None = None,
    tests: list[dict] | None = None,
    required_goals: list[str] | None = None,
    gate_resolver=None,
    source_resolver=None,
) -> ContentBlocksResponse:
    """将课程的既有 slides/practice/test 投影为统一 Block 响应。

    §9 决议 15（读取侧过滤）：只返回 data_scope 与请求作用域一致的块；
    formal 视图不会回退 demo/test 内容（formal 空数据必须为空）。
    发布判定调用 can_publish_formal，其中来源证明必须由 source_resolver 提供
    （无法证明时 fail closed）；课程级 course_publishable 由全部 Block 与目标覆盖共同决定。
    """
    projections: list[BlockProjection] = []
    for index, slide in enumerate(slides):
        projections.append(
            project_legacy_slide(
                course_id=course_id,
                slide_no=slide.get("slide_no") or index + 1,
                title=slide.get("title") or "",
                layout_type=slide.get("layout_type"),
                difficulty_marker=slide.get("difficulty_marker"),
                knowledge_tags=slide.get("knowledge_tags"),
                generation_source=slide.get("generation_source"),
                provider_role=slide.get("provider_role", "none"),
                content_md=slide.get("content_md"),
                gate_resolver=gate_resolver,
                source_resolver=source_resolver,
            )
        )
    for guide in practice or []:
        projections.extend(
            project_practice_guide(
                course_id=course_id,
                guide=guide,
                generation_source=guide.get("generation_source"),
                provider_role=guide.get("provider_role", "none"),
                gate_resolver=gate_resolver,
                source_resolver=source_resolver,
            )
        )
    for item in tests or []:
        projections.append(
            project_test_item(
                course_id=course_id,
                item=item,
                generation_source=item.get("generation_source"),
                provider_role=item.get("provider_role", "none"),
                gate_resolver=gate_resolver,
                source_resolver=source_resolver,
            )
        )

    filtered = [p for p in projections if p.block.data_scope == data_scope]
    goals = list(required_goals or [])
    goals_covered, goal_blockers = True, []
    if goals:
        goals_covered, goal_blockers = check_course_goal_coverage(
            [p.block for p in filtered], goals
        )

    # 课程级正式发布判定：无目标时视为课程覆盖不达标（fail closed），
    # 全部块可发布且目标覆盖达标才可发布
    course_publishable = bool(filtered) and goals_covered and all(
        p.publishable for p in filtered
    )
    course_publish_blockers: list[str] = []
    if not filtered:
        course_publish_blockers.append("no blocks in requested data_scope")
    if not goals_covered:
        course_publish_blockers.extend(goal_blockers)
    for p in filtered:
        if not p.publishable:
            course_publish_blockers.append(
                f"block {p.block.block_id!r} not publishable: {p.publish_blockers[0] if p.publish_blockers else 'unknown'}"
            )

    return ContentBlocksResponse(
        course_id=course_id,
        data_scope=data_scope,
        blocks=filtered,
        required_goals=goals,
        goals_covered=goals_covered,
        goal_blockers=goal_blockers,
        course_publishable=course_publishable,
        course_publish_blockers=course_publish_blockers,
    )
