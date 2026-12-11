"""只读验证基线：复刻前端 CourseSlides.vue 的渲染路径判定与章节分组逻辑，
对全部 46 门课输出"PPT 讲解模块实际会怎么渲染"的清单。

复刻的前端逻辑（勿随意改动，改了就不是同一把尺子）：
  - 渲染路径：courseware_status == 'ready' -> RevealPlayer(结构化)
              'fallback' && slides.length  -> FallbackRevealPlayer(旧版)
              其余                          -> 空态 EmptyState
  - getChapterOrder(slide)：在 used_chunk_ids 里找 ^chapter-order:(\\d+)$
  - displaySlideGroups：有 marker 的按章节分组；未挂章节的并入最近章节，
    若前面还没有任何章节则进 "课程导览" 组；无 marker 时整课退化为单一分组。
"""
from __future__ import annotations

import argparse
import json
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
OVERVIEW = "课程导览"
FLAT = "课件内容"


def get_chapter_order(used_chunk_ids: list[str] | None) -> int | None:
    """复刻 frontend getChapterOrder()。"""
    for value in used_chunk_ids or []:
        m = MARKER.match(str(value))
        if m:
            return int(m.group(1))
    return None


def group_slides(slides: list[dict], chapter_titles: list[str]) -> list[dict]:
    """复刻 frontend displaySlideGroups() 的分组算法。"""
    has_lineage = any(get_chapter_order(s["used_chunk_ids"]) is not None for s in slides)
    if not has_lineage:
        return [{"key": "flat", "title": FLAT, "slide_count": len(slides)}]

    groups: dict[str, dict] = {}
    order: list[str] = []
    last_key: str | None = None

    def ensure(key: str, title: str) -> dict:
        if key not in groups:
            groups[key] = {"key": key, "title": title, "slide_count": 0}
            order.append(key)
        return groups[key]

    for s in slides:
        n = get_chapter_order(s["used_chunk_ids"])
        if n is not None:
            key = f"chapter-{n}"
            t = (chapter_titles[n - 1].strip() if n - 1 < len(chapter_titles) and chapter_titles[n - 1] else None)
            ensure(key, f"第{n}章 · {t}" if t else f"第{n}章")["slide_count"] += 1
            last_key = key
        elif last_key:
            ensure(last_key, groups[last_key]["title"])["slide_count"] += 1
        else:
            ensure("overview", OVERVIEW)["slide_count"] += 1

    if "overview" in groups and groups["overview"]["slide_count"] == 0:
        groups.pop("overview")
        order.remove("overview")
    return [groups[k] for k in order]


def collect() -> list[dict]:
    rows: list[dict] = []
    with Session(engine) as db:
        for course in db.scalars(select(Course).order_by(Course.id)).all():
            entry = {
                "course_id": course.id,
                "title": course.title,
                "status": course.status,
            }
            slides = db.scalars(
                select(CourseSlide)
                .where(CourseSlide.course_id == course.id)
                .order_by(CourseSlide.slide_no)
            ).all()

            package = None
            try:
                package = load_personalized_rag_package(db, course=course)
            except Exception as exc:  # noqa: BLE001
                entry["package_error"] = f"{type(exc).__name__}: {exc}"

            if package is not None:
                proj = build_courseware_projection(package, course_difficulty=course.difficulty)
                entry["path"] = "structured"
                entry["courseware_status"] = "ready"
                deck_slides = [
                    {
                        "slide_no": s.slide_no,
                        "title": s.title,
                        "used_chunk_ids": list(s.used_chunk_ids),
                    }
                    for s in proj.deck.slides
                ]
                entry["slide_count"] = len(deck_slides)
                entry["groups"] = group_slides(deck_slides, [])
            else:
                entry["courseware_status"] = "fallback"
                legacy = [
                    {
                        "slide_no": s.slide_no,
                        "title": s.title,
                        "used_chunk_ids": list(s.used_chunk_ids or []),
                    }
                    for s in slides
                ]
                entry["slide_count"] = len(legacy)
                if legacy:
                    entry["path"] = "legacy"
                    chapter_titles = [c.get("title", "") or "" for c in (package_chapters(db, course) or [])]
                    entry["groups"] = group_slides(legacy, chapter_titles)
                else:
                    entry["path"] = "EMPTY"
                    entry["groups"] = []
            rows.append(entry)
    return rows


def package_chapters(db: Session, course: Course) -> list[dict]:
    """尽力取出课程章节标题，仅用于目录命名，取不到就退化为 '第N章'。"""
    try:
        from app.services.course_content_service import get_course_content  # type: ignore

        data = get_course_content(db, course_id=course.id, current_user=None)
        return (data or {}).get("view", {}).get("chapters") or []
    except Exception:  # noqa: BLE001
        return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = ap.parse_args()

    rows = collect()
    by_path = Counter(r["path"] for r in rows)
    print("=== RENDER PATH DISTRIBUTION ===")
    for k, v in sorted(by_path.items()):
        print(f"  {k:12s} {v}")

    print("\n=== EMPTY (PPT 模块不渲染任何内容) ===")
    for r in rows:
        if r["path"] == "EMPTY":
            print(f"  course={r['course_id']:3d} status={r['status']!r:10s} slides=0 | {r['title'][:40]}")

    print("\n=== FLAT GROUP (无章节分组，整课一个桶) ===")
    for r in rows:
        gs = r.get("groups") or []
        if len(gs) == 1 and gs[0]["key"] == "flat":
            print(f"  course={r['course_id']:3d} slides={r['slide_count']:3d} | {r['title'][:40]}")

    print("\n=== CHAPTER GROUPS (分组形状) ===")
    shapes = Counter()
    for r in rows:
        gs = r.get("groups") or []
        shapes[tuple((g["key"], g["slide_count"]) for g in gs)] += 1
    for shape, n in shapes.most_common():
        print(f"  x{n}: {list(shape)}")

    print("\n=== PER-COURSE GROUP DETAIL ===")
    for r in rows:
        gs = r.get("groups") or []
        desc = " | ".join(f"{g['title']}({g['slide_count']})" for g in gs) or "-"
        print(f"  course={r['course_id']:3d} {r['path']:11s} n={r['slide_count']:3d} {desc}")

    if args.json:
        print("\n=== JSON ===")
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
