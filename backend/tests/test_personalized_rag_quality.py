from copy import deepcopy
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.db.base import Base
from app.models.course import Course, UserCourse
from app.models.generation import GenerationTask
from app.models.user import UserAccount
from app.schemas.personalized_rag import RagResourcePackage
from app.services.personalized_rag_quality_service import (
    ensure_phase4_course_can_learn,
    evaluate_personalized_rag_quality,
    quality_gate_for_course,
)
from app.services import personalized_rag_quality_service as quality_service
from app.services.personalized_rag_resource_service import (
    build_curated_rag_package,
    build_rule_rag_package,
)
from app.services.personalized_rag_storage_service import (
    persist_personalized_rag_package,
)


FORBIDDEN_METRIC_FIELDS = {
    "score",
    "percentage",
    "coverage_rate",
    "hallucination_risk",
    "knowledge_coverage",
    "difficulty_match",
}


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(bind=engine)


def test_v1_course_gate_preserves_rejected_lifecycle_and_exact_block(db: Session):
    owner = UserAccount(
        username="quality-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    course = Course(
        user_id=owner.id,
        title="Phase 4 RAG",
        domain="AI",
        topic="RAG",
        status="draft",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    task = GenerationTask(
        user_id=owner.id,
        status="completed",
        current_stage="completed",
        progress=100,
        generation_options={},
        result_course_id=course.id,
    )
    db.add(task)
    db.flush()
    course.generation_task_id = task.id
    user_course = UserCourse(
        user_id=owner.id,
        course_id=course.id,
        status="saved",
        progress=0,
    )
    db.add(user_course)
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=owner.id,
        package=build_rule_rag_package("backend_developer"),
    )
    db.flush()

    assert quality_gate_for_course(db, course=course).status == "approved"
    rejected_payload = build_rule_rag_package("backend_developer").model_dump(
        mode="json"
    )
    _replace_text_recursive(
        rejected_payload,
        {
            "FastAPI": "服务框架",
            "/ask": "问答端点",
            "接口": "服务入口",
            "日志": "运行记录",
            "部署": "上线运行",
        },
    )
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=owner.id,
        package=RagResourcePackage.model_validate(rejected_payload),
    )
    course.review_status = "rejected"
    rejected = quality_gate_for_course(db, course=course)

    assert rejected.status == "rejected"
    assert rejected.can_start is False
    assert course.status == "draft"
    assert course.review_status == "rejected"
    assert task.status == "completed"
    assert user_course.status == "saved"
    with pytest.raises(AppException, match="course_quality_rejected") as exc_info:
        ensure_phase4_course_can_learn(db, course=course)
    assert exc_info.value.message == "course_quality_rejected"


def test_legacy_passed_maps_to_approved_only_in_compatibility_gate(db: Session):
    owner = UserAccount(
        username="legacy-quality-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    course = Course(
        user_id=owner.id,
        title="Legacy",
        domain="General",
        status="published",
        review_status="passed",
    )
    db.add(course)
    db.flush()

    result = quality_gate_for_course(db, course=course)

    assert result.status == "approved"
    assert course.review_status == "passed"


def test_quality_gate_never_repromotes_persisted_rejected_v1_course(db: Session):
    owner = UserAccount(
        username="terminal-quality-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    course = Course(
        user_id=owner.id,
        title="Terminal Phase 4 RAG",
        domain="AI",
        topic="RAG",
        status="draft",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=owner.id,
        package=build_rule_rag_package("backend_developer"),
    )
    course.review_status = "rejected"
    db.commit()

    result = quality_gate_for_course(db, course=course)

    assert result.status == "rejected"
    assert result.can_start is False
    assert course.review_status == "rejected"


def test_quality_gate_approves_complete_personalized_package_without_scores():
    result = evaluate_personalized_rag_quality(
        build_rule_rag_package("backend_developer")
    )
    payload = result.model_dump(mode="json")

    assert result.status == "approved"
    assert result.can_start is True
    assert result.error_codes == []
    assert result.warning_codes == []
    assert FORBIDDEN_METRIC_FIELDS.isdisjoint(payload)


@pytest.mark.parametrize(
    ("source_segment", "claimed_segment", "completion_tags", "single_anchor"),
    [
        ("beginner", "backend_developer", ["service_deployment"], "FastAPI"),
        (
            "beginner",
            "knowledge_operator",
            ["knowledge_operations", "permission_boundaries"],
            "运营",
        ),
        ("backend_developer", "beginner", ["rag_overview"], "最小 Demo"),
    ],
)
def test_quality_gate_rejects_cross_segment_clone_with_one_anchor(
    source_segment: str,
    claimed_segment: str,
    completion_tags: list[str],
    single_anchor: str,
):
    payload = build_rule_rag_package(source_segment).model_dump(mode="json")
    _replace_learner_segment(payload, claimed_segment)
    payload["handout"]["title"] = (
        f"{payload['handout']['title']} - {single_anchor}"
    )
    payload["handout"]["chapters"][0]["knowledge_tags"] = list(
        dict.fromkeys(
            [
                *payload["handout"]["chapters"][0]["knowledge_tags"],
                *completion_tags,
            ]
        )
    )

    result = evaluate_personalized_rag_quality(payload)

    assert result.status == "rejected"
    assert result.can_start is False
    assert "missing_persona_anchor" in result.error_codes


def test_quality_gate_rejects_cross_segment_clone_with_non_core_keyword_sprinkling():
    payload = build_rule_rag_package("beginner").model_dump(mode="json")
    _replace_learner_segment(payload, "backend_developer")
    payload["handout"]["title"] += " FastAPI 日志 部署"
    payload["assessment"]["title"] += " FastAPI 日志 部署"
    payload["handout"]["chapters"][0]["knowledge_tags"].append(
        "service_deployment"
    )
    payload["practice_guides"][0]["knowledge_tags"].append(
        "service_deployment"
    )
    payload["assessment"]["items"][0]["knowledge_tags"].append(
        "service_deployment"
    )

    result = evaluate_personalized_rag_quality(payload)

    assert result.status == "rejected"
    assert result.can_start is False
    assert "missing_persona_anchor" in result.error_codes


def test_quality_gate_detects_other_catalog_overlap_after_core_keyword_sprinkling():
    payload = build_rule_rag_package("beginner").model_dump(mode="json")
    _replace_learner_segment(payload, "backend_developer")
    backend_terms = " FastAPI /ask 接口契约 日志 故障 部署 回滚"
    for chapter in payload["handout"]["chapters"]:
        chapter["explanation"] += backend_terms
        chapter["knowledge_tags"] = list(
            dict.fromkeys([*chapter["knowledge_tags"], "service_deployment"])
        )
    guide = payload["practice_guides"][0]
    guide["knowledge_tags"].append("service_deployment")
    guide["expected_deliverables"] = [
        f"{item}{backend_terms}" for item in guide["expected_deliverables"]
    ]
    for step in guide["steps"]:
        step["instruction"] += backend_terms
    for item in payload["assessment"]["items"]:
        item["prompt"] += backend_terms
        item["expected_capability"] += backend_terms
        item["knowledge_tags"] = list(
            dict.fromkeys([*item["knowledge_tags"], "service_deployment"])
        )
    for node in payload["learning_path"]["nodes"]:
        node["goal"] += backend_terms
        node["required_deliverable"] += backend_terms

    core_items = quality_service._persona_core_items(payload)
    assert quality_service._resembles_other_persona_catalog(
        core_items,
        claimed_segment="backend_developer",
    ) is True

    result = evaluate_personalized_rag_quality(payload)

    assert result.status == "rejected"
    assert "missing_persona_anchor" in result.error_codes


@pytest.mark.parametrize(
    "segment",
    ["beginner", "backend_developer", "knowledge_operator"],
)
@pytest.mark.parametrize("source", ["rule_fallback", "seed"])
def test_quality_gate_accepts_each_real_catalog_segment_signature(
    segment: str,
    source: str,
):
    package = build_curated_rag_package(segment, resource_source=source)

    result = evaluate_personalized_rag_quality(package)

    assert result.status == "approved"
    assert result.can_start is True


def test_competition_live_profile_does_not_require_static_catalog_keywords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = build_rule_rag_package("beginner").model_dump(mode="json")
    monkeypatch.setitem(
        quality_service.PERSONA_ANCHORS,
        "beginner",
        frozenset({"catalog-only-keyword-that-is-not-present"}),
    )
    monkeypatch.setattr(
        quality_service,
        "_has_segment_specific_signature",
        lambda *_args, **_kwargs: False,
    )

    catalog_result = evaluate_personalized_rag_quality(payload)
    live_result = evaluate_personalized_rag_quality(
        payload,
        persona_validation_profile="competition_live",
    )

    assert catalog_result.status == "rejected"
    assert "missing_persona_anchor" in catalog_result.error_codes
    assert live_result.status == "approved"


def test_competition_live_profile_still_rejects_cross_persona_catalog_clone() -> None:
    payload = build_rule_rag_package("beginner").model_dump(mode="json")
    _replace_learner_segment(payload, "backend_developer")
    for resource in (
        payload["handout"]["chapters"],
        payload["practice_guides"],
        payload["assessment"]["items"],
        payload["learning_path"]["nodes"],
    ):
        for item in resource:
            item["knowledge_tags"] = list(
                dict.fromkeys([*item["knowledge_tags"], "service_deployment"])
            )

    result = evaluate_personalized_rag_quality(
        payload,
        persona_validation_profile="competition_live",
    )

    assert result.status == "rejected"
    assert "missing_persona_anchor" in result.error_codes


def test_competition_live_profile_accepts_provider_persona_tag_in_two_derived_resources() -> None:
    payload = build_rule_rag_package("backend_developer").model_dump(mode="json")
    for resource in (
        payload["handout"]["chapters"],
        payload["practice_guides"],
        payload["assessment"]["items"],
        payload["learning_path"]["nodes"],
    ):
        for item in resource:
            filtered_tags = [
                tag
                for tag in item["knowledge_tags"]
                if tag != "service_deployment"
            ]
            item["knowledge_tags"] = filtered_tags or ["retrieval"]
    payload["handout"]["chapters"][0]["knowledge_tags"].append(
        "service_deployment"
    )
    payload["learning_path"]["nodes"][0]["knowledge_tags"].append(
        "service_deployment"
    )

    catalog_result = evaluate_personalized_rag_quality(payload)
    live_result = evaluate_personalized_rag_quality(
        payload,
        persona_validation_profile="competition_live",
    )

    assert catalog_result.status == "rejected"
    assert "missing_persona_anchor" in catalog_result.error_codes
    assert live_result.status == "approved"


def test_quality_gate_warns_only_for_noncritical_variety():
    payload = _package_payload()
    payload["practice_guides"][0]["common_errors"] = payload["practice_guides"][0][
        "common_errors"
    ][:1]

    result = evaluate_personalized_rag_quality(payload)

    assert result.status == "warning"
    assert result.can_start is True
    assert result.error_codes == []
    assert result.warning_codes == ["limited_error_variety"]


def test_quality_gate_checks_every_practice_source():
    payload = _package_payload()
    second_guide = deepcopy(payload["practice_guides"][0])
    second_guide["title"] = "第二个实践"
    second_guide["resource_source"] = "mock"
    payload["practice_guides"].append(second_guide)

    result = evaluate_personalized_rag_quality(payload)

    assert result.status == "rejected"
    assert "inconsistent_resource_source" in result.error_codes


@pytest.mark.parametrize(
    ("expected_code", "mutate"),
    [
        ("schema_validation_failed", lambda value: value["handout"].update(title="")),
        ("missing_handout", lambda value: value.pop("handout")),
        ("missing_practice", lambda value: value.pop("practice_guides")),
        ("missing_assessment", lambda value: value.pop("assessment")),
        ("missing_learning_path", lambda value: value.pop("learning_path")),
        (
            "missing_common_rag_tag",
            lambda value: _remove_tag(value, "vector_embedding"),
        ),
        (
            "missing_persona_completion_tag",
            lambda value: _remove_tag(value, "service_deployment"),
        ),
        (
            "incomplete_practice",
            lambda value: value["practice_guides"][0].update(
                steps=value["practice_guides"][0]["steps"][:2]
            ),
        ),
        (
            "missing_assessment_dimension",
            lambda value: value["assessment"].update(
                items=[
                    item
                    for item in value["assessment"]["items"]
                    if item["assessment_dimension"] != "effect_evaluation"
                ]
            ),
        ),
        (
            "inconsistent_contract_version",
            lambda value: value["handout"]["chapters"][0].update(
                contract_version="phase4.rag.v0"
            ),
        ),
        (
            "inconsistent_learner_segment",
            lambda value: value["assessment"]["items"][0].update(
                learner_segment="beginner"
            ),
        ),
        (
            "inconsistent_resource_source",
            lambda value: value["practice_guides"][0].update(
                resource_source="mock"
            ),
        ),
        (
            "duplicate_core_content",
            lambda value: value["handout"]["chapters"][1].update(
                explanation=value["handout"]["chapters"][0]["explanation"]
            ),
        ),
        (
            "missing_persona_anchor",
            lambda value: _replace_text_recursive(
                value,
                {
                    "FastAPI": "服务框架",
                    "/ask": "问答端点",
                    "接口": "服务入口",
                    "日志": "运行记录",
                    "部署": "上线运行",
                },
            ),
        ),
        (
            "forbidden_evidence_field",
            lambda value: value.update(citation={"source": "forbidden"}),
        ),
    ],
)
def test_quality_gate_rejects_every_hard_category(
    expected_code: str,
    mutate: Callable[[dict[str, Any]], Any],
):
    payload = _package_payload()
    mutate(payload)

    result = evaluate_personalized_rag_quality(payload)

    assert result.status == "rejected"
    assert result.can_start is False
    assert expected_code in result.error_codes
    assert FORBIDDEN_METRIC_FIELDS.isdisjoint(result.model_dump(mode="json"))


def _package_payload() -> dict[str, Any]:
    return deepcopy(
        build_rule_rag_package("backend_developer").model_dump(mode="json")
    )


def _remove_tag(value: object, tag: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "knowledge_tags" and isinstance(item, list):
                value[key] = [current for current in item if current != tag]
            else:
                _remove_tag(item, tag)
    elif isinstance(value, list):
        for item in value:
            _remove_tag(item, tag)


def _replace_text_recursive(value: object, replacements: dict[str, str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str):
                for source, replacement in replacements.items():
                    item = item.replace(source, replacement)
                value[key] = item
            else:
                _replace_text_recursive(item, replacements)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, str):
                for source, replacement in replacements.items():
                    item = item.replace(source, replacement)
                value[index] = item
            else:
                _replace_text_recursive(item, replacements)


def _replace_learner_segment(value: object, learner_segment: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "learner_segment":
                value[key] = learner_segment
            else:
                _replace_learner_segment(item, learner_segment)
    elif isinstance(value, list):
        for item in value:
            _replace_learner_segment(item, learner_segment)
