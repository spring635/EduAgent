from collections.abc import Generator
from copy import deepcopy
from decimal import Decimal

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import (
    Course,
    CourseTestItem,
    LearningPath,
    LearningRecord,
    PracticeGuide,
    PracticeSubmission,
    TestSubmission as CourseTestSubmission,
    UserCourse,
    UserFeedback,
)
from app.models.generation import GenerationTask, ReviewReport
from app.models.profile import LearnerProfile, ProfileUpdateLog
from app.models.user import UserAccount
from app.schemas.personalized_rag import (
    RagAssessmentItemStorage,
    RagResourcePackage,
    RagTestSubmissionAnswersStorage,
    RagWeakPointsStorage,
    RagWrongItemsStorage,
)
from app.services.generation_source_service import (
    REQUIRED_LLM_STAGES,
    build_generation_source_summary,
)
from app.services.personalized_rag_resource_service import build_rule_rag_package
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
    persist_personalized_rag_package,
)


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
    future=True,
)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-learning-tests-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db

    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def test_add_and_list_my_courses_is_idempotent_and_paginated(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "course-owner")
        learner = _create_user(db, "my-course-user")
        course = _create_course(db, owner, title="RAG Course")
        other_course = _create_course(db, owner, title="Vue Course")
        db.commit()
        token = _token_for(learner)
        course_id = course.id
        other_course_id = other_course.id

    headers = {"Authorization": f"Bearer {token}"}
    first_response = client.post(
        "/api/v1/my/courses",
        json={"course_id": course_id},
        headers=headers,
    )
    second_response = client.post(
        "/api/v1/my/courses",
        json={"course_id": course_id},
        headers=headers,
    )
    client.post(
        "/api/v1/my/courses",
        json={"course_id": other_course_id},
        headers=headers,
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    list_response = client.get(
        "/api/v1/my/courses",
        params={"page": 1, "page_size": 1},
        headers=headers,
    )
    data = list_response.json()["data"]

    assert list_response.status_code == 200
    assert data["page"] == 1
    assert data["page_size"] == 1
    assert data["total"] == 2
    assert len(data["items"]) == 1
    assert {
        "course_id",
        "title",
        "domain",
        "topic",
        "difficulty",
        "summary",
        "status",
        "progress",
        "current_slide_no",
        "updated_at",
    } <= data["items"][0].keys()

    with TestingSessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(UserCourse))
        record_total = db.scalar(select(func.count()).select_from(LearningRecord))

    assert total == 2
    assert record_total == 2


def test_add_my_course_rejects_phase4_quality_failure_before_learning_record(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "add-rejected-phase4-learner")
        course = _create_course(db, learner, status="draft")
        _persist_rejected_phase4_package(db, learner, course)
        course.review_status = "rejected"
        db.commit()
        course_id = course.id
        learner_id = learner.id
        token = _token_for(learner)

    response = client.post(
        "/api/v1/my/courses",
        json={"course_id": course_id},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "course_quality_rejected"
    with TestingSessionLocal() as db:
        learning_record_count = db.scalar(
            select(func.count())
            .select_from(LearningRecord)
            .where(
                LearningRecord.user_id == learner_id,
                LearningRecord.course_id == course_id,
            )
        )
        user_course_count = db.scalar(
            select(func.count())
            .select_from(UserCourse)
            .where(
                UserCourse.user_id == learner_id,
                UserCourse.course_id == course_id,
            )
        )

    assert learning_record_count == 0
    assert user_course_count == 0


def test_my_courses_preserves_generation_source_summary(client: TestClient):
    source_summary = _generation_source_summary()
    with TestingSessionLocal() as db:
        learner = _create_user(db, "my-course-source-user")
        course = _create_course(db, learner, title="Source-aware RAG Course")
        task = GenerationTask(
            user_id=learner.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={"_task_meta": source_summary},
            result_course_id=course.id,
        )
        db.add(task)
        db.flush()
        course.generation_task_id = task.id
        _add_user_course(db, learner, course)
        db.commit()
        token = _token_for(learner)

    response = client.get(
        "/api/v1/my/courses",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["items"][0]["generation_source"] == source_summary


def test_update_progress_only_updates_current_users_course(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "progress-owner")
        learner = _create_user(db, "progress-learner")
        stranger = _create_user(db, "progress-stranger")
        course = _create_course(db, owner)
        _add_user_course(db, learner, course)
        db.commit()
        course_id = course.id
        learner_token = _token_for(learner)
        stranger_token = _token_for(stranger)

    denied_response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 66, "current_slide_no": 3, "status": "learning"},
        headers={"Authorization": f"Bearer {stranger_token}"},
    )
    assert denied_response.status_code == 404
    assert denied_response.json()["message"] == "user course not found"

    response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 66, "current_slide_no": 3, "status": "learning"},
        headers={"Authorization": f"Bearer {learner_token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == {}

    with TestingSessionLocal() as db:
        user_course = db.scalar(select(UserCourse).where(UserCourse.course_id == course_id))
        record = db.scalar(select(LearningRecord).where(LearningRecord.course_id == course_id))

    assert user_course is not None
    assert float(user_course.progress) == 66
    assert user_course.current_slide_no == 3
    assert user_course.status == "learning"
    assert record is not None
    assert float(record.progress) == 66
    assert record.current_slide_no == 3
    assert record.completion_status == "learning"


def test_complete_course_marks_progress_and_learning_record(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "complete-owner")
        learner = _create_user(db, "complete-learner")
        course = _create_course(db, owner)
        _add_user_course(db, learner, course, progress=Decimal("70.00"))
        db.commit()
        course_id = course.id
        token = _token_for(learner)

    response = client.post(
        f"/api/v1/my/courses/{course_id}/complete",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200

    with TestingSessionLocal() as db:
        user_course = db.scalar(select(UserCourse).where(UserCourse.course_id == course_id))
        record = db.scalar(select(LearningRecord).where(LearningRecord.course_id == course_id))

    assert user_course is not None
    assert user_course.status == "completed"
    assert float(user_course.progress) == 100
    assert record is not None
    assert record.completion_status == "completed"
    assert record.completed_at is not None


def test_preview_course_cannot_update_progress_or_complete_learning(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "preview-learning-owner")
        learner = _create_user(db, "preview-learning-learner")
        course = _create_course(db, owner, title="Preview Course", status="draft")
        _mark_course_as_preview(db, course)
        _add_user_course(db, learner, course)
        db.commit()
        course_id = course.id
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    progress_response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 100, "current_slide_no": 3, "status": "completed"},
        headers=headers,
    )
    complete_response = client.post(
        f"/api/v1/my/courses/{course_id}/complete",
        headers=headers,
    )

    assert progress_response.status_code == 400
    assert progress_response.json()["message"] == "预览版课程不能记录正式学习进度"
    assert complete_response.status_code == 400
    assert complete_response.json()["message"] == "预览版课程不能标记为正式学习完成"

    with TestingSessionLocal() as db:
        user_course = db.scalar(select(UserCourse).where(UserCourse.course_id == course_id))
        record_count = db.scalar(
            select(func.count())
            .select_from(LearningRecord)
            .where(LearningRecord.course_id == course_id)
        )

    assert user_course is not None
    assert float(user_course.progress) == 0
    assert user_course.status == "saved"
    assert record_count == 0


def test_rejected_formal_course_cannot_update_progress_or_complete_learning(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "rejected-learning-owner")
        learner = _create_user(db, "rejected-learning-learner")
        course = _create_course(db, owner, title="Rejected Formal Course")
        course.review_status = "rejected"
        _add_user_course(db, learner, course)
        db.commit()
        course_id = course.id
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    progress_response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 20, "current_slide_no": 2, "status": "learning"},
        headers=headers,
    )
    complete_response = client.post(
        f"/api/v1/my/courses/{course_id}/complete",
        headers=headers,
    )

    assert progress_response.status_code == 400
    assert progress_response.json()["message"] == "课程质量审核未通过，不建议直接学习"
    assert complete_response.status_code == 400
    assert complete_response.json()["message"] == "课程质量审核未通过，不建议直接标记完成"

    with TestingSessionLocal() as db:
        user_course = db.scalar(select(UserCourse).where(UserCourse.course_id == course_id))
        record_count = db.scalar(
            select(func.count())
            .select_from(LearningRecord)
            .where(LearningRecord.course_id == course_id)
        )

    assert user_course is not None
    assert float(user_course.progress) == 0

    assert user_course.status == "saved"
    assert record_count == 0


def test_owner_can_track_learning_on_rejected_early_publish_course(client: TestClient):
    """属主窄放宽：Early Publish 后质量审计写回 rejected（无 Phase4 包）的课，
    属主自己仍能记录进度与标记完成——锁死属主会造成"自己生成的课自己翻不了页"。"""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "rejected-learning-owner-self")
        course = _create_course(db, owner, title="Rejected Early Publish Course")
        course.review_status = "rejected"
        _add_user_course(db, owner, course)
        db.commit()
        course_id = course.id
        token = _token_for(owner)

    headers = {"Authorization": f"Bearer {token}"}
    progress_response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 20, "current_slide_no": 2, "status": "learning"},
        headers=headers,
    )
    complete_response = client.post(
        f"/api/v1/my/courses/{course_id}/complete",
        headers=headers,
    )

    assert progress_response.status_code == 200
    assert complete_response.status_code == 200

    with TestingSessionLocal() as db:
        user_course = db.scalar(select(UserCourse).where(UserCourse.course_id == course_id))

    assert user_course is not None
    # complete_course 会把进度推至 100
    assert float(user_course.progress) == 100
    assert user_course.status == "completed"


def test_phase4_rejected_course_blocks_all_learning_writes_but_allows_feedback(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "phase4-rejected-learner")
        course = _create_course(db, learner, status="draft")
        task = GenerationTask(
            user_id=learner.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
            result_course_id=course.id,
        )
        db.add(task)
        db.flush()
        course.generation_task_id = task.id
        user_course = _add_user_course(db, learner, course)
        _persist_rejected_phase4_package(db, learner, course)
        course.review_status = "rejected"
        test_item = db.scalar(
            select(CourseTestItem).where(CourseTestItem.course_id == course.id)
        )
        guide = db.scalar(
            select(PracticeGuide).where(PracticeGuide.course_id == course.id)
        )
        db.commit()
        course_id = course.id
        task_id = task.id
        user_course_id = user_course.id
        test_item_id = test_item.id
        guide_id = guide.id
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    responses = [
        client.put(
            f"/api/v1/my/courses/{course_id}/progress",
            json={"progress": 20, "current_slide_no": 2, "status": "learning"},
            headers=headers,
        ),
        client.post(f"/api/v1/my/courses/{course_id}/complete", headers=headers),
        client.post(
            "/api/v1/learning/test-submissions",
            json={
                "course_id": course_id,
                "answers": [{"item_id": test_item_id, "answer": "A"}],
            },
            headers=headers,
        ),
        client.post(
            "/api/v1/learning/practice-submissions",
            json={
                "course_id": course_id,
                "practice_guide_id": guide_id,
                "completion_status": "completed",
                "submission_text": "仍需修正质量问题",
            },
            headers=headers,
        ),
    ]
    feedback_response = client.post(
        "/api/v1/learning/feedback",
        json={
            "course_id": course_id,
            "difficulty_feedback": "suitable",
            "content_rating": 2,
            "usefulness_rating": 2,
            "feedback_text": "课程审核未通过，需要重新生成。",
        },
        headers=headers,
    )

    assert all(response.status_code == 400 for response in responses)
    assert all(
        response.json()["message"] == "course_quality_rejected"
        for response in responses
    )
    assert feedback_response.status_code == 200

    with TestingSessionLocal() as db:
        stored_course = db.get(Course, course_id)
        stored_task = db.get(GenerationTask, task_id)
        stored_user_course = db.get(UserCourse, user_course_id)
        assert stored_course.status == "draft"
        assert stored_course.review_status == "rejected"
        assert stored_task.status == "completed"
        assert stored_user_course.status == "saved"
        assert float(stored_user_course.progress) == 0
        assert db.scalar(select(func.count()).select_from(CourseTestSubmission)) == 0
        assert db.scalar(select(func.count()).select_from(PracticeSubmission)) == 0
        assert db.scalar(select(func.count()).select_from(UserFeedback)) == 1


def test_phase4_rejected_only_recommendation_and_report_are_explicitly_unmeasured(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "phase4-blocked-report")
        course = _create_course(db, learner, status="draft")
        _add_user_course(db, learner, course)
        _persist_rejected_phase4_package(db, learner, course)
        course.review_status = "rejected"
        db.commit()
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    recommendation = client.get(
        "/api/v1/learning/next-recommendation",
        headers=headers,
    ).json()["data"]
    report = client.get("/api/v1/learning/report", headers=headers).json()["data"]

    assert recommendation == {
        "status": "not_available",
        "reason": "暂无经验证的动态推荐",
        "recommendation_id": None,
    }
    assert report["measurement_status"] == "not_measured"
    assert report["unmeasured_items"] == ["课程审核未通过"]
    assert report["knowledge_gaps"] == []
    assert report["difficulty_curve"] == []


def test_phase4_rejected_plus_preview_still_returns_quality_blocked(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "phase4-blocked-with-preview")
        rejected_course = _create_course(db, learner, status="draft")
        _add_user_course(db, learner, rejected_course)
        _persist_rejected_phase4_package(db, learner, rejected_course)
        rejected_course.review_status = "rejected"

        preview_course = _create_course(db, learner, title="Preview only", status="draft")
        _mark_course_as_preview(db, preview_course)
        _add_user_course(db, learner, preview_course)
        db.commit()
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    recommendation = client.get(
        "/api/v1/learning/next-recommendation",
        headers=headers,
    ).json()["data"]
    report = client.get("/api/v1/learning/report", headers=headers).json()["data"]

    assert recommendation == {
        "status": "not_available",
        "reason": "暂无经验证的动态推荐",
        "recommendation_id": None,
    }
    assert report["measurement_status"] == "not_measured"
    assert report["unmeasured_items"] == ["课程审核未通过"]


def test_phase4_global_recommendation_and_report_skip_newer_rejected_course(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "phase4-mixed-recommendation")
        approved_course = _create_course(db, learner, title="Approved RAG")
        approved_course.review_status = "approved"
        _add_user_course(db, learner, approved_course)
        persist_personalized_rag_package(
            db,
            course=approved_course,
            user_id=learner.id,
            package=build_rule_rag_package("beginner"),
        )
        rejected_course = _create_course(
            db,
            learner,
            title="Rejected RAG",
            status="draft",
        )
        _add_user_course(db, learner, rejected_course)
        _persist_rejected_phase4_package(db, learner, rejected_course)
        rejected_course.review_status = "rejected"
        db.add_all(
            [
                LearningRecord(
                    user_id=learner.id,
                    course_id=approved_course.id,
                    completion_status="learning",
                    progress=Decimal("35.00"),
                    weak_points=["检索"],
                ),
                LearningRecord(
                    user_id=learner.id,
                    course_id=rejected_course.id,
                    completion_status="learning",
                    progress=Decimal("90.00"),
                    weak_points=["不应进入报告"],
                ),
            ]
        )
        db.commit()
        token = _token_for(learner)

    response = client.get(
        "/api/v1/learning/next-recommendation",
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]
    report_response = client.get(
        "/api/v1/learning/report",
        headers={"Authorization": f"Bearer {token}"},
    )
    report = report_response.json()["data"]

    assert response.status_code == 200
    assert report_response.status_code == 200
    assert data == {
        "status": "not_available",
        "reason": "暂无经验证的动态推荐",
        "recommendation_id": None,
    }
    assert report["summary"]["studied_courses"] == 1
    assert report["summary"]["average_progress"] == 35
    assert report["knowledge_gaps"] == []
    assert report["difficulty_curve"] == []
    assert "不应进入报告" not in str(report)


def test_delete_my_course_removes_only_current_users_course(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "delete-owner")
        learner = _create_user(db, "delete-learner")
        other_learner = _create_user(db, "delete-other-learner")
        course = _create_course(db, owner, title="RAG Learning Workshop")
        _add_user_course(db, learner, course)
        _add_user_course(db, other_learner, course)
        db.commit()
        course_id = course.id
        learner_id = learner.id
        other_learner_id = other_learner.id
        token = _token_for(learner)

    response = client.delete(
        f"/api/v1/my/courses/{course_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == {}

    list_response = client.get(
        "/api/v1/my/courses",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert list_response.status_code == 200
    assert list_response.json()["data"]["total"] == 0

    with TestingSessionLocal() as db:
        learner_course = db.scalar(
            select(UserCourse).where(
                UserCourse.user_id == learner_id,
                UserCourse.course_id == course_id,
            )
        )
        other_course = db.scalar(
            select(UserCourse).where(
                UserCourse.user_id == other_learner_id,
                UserCourse.course_id == course_id,
            )
        )
        persisted_course = db.get(Course, course_id)

    assert learner_course is None
    assert other_course is not None
    assert persisted_course is not None

    second_response = client.delete(
        f"/api/v1/my/courses/{course_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert second_response.status_code == 404
    assert second_response.json()["message"] == "user course not found"


def test_learning_records_are_paginated_and_filterable(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "record-owner")
        learner = _create_user(db, "record-learner")
        first_course = _create_course(db, owner, title="First")
        second_course = _create_course(db, owner, title="Second")
        _add_user_course(db, learner, first_course, progress=Decimal("20.00"))
        _add_user_course(db, learner, second_course, progress=Decimal("80.00"))
        db.add_all(
            [
                LearningRecord(
                    user_id=learner.id,
                    course_id=first_course.id,
                    learning_time_seconds=3600,
                    completion_status="learning",
                    progress=Decimal("20.00"),
                    test_score=Decimal("60.00"),
                    weak_points=["检索"],
                ),
                LearningRecord(
                    user_id=learner.id,
                    course_id=second_course.id,
                    learning_time_seconds=1200,
                    completion_status="learning",
                    progress=Decimal("80.00"),
                    test_score=Decimal("90.00"),
                    weak_points=[],
                ),
            ]
        )
        db.commit()
        first_course_id = first_course.id
        token = _token_for(learner)

    response = client.get(
        "/api/v1/learning/records",
        params={"course_id": first_course_id, "page": 1, "page_size": 10},
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["page"] == 1
    assert data["page_size"] == 10
    assert data["total"] == 1
    assert data["items"][0]["course_id"] == first_course_id
    assert data["items"][0]["course_title"] == "First"
    assert data["items"][0]["domain"] == "AI 应用开发"
    assert data["items"][0]["learning_time"] == 60
    assert data["items"][0]["completion_status"] == "in_progress"
    assert data["items"][0]["test_score"] == 60
    assert data["items"][0]["practice_status"] == "not_started"
    assert data["items"][0]["weak_points"] == ["检索"]
    assert "检索" in data["items"][0]["system_suggestion"]


def test_submit_test_scores_and_updates_learning_record(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "test-owner")
        learner = _create_user(db, "test-learner")
        course = _create_course(db, owner)
        _add_user_course(db, learner, course, progress=Decimal("50.00"))
        first_item, second_item = _add_test_items(db, course)
        db.commit()
        course_id = course.id
        first_item_id = first_item.id
        second_item_id = second_item.id
        token = _token_for(learner)

    response = client.post(
        "/api/v1/learning/test-submissions",
        json={
            "course_id": course_id,
            "answers": [
                {"item_id": first_item_id, "answer": "A"},
                {"item_id": second_item_id, "answer": "Wrong answer"},
            ],
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["submission_id"] > 0
    assert data["score"] == 33.33
    assert data["correct_rate"] == 0.5
    assert data["weak_points"] == ["评估"]
    assert "评估" in data["next_recommendation"]

    with TestingSessionLocal() as db:
        submission = db.scalar(select(CourseTestSubmission))
        record = db.scalar(select(LearningRecord).where(LearningRecord.course_id == course_id))

    assert submission is not None
    assert float(submission.score) == 33.33
    assert float(submission.correct_rate) == 0.5
    assert submission.weak_points == ["评估"]
    assert record is not None
    assert float(record.test_score) == 33.33
    assert record.weak_points == ["评估"]


def test_submit_practice_and_feedback_are_persisted(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "practice-owner")
        learner = _create_user(db, "practice-learner")
        course = _create_course(db, owner)
        _add_user_course(db, learner, course)
        guide = _add_practice_guide(db, course)
        db.commit()
        course_id = course.id
        guide_id = guide.id
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    practice_response = client.post(
        "/api/v1/learning/practice-submissions",
        json={
            "course_id": course_id,
            "practice_guide_id": guide_id,
            "completion_status": "completed",
            "submission_text": "Done",
        },
        headers=headers,
    )
    feedback_response = client.post(
        "/api/v1/learning/feedback",
        json={
            "course_id": course_id,
            "difficulty_feedback": "suitable",
            "content_rating": 5,
            "usefulness_rating": 4,
            "feedback_text": "Helpful",
        },
        headers=headers,
    )

    assert practice_response.status_code == 200
    assert feedback_response.status_code == 200
    feedback_receipt = feedback_response.json()["data"]["decision_receipt"]
    assert feedback_receipt["event_ids"]
    assert feedback_receipt["observation_status"] == "observed_no_canonical_recommendation"
    assert feedback_receipt["profile_projection_changed"] is False
    assert feedback_receipt["recommendation_id"] is None
    assert feedback_receipt["recommendation_status"] == "not_created"
    assert feedback_receipt["knowledge_status"] == "knowledge_insufficient"
    assert feedback_receipt["next_page"] == "/recommendations"

    with TestingSessionLocal() as db:
        practice = db.scalar(select(PracticeSubmission))
        feedback = db.scalar(select(UserFeedback))

    assert practice is not None
    assert practice.course_id == course_id
    assert practice.practice_guide_id == guide_id
    assert practice.completion_status == "completed"
    assert practice.submission_text == "Done"
    assert feedback is not None
    assert feedback.difficulty_feedback == "suitable"
    assert feedback.content_rating == 5
    assert feedback.usefulness_rating == 4
    assert feedback.feedback_text == "Helpful"

    records_response = client.get(
        "/api/v1/learning/records",
        params={"course_id": course_id},
        headers=headers,
    )
    record = records_response.json()["data"]["items"][0]
    assert records_response.status_code == 200
    assert record["practice_status"] == "completed"
    assert record["feedback"] == "Helpful"


def test_next_recommendation_does_not_derive_unverified_advice(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "recommend-owner")
        learner = _create_user(db, "recommend-learner")
        course = _create_course(db, owner, title="RAG Advanced")
        _add_user_course(db, learner, course)
        db.add(
            LearningRecord(
                user_id=learner.id,
                course_id=course.id,
                learning_time_seconds=600,
                completion_status="learning",
                progress=Decimal("45.00"),
                weak_points=["向量数据库", "召回评估"],
            )
        )
        db.commit()
        token = _token_for(learner)

    response = client.get(
        "/api/v1/learning/next-recommendation",
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data == {
        "status": "not_available",
        "reason": "暂无经验证的动态推荐",
        "recommendation_id": None,
    }


def test_feedback_loop_records_observations_without_mutating_profile_or_path(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "feedback-loop-owner")
        learner = _create_user(db, "feedback-loop-learner")
        course = _create_course(db, owner, title="RAG Feedback Loop")
        _add_user_course(db, learner, course, progress=Decimal("40.00"))
        first_item, second_item = _add_test_items(db, course)
        guide = _add_practice_guide(db, course)
        db.add(
            LearnerProfile(
                user_id=learner.id,
                education_level="本科",
                major="非计算机",
                learning_goal="完成 RAG 知识库问答 Demo",
                target_level="能完成一个可运行Demo",
                current_level="入门基础",
                ability_scores={"theory": 60, "practice": 42},
                weak_points=["RAG理解"],
                strong_points=["学习投入稳定"],
                learning_preference={"items": ["实操", "项目案例"]},
                recommended_difficulty="入门到中级",
            )
        )
        db.add(
            LearningPath(
                course_id=course.id,
                user_id=learner.id,
                path_nodes=[
                    {
                        "id": "foundation",
                        "order": 1,
                        "title": "补齐 RAG 基础",
                        "status": "current",
                    }
                ],
                current_node="foundation",
                next_recommendation="继续完成当前课程。",
            )
        )
        db.commit()
        course_id = course.id
        guide_id = guide.id
        first_item_id = first_item.id
        second_item_id = second_item.id
        learner_id = learner.id
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    progress_response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 40, "current_slide_no": 2, "status": "learning"},
        headers=headers,
    )
    test_response = client.post(
        "/api/v1/learning/test-submissions",
        json={
            "course_id": course_id,
            "answers": [
                {"item_id": first_item_id, "answer": "B"},
                {"item_id": second_item_id, "answer": "B"},
            ],
        },
        headers=headers,
    )
    practice_response = client.post(
        "/api/v1/learning/practice-submissions",
        json={
            "course_id": course_id,
            "practice_guide_id": guide_id,
            "completion_status": "completed",
            "submission_text": "完成可运行 Demo",
        },
        headers=headers,
    )
    feedback_response = client.post(
        "/api/v1/learning/feedback",
        json={
            "course_id": course_id,
            "difficulty_feedback": "too_hard",
            "content_rating": 3,
            "usefulness_rating": 4,
            "feedback_text": "检索评估部分太难，希望先补充更多案例。",
        },
        headers=headers,
    )

    assert progress_response.status_code == 200
    assert test_response.status_code == 200
    assert practice_response.status_code == 200
    assert feedback_response.status_code == 200

    with TestingSessionLocal() as db:
        profile = db.scalar(
            select(LearnerProfile).where(LearnerProfile.user_id == learner_id)
        )
        logs = db.scalars(
            select(ProfileUpdateLog).order_by(ProfileUpdateLog.id)
        ).all()
        path = db.scalar(select(LearningPath).where(LearningPath.course_id == course_id))

    assert profile is not None
    assert profile.weak_points == ["RAG理解"]
    assert profile.ability_scores == {"theory": 60, "practice": 42}
    assert profile.learning_preference == {"items": ["实操", "项目案例"]}
    assert profile.recommended_difficulty == "入门到中级"
    assert logs == []
    assert path is not None
    assert path.next_recommendation == "继续完成当前课程。"

    recommendation_response = client.get(
        "/api/v1/learning/next-recommendation",
        headers=headers,
    )
    recommendation = recommendation_response.json()["data"]

    assert recommendation_response.status_code == 200
    assert recommendation == {
        "status": "not_available",
        "reason": "暂无经验证的动态推荐",
        "recommendation_id": None,
    }


def test_learning_report_without_formal_activity_is_explicitly_not_measured(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "empty-report-learner")
        db.commit()
        token = _token_for(learner)

    response = client.get(
        "/api/v1/learning/report",
        headers={"Authorization": f"Bearer {token}"},
    )
    report = response.json()["data"]

    assert response.status_code == 200
    assert report["measurement_status"] == "not_measured"
    assert report["weak_points"] == []
    assert report["difficulty_fit"]["status"] == "not_measured"
    assert "测试表现" in report["unmeasured_items"]
    assert report["resource_source"] == "rule_fallback"
    assert report["knowledge_gaps"] == []
    assert report["difficulty_curve"] == []
    assert "gap_score" not in str(report)


def test_learning_report_uses_only_persisted_resources_and_formal_activity(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "report-learner")
        course = _create_course(db, learner, title="RAG Report Course")
        course.review_status = "approved"
        _add_user_course(db, learner, course)
        package = build_rule_rag_package("beginner")
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=learner.id,
            package=package,
        )
        persisted_package = load_personalized_rag_package(db, course=course)
        assert persisted_package is not None
        test_items = db.scalars(
            select(CourseTestItem)
            .where(CourseTestItem.course_id == course.id)
            .order_by(CourseTestItem.id)
        ).all()
        guide = db.scalar(
            select(PracticeGuide).where(PracticeGuide.course_id == course.id)
        )
        path = db.scalar(
            select(LearningPath).where(LearningPath.course_id == course.id)
        )
        assert guide is not None
        assert path is not None
        path_nodes = path.path_nodes["nodes"]
        path.current_node = path_nodes[1]["node_id"]
        db.commit()
        course_id = course.id
        guide_id = guide.id
        submitted_answers = [
            {
                "item_id": item.id,
                "answer": "definitely wrong" if index == 0 else item.answer,
            }
            for index, item in enumerate(test_items)
        ]
        wrong_item_storage = RagAssessmentItemStorage.model_validate(
            test_items[0].knowledge_tags
        )
        expected_weak_tags = set(wrong_item_storage.knowledge_tags)
        expected_course_tags = set(persisted_package.course_structure_tags())
        expected_learning_tags = {
            tag
            for item in persisted_package.assessment.items
            for tag in item.knowledge_tags
        }
        expected_learning_tags.update(
            persisted_package.practice_guides[0].knowledge_tags
        )
        expected_learning_tags.update(
            persisted_package.learning_path.nodes[0].knowledge_tags
        )
        token = _token_for(learner)

    headers = {"Authorization": f"Bearer {token}"}
    progress_response = client.put(
        f"/api/v1/my/courses/{course_id}/progress",
        json={"progress": 55, "current_slide_no": 2, "status": "learning"},
        headers=headers,
    )
    test_response = client.post(
        "/api/v1/learning/test-submissions",
        json={"course_id": course_id, "answers": submitted_answers},
        headers=headers,
    )
    practice_response = client.post(
        "/api/v1/learning/practice-submissions",
        json={
            "course_id": course_id,
            "practice_guide_id": guide_id,
            "completion_status": "completed",
            "submission_text": "已按要求完成并保存运行结果。",
        },
        headers=headers,
    )
    feedback_response = client.post(
        "/api/v1/learning/feedback",
        json={
            "course_id": course_id,
            "difficulty_feedback": "too_hard",
            "content_rating": 4,
            "usefulness_rating": 5,
            "feedback_text": "当前练习对我偏难。",
        },
        headers=headers,
    )
    response = client.get(
        "/api/v1/learning/report",
        headers=headers,
    )
    records_response = client.get(
        "/api/v1/learning/records",
        params={"course_id": course_id, "page": 1, "page_size": 10},
        headers=headers,
    )
    report = response.json()["data"]

    assert progress_response.status_code == 200
    assert test_response.status_code == 200
    assert practice_response.status_code == 200
    assert feedback_response.status_code == 200
    assert response.status_code == 200
    assert records_response.status_code == 200
    assert set(records_response.json()["data"]["items"][0]["weak_points"]) == (
        expected_weak_tags
    )
    assert report["contract_version"] == "phase4.rag.v1"
    assert report["resource_source"] == "rule_fallback"
    assert report["measurement_status"] == "measured"
    assert report["difficulty_fit"]["status"] == "too_hard"
    assert any("用户反馈" in item for item in report["difficulty_fit"]["evidence"])
    assert {item["knowledge_tag"] for item in report["weak_points"]} == expected_weak_tags
    assert all(item["evidence_source"] == "test_wrong_answer" for item in report["weak_points"])
    assert all(item["evidence_count"] >= 1 for item in report["weak_points"])
    assert set(report["course_tag_coverage"]["covered_tags"]) == expected_course_tags
    assert set(report["learning_content_coverage"]["covered_tags"]) == expected_learning_tags
    assert report["supporting_data"] == {
        "contract_version": "phase4.rag.v1",
        "studied_courses": 1,
        "completed_nodes": 1,
        "answered_items": len(submitted_answers),
        "test_submissions": 1,
        "practice_submissions": 1,
        "feedback_count": 1,
    }
    assert report["summary"]["studied_courses"] == 1
    assert report["summary"]["average_progress"] == 55
    assert report["knowledge_gaps"] == []
    assert report["difficulty_curve"] == []
    assert "gap_score" not in str(report)
    assert "learner_ability" not in str(report)
    assert "knowledge_coverage" not in str(report)

    with TestingSessionLocal() as db:
        submission = db.scalar(
            select(CourseTestSubmission).where(
                CourseTestSubmission.course_id == course_id
            )
        )
        record = db.scalar(
            select(LearningRecord).where(LearningRecord.course_id == course_id)
        )
        assert submission is not None
        assert record is not None
        answers_storage = RagTestSubmissionAnswersStorage.model_validate(
            submission.answers
        )
        wrong_items_storage = RagWrongItemsStorage.model_validate(
            submission.wrong_items
        )
        submission_weak_points = RagWeakPointsStorage.model_validate(
            submission.weak_points
        )
        record_weak_points = RagWeakPointsStorage.model_validate(record.weak_points)

    assert len(answers_storage.items) == len(submitted_answers)
    assert len(wrong_items_storage.items) == 1
    assert set(wrong_items_storage.items[0].knowledge_tags) == expected_weak_tags
    assert all(
        str(wrong_items_storage.items[0].item_id) in item["finding"]
        and item["knowledge_tag"] in wrong_items_storage.items[0].knowledge_tags
        for item in report["weak_points"]
    )
    assert set(submission_weak_points.knowledge_tags) == expected_weak_tags
    assert record_weak_points == submission_weak_points


def test_phase4_wrong_answers_bridge_to_task7_events_weak_points_and_wrong_answer_list(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        learner = _create_user(db, "phase4-task7-wrong-answer-learner")
        course = _create_course(db, learner, title="Phase4 Task7 Bridge")
        course.review_status = "approved"
        _add_user_course(db, learner, course)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=learner.id,
            package=build_rule_rag_package("beginner"),
        )
        items = db.scalars(
            select(CourseTestItem)
            .where(CourseTestItem.course_id == course.id)
            .order_by(CourseTestItem.id)
        ).all()
        assert items
        first_item_storage = RagAssessmentItemStorage.model_validate(items[0].knowledge_tags)
        expected_tags = set(first_item_storage.knowledge_tags)
        course_id = course.id
        token = _token_for(learner)
        answers = [
            {
                "item_id": item.id,
                "answer": "definitely wrong" if index == 0 else item.answer,
            }
            for index, item in enumerate(items)
        ]
        db.commit()

    headers = {"Authorization": f"Bearer {token}"}
    submission = client.post(
        "/api/v1/learning/test-submissions",
        json={"course_id": course_id, "answers": answers},
        headers=headers,
    )
    wrong_answers = client.get(
        "/api/v1/learning/wrong-answers",
        params={"course_id": course_id},
        headers=headers,
    )
    weak_points = client.get(
        "/api/v1/learning/weak-points",
        params={"course_id": course_id},
        headers=headers,
    )
    events = client.get(
        "/api/v1/learning/decision-events",
        params={"course_id": course_id},
        headers=headers,
    )
    report = client.get("/api/v1/learning/report", headers=headers)

    assert submission.status_code == 200
    assert wrong_answers.status_code == 200
    assert weak_points.status_code == 200
    assert events.status_code == 200
    assert report.status_code == 200
    assert wrong_answers.json()["data"]["total"] == 1
    assert set(wrong_answers.json()["data"]["items"][0]["knowledge_tags"]) == expected_tags
    assert {item["knowledge_key"] for item in weak_points.json()["data"]["items"]} == expected_tags
    observations = [
        item
        for item in events.json()["data"]["items"]
        if item["event_type"] == "learning_observation"
    ]
    assert {item["payload"]["knowledge_key"] for item in observations} == expected_tags
    assert {item["knowledge_tag"] for item in report.json()["data"]["weak_points"]} == expected_tags


def test_learning_endpoints_require_login(client: TestClient):
    response = client.get(
        "/api/v1/my/courses",
        headers={"X-Request-ID": "learning-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "learning-no-token-trace-id",
    }


def test_task7_notes_are_private_and_persist_across_refresh(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "note-owner")
        other_user = _create_user(db, "note-other")
        course = _create_course(db, owner)
        db.commit()
        course_id = course.id
        owner_headers = {"Authorization": f"Bearer {_token_for(owner)}"}
        other_headers = {"Authorization": f"Bearer {_token_for(other_user)}"}

    created = client.post(
        "/api/v1/learning/notes",
        json={"course_id": course_id, "chapter_id": "chapter-1", "title": "检索笔记", "content_markdown": "只保存给当前用户"},
        headers=owner_headers,
    )
    assert created.status_code == 200
    note = created.json()["data"]
    assert note["content_markdown"] == "只保存给当前用户"

    refreshed = client.get("/api/v1/learning/notes", headers=owner_headers)
    assert refreshed.json()["data"]["total"] == 1
    updated = client.patch(
        f"/api/v1/learning/notes/{note['id']}",
        json={"title": "更新后的笔记"},
        headers=owner_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["title"] == "更新后的笔记"
    assert client.get(f"/api/v1/learning/notes/{note['id']}", headers=other_headers).status_code == 404
    assert client.delete(f"/api/v1/learning/notes/{note['id']}", headers=owner_headers).status_code == 200


def test_task7_wrong_answers_use_submission_truth_and_owner_state(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "wrong-owner")
        other_user = _create_user(db, "wrong-other")
        course = _create_course(db, owner)
        submission = CourseTestSubmission(
            user_id=owner.id,
            course_id=course.id,
            answers={"items": []},
            wrong_items=[{
                "item_id": 7,
                "question": "什么是检索？",
                "answer": "不知道",
                "correct_answer": "从知识库找到相关片段",
                "knowledge_tags": ["retrieval"],
            }],
            weak_points=["retrieval"],
        )
        db.add(submission)
        db.commit()
        submission_id = submission.id
        owner_headers = {"Authorization": f"Bearer {_token_for(owner)}"}
        other_headers = {"Authorization": f"Bearer {_token_for(other_user)}"}

    listed = client.get("/api/v1/learning/wrong-answers", headers=owner_headers)
    item = listed.json()["data"]["items"][0]
    assert item["status"] == "unreviewed"
    changed = client.patch(
        f"/api/v1/learning/wrong-answers/{submission_id}/7",
        json={"status": "reviewing", "user_note": "重做一次"},
        headers=owner_headers,
    )
    assert changed.status_code == 200
    assert changed.json()["data"]["status"] == "reviewing"
    assert client.patch(
        f"/api/v1/learning/wrong-answers/{submission_id}/7",
        json={"status": "mastered"},
        headers=other_headers,
    ).status_code == 404


def _create_user(db: Session, username: str) -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _generation_source_summary() -> dict[str, object]:
    return build_generation_source_summary(
        stage_records=[
            {
                "stage_code": stage_code,
                "source": "llm",
                "execution_mode": "live",
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "output_complete": True,
                "contributes_to_result": True,
            }
            for stage_code in REQUIRED_LLM_STAGES
        ],
        profile_source="questionnaire",
        current_stage="completed",
        output_complete=True,
    )


def _create_course(
    db: Session,
    user: UserAccount,
    *,
    title: str = "Learning Course",
    status: str = "published",
) -> Course:
    course = Course(
        user_id=user.id,
        title=title,
        domain="AI 应用开发",
        topic="RAG",
        difficulty="medium",
        summary="A course for learning APIs.",
        target_level="Demo",
        status=status,
        review_status="passed",
    )
    db.add(course)
    db.flush()
    return course


def _mark_course_as_preview(db: Session, course: Course) -> None:
    task = GenerationTask(
        user_id=course.user_id,
        status="completed",
        current_stage="review",
        generation_options={
            "generation_mode": "project_fast",
            "course_variant": "preview",
        },
        result_course_id=course.id,
    )
    db.add(task)
    db.flush()
    course.generation_task_id = task.id
    course.review_status = "preview_ready"


def _add_user_course(
    db: Session,
    user: UserAccount,
    course: Course,
    *,
    progress: Decimal = Decimal("0.00"),
) -> UserCourse:
    user_course = UserCourse(
        user_id=user.id,
        course_id=course.id,
        status="learning" if progress > 0 else "saved",
        progress=progress,
        current_slide_no=1,
    )
    db.add(user_course)
    db.flush()
    return user_course


def _persist_rejected_phase4_package(
    db: Session,
    user: UserAccount,
    course: Course,
) -> None:
    payload = deepcopy(
        build_rule_rag_package("backend_developer").model_dump(mode="json")
    )
    replacements = {
        "FastAPI": "服务框架",
        "/ask": "问答端点",
        "接口": "服务入口",
        "日志": "运行记录",
        "部署": "上线运行",
    }

    def replace(value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, str):
                    for source, replacement in replacements.items():
                        item = item.replace(source, replacement)
                    value[key] = item
                else:
                    replace(item)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, str):
                    for source, replacement in replacements.items():
                        item = item.replace(source, replacement)
                    value[index] = item
                else:
                    replace(item)

    replace(payload)
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=RagResourcePackage.model_validate(payload),
    )


def _add_test_items(
    db: Session,
    course: Course,
) -> tuple[CourseTestItem, CourseTestItem]:
    first_item = CourseTestItem(
        course_id=course.id,
        question_type="basic",
        question="What is retrieval for?",
        options=[
            {"label": "A", "text": "Find context"},
            {"label": "B", "text": "Change layout"},
        ],
        answer="A",
        explanation="Retrieval finds related context.",
        knowledge_tags=["检索"],
        difficulty="easy",
        score=10,
    )
    second_item = CourseTestItem(
        course_id=course.id,
        question_type="analysis",
        question="Which metric checks answer quality?",
        options=[
            {"label": "A", "text": "Faithfulness"},
            {"label": "B", "text": "Theme color"},
        ],
        answer="A",
        explanation="Faithfulness checks generated answers.",
        knowledge_tags=["评估"],
        difficulty="medium",
        score=20,
    )
    db.add_all([first_item, second_item])
    db.flush()
    return first_item, second_item


def _add_practice_guide(db: Session, course: Course) -> PracticeGuide:
    guide = PracticeGuide(
        course_id=course.id,
        title="Practice",
        objective="Complete a local demo.",
        prerequisites=["Python"],
        steps=[{"order": 1, "title": "Build", "description": "Create a demo."}],
        acceptance_criteria=["Demo runs"],
        common_errors=[],
        troubleshooting=[],
    )
    db.add(guide)
    db.flush()
    return guide
