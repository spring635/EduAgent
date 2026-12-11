"""Diagnostic #2: inspect legacy (fallback) slide payloads per course/chapter.

Goal: find why some chapters render and others do not.
"""
from __future__ import annotations

import re
from collections import Counter, OrderedDict

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.course import Course, CourseSlide

CHAPTER_RE = re.compile(r"^chapter-order:(\d+)$")


def chapter_order(used_chunk_ids):
    for value in used_chunk_ids or []:
        m = CHAPTER_RE.match(str(value))
        if m:
            return int(m.group(1))
    return None


def rich(html: str) -> bool:
    html = (html or "").strip()
    return bool(html) and bool(re.search(r"<[a-z][\s\S]*>", html, re.I))


def main():
    db = SessionLocal()
    try:
        courses = db.scalars(select(Course).order_by(Course.id)).all()
        for course in courses:
            slides = db.scalars(
                select(CourseSlide)
                .where(CourseSlide.course_id == course.id)
                .order_by(CourseSlide.slide_no)
            ).all()
            if not slides:
                continue

            orders = [chapter_order(s.used_chunk_ids) for s in slides]
            grouped = sum(1 for o in orders if o is not None)
            layouts = Counter(s.layout_type or "content" for s in slides)
            rich_count = sum(1 for s in slides if rich(s.content_html))
            md_only = sum(1 for s in slides if not rich(s.content_html) and (s.content_md or "").strip())
            empty = sum(1 for s in slides if not (s.content_html or "").strip() and not (s.content_md or "").strip())
            # distinct root class names found in content_html
            classes = Counter()
            for s in slides:
                for cls in re.findall(r'class="([^"]+)"', s.content_html or ""):
                    for token in cls.split():
                        classes[token] += 1

            print(f"=== course {course.id} | {course.title[:40]}")
            print(f"    slides={len(slides)} grouped={grouped} rich_html={rich_count} md_only={md_only} empty={empty}")
            print(f"    layouts={dict(layouts)}")
            top = [c for c, _ in classes.most_common(8)]
            print(f"    top_classes={top}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
