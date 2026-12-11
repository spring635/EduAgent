"""Stage 12B content-release ledger and active-pointer contract.

``ContentRelease`` rows are immutable release revisions.  Current availability
is intentionally *not* inferred from a mutable release status: exactly one
``ContentReleasePointer`` per knowledge-base/scope names the active revision.
Moving or clearing that pointer is protected by an optimistic revision so a
stale admin request cannot silently replace a newer release.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

RELEASE_STATUSES = ("published", "revoked")
RELEASE_SCOPES = ("test", "demo", "formal")


class ContentRelease(Base):
    __tablename__ = "content_release"
    __table_args__ = (
        UniqueConstraint(
            "release_key",
            name="uq_content_release_key",
        ),
        # The scoped identity is the target of the active-pointer composite FK.
        UniqueConstraint(
            "id",
            "knowledge_base_id",
            "data_scope",
            name="uq_content_release_scope_identity",
        ),
        UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            "release_revision",
            name="uq_content_release_scope_revision",
        ),
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in RELEASE_STATUSES)})",
            name="ck_content_release_status",
        ),
        CheckConstraint(
            f"data_scope IN ({', '.join(repr(s) for s in RELEASE_SCOPES)})",
            name="ck_content_release_scope",
        ),
        CheckConstraint(
            "length(trim(release_key)) BETWEEN 1 AND 160",
            name="ck_content_release_key",
        ),
        CheckConstraint(
            "length(trim(knowledge_base_id)) BETWEEN 1 AND 128",
            name="ck_content_release_kb",
        ),
        CheckConstraint(
            "release_revision >= 1",
            name="ck_content_release_revision",
        ),
        CheckConstraint(
            "(status = 'published' AND revoked_at IS NULL) "
            "OR (status = 'revoked' AND revoked_at IS NOT NULL)",
            name="ck_content_release_revoke_state",
        ),
        Index(
            "ix_content_release_kb_scope_status",
            "knowledge_base_id",
            "data_scope",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="eduagent.content-release.v1",
        server_default="eduagent.content-release.v1",
    )
    release_key: Mapped[str] = mapped_column(String(160), nullable=False)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    knowledge_base_version: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    release_revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    index_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("index_version.id"),
        index=True,
    )
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    published_by: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id"),
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    revoked_by: Mapped[int | None] = mapped_column(
        ForeignKey("user_account.id"),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason_code: Mapped[str | None] = mapped_column(String(128))
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_role: Mapped[str] = mapped_column(String(32), nullable=False)
    formal_gate_refs: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True)
    )
    note: Mapped[str | None] = mapped_column(Text)


class ContentReleasePointer(Base):
    """The sole mutable authority for a content-release scope.

    A nullable ``active_release_id`` represents a deliberately revoked scope;
    it never permits a historical release row to be modified in place.
    """

    __tablename__ = "content_release_pointer"
    __table_args__ = (
        ForeignKeyConstraint(
            ["active_release_id", "knowledge_base_id", "data_scope"],
            [
                "content_release.id",
                "content_release.knowledge_base_id",
                "content_release.data_scope",
            ],
            name="fk_content_release_pointer_active_scope",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "knowledge_base_id",
            "data_scope",
            name="uq_content_release_pointer_scope",
        ),
        CheckConstraint(
            f"data_scope IN ({', '.join(repr(s) for s in RELEASE_SCOPES)})",
            name="ck_content_release_pointer_scope",
        ),
        CheckConstraint(
            "revision >= 0",
            name="ck_content_release_pointer_revision",
        ),
        Index(
            "ix_content_release_pointer_active",
            "active_release_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    knowledge_base_id: Mapped[str] = mapped_column(String(128), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(16), nullable=False)
    active_release_id: Mapped[int | None] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
