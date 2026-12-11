"""幻灯片缩略图持久化模型。

每张幻灯片对应一张缩略图，按 course_id + slide_no 唯一约束。
content_hash 用于缓存判断：幻灯片内容未变更时复用已有缩略图。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CourseSlideThumbnail(Base):
    """课程幻灯片缩略图记录。"""

    __tablename__ = "course_slide_thumbnail"
    __table_args__ = (
        UniqueConstraint(
            "course_id",
            "slide_no",
            name="uq_course_slide_thumbnail",
        ),
        # course_id / slide_no 的索引用列级 index=True 声明（与迁移 20260827_0900
        # 的 ix_course_slide_thumbnail_* 同名）；此处再声明会重复建索引，
        # 导致 Base.metadata.create_all 报 "index already exists"。
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    slide_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=400)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=225)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
