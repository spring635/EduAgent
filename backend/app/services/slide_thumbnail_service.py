"""幻灯片缩略图生成与缓存服务。

基于幻灯片标题与 Markdown 内容生成 PNG 缩略图，使用 artifact_storage_service
持久化到文件系统，并通过 content_hash 做缓存判断：幻灯片内容未变更时直接
复用已有缩略图。
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import sys
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.course import CourseSlide
from app.models.slide_thumbnail import CourseSlideThumbnail
from app.services import artifact_storage_service

# ---------------------------------------------------------------------------
# 文本提取
# ---------------------------------------------------------------------------

_BULLET_MAX_LEN = 40
_BULLET_MAX_COUNT = 5


def _extract_slide_text(slide: CourseSlide) -> tuple[str, list[str]]:
    """从幻灯片中提取标题与要点列表。

    Args:
        slide: CourseSlide 对象。

    Returns:
        (标题, 要点列表)。要点最多 5 条，每条不超过 40 字。
    """
    title = (slide.title or "").strip()
    content_md = slide.content_md or ""
    bullets: list[str] = []

    # 优先取 markdown 列表项（- / * / 数字. 开头）
    for line in content_md.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^[-*+]\s+", stripped):
            text = re.sub(r"^[-*+]\s+", "", stripped).strip()
        elif re.match(r"^\d+\.\s+", stripped):
            text = re.sub(r"^\d+\.\s+", "", stripped).strip()
        else:
            continue
        text = re.sub(r"[#*_`>\[\]]+", "", text).strip()
        if not text:
            continue
        if len(text) > _BULLET_MAX_LEN:
            text = text[: _BULLET_MAX_LEN - 1] + "…"
        bullets.append(text)
        if len(bullets) >= _BULLET_MAX_COUNT:
            break

    # 列表项不足时，从普通段落首句补充
    if len(bullets) < _BULLET_MAX_COUNT:
        for line in content_md.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if re.match(r"^[-*+]\s+", stripped) or re.match(r"^\d+\.\s+", stripped):
                continue
            if stripped.startswith("#"):
                continue
            text = re.sub(r"[#*_`>\[\]]+", "", stripped).strip()
            if not text:
                continue
            # 取首句（以。！？.!? 结尾）
            first_sentence = re.split(r"[。！？.!?]", text, maxsplit=1)[0].strip()
            if not first_sentence:
                continue
            if len(first_sentence) > _BULLET_MAX_LEN:
                first_sentence = first_sentence[: _BULLET_MAX_LEN - 1] + "…"
            if first_sentence in bullets:
                continue
            bullets.append(first_sentence)
            if len(bullets) >= _BULLET_MAX_COUNT:
                break

    return title, bullets


# ---------------------------------------------------------------------------
# 中文字体检测
# ---------------------------------------------------------------------------

_WIN_FONT_CANDIDATES = [
    # (字体名, 常见文件路径)
    ("Microsoft YaHei", r"C:\Windows\Fonts\msyh.ttc"),
    ("Microsoft YaHei UI", r"C:\Windows\Fonts\msyh.ttc"),
    ("SimHei", r"C:\Windows\Fonts\simhei.ttf"),
    ("SimSun", r"C:\Windows\Fonts\simsun.ttc"),
    ("KaiTi", r"C:\Windows\Fonts\simkai.ttf"),
    ("FangSong", r"C:\Windows\Fonts\simfang.ttf"),
]


def _find_chinese_font() -> str | None:
    """检测 Windows 系统可用的中文字体。

    Returns:
        字体文件路径（可直接传给 ImageFont.truetype），找不到则返回 None。
    """
    if sys.platform != "win32":
        return None
    for _name, path in _WIN_FONT_CANDIDATES:
        if os.path.isfile(path):
            return path
    return None


# ---------------------------------------------------------------------------
# 缩略图生成
# ---------------------------------------------------------------------------

def generate_slide_thumbnail_image(
    title: str,
    bullets: list[str],
    slide_no: int,
    width: int = 400,
    height: int = 225,
) -> bytes:
    """使用 Pillow 生成幻灯片缩略图 PNG。

    Args:
        title: 幻灯片标题。
        bullets: 要点列表。
        slide_no: 幻灯片页码。
        width: 图像宽度（像素）。
        height: 图像高度（像素）。

    Returns:
        PNG 格式的 bytes。
    """
    from PIL import Image, ImageDraw, ImageFont

    # 背景：浅蓝渐变
    img = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(img)

    # 绘制垂直渐变背景
    top_color = (240, 246, 255)
    bottom_color = (255, 255, 255)
    for y in range(height):
        ratio = y / max(height - 1, 1)
        r = int(top_color[0] + (bottom_color[0] - top_color[0]) * ratio)
        g = int(top_color[1] + (bottom_color[1] - top_color[1]) * ratio)
        b = int(top_color[2] + (bottom_color[2] - top_color[2]) * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # 字体
    font_path = _find_chinese_font()
    try:
        if font_path:
            title_font = ImageFont.truetype(font_path, 22)
            bullet_font = ImageFont.truetype(font_path, 14)
            page_font = ImageFont.truetype(font_path, 11)
        else:
            title_font = ImageFont.load_default()
            bullet_font = ImageFont.load_default()
            page_font = ImageFont.load_default()
    except OSError:
        title_font = ImageFont.load_default()
        bullet_font = ImageFont.load_default()
        page_font = ImageFont.load_default()

    padding = 16
    title_area_height = height // 4

    # 标题（顶部 1/4 区域，深色，粗体感）
    title_color = (30, 41, 59)
    display_title = title.strip() or "未命名幻灯片"
    # 简单截断：超出宽度时加省略号
    try:
        bbox = draw.textbbox((0, 0), display_title, font=title_font)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]
    except AttributeError:
        text_w, text_h = draw.textsize(display_title, font=title_font)
    max_title_w = width - padding * 2
    if text_w > max_title_w:
        # 逐字缩短直到合适
        while display_title and text_w > max_title_w:
            display_title = display_title[:-1]
            try:
                bbox = draw.textbbox((0, 0), display_title + "…", font=title_font)
                text_w = bbox[2] - bbox[0]
            except AttributeError:
                text_w, _ = draw.textsize(display_title + "…", font=title_font)
        display_title += "…"
    title_y = padding + (title_area_height - padding - text_h) // 2
    draw.text((padding, title_y), display_title, fill=title_color, font=title_font)

    # 要点列表（中间区域）
    bullet_color = (71, 85, 105)
    bullet_start_y = title_area_height + 8
    bullet_line_height = 22
    max_bullets = min(len(bullets), (height - bullet_start_y - 30) // bullet_line_height)
    for i in range(max_bullets):
        bullet_text = f"• {bullets[i]}"
        y = bullet_start_y + i * bullet_line_height
        # 截断过长的要点
        try:
            bbox = draw.textbbox((0, 0), bullet_text, font=bullet_font)
            text_w = bbox[2] - bbox[0]
        except AttributeError:
            text_w, _ = draw.textsize(bullet_text, font=bullet_font)
        max_bullet_w = width - padding * 2
        display_bullet = bullet_text
        if text_w > max_bullet_w:
            while display_bullet and text_w > max_bullet_w:
                display_bullet = display_bullet[:-1]
                try:
                    bbox = draw.textbbox((0, 0), display_bullet + "…", font=bullet_font)
                    text_w = bbox[2] - bbox[0]
                except AttributeError:
                    text_w, _ = draw.textsize(display_bullet + "…", font=bullet_font)
            display_bullet += "…"
        draw.text((padding, y), display_bullet, fill=bullet_color, font=bullet_font)

    # 底部装饰线
    line_y = height - 28
    draw.line(
        [(padding, line_y), (width - padding, line_y)],
        fill=(203, 213, 225),
        width=1,
    )

    # 右下角页码角标
    page_text = f"第 {slide_no} 页"
    page_color = (148, 163, 184)
    try:
        bbox = draw.textbbox((0, 0), page_text, font=page_font)
        page_w = bbox[2] - bbox[0]
        page_h = bbox[3] - bbox[1]
    except AttributeError:
        page_w, page_h = draw.textsize(page_text, font=page_font)
    page_x = width - padding - page_w
    page_y = height - padding - page_h
    draw.text((page_x, page_y), page_text, fill=page_color, font=page_font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 缓存与持久化
# ---------------------------------------------------------------------------

def _compute_content_hash(title: str, content_md: str | None) -> str:
    """基于幻灯片标题与内容计算 SHA-256 哈希。"""
    raw = f"{title}\n{content_md or ''}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def get_or_create_thumbnail(
    db: Session,
    course_id: int,
    slide_no: int,
) -> CourseSlideThumbnail:
    """获取或创建幻灯片缩略图记录。

    若已有 course_id + slide_no 的缩略图且 content_hash 匹配，则直接返回；
    否则加载 CourseSlide、生成缩略图、原子写入文件系统并保存记录。

    Args:
        db: 数据库会话。
        course_id: 课程 ID。
        slide_no: 幻灯片序号。

    Returns:
        CourseSlideThumbnail 记录。

    Raises:
        ValueError: 对应幻灯片不存在。
    """
    slide = (
        db.query(CourseSlide)
        .filter(
            CourseSlide.course_id == course_id,
            CourseSlide.slide_no == slide_no,
        )
        .first()
    )
    if slide is None:
        raise ValueError(f"slide not found: course_id={course_id} slide_no={slide_no}")

    content_hash = _compute_content_hash(slide.title, slide.content_md)

    existing = (
        db.query(CourseSlideThumbnail)
        .filter(
            CourseSlideThumbnail.course_id == course_id,
            CourseSlideThumbnail.slide_no == slide_no,
        )
        .first()
    )
    if existing is not None and existing.content_hash == content_hash:
        return existing

    # 生成缩略图
    title, bullets = _extract_slide_text(slide)
    png_bytes = generate_slide_thumbnail_image(title, bullets, slide_no)

    # 生成存储 key 并原子写入
    artifact_uuid = uuid4().hex
    storage_key = artifact_storage_service.new_storage_key(
        artifact_uuid=artifact_uuid,
        artifact_kind="thumbnail",
        suffix=".png",
    )
    artifact_storage_service.write_bytes_atomically(
        artifact_kind="thumbnail",
        storage_key=storage_key,
        content=png_bytes,
    )

    if existing is not None:
        existing.storage_key = storage_key
        existing.content_hash = content_hash
        existing.width = 400
        existing.height = 225
        db.flush()
        return existing

    record = CourseSlideThumbnail(
        course_id=course_id,
        slide_no=slide_no,
        storage_key=storage_key,
        width=400,
        height=225,
        content_hash=content_hash,
    )
    db.add(record)
    db.flush()
    return record
