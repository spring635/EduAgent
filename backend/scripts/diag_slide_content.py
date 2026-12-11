"""只读诊断：统计各课程 CourseSlide 的存量与 content_html / content_md 形态。

用于判断 fallback 渲染路径在不同课程章节下为何表现不一致。
"""
from __future__ import annotations

import json
import re
import sys
import traceback
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import engine
from app.models.course import Course, CourseSlide


def classify(html: str, md: str) -> str:
    if html and html.strip():
        stripped = html.strip()
        if re.search(r"<section[^>]*class=\"[^\"]*reveal", stripped):
            return "html:reveal-section"
        if re.search(r"^<(section|div|h1|h2|p|ul|ol|article)\b", stripped, re.I):
            return "html:fragment"
        return "html:other"
    if md and md.strip():
        return "md-only"
    return "empty"


def main() -> int:
    rows = []
    with Session(engine) as db:
        counts = dict(
            db.execute(
                select(CourseSlide.course_id, func.count(CourseSlide.id)).group_by(
                    CourseSlide.course_id
                )
            ).all()
        )
        courses = db.scalars(select(Course).order_by(Course.id)).all()
        for course in courses:
            n = counts.get(course.id, 0)
            slides = (
                db.scalars(
                    select(CourseSlide)
                    .where(CourseSlide.course_id == course.id)
                    .order_by(CourseSlide.slide_no)
                ).all()
                if n
                else []
            )
            kinds = Counter(classify(s.content_html or "", s.content_md or "") for s in slides)
            layouts = Counter((s.layout_type or "") for s in slides)
            empty_html = sum(1 for s in slides if not (s.content_html or "").strip())
            rows.append(
                {
                    "course_id": course.id,
                    "title": course.title,
                    "slide_rows": n,
                    "empty_html": empty_html,
                    "content_kinds": dict(kinds),
                    "layout_types": dict(layouts),
                }
            )

    no_slides = [r for r in rows if r["slide_rows"] == 0]
    empty_html = [r for r in rows if r["slide_rows"] > 0 and r["empty_html"] > 0]
    with_slides = [r for r in rows if r["slide_rows"] > 0]

    print("=== SUMMARY ===")
    print(f"courses                      : {len(rows)}")
    print(f"courses with 0 slide rows    : {len(no_slides)}")
    print(f"courses with slides          : {len(with_slides)}")
    print(f"courses w/ empty content_html: {len(empty_html)}")
    kind_total = Counter()
    for r in with_slides:
        kind_total.update(r["content_kinds"])
    print(f"content kinds (slide-level)  : {dict(kind_total)}")

    print("\n=== COURSES WITH 0 SLIDES ===")
    print(json.dumps(no_slides, ensure_ascii=False, indent=2))

    print("\n=== COURSES WITH EMPTY content_html ===")
    print(json.dumps(empty_html, ensure_ascii=False, indent=2))

    print("\n=== FULL DETAIL ===")
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
