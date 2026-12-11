"""Phase 2 accumulated-array page audit contract (Plan 2.2 / decision D4).

The audit agent receives the cumulative array — outline anchors plus one
structured summary per already-audited page — and returns a machine-readable
verdict for the current page.  ``corrective_instruction`` never reaches any
frontend-visible surface: it is injected into subsequent page prompts (D5) and
persisted only as a truncated excerpt plus a sha256 reference inside the
internal audit ledger.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AUDIT_CONTRACT_VERSION = "course.page_audit.v1"

VerdictValue = Literal["pass", "minor", "regenerate"]
SeverityValue = Literal["none", "low", "medium", "high"]
DimensionStatus = Literal["pass", "warn", "fail", "not_evaluated"]

#: Plan 2.6 multi-dimension verdict table.
AUDIT_DIMENSIONS: tuple[str, ...] = (
    "topic_anchor",
    "key_point_coverage",
    "difficulty_fit",
    "pedagogy_alignment",
    "knowledge_grounding",
    "redundancy",
    "cohesion",
    "contract_compliance",
    "learner_profile_fit",
    "cognitive_load",
)


class AuditDimensionVerdict(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: DimensionStatus = "not_evaluated"
    severity: SeverityValue = "none"
    note: str = Field(default="", max_length=300)

    def model_post_init(self, __context: object) -> None:
        if self.status == "not_evaluated" and self.severity == "none":
            return
        if self.status in {"warn", "fail"} and self.severity == "none":
            self.severity = "low" if self.status == "warn" else "medium"


def _default_dimensions() -> dict[str, AuditDimensionVerdict]:
    return {key: AuditDimensionVerdict() for key in AUDIT_DIMENSIONS}


class PageAuditVerdictV1(BaseModel):
    """Structured per-page verdict; rules fallback uses the same shape."""

    model_config = ConfigDict(extra="ignore")

    contract_version: str = AUDIT_CONTRACT_VERSION
    page_id: str = Field(..., min_length=1, max_length=80)
    chapter_title: str = Field(default="", max_length=200)
    verdict: VerdictValue = "pass"
    severity: SeverityValue = "none"
    reasons: list[str] = Field(default_factory=list, max_length=8)
    corrective_instruction: str = Field(default="", max_length=600)
    controlled_deviation: bool = False
    dimensions: dict[str, AuditDimensionVerdict] = Field(
        default_factory=_default_dimensions,
    )
    source: Literal["llm", "rules"] = "rules"
    content_sha256: str = Field(default="", max_length=64)

    def model_post_init(self, __context: object) -> None:
        # Keep the ten-dimension table total and ordered.
        merged = _default_dimensions()
        for key, value in (self.dimensions or {}).items():
            if key in merged and isinstance(value, AuditDimensionVerdict):
                merged[key] = value
        self.dimensions = merged


class PageSummaryV1(BaseModel):
    """One cumulative-array element (Plan 2.1); no provider text inside."""

    model_config = ConfigDict(extra="ignore")

    page_id: str = Field(..., min_length=1, max_length=80)
    chapter_title: str = Field(default="", max_length=200)
    section_title: str = Field(default="", max_length=160)
    key_point: str = Field(default="", max_length=200)
    covered_points: list[str] = Field(default_factory=list, max_length=8)
    difficulty_mark: str = Field(default="", max_length=32)
    content_sha256: str = Field(default="", max_length=64)
    char_count: int = Field(default=0, ge=0)
    deviations_noted: list[str] = Field(default_factory=list, max_length=6)
