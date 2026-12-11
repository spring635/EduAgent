"""幻灯片缩略图 API。

端点：
- `GET /courses/{course_id}/slides/thumbnails`：列出课程所有已生成缩略图；
- `GET /courses/{course_id}/slides/{slide_no}/thumbnail`：返回单张缩略图图片；
- `POST /courses/{course_id}/slides/{slide_no}/thumbnail`：触发生成（懒加载）。

权限复用课程访问规则（published 公开 / admin / 属主 / user_course），
POST 端点需要登录。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_optional_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.course import Course, UserCourse
from app.models.slide_thumbnail import CourseSlideThumbnail
from app.models.user import UserAccount
from app.services.artifact_storage_service import (
    ArtifactStorageError,
    resolve_storage_key,
)
from app.services.slide_thumbnail_service import get_or_create_thumbnail

router = APIRouter(prefix="/courses", tags=["slide-thumbnails"])


def _can_access_course(db: Session, course: Course, user: UserAccount | None) -> bool:
    if course.status == "published":
        return True
    if user is None:
        return False
    if user.role == "admin":
        return True
    if course.user_id == user.id:
        return True
    return (
        db.query(UserCourse.id)
        .filter(UserCourse.course_id == course.id, UserCourse.user_id == user.id)
        .first()
        is not None
    )


def _enforce_course_access(db: Session, course_id: int, user: UserAccount | None) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if not _can_access_course(db, course, user):
        if user is None:
            raise HTTPException(status_code=404, detail="course not found")
        raise HTTPException(status_code=403, detail="course access denied")
    return course


def _thumbnail_url(course_id: int, slide_no: int) -> str:
    return f"/api/v1/courses/{course_id}/slides/{slide_no}/thumbnail"


def _thumbnail_to_dict(
    course_id: int, record: CourseSlideThumbnail
) -> dict:
    return {
        "slide_no": record.slide_no,
        "width": record.width,
        "height": record.height,
        "thumbnail_url": _thumbnail_url(course_id, record.slide_no),
    }


@router.get("/{course_id}/slides/thumbnails")
def list_slide_thumbnails(
    course_id: int,
    user: UserAccount | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """获取课程所有已生成缩略图的列表。

    仅返回已存在缩略图记录的幻灯片；未生成的幻灯片不包含在结果中。
    """
    _enforce_course_access(db, course_id, user)
    records = db.scalars(
        select(CourseSlideThumbnail)
        .where(CourseSlideThumbnail.course_id == course_id)
        .order_by(CourseSlideThumbnail.slide_no.asc())
    ).all()
    thumbnails = [_thumbnail_to_dict(course_id, r) for r in records]
    return success_response(data={"thumbnails": thumbnails})


@router.get("/{course_id}/slides/{slide_no}/thumbnail")
def get_slide_thumbnail_image(
    course_id: int,
    slide_no: int,
    user: UserAccount | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """获取单张幻灯片缩略图图片（image/png）。

    若缩略图不存在则返回 404。
    """
    if slide_no < 1:
        raise HTTPException(status_code=400, detail="slide_no must be >= 1")
    _enforce_course_access(db, course_id, user)
    record = db.scalar(
        select(CourseSlideThumbnail).where(
            CourseSlideThumbnail.course_id == course_id,
            CourseSlideThumbnail.slide_no == slide_no,
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="thumbnail not found")
    try:
        path = resolve_storage_key(
            artifact_kind="thumbnail", storage_key=record.storage_key
        )
    except ArtifactStorageError as exc:
        raise HTTPException(status_code=410, detail="thumbnail storage invalid") from exc
    if not path.exists():
        raise HTTPException(status_code=404, detail="thumbnail file not found")
    return FileResponse(path, media_type="image/png", filename=f"slide_{slide_no}.png")


@router.post("/{course_id}/slides/{slide_no}/thumbnail")
def create_slide_thumbnail(
    course_id: int,
    slide_no: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """触发生成单张幻灯片缩略图（懒加载）。

    若已存在且内容哈希匹配则直接返回，generated=false；
    否则生成新缩略图并返回，generated=true。
    """
    if slide_no < 1:
        raise HTTPException(status_code=400, detail="slide_no must be >= 1")
    _enforce_course_access(db, course_id, user)

    existing = db.scalar(
        select(CourseSlideThumbnail).where(
            CourseSlideThumbnail.course_id == course_id,
            CourseSlideThumbnail.slide_no == slide_no,
        )
    )

    try:
        record = get_or_create_thumbnail(db, course_id, slide_no)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"thumbnail generation failed: {exc}"
        ) from exc

    generated = existing is None or existing.content_hash != record.content_hash
    if generated:
        db.commit()

    data = _thumbnail_to_dict(course_id, record)
    data["generated"] = generated
    return success_response(data=data)
