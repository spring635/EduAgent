"""Stage 9 Typed Block 兼容适配器：phase5.courseware.v1 -> typed.block.v1 只读投影（§5.1）。

只读投影原则：不写回旧表、不修改旧数据；投影块标记 legacy=true、audit_status=warning、
legacy_production_mode=legacy_unknown（无证据时禁止伪写 offline_rule/human_authored），
**不可作为新正式内容发布**，仅保证旧内容可读。

最终冻结（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
- 补齐 slide / practice_guide / course_test_item 三类只读适配；
- 生产方式：有真实证据时映射真实枚举值，无证据时 execution_mode="unknown"
  （显式 unknown 状态，禁止伪标 human_authored/offline_rule）；真值见 legacy_production_mode；
- 旧测评保留 quiz/答案/解释语义：投影为 quiz 块（required_assessment，legacy 不可发布），
  answer 能确定时映射 answer_index，无法证明时置 None（仅展示语义）；
- body 按 block_type 构造合法判别联合（含 block_type 判别字段）。
"""

from __future__ import annotations

import re
from typing import Any

from app.models.knowledge import EXECUTION_MODES
from app.schemas.typed_block import TypedContentBlock

LEGACY_FROM = "phase5.courseware.v1"

# slide layout_hint -> block_type 映射（legacy 投影用；保留旧合同语义）
_LAYOUT_TO_BLOCK_TYPE: dict[str, str] = {
    "cover": "summary",
    "objectives": "paragraph",
    "scenario": "example",
    "process": "steps",
    "concept": "concept",
    "comparison": "concept",
    "practice": "steps",
    "troubleshooting": "example",
    "summary": "summary",
}

# phase5.courseware.v1 difficulty_marker -> typed.block.v1 difficulty（§3.2）
_DIFFICULTY_MARKER_MAP: dict[str, str] = {
    "foundational": "foundational",
    "intermediate": "intermediate",
    "advanced": "advanced",
}


def _map_difficulty(difficulty_marker: str | None) -> str:
    mapped = _DIFFICULTY_MARKER_MAP.get(difficulty_marker or "")
    # 未知值显式回退 foundational（§3.2；失真风险由 legacy=warning 状态承载）
    return mapped if mapped is not None else "foundational"


def _clean_legacy_text(content_md: str | None) -> str:
    """旧 content_md 轻量纯文本化：去 markdown 标记、剔除 HTML 标签并按行截断。

    仅展示用途（非解析器）；HTML 标签剔除防投影内容携带脚本进入渲染层。
    """
    if not content_md:
        return ""
    # 先对整段剔除 HTML 标签（`<[^>]*>` 可跨行匹配，防止 `<img`+换行+`onerror=...>` 绕过单行清理）
    content_md = re.sub(r"<[^>]*>", "", content_md)
    lines: list[str] = []
    for raw in content_md.splitlines():
        line = raw.strip()
        if not line:
            continue
        # 代码围栏整行跳过（先于 lstrip 判断，避免 lstrip 剥掉前缀后失效）
        if line.startswith(("```", "~~~")):
            continue
        # 剥离常见 markdown 标题/列表/行内标记（仅展示用途，非解析器）
        stripped = line.lstrip("#*>-` ")
        stripped = stripped.replace("**", "").replace("`", "").replace("__", "")
        lines.append(stripped)
    return "\n".join(lines)[:2000]


def _clean_legacy_title(title: str | None, fallback_no: int) -> str:
    """§5.1 旧内容可读：title 超长截断 200；截断后不足 2 字符回退兜底。"""
    cleaned = (title or "").strip()
    if not cleaned:
        return f"Legacy item {fallback_no}"
    cleaned = cleaned[:200]
    if len(cleaned) < 2:
        return f"Legacy item {fallback_no}"
    return cleaned


def _clean_legacy_tags(tags: list[str] | None) -> list[str]:
    """§5.1 旧内容可读：标签清洗——去空、单元素截断 40、最多 8 个。"""
    cleaned: list[str] = []
    for tag in tags or []:
        item = (tag or "").strip()[:40]
        if item:
            cleaned.append(item)
        if len(cleaned) >= 8:
            break
    return cleaned


def _legacy_position(no: int) -> int:
    """旧数据防御：position 至少为 1。"""
    return no if no >= 1 else 1


_LEGACY_POSITION_KIND_OFFSETS: dict[str, int] = {
    "slide": 1,
    "practice_steps": 2,
    "practice_objective": 3,
    "assessment": 4,
}
_LEGACY_POSITION_KIND_COUNT = len(_LEGACY_POSITION_KIND_OFFSETS)


def _legacy_content_position(kind: str, source_position: int) -> int:
    """Give legacy content kinds disjoint, deterministic course-wide positions.

    Typed Block persistence orders a course globally, rather than separately by
    source table or scope. Keep historical block identifiers based on the
    original normalized row number, while partitioning positions by content
    kind so ``slide #1``, ``practice #1`` and ``test #1`` cannot collide.
    """
    try:
        offset = _LEGACY_POSITION_KIND_OFFSETS[kind]
    except KeyError as exc:  # Internal caller error: do not silently collide.
        raise ValueError(f"unsupported legacy position kind: {kind}") from exc
    return (source_position - 1) * _LEGACY_POSITION_KIND_COUNT + offset


def _legacy_body(block_type: str, cleaned_text: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """按 block_type 构造合法 body（判别联合，含 block_type 判别字段）。"""
    body: dict[str, Any] = dict(extra or {})
    if block_type == "steps":
        lines = [line.strip()[:500] for line in cleaned_text.splitlines() if line.strip()]
        body["steps"] = lines[:20] if lines else ["（无步骤内容）"]
    elif block_type in ("paragraph", "concept", "summary", "example"):
        body["text"] = cleaned_text[:2000] or "（无正文内容）"
        if block_type == "concept" and "key_terms" not in body:
            body["key_terms"] = []
    body["block_type"] = block_type
    return body


def _map_generation_source(generation_source: str | None) -> str:
    """生产方式映射：有真实证据（在既有 EXECUTION_MODES 内）才映射；否则显式 unknown。

    禁止伪标 human_authored/offline_rule——无证据时统一返回 "unknown"，
    真值可信度由 legacy_production_mode（legacy_unknown/unverified）表达。
    """
    if generation_source is not None and generation_source in EXECUTION_MODES:
        return generation_source
    return "unknown"


def _legacy_production_mode(generation_source: str | None) -> str:
    """legacy 生产方式真值：有证据 unverified（证据类型受信任度未验证），无证据 legacy_unknown。"""
    if generation_source is not None:
        return "unverified"
    return "legacy_unknown"


def _legacy_block(
    *,
    course_id: int,
    block_id: str,
    block_type: str,
    block_category: str,
    position: int,
    title: str,
    body: dict[str, Any],
    difficulty: str,
    generation_source: str | None,
    provider_role: str = "none",
    knowledge_tags: list[str] | None = None,
) -> TypedContentBlock:
    """构造 legacy 投影块（统一真值/状态字段；不可正式发布）。"""
    body["block_type"] = block_type
    return TypedContentBlock(
        block_id=block_id,
        block_type=block_type,  # type: ignore[arg-type]
        block_category=block_category,  # type: ignore[arg-type]
        course_id=course_id,
        position=position,
        title=title,
        body=body,
        difficulty=difficulty,
        knowledge_tags=_clean_legacy_tags(knowledge_tags),
        # 生产方式：有真实证据才映射；无证据 execution_mode="unknown"（禁止伪写）
        execution_mode=_map_generation_source(generation_source),
        provider_role=provider_role,
        data_scope="demo",
        audit_status="warning",
        legacy=True,
        legacy_from=LEGACY_FROM,
        legacy_production_mode=_legacy_production_mode(generation_source),
    )


def adapt_course_slide_to_legacy_block(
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
) -> TypedContentBlock:
    """将 `phase5.courseware.v1` 的一个 slide 投影为 legacy Typed Block。"""
    block_type = _LAYOUT_TO_BLOCK_TYPE.get(layout_type or "", "paragraph")
    safe_slide_no = _legacy_position(slide_no)
    cleaned_text = _clean_legacy_text(content_md)
    body = _legacy_body(block_type, cleaned_text)

    return _legacy_block(
        course_id=course_id,
        block_id=f"legacy-{course_id}-slide-{safe_slide_no}",
        block_type=block_type,
        block_category="required_knowledge",
        position=_legacy_content_position("slide", safe_slide_no),
        title=_clean_legacy_title(title, safe_slide_no),
        body=body,
        difficulty=_map_difficulty(difficulty_marker),
        generation_source=generation_source,
        provider_role=provider_role,
        knowledge_tags=knowledge_tags,
    )


def adapt_practice_guide_to_legacy_blocks(
    *,
    course_id: int,
    guide: dict[str, Any],
    generation_source: str | None = None,
    provider_role: str = "none",
) -> list[TypedContentBlock]:
    """将 `practice_guide` 一行投影为 legacy Typed Blocks（只读；不可发布）。

    steps(JSON 数组) -> steps 块；其余字段合并为 summary/paragraph 块。
    """
    source_position = _legacy_position(int(guide.get("id") or 1))
    title = guide.get("title") or "实操指南"
    steps_raw = guide.get("steps") or []
    # 旧数据兼容：steps 可能是 list，也可能是 storage dict（含 "steps" 键）
    if isinstance(steps_raw, dict):
        steps_raw = steps_raw.get("steps") or []
    step_texts = []
    for step in steps_raw[:20]:
        if isinstance(step, dict):
            text = str(step.get("content") or step.get("title") or "").strip()
        else:
            text = str(step).strip()
        # 与 slide 路径一致：剔除 HTML 标签（防 steps 注入脚本进入渲染层）
        text = _clean_legacy_text(text)
        if text:
            step_texts.append(text[:500])
    if not step_texts:
        step_texts = ["（无步骤内容）"]
    blocks: list[TypedContentBlock] = []

    if step_texts:
        blocks.append(
            _legacy_block(
                course_id=course_id,
                block_id=f"legacy-{course_id}-practice-{source_position}-steps",
                block_type="steps",
                block_category="required_knowledge",
                position=_legacy_content_position("practice_steps", source_position),
                title=_clean_legacy_title(title, source_position),
                body={"steps": step_texts},
                difficulty="foundational",
                generation_source=generation_source,
                provider_role=provider_role,
            )
        )
    objective = _clean_legacy_text(str(guide.get("objective") or ""))
    if objective:
        blocks.append(
            _legacy_block(
                course_id=course_id,
                block_id=f"legacy-{course_id}-practice-{source_position}-obj",
                block_type="paragraph",
                block_category="required_knowledge",
                position=_legacy_content_position("practice_objective", source_position),
                title="实操目标",
                body={"text": objective[:2000]},
                difficulty="foundational",
                generation_source=generation_source,
                provider_role=provider_role,
            )
        )
    return blocks


def _map_legacy_quiz_answer(
    answer: str | None, options: list[str]
) -> tuple[int | None, str | None]:
    """将旧 course_test_item.answer 映射为 QuizBody.answer_index 与说明。

    支持：纯数字下标、A/B/C/D 字母、选项文本精确匹配；无法证明时返回 (None, 原因)
    ——legacy 块仅展示语义，禁止伪装答案。
    """
    if answer is None:
        return None, None
    raw = str(answer).strip()
    if not raw:
        return None, None
    if raw.isdigit():
        idx = int(raw)
        if 0 <= idx < len(options):
            return idx, None
    if len(raw) == 1 and raw.isalpha():
        idx = ord(raw.upper()) - ord("A")
        if 0 <= idx < len(options):
            return idx, None
    for idx, opt in enumerate(options):
        if opt == raw:
            return idx, None
    return None, "旧数据答案无法映射到选项下标（答案未知，仅展示）"


def adapt_test_item_to_legacy_block(
    *,
    course_id: int,
    item: dict[str, Any],
    generation_source: str | None = None,
    provider_role: str = "none",
) -> TypedContentBlock:
    """将 `course_test_item` 一行投影为 legacy Typed Block（只读；不可发布）。

    旧测评保留 quiz/答案/解释语义：投影为 quiz 块（required_assessment，legacy 不可发布）；
    answer 能确定时映射 answer_index，无法证明时置 None；解析保留 explanation。
    """
    source_position = _legacy_position(int(item.get("id") or 1))
    question = _clean_legacy_text(str(item.get("question") or ""))
    options_raw = item.get("options") or []
    options: list[str] = []
    for opt in options_raw[:8]:
        if isinstance(opt, dict):
            raw = str(opt.get("label") or opt.get("text") or str(opt))
        else:
            raw = str(opt)
        cleaned = _clean_legacy_text(raw)
        if cleaned:
            options.append(cleaned[:500])
    if not options:
        options = ["（无选项内容）", "（无选项内容）"]
    if len(options) == 1:
        options.append("（无选项内容）")

    answer_index, answer_note = _map_legacy_quiz_answer(item.get("answer"), options)
    explanation = _clean_legacy_text(str(item.get("explanation") or ""))
    body: dict[str, Any] = {
        "question": question[:1000] or "（无题目内容）",
        "options": options,
        "answer_index": answer_index,
        "explanation": explanation[:1000] or None,
    }
    if answer_note is not None:
        body["explanation"] = (explanation[:700] + "；" + answer_note) if explanation else answer_note

    return _legacy_block(
        course_id=course_id,
        block_id=f"legacy-{course_id}-test-{source_position}",
        block_type="quiz",
        block_category="required_assessment",
        position=_legacy_content_position("assessment", source_position),
        title=_clean_legacy_title(str(item.get("question") or "旧测评题"), source_position),
        body=body,
        difficulty=_map_difficulty(item.get("difficulty")),
        generation_source=generation_source,
        provider_role=provider_role,
        knowledge_tags=item.get("knowledge_tags"),
    )
