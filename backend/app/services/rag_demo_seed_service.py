from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
import re
from typing import Any

from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.data.rag_demo_profiles import RAG_DEMO_PROFILES, SEED_FAMILY, SEED_VERSION
from app.models.course import (
    Course,
    UserCourse,
)
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.profile import LearnerProfile
from app.models.user import UserAccount
from app.services.generation_source_service import (
    CONTRACT_VERSION,
    build_generation_source_summary,
    validate_generation_source_summary_for_write,
)
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.schemas.personalized_rag import (
    PERSONALIZED_RAG_CONTRACT_VERSION,
    PERSONALIZED_RAG_QUALITY_GATE_VERSION,
    RagAgentAuditRecord,
    RagAuditInputSummary,
    RagQualityGateResult,
    RagResourcePackage,
    RagSchemaValidationSummary,
    RagSeedAbilityScoresStorage,
    RagSeedGoalStorage,
    RagSeedLearningPreferenceStorage,
)
from app.services.personalized_rag_quality_service import (
    evaluate_personalized_rag_quality,
)
from app.services.personalized_rag_resource_service import (
    build_curated_rag_package,
)
from app.services.personalized_rag_storage_service import (
    persist_personalized_rag_package,
)


class RagDemoSeedError(RuntimeError):
    """Base error for an explicitly enabled RAG demo Seed operation."""


class RagDemoSeedConfigurationError(RagDemoSeedError):
    """Raised when runtime-only Seed configuration is incomplete."""


class RagDemoSeedConflictError(RagDemoSeedError):
    """Raised when a requested Seed identity belongs to non-Seed data."""


class RagDemoSeedReferenceError(RagDemoSeedError):
    """Raised when a Seed knowledge selector cannot be validated."""


def rag_demo_seed_enabled(environment: Mapping[str, Any]) -> bool:
    value = environment.get("ENABLE_RAG_DEMO_SEED", False)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def validate_seed_runtime_config(
    *,
    enabled: bool,
    usernames: Mapping[str, str],
    password: str,
) -> None:
    if not enabled:
        raise RagDemoSeedConfigurationError("RAG demo Seed is not enabled")
    required_keys = {item["seed_key"] for item in RAG_DEMO_PROFILES}
    normalized_usernames = {
        key: str(value or "").strip() for key, value in usernames.items()
    }
    if any(not normalized_usernames.get(key) for key in required_keys):
        raise RagDemoSeedConfigurationError(
            "runtime demo credentials must include three unique usernames"
        )
    if len({normalized_usernames[key] for key in required_keys}) != len(required_keys):
        raise RagDemoSeedConfigurationError(
            "runtime demo credential usernames must be unique"
        )
    if not str(password or "").strip():
        raise RagDemoSeedConfigurationError("runtime demo credential password is required")


def public_learning_preference(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    return {
        key: item
        for key, item in value.items()
        if key not in {"contract_version", "_profile_meta"}
    }


def recommendation_learning_preference(value: Any) -> Any:
    return public_learning_preference(value)


def profile_seed_metadata(profile: LearnerProfile | None) -> dict[str, str]:
    if profile is None or not isinstance(profile.learning_preference, dict):
        return {}
    raw = profile.learning_preference.get("_profile_meta")
    if not isinstance(raw, dict):
        return {}
    return {
        key: str(raw.get(key) or "").strip()
        for key in ("seed_family", "seed_key", "seed_version")
        if str(raw.get(key) or "").strip()
    }


def seed_agent_meta(*, stage_code: str, seed_key: str, seed_version: str = SEED_VERSION) -> dict[str, Any]:
    return {
        "contract_version": CONTRACT_VERSION,
        "resource_contract_version": PERSONALIZED_RAG_CONTRACT_VERSION,
        "quality_gate_version": PERSONALIZED_RAG_QUALITY_GATE_VERSION,
        "stage_code": stage_code,
        "source": "seed",
        "content_source": "seed",
        "execution_mode": "seed_fixture",
        "provider": None,
        "model": None,
        "attempt_count": 0,
        "retry_count": 0,
        "repair_count": 0,
        "fallback_used": False,
        "fallback_reason": None,
        "partial_output": False,
        "partial_recovered": False,
        "output_complete": True,
        "contributes_to_result": True,
        "synthetic_trace": True,
        "seed_family": SEED_FAMILY,
        "seed_key": seed_key,
        "seed_version": seed_version,
    }


def seed_rag_demo_profiles(
    db: Session,
    *,
    enabled: bool,
    usernames: Mapping[str, str],
    password: str,
    seed_version: str = SEED_VERSION,
    knowledge_root: str | Path | None = None,
) -> list[dict[str, Any]]:
    validate_seed_runtime_config(
        enabled=enabled,
        usernames=usernames,
        password=password,
    )
    normalized_version = str(seed_version or "").strip()
    if not normalized_version:
        raise RagDemoSeedConfigurationError("seed_version is required")

    try:
        _validate_seed_ownership(
            db,
            usernames=usernames,
            requested_version=normalized_version,
        )
        if normalized_version != SEED_VERSION:
            raise RagDemoSeedConfigurationError(
                f"only Seed version {SEED_VERSION} can be written"
            )
        bundles = [
            _persist_seed_bundle(
                db,
                definition=definition,
                username=str(usernames[definition["seed_key"]]).strip(),
                password=password,
                seed_version=normalized_version,
                knowledge_root=knowledge_root,
            )
            for definition in RAG_DEMO_PROFILES
        ]
        db.commit()
        return bundles
    except Exception:
        db.rollback()
        raise


def _validate_seed_ownership(
    db: Session,
    *,
    usernames: Mapping[str, str],
    requested_version: str,
) -> None:
    for definition in RAG_DEMO_PROFILES:
        seed_key = definition["seed_key"]
        username = str(usernames.get(seed_key) or "").strip()
        user = db.scalar(select(UserAccount).where(UserAccount.username == username))
        if user is None:
            continue
        profile = db.scalar(
            select(LearnerProfile).where(LearnerProfile.user_id == user.id)
        )
        metadata = profile_seed_metadata(profile)
        if (
            metadata.get("seed_family") != SEED_FAMILY
            or metadata.get("seed_key") != seed_key
        ):
            raise RagDemoSeedConflictError(
                f"runtime username collision for Seed key {seed_key}"
            )
        current_version = metadata.get("seed_version")
        if current_version and current_version != requested_version:
            current_rank = _seed_version_rank(current_version)
            requested_rank = _seed_version_rank(requested_version)
            if (
                current_rank is None
                or requested_rank is None
                or requested_rank <= current_rank
            ):
                raise RagDemoSeedConflictError(
                    f"Seed version must increase from {current_version}"
                )


def _seed_version_rank(value: str) -> int | None:
    match = re.search(r"(?:^|[-_])v(?P<version>\d+)$", value.strip(), re.IGNORECASE)
    return int(match.group("version")) if match else None


def _persist_seed_bundle(
    db: Session,
    *,
    definition: Mapping[str, Any],
    username: str,
    password: str,
    seed_version: str,
    knowledge_root: str | Path | None = None,
) -> dict[str, Any]:
    seed_key = str(definition["seed_key"])
    package = build_curated_rag_package(seed_key, resource_source="seed")
    quality = evaluate_personalized_rag_quality(package)
    if not quality.can_start:
        raise RagDemoSeedError(
            "curated RAG Seed package failed the shared quality gate"
        )

    user = db.scalar(select(UserAccount).where(UserAccount.username == username))
    if user is None:
        user = UserAccount(
            username=username,
            password_hash=hash_password(password),
            nickname=str(definition["profile_name"]),
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
    else:
        user.password_hash = hash_password(password)
        user.nickname = str(definition["profile_name"])
        user.role = "user"
        user.status = "active"

    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == user.id)
    )
    if profile is None:
        profile = LearnerProfile(user_id=user.id)
        db.add(profile)
    _apply_profile_definition(
        profile,
        definition=definition,
        seed_version=seed_version,
    )
    db.flush()

    goal, task, course = _owned_generation_bundle(
        db,
        user=user,
        seed_key=seed_key,
    )
    if task is None:
        goal = LearningGoal(
            user_id=user.id,
            raw_input=str(definition["learning_goal"]),
            domain=str(definition["domain"]),
            topic="RAG",
            target_depth=str(definition["recommended_difficulty"]),
            intent_type="demo_seed",
            confirmed=True,
        )
        db.add(goal)
        db.flush()
        task = GenerationTask(
            user_id=user.id,
            learning_goal_id=goal.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
        )
        db.add(task)
        db.flush()
        course = Course(
            user_id=user.id,
            generation_task_id=task.id,
            title="",
            domain=str(definition["domain"]),
        )
        db.add(course)
        db.flush()
        task.result_course_id = course.id
    elif goal is None or course is None:
        raise RagDemoSeedConflictError(
            f"incomplete Seed-owned bundle for key {seed_key}"
        )

    _apply_goal_definition(goal, definition=definition)
    _apply_course_definition(course, definition=definition)
    course.generation_task_id = task.id
    task.learning_goal_id = goal.id
    task.result_course_id = course.id
    task.status = "completed"
    task.current_stage = "completed"
    task.progress = Decimal("100.00")
    task.error_message = None

    agent_meta = seed_agent_meta(
        stage_code="content_generation",
        seed_key=seed_key,
        seed_version=seed_version,
    )
    source_summary = build_generation_source_summary(
        stage_records=[agent_meta],
        profile_source="seed",
        profile_seed_family=SEED_FAMILY,
        profile_seed_key=seed_key,
        profile_seed_version=seed_version,
        current_stage="completed",
        execution_mode="seed_fixture",
        output_complete=True,
        metrics_status="not_measured",
        resource_contract_version=PERSONALIZED_RAG_CONTRACT_VERSION,
        quality_gate_version=PERSONALIZED_RAG_QUALITY_GATE_VERSION,
    )
    source_summary = validate_generation_source_summary_for_write(source_summary)
    task.generation_options = {
        "generation_mode": "demo_seed",
        "course_variant": "formal",
        "_task_meta": source_summary,
    }

    _replace_seed_children(
        db,
        user=user,
        task=task,
        course=course,
        definition=definition,
        agent_meta=agent_meta,
        package=package,
        quality=quality,
    )
    db.flush()
    return {
        "seed_key": seed_key,
        "user_id": user.id,
        "profile_id": profile.id,
        "task_id": task.id,
        "public_demo_course_id": course.id,
        "seed_version": seed_version,
    }


def _apply_profile_definition(
    profile: LearnerProfile,
    *,
    definition: Mapping[str, Any],
    seed_version: str,
) -> None:
    preference = RagSeedLearningPreferenceStorage.model_validate(
        {
            **dict(definition["learning_preference"]),
            "_profile_meta": {
                "seed_family": SEED_FAMILY,
                "seed_key": definition["seed_key"],
                "seed_version": seed_version,
            },
        }
    )
    ability_scores = RagSeedAbilityScoresStorage.model_validate({})
    profile.education_level = "demo"
    profile.major = str(definition["background"])
    profile.grade = "demo"
    profile.skill_tags = ["RAG", "knowledge-base Q&A"]
    profile.project_experience = str(definition["background"])
    profile.learning_goal = str(definition["learning_goal"])
    profile.target_level = str(definition["practice_task"]["deliverable"])
    profile.learning_preference = preference.model_dump(
        mode="json",
        by_alias=True,
    )
    profile.weekly_time = "demo"
    profile.current_level = str(definition["recommended_difficulty"])
    profile.ability_scores = ability_scores.model_dump(mode="json")
    profile.weak_points = list(definition["weak_points"])
    profile.strong_points = [str(definition["learning_path_advice"])]
    profile.recommended_difficulty = str(definition["recommended_difficulty"])
    profile.profile_source = "seed"


def _apply_goal_definition(goal: LearningGoal, *, definition: Mapping[str, Any]) -> None:
    clarification = RagSeedGoalStorage.model_validate(
        {
            "clarification_questions": [],
            "clarification_answers": {},
        }
    )
    goal.raw_input = str(definition["learning_goal"])
    goal.domain = str(definition["domain"])
    goal.topic = "RAG"
    goal.target_depth = str(definition["recommended_difficulty"])
    goal.intent_type = "demo_seed"
    goal.clarification_needed = False
    goal.clarification_questions = list(clarification.clarification_questions)
    goal.clarification_answers = dict(clarification.clarification_answers)
    goal.confirmed = True


def _apply_course_definition(course: Course, *, definition: Mapping[str, Any]) -> None:
    course.title = f"{definition['profile_name']}：RAG 知识库问答"
    course.domain = str(definition["domain"])
    course.topic = "RAG knowledge-base Q&A"
    course.difficulty = str(definition["recommended_difficulty"])
    course.summary = "；".join(str(item) for item in definition["personalized_outline"])
    course.target_level = str(definition["practice_task"]["deliverable"])
    course.status = "published"
    course.review_status = "not_measured"


def _owned_generation_bundle(
    db: Session,
    *,
    user: UserAccount,
    seed_key: str,
) -> tuple[LearningGoal | None, GenerationTask | None, Course | None]:
    owned_tasks = []
    for task in db.scalars(
        select(GenerationTask).where(GenerationTask.user_id == user.id)
    ):
        meta = (task.generation_options or {}).get("_task_meta")
        if not isinstance(meta, dict):
            continue
        if meta.get("seed_family") == SEED_FAMILY and meta.get("seed_key") == seed_key:
            owned_tasks.append(task)
    if len(owned_tasks) > 1:
        raise RagDemoSeedConflictError(f"duplicate Seed-owned tasks for key {seed_key}")
    if not owned_tasks:
        return None, None, None
    task = owned_tasks[0]
    goal = db.get(LearningGoal, task.learning_goal_id) if task.learning_goal_id else None
    course = db.get(Course, task.result_course_id) if task.result_course_id else None
    if course is not None and course.user_id != user.id:
        raise RagDemoSeedConflictError(f"Seed course ownership mismatch for key {seed_key}")
    return goal, task, course


def _replace_seed_children(
    db: Session,
    *,
    user: UserAccount,
    task: GenerationTask,
    course: Course,
    definition: Mapping[str, Any],
    agent_meta: Mapping[str, Any],
    package: RagResourcePackage,
    quality: RagQualityGateResult,
) -> None:
    db.execute(delete(UserCourse).where(UserCourse.course_id == course.id))
    db.execute(delete(AgentLog).where(AgentLog.task_id == task.id))
    db.execute(delete(ReviewReport).where(ReviewReport.task_id == task.id))
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=package,
    )
    course.status = "published" if quality.can_start else "draft"
    course.review_status = quality.status
    db.add(
        UserCourse(
            user_id=user.id,
            course_id=course.id,
            status="saved",
            progress=Decimal("0.00"),
            current_slide_no=1,
        )
    )
    input_summary = RagAuditInputSummary.model_validate(
        {
            "learner_segment": definition["seed_key"],
            "task_id": task.id,
            "input_character_count": len(str(definition["learning_goal"])),
            "requested_resource_count": len(package.handout.chapters),
        }
    )
    audit = RagAgentAuditRecord.model_validate(
        {
            "input_summary": input_summary.model_dump(mode="json"),
            "resource_source": "seed",
            "schema_validation": RagSchemaValidationSummary(
                status="passed",
                errors=[],
            ).model_dump(mode="json"),
            "audit_events": [
                "adapted",
                "validated",
                "quality_checked",
                "persisted",
            ],
        }
    )
    db.add(
        AgentLog(
            task_id=task.id,
            agent_key="content_generation",
            agent_name="Seed fixture",
            status="seed_fixture",
            input_data=input_summary.model_dump(mode="json"),
            output_data={
                **audit.model_dump(mode="json"),
                "_agent_meta": dict(agent_meta),
            },
            summary="Synthetic RAG profile fixture; no Agent or Provider was executed.",
        )
    )
    if _review_metrics_are_nullable(db):
        db.add(
            ReviewReport(
                course_id=course.id,
                task_id=task.id,
                review_status=quality.status,
                risk_level="not_measured",
                hallucination_risk=None,
                knowledge_coverage=None,
                difficulty_match=None,
                summary=quality.message,
            )
        )


def resolve_seed_references(
    definition: Mapping[str, Any],
    *,
    knowledge_root: str | Path | None = None,
    expected_references: list[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    knowledge_base = MarkdownKnowledgeBase(root_path=knowledge_root)
    expected = {
        _reference_identity(item): item
        for item in (expected_references or [])
        if _reference_identity(item) is not None
    }
    resolved: list[dict[str, Any]] = []
    for raw_selector in definition.get("reference_selectors") or []:
        if not isinstance(raw_selector, Mapping):
            raise RagDemoSeedReferenceError("Seed reference selector is invalid")
        selector = {
            "source_path": raw_selector.get("source_path"),
            "heading_path": raw_selector.get("heading_path"),
            "occurrence_index": raw_selector.get("occurrence_index", 1),
        }
        chunk = knowledge_base.resolve_selector(selector)
        if chunk is None:
            raise RagDemoSeedReferenceError(
                f"Seed reference no longer resolves for {definition.get('seed_key')}"
            )
        reference = {
            "chunk_id": chunk.chunk_id,
            "title": chunk.heading or chunk.document_title,
            "document_title": chunk.document_title,
            "source_path": chunk.source_path,
            "heading_path": list(chunk.heading_path),
            "occurrence_index": chunk.occurrence_index,
            "parser_version": chunk.parser_version,
            "content_sha256": chunk.content_sha256,
            "excerpt": chunk.excerpt,
            "knowledge_tags": list(chunk.knowledge_tags),
        }
        identity = _reference_identity(reference)
        previous = expected.get(identity)
        if expected and previous is None:
            raise RagDemoSeedReferenceError("Seed reference selector set changed")
        if previous is not None and (
            previous.get("content_sha256") != reference["content_sha256"]
            or previous.get("parser_version") != reference["parser_version"]
        ):
            raise RagDemoSeedReferenceError("Seed reference content changed")
        resolved.append(reference)
    if expected and len(resolved) != len(expected):
        raise RagDemoSeedReferenceError("Seed reference selector set changed")
    if not resolved:
        raise RagDemoSeedReferenceError("Seed profile has no resolved references")
    return resolved


def _stored_seed_references(db: Session, *, task_id: int) -> list[dict[str, Any]]:
    log = db.scalar(
        select(AgentLog)
        .where(AgentLog.task_id == task_id)
        .order_by(AgentLog.id.desc())
    )
    if log is None or not isinstance(log.output_data, dict):
        return []
    raw = log.output_data.get("references")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


def _reference_identity(value: Mapping[str, Any]) -> tuple[str, tuple[str, ...], int] | None:
    source_path = str(value.get("source_path") or "").replace("\\", "/").strip()
    raw_heading_path = value.get("heading_path")
    if not isinstance(raw_heading_path, list | tuple):
        return None
    heading_path = tuple(str(item).strip() for item in raw_heading_path if str(item).strip())
    try:
        occurrence_index = int(value.get("occurrence_index", 1))
    except (TypeError, ValueError):
        return None
    if not source_path or not heading_path or occurrence_index < 1:
        return None
    return source_path, heading_path, occurrence_index


def _review_metrics_are_nullable(db: Session) -> bool:
    columns = {
        str(item["name"]): bool(item.get("nullable"))
        for item in inspect(db.connection()).get_columns(ReviewReport.__tablename__)
    }
    return all(
        columns.get(name, False)
        for name in ("hallucination_risk", "knowledge_coverage", "difficulty_match")
    )


def safe_rag_demo_dto(value: Mapping[str, Any]) -> dict[str, Any]:
    raw_profile = value.get("profile")
    profile = raw_profile if isinstance(raw_profile, Mapping) else value
    allowed = (
        "seed_key",
        "profile_name",
        "domain",
        "learning_goal",
        "background",
        "weak_points",
        "learning_preference",
        "recommended_difficulty",
        "personalized_outline",
        "resource_difficulty",
        "practice_task",
        "assessment_method",
        "learning_path_advice",
    )
    dto = {key: profile[key] for key in allowed if key in profile}
    for key in (
        "available",
        "profile_source",
        "content_source",
        "seed_version",
        "public_demo_course_id",
    ):
        if key in value:
            dto[key] = value[key]
    return dto


def rag_demo_catalog(db: Session, *, enabled: bool) -> dict[str, Any]:
    if not enabled:
        return {
            "enabled": False,
            "seed_family": SEED_FAMILY,
            "seed_version": SEED_VERSION,
            "profiles": [],
        }

    profiles = []
    for definition in RAG_DEMO_PROFILES:
        course_id = _public_course_id(db, seed_key=str(definition["seed_key"]))
        profiles.append(
            safe_rag_demo_dto(
                {
                    "profile": definition,
                    "available": course_id is not None,
                    "profile_source": "seed",
                    "content_source": "seed",
                    "seed_version": SEED_VERSION,
                    "public_demo_course_id": course_id,
                }
            )
        )
    return {
        "enabled": True,
        "seed_family": SEED_FAMILY,
        "seed_version": SEED_VERSION,
        "profiles": profiles,
    }


def _public_course_id(db: Session, *, seed_key: str) -> int | None:
    for task in db.scalars(select(GenerationTask).where(GenerationTask.status == "completed")):
        meta = (task.generation_options or {}).get("_task_meta")
        if not isinstance(meta, dict):
            continue
        if (
            meta.get("seed_family") == SEED_FAMILY
            and meta.get("seed_key") == seed_key
            and meta.get("execution_mode") == "seed_fixture"
        ):
            return task.result_course_id
    return None
