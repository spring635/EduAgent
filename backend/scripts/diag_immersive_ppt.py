"""Diagnostic: reproduce the immersive PPT rendering state for every course.

Mirrors frontend CourseSlides.vue logic (chapter grouping, active slide, player routing)
against the real backend data so we can see which courses/chapters break.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.course import Course, CourseSlide
from app.models.user import UserAccount
from app.services.course_service import get_course_slides

CHAPTER_RE = re.compile(r"^chapter-order:(\d+)$")


def chapter_order(used_chunk_ids):
    for value in used_chunk_ids or []:
        m = CHAPTER_RE.match(str(value))
        if m:
            return int(m.group(1))
    return None


def has_rich_html(html: str) -> bool:
    html = (html or "").strip()
    return bool(html) and bool(re.search(r"<[a-z][\s\S]*>", html, re.I))


def analyze():
    db = SessionLocal()
    try:
        courses = db.scalars(select(Course).order_by(Course.id)).all()
        print(f"{'ID':>4} {'status':<12} {'err':<28} {'slides':>6} {'deck':>5} {'groups':>6} {'emptyHtml':>9}  title")
        print("-" * 130)
        summary = Counter()
        problems = []
        for course in courses:
            # 以课程所有者身份访问，绕过 published 门禁（诊断需要覆盖 draft 课程）
            owner = db.get(UserAccount, course.user_id)
            try:
                result = get_course_slides(db, course_id=course.id, current_user=owner)
            except Exception as exc:  # noqa: BLE001
                print(f"{course.id:>4} EXCEPTION {type(exc).__name__}: {exc}")
                summary["exception"] += 1
                problems.append((course.id, "exception", str(exc)))
                continue

            status = result.get("courseware_status")
            err = result.get("courseware_error") or "-"
            slides = result["slides"]
            deck = result.get("courseware") or {}
            deck_slides = deck.get("slides") or []

            # ---- fallback path analysis (legacy slides) ----
            empty_html = sum(1 for s in slides if not (s["content_html"] or "").strip())
            no_rich = sum(1 for s in slides if not has_rich_html(s["content_html"]))
            slide_nos = [s["slide_no"] for s in slides]
            dup_no = [no for no, c in Counter(slide_nos).items() if c > 1]

            # ---- structured deck chapter grouping (mirrors displaySlideGroups) ----
            groups = 0
            if status == "ready" and deck_slides:
                keys = []
                for s in deck_slides:
                    order = chapter_order(s.get("used_chunk_ids"))
                    keys.append("overview" if order is None else f"chapter-{order}")
                groups = len(dict.fromkeys(keys))

            summary[status] += 1
            print(
                f"{course.id:>4} {status:<12} {err:<28} {len(slides):>6} {len(deck_slides):>5} "
                f"{groups:>6} {empty_html:>9}  {course.title[:44]}"
            )

            # ---- problem detection ----
            if status == "unavailable":
                problems.append((course.id, "courseware_unavailable", err))
            if dup_no:
                problems.append((course.id, "duplicate_slide_no", dup_no[:5]))
            if status == "fallback" and len(slides) == 0:
                problems.append((course.id, "no_slides", ""))
            if status == "fallback":
                # chapters with no renderable content at all
                for s in slides:
                    if not (s["content_html"] or "").strip() and not (s["content_md"] or "").strip():
                        problems.append((course.id, "blank_slide", s["slide_no"]))
                        break

        print()
        print("SUMMARY:", dict(summary))
        print()
        print(f"PROBLEMS ({len(problems)}):")
        for pid, kind, detail in problems:
            print(f"  course {pid:>3}  {kind:<24} {detail}")
    finally:
        db.close()


if __name__ == "__main__":
    analyze()
