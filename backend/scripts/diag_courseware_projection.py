"""只读诊断：对每门课程尝试构建 courseware 投影，输出成功/失败与失败原因。

不写库、不改配置、不发起外部请求。
"""
from __future__ import annotations

import json
import sys
import traceback

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import engine
from app.models.course import Course
from app.services.courseware_service import build_courseware_projection
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
)

REQUIRED_TAGS = (
    "document_loading",
    "text_chunking",
    "vector_embedding",
    "retrieval",
    "prompt_assembly",
    "answer_generation",
)


def main() -> int:
    rows: list[dict] = []
    with Session(engine) as db:
        courses = db.scalars(select(Course).order_by(Course.id)).all()
        print(f"total courses: {len(courses)}")
        for course in courses:
            entry: dict = {
                "course_id": course.id,
                "title": course.title,
                "domain": course.domain,
                "topic": course.topic,
            }
            try:
                package = load_personalized_rag_package(db, course=course)
            except Exception as exc:  # noqa: BLE001
                entry["package"] = f"LOAD_ERROR: {type(exc).__name__}: {exc}"
                rows.append(entry)
                continue

            if package is None:
                entry["package"] = "None (legacy -> fallback)"
                rows.append(entry)
                continue

            entry["package"] = "loaded"
            entry["segment"] = package.handout.learner_segment
            entry["chapter_count"] = len(package.handout.chapters)
            chapter_tags = [
                sorted(set(c.knowledge_tags)) for c in package.handout.chapters
            ]
            entry["chapter_tags"] = chapter_tags
            all_tags = {t for tags in chapter_tags for t in tags}
            entry["missing_tags"] = sorted(set(REQUIRED_TAGS) - all_tags)

            try:
                projection = build_courseware_projection(
                    package, course_difficulty=course.difficulty
                )
                entry["projection"] = "OK"
                entry["slide_count"] = len(projection.deck.slides)
            except Exception as exc:  # noqa: BLE001
                entry["projection"] = f"FAIL: {type(exc).__name__}: {exc}"
            rows.append(entry)

    ok = [r for r in rows if r.get("projection") == "OK"]
    fail = [r for r in rows if str(r.get("projection", "")).startswith("FAIL")]
    none_pkg = [r for r in rows if r.get("package") == "None (legacy -> fallback)"]
    load_err = [r for r in rows if str(r.get("package", "")).startswith("LOAD_ERROR")]

    print("\n=== SUMMARY ===")
    print(f"projection OK          : {len(ok)}")
    print(f"projection FAIL        : {len(fail)}")
    print(f"package None (fallback): {len(none_pkg)}")
    print(f"package LOAD_ERROR     : {len(load_err)}")

    print("\n=== DETAIL ===")
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
