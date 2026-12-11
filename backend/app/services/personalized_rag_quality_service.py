from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import lru_cache
import re
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.data.personalized_rag_resources import (
    PERSONA_ANCHORS,
    build_catalog_package,
)
from app.schemas.personalized_rag import (
    COMMON_RAG_TAGS,
    PERSONA_COMPLETION_TAGS,
    PERSONALIZED_RAG_CONTRACT_VERSION,
    REQUIRED_ASSESSMENT_DIMENSIONS,
    LearnerSegment,
    RagQualityGateResult,
    RagResourcePackage,
)
from app.models.course import Course
from app.models.generation import ReviewReport
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
)


_FORBIDDEN_EVIDENCE_KEYS = frozenset(
    {
        "chunk_id",
        "chunk_ids",
        "citation",
        "citations",
        "retrieval_evidence",
        "knowledge_insufficient",
    }
)
_PERSONA_COMPLETION_TAG_MIN_LOCATIONS: dict[
    LearnerSegment, dict[str, int]
] = {
    "beginner": {"rag_overview": 2},
    "backend_developer": {"service_deployment": 3},
    "knowledge_operator": {
        "knowledge_operations": 2,
        "permission_boundaries": 2,
    },
}
_PERSONA_SIGNATURE_GROUPS: dict[
    LearnerSegment, tuple[frozenset[str], ...]
] = {
    "beginner": (
        frozenset({"零基础", "直观", "类比", "便签"}),
        frozenset({"最小 demo", "最小可运行", "小资料"}),
        frozenset({"分步", "观察", "人工核对", "原文核对"}),
    ),
    "backend_developer": (
        frozenset({"fastapi", "/ask", "openapi", "接口契约", "http", "api"}),
        frozenset({"日志", "可观测", "pytest", "测试", "故障注入", "request_id"}),
        frozenset({"部署", "回滚", "健康检查", "容器", "环境变量"}),
    ),
    "knowledge_operator": (
        frozenset({"文档准入", "文档台账", "现行文档", "制度文档"}),
        frozenset({"权限边界", "访问范围", "敏感", "受限"}),
        frozenset({"责任人", "运营", "复验", "问题闭环"}),
    ),
}
_PERSONA_CORE_TERMS: dict[LearnerSegment, frozenset[str]] = {
    "beginner": frozenset(
        {
            "零基础",
            "最小 demo",
            "便签",
            "观察",
            "分步",
            "原文核对",
            "三方核对",
            "小资料",
            "四问",
            "人工核对",
            "校园 faq",
        }
    ),
    "backend_developer": frozenset(
        {
            "fastapi",
            "/ask",
            "接口",
            "契约",
            "dto",
            "loader",
            "retriever",
            "pytest",
            "http",
            "日志",
            "故障",
            "部署",
            "回滚",
            "request_id",
            "适配器",
            "健康检查",
        }
    ),
    "knowledge_operator": frozenset(
        {
            "文档准入",
            "责任人",
            "权限",
            "制度",
            "运营",
            "业务验收",
            "问题集",
            "复验",
            "台账",
            "现行",
            "受限",
            "整改",
            "有效期",
            "版本治理",
        }
    ),
}
_NORMALIZE_PATTERN = re.compile(r"\W+", re.UNICODE)


def evaluate_personalized_rag_quality(
    value: RagResourcePackage | Mapping[str, Any],
    *,
    persona_validation_profile: Literal["catalog", "competition_live"] = "catalog",
) -> RagQualityGateResult:
    if persona_validation_profile not in {"catalog", "competition_live"}:
        raise ValueError("unsupported persona validation profile")
    raw = (
        value.model_dump(mode="json")
        if isinstance(value, RagResourcePackage)
        else _plain_mapping(value)
    )
    errors: list[str] = []
    warnings: list[str] = []

    handout = _mapping(raw.get("handout"))
    practices = _mapping_list(raw.get("practice_guides"))
    assessment = _mapping(raw.get("assessment"))
    learning_path = _mapping(raw.get("learning_path"))
    if not handout:
        errors.append("missing_handout")
    if not practices:
        errors.append("missing_practice")
    if not assessment:
        errors.append("missing_assessment")
    if not learning_path:
        errors.append("missing_learning_path")

    tags = _collect_string_list_values(raw, key="knowledge_tags")
    missing_tags = sorted(COMMON_RAG_TAGS - set(tags))
    if missing_tags:
        errors.append("missing_common_rag_tag")

    segment = handout.get("learner_segment")
    required_completion_tags = PERSONA_COMPLETION_TAGS.get(segment, frozenset())
    if required_completion_tags and not required_completion_tags.issubset(tags):
        errors.append("missing_persona_completion_tag")

    if any(not _practice_is_complete(guide) for guide in practices):
        errors.append("incomplete_practice")

    items = _mapping_list(assessment.get("items"))
    dimensions = {
        item.get("assessment_dimension")
        for item in items
        if isinstance(item.get("assessment_dimension"), str)
    }
    missing_dimensions = sorted(REQUIRED_ASSESSMENT_DIMENSIONS - dimensions)
    if missing_dimensions:
        errors.append("missing_assessment_dimension")

    versions = _collect_scalar_values(raw, key="contract_version")
    if versions != {PERSONALIZED_RAG_CONTRACT_VERSION}:
        errors.append("inconsistent_contract_version")

    segments = _collect_scalar_values(raw, key="learner_segment")
    if len(segments) != 1:
        errors.append("inconsistent_learner_segment")

    if not _resource_sources_are_consistent(raw):
        errors.append("inconsistent_resource_source")

    if _has_duplicate_core_content(raw):
        errors.append("duplicate_core_content")

    if segment in PERSONA_ANCHORS:
        if persona_validation_profile == "competition_live":
            persona_valid = _has_competition_live_persona_signature(
                raw,
                segment=segment,
            )
        else:
            visible_text = _all_string_content(raw)
            persona_valid = any(
                anchor in visible_text for anchor in PERSONA_ANCHORS[segment]
            ) and _has_segment_specific_signature(raw, segment=segment)
        if not persona_valid:
            errors.append("missing_persona_anchor")

    if _contains_forbidden_evidence_key(raw):
        errors.append("forbidden_evidence_field")

    try:
        RagResourcePackage.model_validate(raw)
    except ValidationError:
        errors.append("schema_validation_failed")

    errors = list(dict.fromkeys(errors))
    if not errors:
        if any(len(_mapping_list(guide.get("common_errors"))) == 1 for guide in practices):
            warnings.append("limited_error_variety")
        if any(len(_mapping_list(guide.get("troubleshooting"))) == 1 for guide in practices):
            warnings.append("limited_troubleshooting_variety")

    if errors:
        return RagQualityGateResult(
            status="rejected",
            can_start=False,
            error_codes=errors,
            warning_codes=[],
            missing_tags=missing_tags,
            missing_dimensions=missing_dimensions,
            message="课程资源未通过 Phase 4 质量门禁，必须修正后重新生成。",
        )
    if warnings:
        return RagQualityGateResult(
            status="warning",
            can_start=True,
            error_codes=[],
            warning_codes=list(dict.fromkeys(warnings)),
            missing_tags=[],
            missing_dimensions=[],
            message="课程资源结构完整，但存在非关键内容多样性提示。",
        )
    return RagQualityGateResult(
        status="approved",
        can_start=True,
        error_codes=[],
        warning_codes=[],
        missing_tags=[],
        missing_dimensions=[],
        message="课程资源已通过 Phase 4 质量门禁。",
    )


def quality_gate_for_course(
    db: Session,
    *,
    course: Course,
) -> RagQualityGateResult:
    if str(course.review_status or "").strip().lower() == "rejected":
        return RagQualityGateResult(
            status="rejected",
            can_start=False,
            error_codes=["schema_validation_failed"],
            message="课程审核已拒绝；该记录不可原地重新批准，请重新生成新课程。",
        )
    package = load_personalized_rag_package(db, course=course)
    if package is not None:
        return evaluate_personalized_rag_quality(package)

    report = db.scalar(
        select(ReviewReport)
        .where(ReviewReport.course_id == course.id)
        .order_by(ReviewReport.id.desc())
    )
    review_status = str(
        course.review_status
        or (report.review_status if report is not None else "")
        or "pending"
    ).strip().lower()
    risk_level = str(report.risk_level if report is not None else "").strip().lower()
    if review_status == "rejected" or risk_level == "high":
        return RagQualityGateResult(
            status="rejected",
            can_start=False,
            error_codes=["schema_validation_failed"],
            message="兼容课程审核未通过。",
        )
    if review_status == "warning" or risk_level == "medium":
        return RagQualityGateResult(
            status="warning",
            can_start=True,
            warning_codes=["limited_optional_depth"],
            message="兼容课程审核存在提示。",
        )
    if review_status in {"approved", "passed"} or risk_level == "low":
        return RagQualityGateResult(
            status="approved",
            can_start=True,
            message="兼容课程审核已通过。",
        )
    return RagQualityGateResult(
        status="warning",
        can_start=True,
        warning_codes=["limited_optional_depth"],
        message="兼容课程审核存在提示或尚未完成。",
    )


def ensure_phase4_course_can_learn(
    db: Session,
    *,
    course: Course,
) -> None:
    if not quality_gate_for_course(db, course=course).can_start:
        raise AppException(code=400, message="course_quality_rejected")


def _plain_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    return {str(key): item for key, item in value.items()}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _mapping_list(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _collect_string_list_values(value: object, *, key: str) -> set[str]:
    values: set[str] = set()
    if isinstance(value, Mapping):
        for current_key, item in value.items():
            if current_key == key and isinstance(item, Sequence) and not isinstance(
                item, str | bytes | bytearray
            ):
                values.update(current for current in item if isinstance(current, str))
            else:
                values.update(_collect_string_list_values(item, key=key))
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for item in value:
            values.update(_collect_string_list_values(item, key=key))
    return values


def _collect_scalar_values(value: object, *, key: str) -> set[str]:
    values: set[str] = set()
    if isinstance(value, Mapping):
        for current_key, item in value.items():
            if current_key == key and isinstance(item, str):
                values.add(item)
            else:
                values.update(_collect_scalar_values(item, key=key))
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for item in value:
            values.update(_collect_scalar_values(item, key=key))
    return values


def _practice_is_complete(guide: Mapping[str, Any]) -> bool:
    return bool(
        guide.get("objective")
        and _mapping_list(guide.get("steps"))
        and len(_mapping_list(guide.get("steps"))) >= 3
        and _string_list(guide.get("prerequisites"))
        and _string_list(guide.get("expected_deliverables"))
        and _string_list(guide.get("validation_criteria"))
        and _mapping_list(guide.get("common_errors"))
        and _mapping_list(guide.get("troubleshooting"))
    )


def _string_list(value: object) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    return [item for item in value if isinstance(item, str)]


def _resource_sources_are_consistent(raw: Mapping[str, Any]) -> bool:
    sources = _mapping(raw.get("sources"))
    resources = {
        "handout": _mapping(raw.get("handout")).get("resource_source"),
        "assessment": _mapping(raw.get("assessment")).get("resource_source"),
        "learning_path": _mapping(raw.get("learning_path")).get("resource_source"),
    }
    practices = _mapping_list(raw.get("practice_guides"))
    fixed_resources_match = all(
        isinstance(resources[key], str) and resources[key] == sources.get(key)
        for key in resources
    )
    every_practice_matches = bool(practices) and all(
        isinstance(guide.get("resource_source"), str)
        and guide.get("resource_source") == sources.get("practice")
        for guide in practices
    )
    return fixed_resources_match and every_practice_matches


def _has_duplicate_core_content(raw: Mapping[str, Any]) -> bool:
    handout = _mapping(raw.get("handout"))
    assessment = _mapping(raw.get("assessment"))
    learning_path = _mapping(raw.get("learning_path"))
    groups = [
        [item.get("explanation") for item in _mapping_list(handout.get("chapters"))],
        [item.get("prompt") for item in _mapping_list(assessment.get("items"))],
        [
            step.get("instruction")
            for guide in _mapping_list(raw.get("practice_guides"))
            for step in _mapping_list(guide.get("steps"))
        ],
        [item.get("goal") for item in _mapping_list(learning_path.get("nodes"))],
    ]
    for group in groups:
        normalized = [
            _normalize_text(item)
            for item in group
            if isinstance(item, str) and _normalize_text(item)
        ]
        if len(normalized) != len(set(normalized)):
            return True
    return False


def _normalize_text(value: str) -> str:
    return _NORMALIZE_PATTERN.sub("", value).casefold()


def _all_string_content(value: object) -> str:
    parts: list[str] = []
    if isinstance(value, Mapping):
        for item in value.values():
            parts.append(_all_string_content(item))
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for item in value:
            parts.append(_all_string_content(item))
    elif isinstance(value, str):
        parts.append(value)
    return " ".join(parts)


def _contains_forbidden_evidence_key(value: object) -> bool:
    if isinstance(value, Mapping):
        if any(str(key).casefold() in _FORBIDDEN_EVIDENCE_KEYS for key in value):
            return True
        return any(_contains_forbidden_evidence_key(item) for item in value.values())
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return any(_contains_forbidden_evidence_key(item) for item in value)
    return False


def _has_segment_specific_signature(
    raw: Mapping[str, Any],
    *,
    segment: LearnerSegment,
) -> bool:
    resource_values: tuple[object, ...] = (
        raw.get("handout"),
        raw.get("practice_guides"),
        raw.get("assessment"),
        raw.get("learning_path"),
    )
    resource_texts = tuple(
        _all_string_content(value).casefold() for value in resource_values
    )
    for signature_group in _PERSONA_SIGNATURE_GROUPS[segment]:
        matching_resources = sum(
            any(signature.casefold() in text for signature in signature_group)
            for text in resource_texts
        )
        if matching_resources < 2:
            return False

    core_items = _persona_core_items(raw)
    core_terms = _PERSONA_CORE_TERMS[segment]
    if any(
        not any(term.casefold() in _all_string_content(items).casefold() for term in core_terms)
        for items in core_items.values()
    ):
        return False
    if _resembles_other_persona_catalog(core_items, claimed_segment=segment):
        return False

    resource_tags = tuple(
        _collect_string_list_values(value, key="knowledge_tags")
        for value in resource_values
    )
    for tag, minimum_locations in _PERSONA_COMPLETION_TAG_MIN_LOCATIONS[
        segment
    ].items():
        if sum(tag in tags for tags in resource_tags) < minimum_locations:
            return False
    return True


def _has_competition_live_persona_signature(
    raw: Mapping[str, Any],
    *,
    segment: LearnerSegment,
) -> bool:
    """Validate structured persona evidence without catalog-only keywords.

    Real-Provider prose is free to use synonymous wording.  The competition
    profile therefore retains the controlled multi-resource completion tags
    and the cross-persona catalog-clone rejection, while the default catalog
    profile keeps its stricter static positive fingerprints unchanged.
    """

    resource_values: tuple[object, ...] = (
        raw.get("handout"),
        raw.get("practice_guides"),
        raw.get("assessment"),
        raw.get("learning_path"),
    )
    resource_tags = tuple(
        _collect_string_list_values(value, key="knowledge_tags")
        for value in resource_values
    )
    live_minimum_locations = {
        tag: min(2, minimum_locations)
        for tag, minimum_locations in _PERSONA_COMPLETION_TAG_MIN_LOCATIONS[
            segment
        ].items()
    }
    for tag, minimum_locations in live_minimum_locations.items():
        if sum(tag in tags for tags in resource_tags) < minimum_locations:
            return False
    core_items = _persona_core_items(raw)
    return not _resembles_other_persona_catalog(
        core_items,
        claimed_segment=segment,
    )


def _persona_core_items(raw: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    handout = _mapping(raw.get("handout"))
    practices = _mapping_list(raw.get("practice_guides"))
    assessment = _mapping(raw.get("assessment"))
    learning_path = _mapping(raw.get("learning_path"))
    return {
        "handout": tuple(
            text
            for chapter in _mapping_list(handout.get("chapters"))
            for text in _core_strings(
                chapter,
                keys=(
                    "title",
                    "learning_objectives",
                    "explanation",
                    "worked_example",
                    "checkpoint",
                ),
            )
        ),
        "practice": tuple(
            [
                *(
                    text
                    for guide in practices
                    for step in _mapping_list(guide.get("steps"))
                    for text in _core_strings(
                        step,
                        keys=("title", "instruction", "expected_observation"),
                    )
                ),
                *(
                    text
                    for guide in practices
                    for text in _string_list(guide.get("expected_deliverables"))
                ),
            ]
        ),
        "assessment": tuple(
            text
            for item in _mapping_list(assessment.get("items"))
            for text in _core_strings(
                item,
                keys=("prompt", "expected_capability"),
            )
        ),
        "learning_path": tuple(
            text
            for node in _mapping_list(learning_path.get("nodes"))
            for text in _core_strings(
                node,
                keys=("goal", "required_deliverable"),
            )
        ),
    }


def _core_strings(
    value: Mapping[str, Any],
    *,
    keys: tuple[str, ...],
) -> tuple[str, ...]:
    return tuple(
        text
        for key in keys
        for text in (
            _string_list(value.get(key))
            if isinstance(value.get(key), Sequence)
            and not isinstance(value.get(key), str | bytes | bytearray)
            else [value.get(key)]
        )
        if isinstance(text, str) and text.strip()
    )


def _resembles_other_persona_catalog(
    core_items: Mapping[str, tuple[str, ...]],
    *,
    claimed_segment: LearnerSegment,
) -> bool:
    normalized_current = _normalized_core_items(core_items)
    for segment, reference in _catalog_core_signatures().items():
        if segment == claimed_segment:
            continue
        if all(
            _catalog_category_overlap(
                normalized_current.get(category, ()),
                reference_items,
            )
            >= 0.8
            for category, reference_items in reference.items()
        ):
            return True
    return False


def _normalized_core_items(
    core_items: Mapping[str, tuple[str, ...]],
) -> dict[str, tuple[str, ...]]:
    return {
        category: tuple(
            normalized
            for item in items
            if (normalized := _normalize_text(item))
        )
        for category, items in core_items.items()
    }


@lru_cache(maxsize=1)
def _catalog_core_signatures() -> dict[
    LearnerSegment, dict[str, tuple[str, ...]]
]:
    return {
        segment: _normalized_core_items(
            _persona_core_items(
                build_catalog_package(
                    segment,
                    resource_source="rule_fallback",
                ).model_dump(mode="json")
            )
        )
        for segment in ("beginner", "backend_developer", "knowledge_operator")
    }


def _catalog_category_overlap(
    current_items: tuple[str, ...],
    reference_items: tuple[str, ...],
) -> float:
    if not current_items or not reference_items:
        return 0.0
    matched = sum(
        any(
            reference == current
            or reference in current
            or current in reference
            for current in current_items
        )
        for reference in reference_items
    )
    return matched / len(reference_items)
