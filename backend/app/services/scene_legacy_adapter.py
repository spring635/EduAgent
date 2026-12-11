"""Stage 10 Scene legacy 只读投影适配器（docs/designs/stage10-... §8.1）。

旧课程（phase5.courseware.v1 的 course_slide）只读投影为 `lecture` 类型 Scene：
- `legacy=true`、`legacy_from=phase5.courseware.v1`、`data_scope=demo/test`（不可正式发布）；
- `execution_mode` 由 `generation_source` 映射（无证据 → unknown，禁止伪标）；
- Action 为静态 `step`/`speech`（不新增来源；知识性 Action 需 canonical_source_anchor
  或 knowledge_insufficient=true——legacy 投影无 canonical 来源，故统一 knowledge_insufficient=true）；
- 投影不落库（按需实时适配），不改写旧表。
"""

from __future__ import annotations

from app.models.course import CourseSlide
from app.schemas.scene import TypedScene, TypedSceneAction
from app.schemas.scene_action_bodies import StepPayload

LEGACY_SCENE_FROM = "phase5.courseware.v1"
_SCENE_ID_BASE = "legacy-slide"

# 生产方式映射：有真实证据（在 EXECUTION_MODES 内）才映射；否则显式 unknown（禁止伪标）
_EXECUTION_MODES = frozenset(
    {
        "real_provider",
        "offline_rule",
        "seed",
        "mock",
        "fallback",
        "human_authored",
        "unknown",
    }
)


def _map_generation_source(generation_source: str | None) -> str:
    if generation_source is not None and generation_source in _EXECUTION_MODES:
        return generation_source
    return "unknown"


def adapt_course_slide_to_legacy_scene(
    slide: CourseSlide,
    *,
    course_id: int,
    generation_source: str | None = None,
) -> TypedScene:
    """把一张旧 slide 只读投影为 legacy Scene（静态 step 编排，不落库）。"""
    scene_id = f"{_SCENE_ID_BASE}-{max(slide.slide_no, 1)}"
    execution_mode = _map_generation_source(generation_source)
    # 投影块 id 与 Stage 9 typed_block_adapter 的 legacy block id 规则保持一致：
    # block 引用在读取侧由内容块 API 提供；此处 Scene 只声明占位编排关系（不解析真实 block）。
    # 由于 legacy 投影无 canonical 来源，Action 统一 knowledge_insufficient=true。
    scene = TypedScene(
        scene_id=scene_id,
        course_id=course_id,
        position=max(slide.slide_no, 1),
        title=slide.title or f"幻灯片 {slide.slide_no}",
        scene_type="lecture",
        blocks=[
            {
                # legacy 投影不绑定真实 revision（旧表无 typed block 身份），
                # 使用固定占位 hash 表达"无内容 revision 证明"；仅用于静态阅读降级。
                "block_id": f"legacy-slide-{max(slide.slide_no, 1)}",
                "revision_hash": "0" * 64,
                "role": "primary",
            }
        ],
        actions=[],
        execution_mode=execution_mode,
        provider_role="none",
        data_scope="demo",
        audit_status="warning",
        legacy=True,
        legacy_from=LEGACY_SCENE_FROM,
    )
    return scene


def legacy_scene_actions(scene: TypedScene, step_count: int = 3) -> list[TypedSceneAction]:
    """为 legacy Scene 生成静态 step Action（无来源 → knowledge_insufficient=true）。

    只生成展示动作，不新增知识事实；step 内容由前端按 block 静态展示。
    """
    content_hash = "0" * 64
    actions: list[TypedSceneAction] = []
    for position in range(1, max(step_count, 1) + 1):
        actions.append(
            TypedSceneAction(
                action_id=f"legacy-step-{position}",
                action_type="step",
                scene_id=scene.scene_id,
                scene_revision_hash=scene.content_revision_hash or "0" * 64,
                position=position,
                payload=StepPayload(
                    action_type="step", step_no=position, total_steps=step_count
                ),
                bind_block_id=scene.blocks[0].block_id,
                knowledge_insufficient=True,
                execution_mode=scene.execution_mode,
                provider_role="none",
                data_scope=scene.data_scope,
                content_hash=content_hash,
            )
        )
    return actions
