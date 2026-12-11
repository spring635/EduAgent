"""Stage 14A PPTX export adapter (python-pptx, MIT).

只消费 `CourseExportSnapshot`（export_snapshot_service）的纯数据，不直接读库；
保证 PPTX 与离线包 / Web Player 同一内容来源。版式 v1（冻结）：
- 每 scene 起一页，blocks 要点按 6 个/页 自动分页（页脚标注"（续）"）；
- 页脚 = 该页 blocks 的 canonical_source_anchor 摘要 + knowledge_point_key；
- 讲者备注 = scene 内 speech action 文本；
- knowledge_gap 块渲染为警示框文本，不伪造来源。

设计依据：docs/designs/stage14-14a-pptx-offline-rfc.md §3.1。
"""

from __future__ import annotations

import io
from typing import Any

from pptx import Presentation
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Inches, Pt

from app.services.export_snapshot_service import SceneExportSnapshot

# 版式常量（v1 冻结）
SLIDE_WIDTH_IN = 13.333
SLIDE_HEIGHT_IN = 7.5
BLOCKS_PER_PAGE = 6
FONT_CN = "微软雅黑"
FONT_CODE = "Consolas"
BODY_FONT_SIZE = Pt(16)
FOOTER_FONT_SIZE = Pt(9)
TITLE_FONT_SIZE = Pt(28)

# 无来源 block（知识不足）页脚固定文案：不伪造来源
KNOWLEDGE_INSUFFICIENT_FOOTER = "【知识不足】本页未补充无来源内容"


def _body_to_lines(body: dict[str, Any], block_type: str) -> list[str]:
    """将 body 判别联合映射为 PPTX 要点行（纯文本，无外部依赖）。"""
    lines: list[str] = []
    if block_type == "paragraph":
        lines.append(_bounded(str(body.get("text", ""))))
    elif block_type == "concept":
        text = _bounded(str(body.get("text", "")))
        lines.append(text)
        terms = body.get("key_terms") or []
        if terms:
            lines.append("关键术语：" + "、".join(str(t) for t in terms))
    elif block_type == "example":
        title = body.get("title")
        prefix = f"示例：{title}" if title else "示例："
        lines.append(prefix)
        lines.append(_bounded(str(body.get("text", ""))))
    elif block_type == "steps":
        for idx, step in enumerate(body.get("steps") or [], start=1):
            lines.append(f"{idx}. {_bounded(str(step))}")
    elif block_type == "code":
        lines.append(f"代码（{body.get('language', '')}）：")
        code = str(body.get("code", ""))
        lines.extend(_bounded(line) for line in code.splitlines()[:20])
        explanation = body.get("explanation")
        if explanation:
            lines.append(f"说明：{_bounded(str(explanation))}")
    elif block_type == "summary":
        lines.append(_bounded(str(body.get("text", ""))))
    elif block_type == "quiz":
        lines.append(f"题目：{_bounded(str(body.get('question', '')))}")
        for idx, opt in enumerate(body.get("options") or [], start=1):
            lines.append(f"  {chr(64 + idx)}. {_bounded(str(opt))}")
        explanation = body.get("explanation")
        if explanation:
            lines.append(f"解析：{_bounded(str(explanation))}")
    elif block_type == "diagram":
        caption = body.get("caption")
        if caption:
            lines.append(f"图表：{_bounded(str(caption))}")
        desc = body.get("description")
        if desc:
            lines.append(_bounded(str(desc)))
    elif block_type == "concept_map":
        desc = body.get("description")
        if desc:
            lines.append(_bounded(str(desc)))
        nodes = body.get("nodes") or []
        edges = body.get("edges") or []
        if nodes:
            lines.append("节点：" + "、".join(_bounded(str(n)) for n in nodes[:12]))
        if edges:
            lines.append("关系：" + "；".join(_bounded(str(e)) for e in edges[:12]))
    elif block_type == "knowledge_gap":
        lines.append(f"【知识缺口】{_bounded(str(body.get('note', '')))}")
        missing = body.get("missing_goals") or []
        if missing:
            lines.append("未覆盖目标：" + "、".join(str(m) for m in missing))
    else:
        lines.append(f"[{block_type}]（暂不支持该版式，保留标题）")
    return [line for line in lines if line]


def _bounded(text: str, max_len: int = 480) -> str:
    text = " ".join(text.split())
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


def _anchor_footer(block: dict[str, Any]) -> str:
    """引用页脚：canonical_source_anchor 摘要 + knowledge_point_key。"""
    anchor = block.get("canonical_source_anchor") or {}
    parts = []
    if anchor:
        parts.append(
            "来源:"
            + " ".join(
                f"{k}={v}" for k, v in sorted(anchor.items()) if v is not None
            )
        )
    kp = block.get("knowledge_point_key")
    if kp:
        parts.append(f"知识点:{kp}")
    if not parts:
        return KNOWLEDGE_INSUFFICIENT_FOOTER
    return " | ".join(parts)


def _scene_notes(scene: SceneExportSnapshot) -> str:
    """讲者备注 = scene 内 speech action 文本（空则跳过）。"""
    notes: list[str] = []
    for action in scene.actions:
        if action.get("action_type") == "speech":
            text = (action.get("payload") or {}).get("text")
            if text:
                notes.append(str(text).strip())
    return "\n".join(notes)


def _new_slide(prs: Presentation) -> Any:
    layout = prs.slide_layouts[6]  # blank layout
    return prs.slides.add_slide(layout)


def _add_title(slide: Any, text: str) -> None:
    box = slide.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(12.3), Inches(0.9))
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = text
    p.font.size = TITLE_FONT_SIZE
    p.font.bold = True
    p.font.name = FONT_CN
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE


def _add_body(slide: Any, lines: list[str]) -> None:
    box = slide.shapes.add_textbox(Inches(0.6), Inches(1.3), Inches(12.1), Inches(5.2))
    tf = box.text_frame
    tf.word_wrap = True
    first = True
    for line in lines:
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.text = line
        p.font.size = BODY_FONT_SIZE
        p.font.name = FONT_CN
        p.level = 1 if line.startswith("  ") else 0
    box.text_frame.vertical_anchor = MSO_ANCHOR.TOP


def _add_footer(slide: Any, footer: str, page_no: int, total: int) -> None:
    box = slide.shapes.add_textbox(Inches(0.5), Inches(6.9), Inches(12.3), Inches(0.5))
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = footer
    p.font.size = FOOTER_FONT_SIZE
    p.font.name = FONT_CN
    p.alignment = PP_ALIGN.LEFT
    if total > 1:
        p2 = tf.add_paragraph()
        p2.text = f"{page_no}/{total}"
        p2.font.size = FOOTER_FONT_SIZE
        p2.font.name = FONT_CN
        p2.alignment = PP_ALIGN.RIGHT


def render_pptx_bytes(scenes: list[SceneExportSnapshot]) -> bytes:
    """渲染 PPTX 字节流（纯函数，可单测；不触库）。"""
    prs = Presentation()
    prs.slide_width = Inches(SLIDE_WIDTH_IN)
    prs.slide_height = Inches(SLIDE_HEIGHT_IN)

    slide_no = 0
    for scene in scenes:
        blocks = scene.blocks
        if not blocks:
            # 无 block 的 scene：只出标题页
            slide = _new_slide(prs)
            _add_title(slide, scene.scene.get("title") or scene.scene.get("scene_id"))
            notes = _scene_notes(scene)
            if notes:
                slide.notes_slide.notes_text_frame.text = notes
            slide_no += 1
            continue

        # 每个 scene 一页起，blocks 按 BLOCKS_PER_PAGE 分页
        for chunk_idx in range(0, len(blocks), BLOCKS_PER_PAGE):
            chunk = blocks[chunk_idx : chunk_idx + BLOCKS_PER_PAGE]
            slide = _new_slide(prs)
            title = scene.scene.get("title") or scene.scene.get("scene_id")
            if chunk_idx > 0:
                title = f"{title}（续）"
            _add_title(slide, title)

            lines: list[str] = []
            for block in chunk:
                if block.get("title"):
                    lines.append(f"◆ {_bounded(str(block['title']), 60)}")
                lines.extend(_body_to_lines(block.get("body") or {}, block.get("block_type") or ""))
                if block.get("stale"):
                    lines.append("【stale】内容已过时，请先重新审核")
            _add_body(slide, lines)

            footers = [_anchor_footer(b) for b in chunk]
            _add_footer(slide, " | ".join(dict.fromkeys(footers)), chunk_idx // BLOCKS_PER_PAGE + 1, (len(blocks) + BLOCKS_PER_PAGE - 1) // BLOCKS_PER_PAGE)

            notes = _scene_notes(scene)
            if notes:
                slide.notes_slide.notes_text_frame.text = notes
            slide_no += 1

    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()
