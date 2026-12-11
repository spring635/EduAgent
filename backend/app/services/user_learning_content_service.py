"""Owner-scoped Task7 note and wrong-answer read/write services."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import Course, CourseSlide, TestSubmission, UserCourse
from app.models.task7 import LearningNote, WrongAnswerState
from app.services.wrong_item_storage_adapter import wrong_items_or_empty


_VISIBLE_COURSE_STATUSES = ("saved", "learning", "completed")
_WRONG_ANSWER_STATUSES = {"unreviewed", "reviewing", "mastered"}


def list_notes(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    chapter_id: str | None,
    slide_no: int | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    conditions = [LearningNote.user_id == user_id]
    if course_id is not None:
        conditions.append(LearningNote.course_id == course_id)
    if chapter_id is not None:
        conditions.append(LearningNote.chapter_id == chapter_id)
    if slide_no is not None:
        conditions.append(LearningNote.slide_no == slide_no)
    rows = db.scalars(
        select(LearningNote)
        .where(*conditions)
        .order_by(LearningNote.updated_at.desc(), LearningNote.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = db.scalar(select(func.count()).select_from(LearningNote).where(*conditions))
    return {
        "items": [_note_view(item) for item in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total or 0),
    }


def get_note(db: Session, *, user_id: int, note_id: int) -> dict[str, Any]:
    return _note_view(_owned_note(db, user_id=user_id, note_id=note_id))


def create_note(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    chapter_id: str | None,
    slide_no: int | None,
    title: str,
    content_markdown: str,
) -> dict[str, Any]:
    _owned_learning_course(db, user_id=user_id, course_id=course_id)
    _validate_slide_anchor(db, course_id=course_id, slide_no=slide_no)
    note = LearningNote(
        user_id=user_id,
        course_id=course_id,
        chapter_id=chapter_id,
        slide_no=slide_no,
        title=title,
        content_markdown=content_markdown,
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    return _note_view(note)


def update_note(
    db: Session,
    *,
    user_id: int,
    note_id: int,
    values: dict[str, Any],
) -> dict[str, Any]:
    note = _owned_note(db, user_id=user_id, note_id=note_id)
    if "course_id" in values:
        course_id = int(values["course_id"])
        _owned_learning_course(db, user_id=user_id, course_id=course_id)
        note.course_id = course_id
    if "slide_no" in values:
        _validate_slide_anchor(db, course_id=note.course_id, slide_no=values["slide_no"])
    for field in ("chapter_id", "slide_no", "title", "content_markdown"):
        if field in values:
            setattr(note, field, values[field])
    db.commit()
    db.refresh(note)
    return _note_view(note)


def delete_note(db: Session, *, user_id: int, note_id: int) -> None:
    note = _owned_note(db, user_id=user_id, note_id=note_id)
    db.delete(note)
    db.commit()


def list_wrong_answers(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    knowledge_tag: str | None,
    status: str | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    submissions = db.scalars(
        select(TestSubmission)
        .where(
            TestSubmission.user_id == user_id,
            *([TestSubmission.course_id == course_id] if course_id is not None else []),
        )
        .order_by(TestSubmission.submitted_at.desc(), TestSubmission.id.desc())
    ).all()
    rows: list[dict[str, Any]] = []
    for submission in submissions:
        for item in _wrong_items(submission):
            item_id = str(item.get("item_id") or "")
            if not item_id:
                continue
            tags = _string_list(item.get("knowledge_tags"))
            if knowledge_tag is not None and knowledge_tag not in tags:
                continue
            state = db.scalar(
                select(WrongAnswerState).where(
                    WrongAnswerState.user_id == user_id,
                    WrongAnswerState.test_submission_id == submission.id,
                    WrongAnswerState.item_id == item_id,
                )
            )
            effective_status = state.status if state is not None else "unreviewed"
            if status is not None and effective_status != status:
                continue
            rows.append(_wrong_answer_view(submission, item, state))
    total = len(rows)
    start = (page - 1) * page_size
    return {"items": rows[start : start + page_size], "page": page, "page_size": page_size, "total": total}


def update_wrong_answer(
    db: Session,
    *,
    user_id: int,
    submission_id: int,
    item_id: str,
    status: str | None,
    user_note: str | None,
    update_user_note: bool,
    expected_updated_at: str | None,
) -> dict[str, Any]:
    submission = db.scalar(
        select(TestSubmission).where(
            TestSubmission.id == submission_id,
            TestSubmission.user_id == user_id,
        )
    )
    if submission is None:
        raise AppException(code=404, message="wrong_answer_not_found")
    item = next((candidate for candidate in _wrong_items(submission) if str(candidate.get("item_id")) == item_id), None)
    if item is None:
        raise AppException(code=404, message="wrong_answer_not_found")
    state = db.scalar(
        select(WrongAnswerState).where(
            WrongAnswerState.user_id == user_id,
            WrongAnswerState.test_submission_id == submission.id,
            WrongAnswerState.item_id == item_id,
        )
    )
    if state is not None and expected_updated_at is not None and _iso(state.updated_at) != expected_updated_at:
        raise AppException(code=409, message="wrong_answer_conflict")
    if state is None:
        if expected_updated_at is not None:
            raise AppException(code=409, message="wrong_answer_conflict")
        state = WrongAnswerState(
            user_id=user_id,
            test_submission_id=submission.id,
            item_id=item_id,
            status=status or "unreviewed",
            user_note=user_note if update_user_note else None,
            last_reviewed_at=_now() if status in {"reviewing", "mastered"} else None,
        )
        db.add(state)
    else:
        if status is not None:
            state.status = status
            state.last_reviewed_at = _now() if status in {"reviewing", "mastered"} else None
        if update_user_note:
            state.user_note = user_note
    db.commit()
    db.refresh(state)
    return _wrong_answer_view(submission, item, state)


def _owned_note(db: Session, *, user_id: int, note_id: int) -> LearningNote:
    note = db.scalar(select(LearningNote).where(LearningNote.id == note_id, LearningNote.user_id == user_id))
    if note is None:
        raise AppException(code=404, message="note_not_found")
    return note


def _owned_learning_course(db: Session, *, user_id: int, course_id: int) -> Course:
    course = db.scalar(
        select(Course)
        .where(Course.id == course_id)
        .where(
            or_(
                Course.user_id == user_id,
                Course.id.in_(
                    select(UserCourse.course_id).where(
                        UserCourse.user_id == user_id,
                        UserCourse.status.in_(_VISIBLE_COURSE_STATUSES),
                    )
                ),
            )
        )
    )
    if course is None:
        raise AppException(code=404, message="note_not_found")
    return course


def _validate_slide_anchor(db: Session, *, course_id: int, slide_no: int | None) -> None:
    if slide_no is None:
        return
    found = db.scalar(select(CourseSlide.id).where(CourseSlide.course_id == course_id, CourseSlide.slide_no == slide_no))
    if found is None:
        raise AppException(code=422, message="request_validation_error")


def _wrong_items(submission: TestSubmission) -> list[dict[str, Any]]:
    return wrong_items_or_empty(submission.wrong_items)


def _string_list(value: object) -> list[str]:
    return [item.strip() for item in value if isinstance(item, str) and item.strip()] if isinstance(value, list) else []


def _note_view(note: LearningNote) -> dict[str, Any]:
    return {
        "id": note.id,
        "course_id": note.course_id,
        "chapter_id": note.chapter_id,
        "slide_no": note.slide_no,
        "title": note.title,
        "content_markdown": note.content_markdown,
        "created_at": _iso(note.created_at),
        "updated_at": _iso(note.updated_at),
    }


def _wrong_answer_view(
    submission: TestSubmission,
    item: dict[str, Any],
    state: WrongAnswerState | None,
) -> dict[str, Any]:
    return {
        "submission_id": submission.id,
        "course_id": submission.course_id,
        "item_id": str(item.get("item_id")),
        "question": str(item.get("question") or ""),
        "answer": str(item.get("answer") or ""),
        "correct_answer": str(item.get("correct_answer") or ""),
        "knowledge_tags": _string_list(item.get("knowledge_tags")),
        "status": state.status if state is not None else "unreviewed",
        "user_note": state.user_note if state is not None else None,
        "last_reviewed_at": _iso(state.last_reviewed_at) if state is not None else None,
        "updated_at": _iso(state.updated_at) if state is not None else None,
        "submitted_at": _iso(submission.submitted_at),
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None
