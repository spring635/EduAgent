from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import ReviewReport
from app.models.generation import AgentLog
from app.models.generation import GenerationTask
from app.models.multi_agent import MultiAgentTask
from app.models.user import UserAccount
from app.schemas.personalized_rag import RagResourcePackage
from app.services.course_variant import PREVIEW_REVIEW_STATUSES
from app.services.course_variant import metadata_from_course
from app.services.courseware_service import (
    CoursewareSourceInsufficientError,
    build_courseware_projection,
)
from app.services.courseware_evidence_adapter import (
    adapt_courseware_evidence,
    read_task_owned_evidence_sidecar,
)
from app.services.knowledge_runtime_service import database_knowledge_authority
from app.services.generation_source_service import generation_source_for_course
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
)
from app.services.personalized_rag_quality_service import (
    quality_gate_for_course as personalized_rag_quality_gate_for_course,
)


def get_course_package(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> dict[str, Any]:
    course = _get_accessible_course(db, course_id=course_id, current_user=current_user)
    user_course = (
        _get_user_course(db, user_id=current_user.id, course_id=course.id)
        if current_user is not None
        else None
    )

    slides_count = _count_by_course(db, CourseSlide, course.id)
    practice_count = _count_by_course(db, PracticeGuide, course.id)
    test_items_count = _count_by_course(db, CourseTestItem, course.id)
    learning_path_count = _count_by_course(db, LearningPath, course.id)
    rag_package = load_personalized_rag_package(db, course=course)
    if rag_package is None:
        planning_output = _agent_output(
            db,
            task_id=course.generation_task_id,
            agent_key="planning",
        )
        generation_output = _agent_output(
            db,
            task_id=course.generation_task_id,
            agent_key="course_generation",
        )
        chapter_views = _chapter_views_from_planning(planning_output)
        chapter_content_views = _chapter_content_views(
            generation_output.get("chapter_contents")
            if generation_output
            else None,
            chapters=chapter_views,
        )
    else:
        chapter_views = _rag_chapter_views(rag_package)
        chapter_content_views = _rag_chapter_content_views(rag_package)
    review_output = _agent_output(db, task_id=course.generation_task_id, agent_key="review")
    review_report = _latest_review_report(db, course_id=course.id)
    metadata = _course_metadata(db, course)
    quality = _quality_gate_for_course(
        db=db,
        course=course,
        report=review_report,
        review_output=review_output,
        metadata=metadata,
    )
    resource_contract_version = (
        rag_package.contract_version if rag_package is not None else "unversioned"
    )
    learner_segment = (
        rag_package.handout.learner_segment if rag_package is not None else None
    )
    resource_sources = (
        rag_package.sources.model_dump(mode="json")
        if rag_package is not None
        else {
            "contract_version": "unversioned",
            "handout": "unknown",
            "practice": "unknown",
            "assessment": "unknown",
            "learning_path": "unknown",
        }
    )

    return {
        "course_id": course.id,
        "title": course.title,
        "domain": course.domain,
        "topic": course.topic or "",
        "difficulty": course.difficulty or "",
        "summary": course.summary or "",
        "status": _course_status_for_frontend(course.status),
        "review_status": _review_status_for_frontend(course.review_status),
        "resource_contract_version": resource_contract_version,
        "learner_segment": learner_segment,
        "resource_sources": resource_sources,
        "generation_mode": metadata["generation_mode"],
        "course_variant": metadata["course_variant"],
        "is_preview": metadata["is_preview"],
        "source_preview_course_id": metadata["source_preview_course_id"],
        "formal_course_id": metadata["formal_course_id"],
        "can_generate_full": quality["can_generate_full"],
        "quality_gate_version": quality["quality_gate_version"],
        "quality_status": quality["quality_status"],
        "quality_risk_level": quality["quality_risk_level"],
        "quality_message": quality["quality_message"],
        "can_start_learning": quality["can_start_learning"],
        "generation_source": generation_source_for_course(db, course),
        "multi_agent_task_id": _latest_course_multi_agent_task_id(db, course=course),
        "resources": {
            "slides_count": slides_count,
            "has_practice_guide": practice_count > 0,
            "test_items_count": test_items_count,
            "has_learning_path": learning_path_count > 0,
            "has_review_report": course.review_status is not None,
        },
        "view": {
            "basicInfo": {
                "id": course.id,
                "title": course.title,
                "domain": course.domain,
                "topic": course.topic or "",
                "difficulty": course.difficulty or "",
                "difficultyLabel": _difficulty_label(course.difficulty),
                "summary": course.summary or "",
                "progress": _decimal_to_float(user_course.progress)
                if user_course is not None
                else 0,
                "createdAt": _datetime_to_iso(course.created_at),
                "updatedAt": _datetime_to_iso(course.updated_at),
                "isFavorite": user_course.status == "saved"
                if user_course is not None
                else False,
                "tags": [item for item in [course.topic, course.domain] if item],
                "generationMode": metadata["generation_mode"],
                "courseVariant": metadata["course_variant"],
                "isPreview": metadata["is_preview"],
                "sourcePreviewCourseId": metadata["source_preview_course_id"],
                "formalCourseId": metadata["formal_course_id"],
                "canGenerateFull": quality["can_generate_full"],
                "qualityStatus": quality["quality_status"],
                "qualityRiskLevel": quality["quality_risk_level"],
                "qualityMessage": quality["quality_message"],
                "canStartLearning": quality["can_start_learning"],
                "resourceContractVersion": resource_contract_version,
                "learnerSegment": learner_segment,
                "resourceSources": resource_sources,
            },
            "chapters": chapter_views,
            "chapterContents": chapter_content_views,
            "review": _review_view_from_output(review_output, quality=quality),
        },
    }


def get_course_slides(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> dict[str, Any]:
    course = _get_accessible_course(db, course_id=course_id, current_user=current_user)
    user_course = (
        _get_user_course(db, user_id=current_user.id, course_id=course.id)
        if current_user is not None
        else None
    )
    generation_task = (
        db.get(GenerationTask, course.generation_task_id)
        if course.generation_task_id
        else None
    )
    slides = db.scalars(
        select(CourseSlide)
        .where(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
    ).all()
    rag_package = load_personalized_rag_package(db, course=course)
    identity = _resource_identity(
        rag_package,
        resource="handout",
    )
    courseware = None
    courseware_evidence = None
    courseware_status = "fallback"
    courseware_error = None
    if rag_package is not None:
        quality_gate = personalized_rag_quality_gate_for_course(db, course=course)
        if not quality_gate.can_start:
            raise AppException(code=409, message="course_quality_rejected")
        try:
            projection = build_courseware_projection(
                rag_package,
                course_difficulty=course.difficulty,
            )
            sidecar_read = read_task_owned_evidence_sidecar(
                db,
                course=course,
                phase4_package=rag_package,
            )
            evidence_overlay = adapt_courseware_evidence(
                projection=projection,
                sidecar_read=sidecar_read,
                authority=database_knowledge_authority(
                    db,
                    bootstrap_if_missing=False,
                    detect_source_drift=False,
                ),
            )
            courseware = projection.deck.model_dump(mode="json")
            courseware_evidence = evidence_overlay.model_dump(mode="json")
            courseware_status = "ready"
        except CoursewareSourceInsufficientError:
            courseware_status = "unavailable"
            courseware_error = "courseware_source_insufficient"
        except (TypeError, ValueError, ValidationError):
            courseware_status = "unavailable"
            courseware_error = "courseware_contract_invalid"

    response = {
        "course_id": course.id,
        # Early Publish awareness: lets the frontend keep learning while the
        # remaining generation stages run, and show per-chapter "generating"
        # placeholders for chapters whose slides have not landed yet.
        "generation_task_id": course.generation_task_id,
        "generation_task_status": generation_task.status if generation_task is not None else None,
        "generation_running": bool(
            generation_task is not None and generation_task.status == "running"
        ),
        **identity,
        "courseware_status": courseware_status,
        "courseware_error": courseware_error,
        "courseware": courseware,
        "courseware_evidence": courseware_evidence,
        "current_slide_no": user_course.current_slide_no
        if user_course is not None
        else None,
        "progress": _decimal_to_float(user_course.progress)
        if user_course is not None
        else 0,
        "slides": [
            {
                "slide_no": slide.slide_no,
                "title": slide.title,
                "content_html": slide.content_html or "",
                "content_md": slide.content_md or "",
                "layout_type": slide.layout_type or "content",
                "used_chunk_ids": _string_list(slide.used_chunk_ids),
            }
            for slide in slides
        ],
    }
    if rag_package is not None:
        response["handout"] = rag_package.handout.model_dump(mode="json")
    return response


def get_course_practice_guide(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> dict[str, Any]:
    course = _get_accessible_course(db, course_id=course_id, current_user=current_user)
    rag_package = load_personalized_rag_package(db, course=course)
    guide = db.scalar(
        select(PracticeGuide)
        .where(PracticeGuide.course_id == course.id)
        .order_by(PracticeGuide.id)
    )
    if guide is None:
        return {
            **_resource_identity(rag_package, resource="practice"),
            "practice_guide_id": None,
            "title": "",
            "objective": "",
            "prerequisites": [],
            "steps": [],
            "acceptance_criteria": [],
            "common_errors": [],
            "troubleshooting": [],
            "expected_deliverables": [],
            "validation_criteria": [],
            "knowledge_tags": [],
        }

    if rag_package is not None:
        resource = rag_package.practice_guides[0]
        return {
            **_resource_identity(rag_package, resource="practice"),
            "practice_guide_id": guide.id,
            "title": resource.title,
            "objective": resource.objective,
            "prerequisites": list(resource.prerequisites),
            "steps": [item.model_dump(mode="json") for item in resource.steps],
            "acceptance_criteria": list(resource.validation_criteria),
            "validation_criteria": list(resource.validation_criteria),
            "expected_deliverables": list(resource.expected_deliverables),
            "common_errors": [
                item.model_dump(mode="json") for item in resource.common_errors
            ],
            "troubleshooting": [
                item.model_dump(mode="json") for item in resource.troubleshooting
            ],
            "knowledge_tags": list(resource.knowledge_tags),
        }

    return {
        **_resource_identity(None, resource="practice"),
        "practice_guide_id": guide.id,
        "title": guide.title,
        "objective": guide.objective or "",
        "prerequisites": _string_list(guide.prerequisites),
        "steps": _step_list(guide.steps),
        "acceptance_criteria": _string_list(guide.acceptance_criteria),
        "common_errors": _error_list(guide.common_errors),
        "troubleshooting": [],
        "expected_deliverables": [],
        "validation_criteria": _string_list(guide.acceptance_criteria),
        "knowledge_tags": [],
    }


def get_course_test_items(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> dict[str, Any]:
    course = _get_accessible_course(db, course_id=course_id, current_user=current_user)
    rag_package = load_personalized_rag_package(db, course=course)
    items = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id == course.id)
        .order_by(CourseTestItem.id)
    ).all()

    if rag_package is not None:
        return {
            "course_id": course.id,
            **_resource_identity(rag_package, resource="assessment"),
            "assessment_title": rag_package.assessment.title,
            "items": [
                {
                    "id": row.id,
                    "contract_version": item.contract_version,
                    "resource_source": item.resource_source,
                    "item_id": item.item_id,
                    "question_type": item.question_type,
                    "question": item.prompt,
                    "options": _option_list(
                        [option.model_dump(mode="json") for option in item.options]
                    ),
                    "difficulty": item.difficulty,
                    "score": item.score,
                    "assessment_dimension": item.assessment_dimension,
                    "knowledge_tags": list(item.knowledge_tags),
                    "learner_segment": item.learner_segment,
                    "expected_capability": item.expected_capability,
                }
                for row, item in zip(
                    items,
                    rag_package.assessment.items,
                    strict=True,
                )
            ],
        }

    return {
        "course_id": course.id,
        **_resource_identity(None, resource="assessment"),
        "assessment_title": "",
        "items": [
            {
                "id": item.id,
                "question_type": item.question_type,
                "question": item.question,
                "options": _option_list(item.options),
                "difficulty": item.difficulty or "",
                "score": item.score or 0,
            }
            for item in items
        ],
    }


def get_course_learning_path(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> dict[str, Any]:
    course = _get_accessible_course(db, course_id=course_id, current_user=current_user)
    rag_package = load_personalized_rag_package(db, course=course)
    path = None
    if current_user is not None:
        path = db.scalar(
            select(LearningPath)
            .where(
                LearningPath.course_id == course.id,
                LearningPath.user_id == current_user.id,
            )
            .order_by(LearningPath.id)
        )
    if path is None:
        path = db.scalar(
            select(LearningPath)
            .where(LearningPath.course_id == course.id)
            .order_by(LearningPath.id)
        )

    if path is None:
        return {
            **_resource_identity(rag_package, resource="learning_path"),
            "path_nodes": [],
            "next_recommendation": "",
            "generation_source": generation_source_for_course(db, course),
        }

    if rag_package is not None:
        resource = rag_package.learning_path
        return {
            **_resource_identity(rag_package, resource="learning_path"),
            "path_nodes": [
                {
                    **node.model_dump(mode="json"),
                    "status": (
                        "current"
                        if node.node_id == resource.current_node_id
                        else "pending"
                    ),
                }
                for node in resource.nodes
            ],
            "current_node_id": resource.current_node_id,
            "next_recommendation": resource.next_recommendation,
            "generation_source": generation_source_for_course(db, course),
        }

    return {
        **_resource_identity(None, resource="learning_path"),
        "path_nodes": _path_nodes(path.path_nodes),
        "next_recommendation": path.next_recommendation or "",
        "generation_source": generation_source_for_course(db, course),
    }


def get_course_review_report(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> dict[str, Any]:
    course = _get_accessible_course(db, course_id=course_id, current_user=current_user)
    report = db.scalar(
        select(ReviewReport)
        .where(ReviewReport.course_id == course.id)
        .order_by(ReviewReport.id.desc())
    )
    review_output = _agent_output(db, task_id=course.generation_task_id, agent_key="review")
    metadata = _course_metadata(db, course)
    quality = _quality_gate_for_course(
        db=db,
        course=course,
        report=report,
        review_output=review_output,
        metadata=metadata,
    )
    review_view = _review_view_from_output(review_output, quality=quality)
    if report is not None:
        metrics = (
            report.hallucination_risk,
            report.knowledge_coverage,
            report.difficulty_match,
        )
        metrics_status = (
            "measured" if all(value is not None for value in metrics) else "not_measured"
        )
        return {
            "review_status": report.review_status,
            "risk_level": report.risk_level,
            "hallucination_risk": (
                float(report.hallucination_risk)
                if report.hallucination_risk is not None
                else None
            ),
            "knowledge_coverage": (
                float(report.knowledge_coverage)
                if report.knowledge_coverage is not None
                else None
            ),
            "difficulty_match": (
                float(report.difficulty_match)
                if report.difficulty_match is not None
                else None
            ),
            "metrics_status": metrics_status,
            "summary": (
                "课程审核指标尚未完整测量，暂不提供量化结论。"
                if metrics_status == "not_measured"
                else report.summary or ""
            ),
            "issues": review_view["issues"],
            "revision_suggestions": review_view["revisionSuggestions"],
            "quality_gate_version": quality["quality_gate_version"],
            "quality_status": quality["quality_status"],
            "quality_risk_level": quality["quality_risk_level"],
            "quality_message": quality["quality_message"],
            "can_start_learning": quality["can_start_learning"],
            "can_generate_full": quality["can_generate_full"],
            "generation_mode": metadata["generation_mode"],
            "course_variant": metadata["course_variant"],
            "is_preview": metadata["is_preview"],
            "quality_correction": review_view.get("qualityCorrection"),
            "assessment_coverage": review_view.get("assessmentCoverage"),
        }

    review_status = _review_status_for_frontend(course.review_status)
    return {
        "review_status": review_status,
        "risk_level": "not_measured",
        "hallucination_risk": None,
        "knowledge_coverage": None,
        "difficulty_match": None,
        "metrics_status": "not_measured",
        "summary": "课程审核指标尚未测量，暂不提供量化结论。",
        "issues": [],
        "revision_suggestions": [],
        "quality_gate_version": quality["quality_gate_version"],
        "quality_status": quality["quality_status"],
        "quality_risk_level": quality["quality_risk_level"],
        "quality_message": quality["quality_message"],
        "can_start_learning": quality["can_start_learning"],
        "can_generate_full": quality["can_generate_full"],
    }


def _agent_output(
    db: Session,
    *,
    task_id: int | None,
    agent_key: str,
) -> dict[str, Any]:
    if task_id is None:
        return {}
    log = db.scalar(
        select(AgentLog)
        .where(AgentLog.task_id == task_id, AgentLog.agent_key == agent_key)
        .order_by(AgentLog.id.desc())
    )
    output = log.output_data if log is not None and isinstance(log.output_data, dict) else {}
    return {key: value for key, value in output.items() if key != "_agent_meta"}


def _latest_review_report(db: Session, *, course_id: int) -> ReviewReport | None:
    return db.scalar(
        select(ReviewReport)
        .where(ReviewReport.course_id == course_id)
        .order_by(ReviewReport.id.desc())
    )


def _latest_course_multi_agent_task_id(
    db: Session,
    *,
    course: Course,
) -> int | None:
    """Return only the newest collaboration task anchored to this course's task.

    Course access is decided before this helper is called.  The ownership join
    still rejects malformed legacy links where a course points at another
    user's generation task, so a task identifier cannot cross that boundary.
    """
    if course.generation_task_id is None:
        return None

    return db.scalar(
        select(MultiAgentTask.id)
        .join(
            GenerationTask,
            GenerationTask.id == MultiAgentTask.generation_task_id,
        )
        .where(
            MultiAgentTask.generation_task_id == course.generation_task_id,
            GenerationTask.user_id == course.user_id,
        )
        .order_by(MultiAgentTask.created_at.desc(), MultiAgentTask.id.desc())
        .limit(1)
    )


def _course_metadata(db: Session, course: Course) -> dict[str, Any]:
    task = db.get(GenerationTask, course.generation_task_id) if course.generation_task_id else None
    return metadata_from_course(course, task)


def _quality_gate_for_course(
    *,
    db: Session,
    course: Course,
    report: ReviewReport | None,
    review_output: dict[str, Any],
    metadata: dict[str, Any],
) -> dict[str, Any]:
    review_status = str(
        course.review_status
        or (report.review_status if report is not None else "")
        or review_output.get("review_status")
        or "pending"
    )
    risk_level = str(
        (report.risk_level if report is not None else "")
        or review_output.get("risk_level")
        or ""
    )
    if metadata["is_preview"]:
        normalized_status = (
            review_status
            if review_status in PREVIEW_REVIEW_STATUSES
            else str(review_output.get("preview_status") or "preview_ready")
        )
        failed = normalized_status == "preview_failed"
        return {
            "quality_status": normalized_status,
            "quality_gate_version": None,
            "quality_risk_level": "high" if failed else risk_level or "medium",
            "quality_message": (
                "课程预览检查未通过，请重新生成预览或调整学习目标。"
                if failed
                else "当前为课程预览版，用于确认课程方向；确认后可生成正式课程。"
            ),
            "can_start_learning": False,
            "can_generate_full": (not failed) and metadata["formal_course_id"] is None,
        }
    is_phase4 = load_personalized_rag_package(db, course=course) is not None
    result = personalized_rag_quality_gate_for_course(db, course=course)
    return {
        "quality_gate_version": result.quality_gate_version if is_phase4 else None,
        "quality_status": result.status,
        "quality_risk_level": {
            "approved": "low",
            "warning": "medium",
            "rejected": "high",
        }[result.status],
        "quality_message": result.message,
        "can_start_learning": result.can_start,
        "can_generate_full": False,
    }


def _quality_gate_from_values(*, review_status: str, risk_level: str) -> dict[str, Any]:
    normalized_status = str(review_status or "").strip().lower()
    normalized_risk = str(risk_level or "").strip().lower()
    if normalized_status == "rejected" or normalized_risk == "high":
        return {
            "quality_status": "rejected",
            "quality_risk_level": "high",
            "quality_message": "课程质量审核未通过，不建议直接学习。建议重新生成或补全章节后再学习。",
            "can_start_learning": False,
            "can_generate_full": False,
        }
    if normalized_status == "warning" or normalized_risk == "medium":
        return {
            "quality_status": "warning",
            "quality_risk_level": normalized_risk or "medium",
            "quality_message": "课程质量审核存在风险，建议先查看审核原因并优化后学习。",
            "can_start_learning": True,
            "can_generate_full": False,
        }
    if normalized_status in {"approved", "passed"} or normalized_risk == "low":
        return {
            "quality_status": "approved",
            "quality_risk_level": normalized_risk or "low",
            "quality_message": "课程质量审核通过，可以开始学习。",
            "can_start_learning": True,
            "can_generate_full": False,
        }
    return {
        "quality_status": "warning",
        "quality_risk_level": normalized_risk or "medium",
        "quality_message": "课程质量审核尚未完成，请先查看课程详情中的审核状态。",
        "can_start_learning": True,
        "can_generate_full": False,
    }


def _resource_identity(
    package: RagResourcePackage | None,
    *,
    resource: str,
) -> dict[str, Any]:
    if package is None:
        return {
            "contract_version": "unversioned",
            "learner_segment": None,
            "resource_source": "unknown",
        }
    return {
        "contract_version": package.contract_version,
        "learner_segment": package.handout.learner_segment,
        "resource_source": getattr(package.sources, resource),
    }


def _rag_chapter_views(package: RagResourcePackage) -> list[dict[str, Any]]:
    return [
        {
            "id": chapter.chapter_id,
            "title": chapter.title,
            "summary": chapter.learning_objectives[0],
            "status": "current" if index == 1 else "pending",
            "duration": "",
            "moduleTitle": package.handout.title,
            "keyPoints": list(chapter.knowledge_tags),
        }
        for index, chapter in enumerate(package.handout.chapters, start=1)
    ]


def _rag_chapter_content_views(
    package: RagResourcePackage,
) -> list[dict[str, Any]]:
    return [
        {
            "chapterId": chapter.chapter_id,
            "title": chapter.title,
            "contentType": "full",
            "summaryNotice": "",
            "learningObjectives": list(chapter.learning_objectives),
            "intro": chapter.explanation.split("\n\n", 1)[0],
            "paragraphs": [
                paragraph
                for paragraph in chapter.explanation.split("\n\n")
                if paragraph
            ],
            "keyPoints": list(chapter.knowledge_tags),
            "knowledgeTags": list(chapter.knowledge_tags),
            "sections": [],
            "caseStudy": {
                "title": "情境示例",
                "description": chapter.worked_example,
                "steps": [],
                "expectedResult": "",
            },
            "handsOnTask": {
                "title": "本章检查点",
                "description": chapter.checkpoint,
                "steps": [],
                "deliverables": [],
                "acceptanceCriteria": [],
            },
            "checkQuestions": [chapter.checkpoint],
            "commonMisunderstandings": list(
                chapter.common_misunderstandings
            ),
            "summary": chapter.checkpoint,
            "nextStepSuggestion": "",
            "example": {
                "title": "情境示例",
                "description": chapter.worked_example,
                "steps": [],
            },
        }
        for chapter in package.handout.chapters
    ]


def _chapter_views_from_planning(planning_output: dict[str, Any]) -> list[dict[str, Any]]:
    modules = planning_output.get("modules")
    if not isinstance(modules, list):
        return []

    chapters: list[dict[str, Any]] = []
    order = 0
    for module_index, module in enumerate(modules, start=1):
        if not isinstance(module, dict):
            continue
        raw_chapters = module.get("chapters")
        if not isinstance(raw_chapters, list):
            continue
        for chapter_index, chapter in enumerate(raw_chapters, start=1):
            if not isinstance(chapter, dict):
                continue
            order += 1
            chapter_id = str(
                chapter.get("chapter_id")
                or f"chapter-{module.get('module_index') or module_index}-{chapter.get('chapter_index') or chapter_index}"
            )
            minutes = _int_value(chapter.get("estimated_minutes"), 0)
            chapters.append(
                {
                    "id": chapter_id,
                    "title": str(chapter.get("chapter_title") or f"第 {order} 章"),
                    "summary": str(chapter.get("chapter_goal") or ""),
                    "status": "current" if order == 1 else "pending",
                    "duration": f"{minutes} 分钟" if minutes > 0 else "",
                    "moduleTitle": str(module.get("module_title") or ""),
                    "keyPoints": _string_list(chapter.get("key_points")),
                }
            )
    return chapters


def _chapter_content_views(
    raw_contents: Any,
    *,
    chapters: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(raw_contents, list):
        return []

    views: list[dict[str, Any]] = []
    for index, content in enumerate(raw_contents):
        if not isinstance(content, dict):
            continue
        chapter = chapters[index] if index < len(chapters) else {}
        sections = _section_views(content.get("sections"))
        content_type = str(content.get("content_type") or "full")
        if content_type not in {"full", "summary"}:
            content_type = "full"
        summary_notice = (
            "当前章节为摘要内容，完整正文尚未生成。"
            if content_type == "summary"
            else ""
        )
        key_points = _string_list(content.get("key_points"))
        if not key_points:
            for section in sections:
                key_points.extend(_string_list(section.get("keyTerms")))
        view = {
            "chapterId": str(content.get("chapter_id") or chapter.get("id") or f"chapter-{index + 1}"),
            "title": str(content.get("chapter_title") or chapter.get("title") or "章节内容"),
            "contentType": content_type,
            "summaryNotice": summary_notice,
            "learningObjectives": _string_list(content.get("learning_objectives")),
            "intro": str(content.get("intro") or ""),
            "paragraphs": _content_paragraphs(content, sections=sections),
            "keyPoints": _dedupe(key_points),
            "sections": sections,
            "caseStudy": _case_study_view(content.get("case_study")),
            "handsOnTask": _hands_on_task_view(content.get("hands_on_task")),
            "checkQuestions": _string_list(content.get("check_questions")),
            "summary": str(content.get("summary") or ""),
            "nextStepSuggestion": str(content.get("next_step_suggestion") or ""),
            "example": _legacy_example_view(content),
        }
        views.append(view)
    return views


def _section_views(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    sections: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        sections.append(
            {
                "title": str(item.get("section_title") or item.get("title") or ""),
                "explanation": str(item.get("explanation") or ""),
                "whyItMatters": str(item.get("why_it_matters") or ""),
                "usageScenario": str(item.get("usage_scenario") or ""),
                "example": str(item.get("example") or ""),
                "commonMistakes": _string_list(item.get("common_mistakes")),
                "keyTerms": _string_list(item.get("key_terms")),
            }
        )
    return sections


def _content_paragraphs(
    content: dict[str, Any],
    *,
    sections: list[dict[str, Any]],
) -> list[str]:
    if content.get("content_type") == "summary":
        return [text for text in [str(content.get("summary") or "")] if text]
    paragraphs = [str(content.get("intro") or "")]
    paragraphs.extend(str(section.get("explanation") or "") for section in sections)
    return [paragraph for paragraph in paragraphs if paragraph]


def _case_study_view(value: Any) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    return {
        "title": str(raw.get("title") or ""),
        "description": str(raw.get("description") or ""),
        "steps": _string_list(raw.get("steps")),
        "expectedResult": str(raw.get("expected_result") or ""),
    }


def _hands_on_task_view(value: Any) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    return {
        "title": str(raw.get("title") or ""),
        "description": str(raw.get("description") or ""),
        "steps": _string_list(raw.get("steps")),
        "deliverables": _string_list(raw.get("deliverables")),
        "acceptanceCriteria": _string_list(raw.get("acceptance_criteria")),
    }


def _legacy_example_view(content: dict[str, Any]) -> dict[str, Any]:
    case_study = _case_study_view(content.get("case_study"))
    if case_study["title"] or case_study["description"]:
        return {
            "title": case_study["title"],
            "description": case_study["description"],
            "steps": case_study["steps"],
        }
    examples = content.get("examples")
    if isinstance(examples, list) and examples and isinstance(examples[0], dict):
        example = examples[0]
        return {
            "title": str(example.get("title") or ""),
            "description": str(example.get("description") or ""),
            "steps": _string_list(example.get("steps")),
        }
    return {"title": "", "description": "", "steps": []}


def _review_view_from_output(
    output: dict[str, Any],
    *,
    quality: dict[str, Any] | None = None,
) -> dict[str, Any]:
    audit = output.get("audit") if isinstance(output.get("audit"), dict) else {}
    issues = audit.get("issues") if isinstance(audit.get("issues"), list) else []
    quality = quality or _quality_gate_from_values(
        review_status=str(output.get("review_status") or audit.get("audit_status") or "pending"),
        risk_level=str(output.get("risk_level") or audit.get("risk_level") or "medium"),
    )
    correction = output.get("quality_correction") if isinstance(output.get("quality_correction"), dict) else {}
    assessment_coverage = _assessment_coverage_from_output(output)
    return {
        "reviewStatus": str(output.get("review_status") or audit.get("audit_status") or "pending"),
        "riskLevel": str(output.get("risk_level") or audit.get("risk_level") or "medium"),
        "summary": _review_summary_from_output(output, audit),
        "issues": [_issue_view(issue) for issue in issues if isinstance(issue, dict)],
        "revisionSuggestions": _string_list(audit.get("revision_suggestions")),
        "qualityStatus": quality["quality_status"],
        "qualityRiskLevel": quality["quality_risk_level"],
        "qualityMessage": quality["quality_message"],
        "canStartLearning": quality["can_start_learning"],
        "qualityCorrection": correction,
        "assessmentCoverage": assessment_coverage,
    }


def _review_summary_from_output(output: dict[str, Any], audit: dict[str, Any]) -> str:
    if output:
        suggestions = _string_list(audit.get("revision_suggestions"))
        if suggestions:
            return "；".join(suggestions[:3])
        status = str(output.get("review_status") or audit.get("audit_status") or "")
        risk = str(output.get("risk_level") or audit.get("risk_level") or "")
        if status or risk:
            return f"审核状态：{status or 'pending'}，风险等级：{risk or 'medium'}。"
    return ""


def _assessment_coverage_from_output(output: dict[str, Any]) -> dict[str, int]:
    direct = output.get("assessment_coverage")
    if isinstance(direct, dict):
        return {
            "full_chapters": _int_value(direct.get("full_chapters"), 0),
            "covered_chapters": _int_value(direct.get("covered_chapters"), 0),
            "summary_chapters": _int_value(direct.get("summary_chapters"), 0),
        }
    correction = output.get("quality_correction")
    if isinstance(correction, dict) and isinstance(correction.get("assessment_coverage"), dict):
        coverage = correction["assessment_coverage"]
        return {
            "full_chapters": _int_value(coverage.get("full_chapters"), 0),
            "covered_chapters": _int_value(coverage.get("covered_chapters"), 0),
            "summary_chapters": _int_value(coverage.get("summary_chapters"), 0),
        }
    assessment = output.get("assessment")
    coverage = assessment.get("assessment_coverage") if isinstance(assessment, dict) else None
    if isinstance(coverage, dict):
        return {
            "full_chapters": _int_value(coverage.get("full_chapters"), 0),
            "covered_chapters": _int_value(coverage.get("covered_chapters"), 0),
            "summary_chapters": _int_value(coverage.get("summary_chapters"), 0),
        }
    return {"full_chapters": 0, "covered_chapters": 0, "summary_chapters": 0}


def _issue_view(issue: dict[str, Any]) -> dict[str, Any]:
    return {
        "issueType": str(issue.get("issue_type") or ""),
        "severity": str(issue.get("severity") or ""),
        "location": str(issue.get("location") or ""),
        "description": str(issue.get("description") or ""),
        "suggestion": str(issue.get("suggestion") or ""),
        "evidence": str(issue.get("evidence") or ""),
        "requiresRegeneration": bool(issue.get("requires_regeneration")),
    }


def _get_accessible_course(
    db: Session,
    *,
    course_id: int,
    current_user: UserAccount | None,
) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise AppException(code=404, message="course not found")

    if _can_access_course(db, course=course, current_user=current_user):
        return course

    if current_user is None:
        raise AppException(code=404, message="course not found")

    raise AppException(code=403, message="course access denied")


def _can_access_course(
    db: Session,
    *,
    course: Course,
    current_user: UserAccount | None,
) -> bool:
    if course.status == "published":
        return True
    if current_user is None:
        return False
    if current_user.role == "admin":
        return True
    if course.user_id == current_user.id:
        return True

    return _get_user_course(
        db,
        user_id=current_user.id,
        course_id=course.id,
    ) is not None


def _get_user_course(
    db: Session,
    *,
    user_id: int,
    course_id: int,
) -> UserCourse | None:
    return db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
        )
    )


def _count_by_course(db: Session, model: type[Any], course_id: int) -> int:
    total = db.scalar(
        select(func.count()).select_from(model).where(model.course_id == course_id)
    )
    return int(total or 0)


def _course_status_for_frontend(status: str) -> str:
    if status in {"draft", "published", "archived"}:
        return status
    if status == "completed":
        return "archived"
    return "published"


def _review_status_for_frontend(status: str | None) -> str:
    if status in PREVIEW_REVIEW_STATUSES:
        return str(status)
    if status in {"approved", "passed", "rejected", "warning"}:
        return status
    return "pending"


def _difficulty_label(difficulty: str | None) -> str:
    label_map = {
        "beginner": "入门",
        "easy": "入门",
        "intermediate": "中级",
        "medium": "中级",
        "advanced": "高级",
        "hard": "高级",
    }
    if not difficulty:
        return ""
    return label_map.get(difficulty, difficulty)


def _decimal_to_float(value: Decimal | None) -> float:
    return 0 if value is None else float(value)


def _int_value(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _datetime_to_iso(value: datetime | None) -> str:
    return "" if value is None else value.isoformat()


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        return [str(value)]

    return [str(item) for item in value if item is not None]


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result


def _step_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []

    steps: list[str] = []
    for item in value:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            description = str(item.get("description") or "").strip()
            if title and description:
                steps.append(f"{title}: {description}")
            elif title:
                steps.append(title)
            elif description:
                steps.append(description)
            continue
        if item is not None:
            steps.append(str(item))

    return steps


def _error_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []

    errors: list[str] = []
    for item in value:
        if isinstance(item, dict):
            error = str(item.get("error") or item.get("issue") or "").strip()
            hint = str(item.get("hint") or item.get("solution") or "").strip()
            if error and hint:
                errors.append(f"{error}: {hint}")
            elif error:
                errors.append(error)
            elif hint:
                errors.append(hint)
            continue
        if item is not None:
            errors.append(str(item))

    return errors


def _option_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []

    options: list[str] = []
    for item in value:
        if isinstance(item, dict):
            label = str(item.get("label") or "").strip()
            text = str(item.get("text") or item.get("value") or "").strip()
            if label and text:
                options.append(f"{label}. {text}")
            elif text:
                options.append(text)
            elif label:
                options.append(label)
            continue
        if item is not None:
            options.append(str(item))

    return options


def _path_nodes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []

    nodes: list[dict[str, Any]] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            continue

        order = item.get("order") or index
        try:
            normalized_order = int(order)
        except (TypeError, ValueError):
            normalized_order = index

        status = str(item.get("status") or "pending")
        if status not in {"completed", "current", "pending"}:
            status = "pending"

        nodes.append(
            {
                "order": normalized_order,
                "title": str(item.get("title") or ""),
                "status": status,
            }
        )

    return nodes
