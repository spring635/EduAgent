from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from pydantic import model_validator


COURSEWARE_EVIDENCE_CONTRACT_VERSION = "phase5.courseware-evidence.v1"
COURSEWARE_PROJECTION_CONTRACT_VERSION = "phase5.courseware-projection.v1"

CoursewareEvidenceStatus = Literal[
    "not_available",
    "supported",
    "partially_supported",
    "knowledge_insufficient",
    "unverified",
    "isolated",
    "tampered",
    "missing",
]
Sha256 = Annotated[
    str,
    StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
SafeText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

_COVERAGE_STATUSES = frozenset(
    {"supported", "partially_supported", "knowledge_insufficient"}
)
_EMPTY_STATUSES = frozenset(
    {"not_available", "unverified", "isolated", "tampered", "missing"}
)
_WINDOWS_DRIVE_PATH = re.compile(r"^[a-zA-Z]:")
_URI_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


class FrozenCoursewareEvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CoursewareSlideProjection(FrozenCoursewareEvidenceModel):
    """Exact Phase4 artifact selectors read while one Deck V1 slide is built."""

    slide_id: str = Field(min_length=1, max_length=128)
    artifact_selectors: tuple[str, ...] = Field(default=(), max_length=22)

    @model_validator(mode="after")
    def validate_unique_selectors(self) -> Self:
        if len(self.artifact_selectors) != len(set(self.artifact_selectors)):
            raise ValueError("slide artifact selectors must be unique")
        if any(
            not selector.strip() or len(selector) > 512
            for selector in self.artifact_selectors
        ):
            raise ValueError("slide artifact selector is invalid")
        return self


class CoursewareProjectionTrace(FrozenCoursewareEvidenceModel):
    """Ephemeral trace; it is never embedded in or persisted with Deck V1."""

    contract_version: Literal["phase5.courseware-projection.v1"] = (
        COURSEWARE_PROJECTION_CONTRACT_VERSION
    )
    phase4_package_sha256: Sha256
    deck_sha256: Sha256
    slides: tuple[CoursewareSlideProjection, ...] = Field(
        min_length=12,
        max_length=16,
    )
    projection_sha256: Sha256

    @model_validator(mode="after")
    def validate_projection_identity(self) -> Self:
        slide_ids = tuple(slide.slide_id for slide in self.slides)
        if len(slide_ids) != len(set(slide_ids)):
            raise ValueError("courseware projection slide ids must be unique")

        from app.services.canonical_hash_service import canonical_sha256

        payload = self.model_dump(mode="json", exclude={"projection_sha256"})
        if canonical_sha256(payload) != self.projection_sha256:
            raise ValueError("courseware projection hash mismatch")
        return self


class CoursewareEvidenceCitation(FrozenCoursewareEvidenceModel):
    """Canonical verified citation fields safe for the public overlay."""

    chunk_id: str = Field(min_length=1, max_length=512)
    chunk_version: Sha256
    document_title: str = Field(min_length=1, max_length=255)
    heading: str = Field(min_length=1, max_length=255)
    heading_path: tuple[str, ...] = Field(min_length=1)
    source_path: str = Field(min_length=1, max_length=1000)
    excerpt: str = Field(min_length=1, max_length=800)
    parser_version: str = Field(min_length=1, max_length=128)
    source_version: str = Field(min_length=1, max_length=256)
    content_sha256: Sha256
    verification_status: Literal["verified"] = "verified"

    @field_validator("heading_path")
    @classmethod
    def validate_heading_path(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() or len(item) > 255 for item in value):
            raise ValueError("citation heading path contains an invalid segment")
        return value

    @field_validator("source_path")
    @classmethod
    def validate_relative_source_path(cls, value: str) -> str:
        normalized = value.strip()
        path = PurePosixPath(normalized)
        if (
            not normalized
            or "\\" in normalized
            or normalized.startswith("/")
            or _WINDOWS_DRIVE_PATH.match(normalized)
            or _URI_SCHEME.match(normalized)
            or ".." in path.parts
            or "." in path.parts
        ):
            raise ValueError("citation source path must be knowledge-base relative")
        return normalized


class CoursewareSlideEvidence(FrozenCoursewareEvidenceModel):
    slide_id: str = Field(min_length=1, max_length=128)
    status: CoursewareEvidenceStatus
    citations: tuple[CoursewareEvidenceCitation, ...] = ()
    missing_points: tuple[SafeText, ...] = ()

    @model_validator(mode="after")
    def validate_status_semantics(self) -> Self:
        _validate_unique_citations(self.citations)
        if len(self.missing_points) != len(set(self.missing_points)):
            raise ValueError("slide missing points must be unique")
        _validate_coverage_counts(
            status=self.status,
            citation_count=len(self.citations),
            missing_count=len(self.missing_points),
        )
        return self


class CoursewareEvidenceOverlay(FrozenCoursewareEvidenceModel):
    """Sibling API overlay; it never mutates or extends the Deck V1 contract."""

    contract_version: Literal["phase5.courseware-evidence.v1"] = (
        COURSEWARE_EVIDENCE_CONTRACT_VERSION
    )
    status: CoursewareEvidenceStatus
    slides: tuple[CoursewareSlideEvidence, ...] = ()
    missing_points: tuple[SafeText, ...] = ()

    @model_validator(mode="after")
    def validate_overlay_semantics(self) -> Self:
        slide_ids = tuple(slide.slide_id for slide in self.slides)
        if len(slide_ids) != len(set(slide_ids)):
            raise ValueError("courseware evidence slide ids must be unique")
        if len(self.missing_points) != len(set(self.missing_points)):
            raise ValueError("overlay missing points must be unique")

        if self.status in _EMPTY_STATUSES:
            if self.slides or self.missing_points:
                raise ValueError("fail-closed overlay cannot expose evidence data")
            return self

        if not self.slides:
            raise ValueError("coverage overlay requires slide evidence")
        if any(
            slide.status not in _COVERAGE_STATUSES
            and slide.status != "not_available"
            for slide in self.slides
        ):
            raise ValueError("coverage overlay contains a fail-closed slide")

        expected_missing = tuple(
            dict.fromkeys(
                point
                for slide in self.slides
                for point in slide.missing_points
            )
        )
        if self.missing_points != expected_missing:
            raise ValueError("overlay missing points must equal the slide union")
        _validate_coverage_counts(
            status=self.status,
            citation_count=sum(len(slide.citations) for slide in self.slides),
            missing_count=len(self.missing_points),
        )
        return self


def _validate_unique_citations(
    citations: tuple[CoursewareEvidenceCitation, ...],
) -> None:
    identities = tuple(
        (citation.chunk_id, citation.chunk_version) for citation in citations
    )
    if len(identities) != len(set(identities)):
        raise ValueError("slide citations must have unique canonical identities")


def _validate_coverage_counts(
    *,
    status: CoursewareEvidenceStatus,
    citation_count: int,
    missing_count: int,
) -> None:
    if status == "supported":
        valid = citation_count > 0 and missing_count == 0
    elif status == "partially_supported":
        valid = citation_count > 0 and missing_count > 0
    elif status == "knowledge_insufficient":
        valid = citation_count == 0 and missing_count > 0
    else:
        valid = citation_count == 0 and missing_count == 0
    if not valid:
        raise ValueError("courseware evidence status contradicts its coverage")
