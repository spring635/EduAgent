"""Fail-closed reader for persisted test wrong-answer payloads.

``TestSubmission.wrong_items`` predates the Phase 4 resource contract, so the
same JSON column legitimately contains either a legacy list or the versioned
``phase4.rag.v1`` object.  Consumers must not guess which shape they received:
an invalid or mixed payload is not evidence and is deliberately exposed as an
empty result.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.schemas.personalized_rag import (
    PERSONALIZED_RAG_CONTRACT_VERSION,
    RagWrongItemsStorage,
)


WrongItemsStorageKind = Literal["legacy", "phase4"]


class _LegacyWrongItem(BaseModel):
    """The only non-versioned shape written by the pre-Phase 4 endpoint."""

    model_config = ConfigDict(extra="forbid", strict=True)

    item_id: int = Field(ge=1)
    question: str = Field(min_length=1, max_length=2400)
    answer: str = Field(max_length=4000)
    correct_answer: str = Field(min_length=1, max_length=4000)
    knowledge_tags: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("question", "correct_answer")
    @classmethod
    def require_non_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("field cannot be blank")
        return value

    @field_validator("knowledge_tags")
    @classmethod
    def validate_knowledge_tags(cls, value: list[str]) -> list[str]:
        if any(not tag.strip() or len(tag) > 128 for tag in value):
            raise ValueError("knowledge tags must be non-blank bounded text")
        if len(value) != len(set(value)):
            raise ValueError("knowledge tags must be unique")
        return value


@dataclass(frozen=True)
class WrongItemsStorage:
    """Validated, canonicalized wrong-answer items and their source shape."""

    storage_kind: WrongItemsStorageKind
    items: tuple[dict[str, Any], ...]

    @property
    def is_phase4(self) -> bool:
        return self.storage_kind == "phase4"


def read_wrong_items(raw: Any) -> WrongItemsStorage | None:
    """Parse only recognized complete storage forms.

    ``None`` is intentional: callers must fail closed when a row contains a
    malformed payload, an unversioned object, or a list/object hybrid.  This
    keeps malformed historical JSON from becoming Task7 evidence.
    """

    if isinstance(raw, dict):
        if raw.get("contract_version") != PERSONALIZED_RAG_CONTRACT_VERSION:
            return None
        if "items" not in raw:
            return None
        try:
            storage = RagWrongItemsStorage.model_validate(raw)
        except ValidationError:
            return None
        return WrongItemsStorage(
            storage_kind="phase4",
            items=tuple(item.model_dump(mode="json") for item in storage.items),
        )

    if not isinstance(raw, list):
        return None
    try:
        items = tuple(
            _LegacyWrongItem.model_validate(item).model_dump(mode="json")
            for item in raw
        )
    except ValidationError:
        return None
    return WrongItemsStorage(storage_kind="legacy", items=items)


def wrong_items_or_empty(raw: Any) -> list[dict[str, Any]]:
    """Return validated items only; malformed data is never partial evidence."""

    storage = read_wrong_items(raw)
    return list(storage.items) if storage is not None else []
