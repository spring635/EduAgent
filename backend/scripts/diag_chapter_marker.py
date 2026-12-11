"""只读诊断：检查 legacy CourseSlide 的 used_chunk_ids 是否携带 chapter-order 标记，
以及结构化 deck 的 chapter_order 字段分布，用于判断两条路径的章节分组是否一致。
"""
from __future__ import annotations

import re
import sys
import traceback
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import engine
from app.models.course import Course, CourseSlide
from app.services.courseware_service import build_courseware_projection
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
)

MARKER = re.compile(r"^chapter-order:(\d+)$")


def main() -> int:
    with Session(engine) as db:
        slides = db.scalars(
            select(CourseSlide).order_by(CourseSlide.course_id, CourseSlide.slide_no)
        ).all()
        print(f"total CourseSlide rows: {len(slides)}")

        per_course: dict[int, Counter] = {}
        for s in slides:
            c = per_course.setdefault(s.course_id, Counter())
            vals = s.used_chunk_ids or []
            has_marker = any(MARKER.match(str(v)) for v in vals)
            c["rows"] += 1
            c["with_marker"] += 1 if has_marker else 0
            if not vals:
                c["empty_chunk_ids"] += 1
            elif not has_marker:
                c["other_chunk_ids"] += 1

        marker_courses = sorted(cid for cid, c in per_course.items() if c["with_marker"] > 0)
        no_marker_courses = sorted(cid for cid, c in per_course.items() if c["with_marker"] == 0)
        print(f"\ncourses with chapter-order marker : {len(marker_courses)} -> {marker_courses[:30]}")
        print(f"courses WITHOUT any marker        : {len(no_marker_courses)} -> {no_marker_courses[:30]}")

        print("\n=== SAMPLE used_chunk_ids (courses without marker) ===")
        shown = 0
        for s in slides:
            if shown >= 12:
                break
            vals = s.used_chunk_ids or []
            if vals and not any(MARKER.match(str(v)) for v in vals):
                print(f"  course={s.course_id} no={s.slide_no} layout={s.layout_type} -> {vals[:4]}")
                shown += 1

        print("\n=== SAMPLE used_chunk_ids (courses with marker) ===")
        shown = 0
        for s in slides:
            if shown >= 8:
                break
            vals = s.used_chunk_ids or []
            if any(MARKER.match(str(v)) for v in vals):
                print(f"  course={s.course_id} no={s.slide_no} layout={s.layout_type} -> {vals[:4]}")
                shown += 1

        print("\n=== STRUCTURED DECK chapter metadata ===")
        for course in db.scalars(select(Course).order_by(Course.id)).all():
            pkg = load_personalized_rag_package(db, course=course)
            if pkg is None:
                continue
            proj = build_courseware_projection(pkg, course_difficulty=course.difficulty)
            print(f"  course={course.id} {course.title[:30]}")
            print(f"    used_chunk_ids: {[sl.used_chunk_ids for sl in proj.deck.slides]}")
            print(f"    layout_hint   : {[sl.layout_hint for sl in proj.deck.slides]}")
            print(f"    slide keys    : {sorted(proj.deck.slides[0].model_dump().keys())}")
            break  # 结构一致，看一门即可
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
