from importlib import import_module
from collections.abc import Generator
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import (
    AgentLog,
    GenerationTask,
    LearningGoal,
    ReviewReport,
)
from app.models.profile import LearnerProfile
from app.models.user import UserAccount


def _profiles_module():
    return import_module("app.data.rag_demo_profiles")


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(bind=engine, class_=Session, future=True)


def _runtime_usernames() -> dict[str, str]:
    return {
        "beginner": "runtime-rag-beginner",
        "backend_developer": "runtime-rag-developer",
        "knowledge_operator": "runtime-rag-operator",
    }


def test_rag_demo_profiles_have_stable_identity_and_complete_dimensions():
    profiles = _profiles_module()

    assert profiles.SEED_FAMILY == "eduagent-rag-profiles"
    assert profiles.SEED_VERSION == "phase4-rag-v3"
    assert tuple(item["seed_key"] for item in profiles.RAG_DEMO_PROFILES) == (
        "beginner",
        "backend_developer",
        "knowledge_operator",
    )
    required = {
        "seed_key",
        "profile_name",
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
        "reference_selectors",
    }
    assert all(required <= item.keys() for item in profiles.RAG_DEMO_PROFILES)


def test_three_profiles_are_materially_different_but_share_the_rag_domain():
    profiles = _profiles_module()
    items = profiles.RAG_DEMO_PROFILES

    assert {item["domain"] for item in items} == {"RAG knowledge-base Q&A"}
    for field in (
        "learning_goal",
        "background",
        "learning_preference",
        "recommended_difficulty",
        "resource_difficulty",
        "assessment_method",
        "learning_path_advice",
    ):
        assert len({repr(item[field]) for item in items}) == 3
    assert len({tuple(item["personalized_outline"]) for item in items}) == 3
    assert len({repr(item["practice_task"]) for item in items}) == 3


def test_profile_metadata_is_private_and_not_used_as_a_learning_preference():
    service = import_module("app.services.rag_demo_seed_service")
    stored = {
        "contract_version": "phase4.rag.v1",
        "style": "visual_step_by_step",
        "_profile_meta": {
            "seed_family": "eduagent-rag-profiles",
            "seed_key": "beginner",
            "seed_version": "phase4-rag-v3",
        },
    }

    assert service.public_learning_preference(stored) == {
        "style": "visual_step_by_step"
    }
    assert service.recommendation_learning_preference(stored) == {
        "style": "visual_step_by_step"
    }


def test_safe_demo_dto_excludes_accounts_credentials_and_private_metadata():
    service = import_module("app.services.rag_demo_seed_service")
    unsafe = {
        "user_id": 9,
        "username": "private-demo-user",
        "email": "private@example.com",
        "password": "runtime-password",
        "profile": {
            "seed_key": "beginner",
            "profile_name": "零基础学生",
            "learning_goal": "理解 RAG 并运行最小 Demo",
            "_profile_meta": {"owner_id": 9},
        },
        "course_ids": [101, 202],
        "public_demo_course_id": 101,
    }

    dto = service.safe_rag_demo_dto(unsafe)
    rendered = repr(dto)

    assert dto["seed_key"] == "beginner"
    assert dto["profile_name"] == "零基础学生"
    assert dto["public_demo_course_id"] == 101
    for forbidden in (
        "user_id",
        "username",
        "email",
        "password",
        "runtime-password",
        "private@example.com",
        "_profile_meta",
        "course_ids",
        "202",
    ):
        assert forbidden not in rendered


def test_seed_configuration_defaults_off_and_requires_runtime_credentials():
    service = import_module("app.services.rag_demo_seed_service")

    assert service.rag_demo_seed_enabled({}) is False
    with pytest.raises(service.RagDemoSeedConfigurationError, match="credential"):
        service.validate_seed_runtime_config(
            enabled=True,
            usernames={},
            password="",
        )


def test_seed_trace_is_synthetic_and_cannot_aggregate_as_real_llm():
    service = import_module("app.services.rag_demo_seed_service")

    trace = service.seed_agent_meta(
        stage_code="content_generation",
        seed_key="beginner",
    )

    assert trace["contract_version"] == "1.0"
    assert trace["synthetic_trace"] is True
    assert trace["execution_mode"] == "seed_fixture"
    assert trace["content_source"] == "seed"
    assert trace["attempt_count"] == 0
    assert trace["retry_count"] == 0
    assert trace["repair_count"] == 0
    assert trace["output_complete"] is True
    assert trace["seed_version"] == "phase4-rag-v3"
    assert trace["resource_contract_version"] == "phase4.rag.v1"
    assert trace["quality_gate_version"] == "phase4.rag.quality.v1"


def test_seed_v3_persists_exact_catalog_packages_and_audit_only_logs():
    service = import_module("app.services.rag_demo_seed_service")
    resource_service = import_module(
        "app.services.personalized_rag_resource_service"
    )
    storage_service = import_module(
        "app.services.personalized_rag_storage_service"
    )
    schemas = import_module("app.schemas.personalized_rag")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            bundles = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )

            persisted_packages = {}
            for bundle in bundles:
                segment = bundle["seed_key"]
                course = db.get(Course, bundle["public_demo_course_id"])
                package = storage_service.load_personalized_rag_package(
                    db,
                    course=course,
                )
                expected = resource_service.build_curated_rag_package(
                    segment,
                    resource_source="seed",
                )
                assert package is not None
                assert package.model_dump(mode="json") == expected.model_dump(
                    mode="json"
                )
                assert package.sources.model_dump(mode="json") == {
                    "contract_version": "phase4.rag.v1",
                    "handout": "seed",
                    "practice": "seed",
                    "assessment": "seed",
                    "learning_path": "seed",
                }
                assert all(
                    resource.resource_source == "seed"
                    for resource in (
                        package.handout,
                        *package.practice_guides,
                        package.assessment,
                        package.learning_path,
                    )
                )
                slides = db.scalars(
                    select(CourseSlide)
                    .where(CourseSlide.course_id == course.id)
                    .order_by(CourseSlide.slide_no)
                ).all()
                assert slides
                assert all(
                    slide.layout_type == "p4rag_handout_v1__seed"
                    and slide.used_chunk_ids is None
                    for slide in slides
                )

                task = db.get(GenerationTask, bundle["task_id"])
                source = task.generation_options["_task_meta"]
                import_module(
                    "app.schemas.generation_source"
                ).GenerationSourceSummary.model_validate(source)
                assert source["content_source"] == "seed"
                assert source["execution_mode"] == "seed_fixture"
                assert source["synthetic_trace"] is True
                assert source["attempt_count"] == 0
                assert source["retry_count"] == 0
                assert source["repair_count"] == 0
                assert source["seed_version"] == "phase4-rag-v3"
                assert source["resource_contract_version"] == "phase4.rag.v1"
                assert source["quality_gate_version"] == "phase4.rag.quality.v1"
                assert source["source_notice"] == (
                    "最终课程包含 Seed 演示内容（phase4-rag-v3）"
                )
                assert source["seed_involved"] is True
                stage_source = source["source_breakdown"]["content_generation"]
                assert stage_source["execution_mode"] == "seed_fixture"
                assert stage_source["synthetic_trace"] is True
                assert stage_source["attempt_count"] == 0
                assert stage_source["retry_count"] == 0
                assert stage_source["repair_count"] == 0
                assert stage_source["seed_version"] == "phase4-rag-v3"

                profile = db.get(LearnerProfile, bundle["profile_id"])
                schemas.RagSeedLearningPreferenceStorage.model_validate(
                    profile.learning_preference
                )
                schemas.RagSeedAbilityScoresStorage.model_validate(
                    profile.ability_scores
                )
                goal = db.get(LearningGoal, task.learning_goal_id)
                schemas.RagSeedGoalStorage.model_validate(
                    {
                        "clarification_questions": goal.clarification_questions,
                        "clarification_answers": goal.clarification_answers,
                    }
                )

                logs = db.scalars(
                    select(AgentLog).where(AgentLog.task_id == task.id)
                ).all()
                assert logs
                for log in logs:
                    assert set(log.output_data) == {
                        "contract_version",
                        "input_summary",
                        "resource_source",
                        "schema_validation",
                        "audit_events",
                        "_agent_meta",
                    }
                    audit = {
                        key: value
                        for key, value in log.output_data.items()
                        if key != "_agent_meta"
                    }
                    schemas.RagAgentAuditRecord.model_validate(audit)
                    schemas.RagAuditInputSummary.model_validate(log.input_data)
                    assert log.input_data["requested_resource_count"] == len(
                        package.handout.chapters
                    )
                    assert audit["resource_source"] == "seed"
                    assert audit["schema_validation"] == {
                        "contract_version": "phase4.rag.v1",
                        "status": "passed",
                        "errors": [],
                    }
                    assert audit["audit_events"] == [
                        "adapted",
                        "validated",
                        "quality_checked",
                        "persisted",
                    ]
                    assert log.output_data["_agent_meta"]["execution_mode"] == (
                        "seed_fixture"
                    )
                    assert log.output_data["_agent_meta"]["synthetic_trace"] is True
                    assert log.output_data["_agent_meta"]["attempt_count"] == 0
                    assert log.output_data["_agent_meta"]["retry_count"] == 0
                    assert log.output_data["_agent_meta"]["repair_count"] == 0
                    assert log.output_data["_agent_meta"]["seed_version"] == (
                        "phase4-rag-v3"
                    )
                    assert log.output_data["_agent_meta"][
                        "resource_contract_version"
                    ] == "phase4.rag.v1"
                    assert log.output_data["_agent_meta"][
                        "quality_gate_version"
                    ] == "phase4.rag.quality.v1"
                    rendered = repr(log.output_data)
                    for forbidden in (
                        "practice_guides",
                        "assessment_title",
                        "expected_deliverables",
                        "chapter_objectives",
                        "references",
                        "chunk_id",
                        "citation",
                    ):
                        assert forbidden not in rendered
                persisted_packages[segment] = package.model_dump(mode="json")

            assert len(
                {
                    repr(payload["handout"])
                    for payload in persisted_packages.values()
                }
            ) == 3
            assert len(
                {
                    repr(payload["practice_guides"])
                    for payload in persisted_packages.values()
                }
            ) == 3
            assert len(
                {
                    repr(payload["assessment"])
                    for payload in persisted_packages.values()
                }
            ) == 3
            assert len(
                {
                    repr(payload["learning_path"])
                    for payload in persisted_packages.values()
                }
            ) == 3
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_v3_never_resolves_legacy_knowledge_references(monkeypatch, tmp_path):
    service = import_module("app.services.rag_demo_seed_service")
    monkeypatch.setattr(
        service,
        "resolve_seed_references",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("v3 must not resolve legacy references")
        ),
    )
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            first = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
                knowledge_root=tmp_path,
            )
            second = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
                knowledge_root=tmp_path,
            )
            assert [item["user_id"] for item in first] == [
                item["user_id"] for item in second
            ]
            assert db.scalar(select(func.count()).select_from(UserAccount)) == 3
            assert db.scalar(select(func.count()).select_from(Course)) == 3
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_same_version_is_idempotent_without_duplicate_rows():
    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            first = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )
            second = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )
            assert [item["seed_key"] for item in first] == [
                "beginner",
                "backend_developer",
                "knowledge_operator",
            ]
            assert [item["user_id"] for item in first] == [
                item["user_id"] for item in second
            ]
            assert db.scalar(select(func.count()).select_from(UserAccount)) == 3
            assert db.scalar(select(func.count()).select_from(LearnerProfile)) == 3
            assert db.scalar(select(func.count()).select_from(Course)) == 3
            assert db.scalar(select(func.count()).select_from(GenerationTask)) == 3
            assert db.scalar(select(func.count()).select_from(AgentLog)) > 0
            assert db.scalar(select(func.count()).select_from(CourseSlide)) == 24
            assert db.scalar(select(func.count()).select_from(PracticeGuide)) == 3
            resource_service = import_module(
                "app.services.personalized_rag_resource_service"
            )
            expected_item_count = sum(
                len(
                    resource_service.build_curated_rag_package(
                        segment,
                        resource_source="seed",
                    ).assessment.items
                )
                for segment in _runtime_usernames()
            )
            assert (
                db.scalar(select(func.count()).select_from(CourseTestItem))
                == expected_item_count
            )
            assert db.scalar(select(func.count()).select_from(LearningPath)) == 3
            assert db.scalar(select(func.count()).select_from(UserCourse)) == 3
            tasks = db.scalars(select(GenerationTask)).all()
            assert all(
                task.generation_options["_task_meta"]["metrics_status"]
                == "not_measured"
                for task in tasks
            )
            reports = db.scalars(select(ReviewReport)).all()
            assert all(
                report.hallucination_risk is None
                and report.knowledge_coverage is None
                and report.difficulty_match is None
                for report in reports
            )
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_username_collision_aborts_without_overwriting_real_user():
    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            db.add(
                UserAccount(
                    username=_runtime_usernames()["beginner"],
                    password_hash="real-user-hash",
                    role="user",
                    status="active",
                )
            )
            db.commit()

            with pytest.raises(service.RagDemoSeedConflictError):
                service.seed_rag_demo_profiles(
                    db,
                    enabled=True,
                    usernames=_runtime_usernames(),
                    password="runtime-only-password",
                )

            user = db.scalar(select(UserAccount))
            assert user is not None and user.password_hash == "real-user-hash"
            assert db.scalar(select(func.count()).select_from(UserAccount)) == 1
            assert db.scalar(select(func.count()).select_from(LearnerProfile)) == 0
            assert db.scalar(select(func.count()).select_from(Course)) == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_failure_rolls_back_all_three_profiles(monkeypatch):
    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    original = service._persist_seed_bundle

    def fail_on_developer(*args, **kwargs):
        if kwargs["definition"]["seed_key"] == "backend_developer":
            raise RuntimeError("injected seed failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "_persist_seed_bundle", fail_on_developer)
    try:
        with SessionLocal() as db:
            with pytest.raises(RuntimeError, match="injected seed failure"):
                service.seed_rag_demo_profiles(
                    db,
                    enabled=True,
                    usernames=_runtime_usernames(),
                    password="runtime-only-password",
                )

        with SessionLocal() as db:
            for model in (
                UserAccount,
                LearnerProfile,
                LearningGoal,
                GenerationTask,
                Course,
                CourseSlide,
                PracticeGuide,
                CourseTestItem,
                LearningPath,
                UserCourse,
                AgentLog,
                ReviewReport,
            ):
                assert db.scalar(select(func.count()).select_from(model)) == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_version_upgrade_preserves_identity_and_updates_owned_metadata():
    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            first = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )
            first_course_ids = [item["public_demo_course_id"] for item in first]
            first_task_ids = [item["task_id"] for item in first]
            for profile in db.scalars(select(LearnerProfile)):
                preference = dict(profile.learning_preference)
                marker = dict(preference["_profile_meta"])
                marker["seed_version"] = "phase2-rag-v2"
                preference["_profile_meta"] = marker
                profile.learning_preference = preference
            for task in db.scalars(select(GenerationTask)):
                options = dict(task.generation_options)
                task_meta = dict(options["_task_meta"])
                task_meta["seed_version"] = "phase2-rag-v2"
                task_meta["profile_seed_version"] = "phase2-rag-v2"
                options["_task_meta"] = task_meta
                task.generation_options = options
            for slide in db.scalars(select(CourseSlide)):
                slide.layout_type = "seed_demo"
                slide.used_chunk_ids = ["knowledge://legacy-v2"]
            for guide in db.scalars(select(PracticeGuide)):
                guide.steps = [
                    {
                        "order": 1,
                        "title": "legacy",
                        "description": "legacy v2 practice row",
                    }
                ]
            for item in db.scalars(select(CourseTestItem)):
                item.knowledge_tags = ["RAG", "legacy-v2"]
            for path in db.scalars(select(LearningPath)):
                path.path_nodes = [
                    {"order": 1, "title": "legacy v2 path", "status": "pending"}
                ]
            db.commit()

            upgraded = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )
            assert [item["user_id"] for item in first] == [
                item["user_id"] for item in upgraded
            ]
            assert first_course_ids == [
                item["public_demo_course_id"] for item in upgraded
            ]
            assert first_task_ids == [item["task_id"] for item in upgraded]
            profiles = db.scalars(select(LearnerProfile).order_by(LearnerProfile.id)).all()
            assert all(
                profile.learning_preference["_profile_meta"]["seed_version"]
                == "phase4-rag-v3"
                for profile in profiles
            )
            tasks = db.scalars(select(GenerationTask)).all()
            assert all(
                task.generation_options["_task_meta"]["seed_version"]
                == "phase4-rag-v3"
                for task in tasks
            )
            assert all(
                slide.layout_type == "p4rag_handout_v1__seed"
                and slide.used_chunk_ids is None
                for slide in db.scalars(select(CourseSlide))
            )
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_version_downgrade_aborts_without_modifying_owned_rows():
    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )
            with pytest.raises(service.RagDemoSeedConflictError, match="version"):
                service.seed_rag_demo_profiles(
                    db,
                    enabled=True,
                    usernames=_runtime_usernames(),
                    password="runtime-only-password",
                    seed_version="phase2-rag-v2",
                )

            versions = {
                profile.learning_preference["_profile_meta"]["seed_version"]
                for profile in db.scalars(select(LearnerProfile))
            }
            assert versions == {"phase4-rag-v3"}
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_profile_source_does_not_make_live_course_content_seed():
    service = import_module("app.services.rag_demo_seed_service")
    generation_service = import_module("app.services.generation_service")
    source_service = import_module("app.services.generation_source_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            seeded = service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )[0]
            seed_task = db.get(GenerationTask, seeded["task_id"])
            created = generation_service.create_generation_task(
                db,
                user_id=seeded["user_id"],
                learning_goal_id=seed_task.learning_goal_id,
                generation_options={},
            )
            live_task = db.get(GenerationTask, created["task_id"])
            summary = source_service.generation_source_for_task(db, live_task)

            assert summary["profile_source"] == "seed"
            assert summary["profile_seed_family"] == "eduagent-rag-profiles"
            assert summary["profile_seed_key"] == "beginner"
            assert summary["profile_seed_version"] == "phase4-rag-v3"
            assert summary["content_source"] == "unknown"
            assert summary["seed_involved"] is False
            assert summary["seed_version"] is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_seed_omits_review_report_when_metric_columns_are_not_nullable(
    monkeypatch,
):
    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    monkeypatch.setattr(service, "_review_metrics_are_nullable", lambda db: False)
    try:
        with SessionLocal() as db:
            service.seed_rag_demo_profiles(
                db,
                enabled=True,
                usernames=_runtime_usernames(),
                password="runtime-only-password",
            )
            assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
            tasks = db.scalars(select(GenerationTask)).all()
            assert all(
                task.generation_options["_task_meta"]["metrics_status"]
                == "not_measured"
                for task in tasks
            )
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_rag_demo_endpoint_returns_minimal_disabled_dto(monkeypatch):
    from app.core.config import get_settings

    engine, SessionLocal = _session_factory()

    def override_get_db() -> Generator[Session, None, None]:
        with SessionLocal() as db:
            yield db

    monkeypatch.setenv("ENABLE_RAG_DEMO_SEED", "false")
    get_settings.cache_clear()
    app.dependency_overrides[get_db] = override_get_db
    try:
        response = TestClient(app).get("/api/v1/profiles/rag-demo")
        assert response.status_code == 200
        assert response.json()["data"] == {
            "enabled": False,
            "seed_family": "eduagent-rag-profiles",
            "seed_version": "phase4-rag-v3",
            "profiles": [],
        }
    finally:
        app.dependency_overrides.pop(get_db, None)
        get_settings.cache_clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_rag_demo_endpoint_returns_only_public_seed_comparison_data(monkeypatch):
    from app.core.config import get_settings

    service = import_module("app.services.rag_demo_seed_service")
    engine, SessionLocal = _session_factory()
    with SessionLocal() as db:
        service.seed_rag_demo_profiles(
            db,
            enabled=True,
            usernames=_runtime_usernames(),
            password="runtime-only-password",
        )

    def override_get_db() -> Generator[Session, None, None]:
        with SessionLocal() as db:
            yield db

    monkeypatch.setenv("ENABLE_RAG_DEMO_SEED", "true")
    get_settings.cache_clear()
    app.dependency_overrides[get_db] = override_get_db
    try:
        response = TestClient(app).get("/api/v1/profiles/rag-demo")
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["enabled"] is True
        assert data["seed_family"] == "eduagent-rag-profiles"
        assert data["seed_version"] == "phase4-rag-v3"
        assert len(data["profiles"]) == 3
        assert all(item["available"] is True for item in data["profiles"])
        assert all(item["profile_source"] == "seed" for item in data["profiles"])
        assert all(item["content_source"] == "seed" for item in data["profiles"])
        rendered = repr(data)
        for forbidden in (
            "user_id",
            "username",
            "email",
            "password",
            "_profile_meta",
            "runtime-rag-beginner",
            "runtime-only-password",
        ):
            assert forbidden not in rendered
    finally:
        app.dependency_overrides.pop(get_db, None)
        get_settings.cache_clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
