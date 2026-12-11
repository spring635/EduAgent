"""Stage 14B TTS consent persistence model (20260805_1200).

语音合成涉及文本外发边界与隐私：任何 TTS 生成前必须存在用户显式同意记录
（tts_consent），未同意一律 skipped。同意记录 append-only，撤回 = 新增
consent_granted=false 记录（保留历史，不删除）。

设计依据：docs/designs/stage14-14b-tts-asr-rfc.md §3.2。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

TTS_CONSENT_CONTRACT_VERSION = "tts.consent.persistence.v1"
TTS_CONSENT_VERSION = "tts.consent.v1"


class TtsConsent(Base):
    """用户语音合成同意记录（append-only；撤回=新 false 记录）。"""

    __tablename__ = "tts_consent"
    __table_args__ = (
        Index("ix_tts_consent_user", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    contract_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=TTS_CONSENT_CONTRACT_VERSION,
        server_default=TTS_CONSENT_CONTRACT_VERSION,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"),
        nullable=False,
    )
    consent_version: Mapped[str] = mapped_column(
        String(64), nullable=False, default=TTS_CONSENT_VERSION
    )
    consent_granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # 同意文案/范围摘要（如"用于本课程语音讲解，文本不离开本机"）
    consent_text: Mapped[str | None] = mapped_column(String(500))
    ip_anonymized_hash: Mapped[str | None] = mapped_column(String(64))
    operator: Mapped[str] = mapped_column(
        String(128), nullable=False, default="user"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
