from collections.abc import Generator
from decimal import Decimal

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import (
    Course,
    LearningRecord,
    PracticeGuide,
    PracticeSubmission,
    TestSubmission,
    UserFeedback,
)
from app.models.profile import (
    LearnerProfile,
    ProfileUpdateLog,
    QuestionnaireAnswer,
)
from app.models.user import UserAccount
from app.services.profile_fusion_service import build_fused_profile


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-profile-tests-32-bytes")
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


def _login_user(client: TestClient, username: str = "profile-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _submit_questionnaire(
    client: TestClient,
    token: str,
    *,
    major: str = "software engineering",
    skill_tags: list[str] | None = None,
    learning_goal: str = "build a RAG demo",
    target_level: str = "Demo",
):
    return client.post(
        "/api/v1/profile/questionnaire",
        json={
            "questionnaire_version": "v1.0",
            "answers": {
                "education_level": "undergraduate",
                "major": major,
                "grade": "year two",
                "skill_tags": skill_tags or ["Python", "HTML/CSS"],
                "project_experience": "simple project",
                "learning_goal": learning_goal,
                "target_level": target_level,
                "learning_preference": ["text", "practice"],
                "weekly_time": "5-10 hours",
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )


def test_questionnaire_config_is_public(client: TestClient):
    response = client.get(
        "/api/v1/profile/questionnaire",
        headers={"X-Request-ID": "profile-public-trace-id"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "profile-public-trace-id"
    assert body["data"]["version"] == "v1.0"
    assert len(body["data"]["questions"]) >= 2


def test_questionnaire_returns_config_for_user(client: TestClient):
    token = _login_user(client)

    response = client.get(
        "/api/v1/profile/questionnaire",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profile-questionnaire-trace-id",
        },
    )

    body = response.json()
    questions = body["data"]["questions"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "profile-questionnaire-trace-id"
    assert body["data"]["version"] == "v1.0"
    assert len(questions) >= 2
    assert questions[0] == {
        "key": "education_level",
        "title": "你的学历阶段是？",
        "type": "single",
        "required": True,
        "options": ["专科", "本科", "研究生", "其他"],
    }
    assert all(
        {"key", "title", "type", "required", "options"} <= question.keys()
        for question in questions
    )
    assert all(isinstance(question["options"], list) for question in questions)


def test_questionnaire_config_allows_admin_role(client: TestClient):
    with TestingSessionLocal() as db:
        admin = UserAccount(
            username="profile-admin",
            password_hash=hash_password("123456"),
            role="admin",
            status="active",
        )
        db.add(admin)
        db.commit()

    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "profile-admin", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    response = client.get(
        "/api/v1/profile/questionnaire",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profile-admin-trace-id",
        },
    )

    body = response.json()
    assert response.status_code == 200
    assert body["code"] == 200
    assert body["trace_id"] == "profile-admin-trace-id"
    assert body["data"]["version"] == "v1.0"


def test_submit_questionnaire_creates_answer_and_profile(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/profile/questionnaire",
        json={
            "questionnaire_version": "v1.0",
            "answers": {
                "education_level": "专科",
                "major": "计算机应用技术",
                "grade": "大二",
                "skill_tags": ["Python", "HTML/CSS", "AI工具使用"],
                "project_experience": "有简单项目经验",
                "learning_goal": "学习RAG应用开发",
                "target_level": "能完成一个可运行Demo",
                "learning_preference": ["图文", "实操"],
                "weekly_time": "5-10小时",
            },
        },
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "submit-questionnaire-trace-id",
        },
    )

    body = response.json()

    assert response.status_code == 200
    assert body == {
        "code": 200,
        "message": "success",
        "data": {
            "profile_id": 1,
            "current_level": "中等基础",
            "weak_points": ["RAG理解", "向量数据库", "项目部署"],
            "recommended_difficulty": "入门到中级",
        },
        "trace_id": "submit-questionnaire-trace-id",
    }

    with TestingSessionLocal() as db:
        answer_count = db.scalar(
            select(func.count()).select_from(QuestionnaireAnswer)
        )
        profile = db.scalar(select(LearnerProfile))
        log_count = db.scalar(select(func.count()).select_from(ProfileUpdateLog))

    assert answer_count == 1
    assert log_count == 0
    assert profile is not None
    assert profile.user_id == 1
    assert profile.education_level == "专科"
    assert profile.major == "计算机应用技术"
    assert profile.skill_tags == ["Python", "HTML/CSS", "AI工具使用"]
    assert profile.current_level == "中等基础"
    assert profile.recommended_difficulty == "入门到中级"


def test_submit_questionnaire_updates_profile_and_writes_log(client: TestClient):
    token = _login_user(client)
    headers = {"Authorization": f"Bearer {token}"}

    client.post(
        "/api/v1/profile/questionnaire",
        json={
            "questionnaire_version": "v1.0",
            "answers": {
                "skill_tags": ["Python"],
                "project_experience": "暂无项目经验",
                "learning_goal": "学习Python项目开发",
                "target_level": "能独立完成练习",
            },
        },
        headers=headers,
    )

    response = client.post(
        "/api/v1/profile/questionnaire",
        json={
            "questionnaire_version": "v1.0",
            "answers": {
                "skill_tags": ["Python", "JavaScript", "数据库", "RAG理解"],
                "project_experience": "有完整项目经验",
                "learning_goal": "学习RAG应用开发",
                "target_level": "能完成项目交付",
            },
        },
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "update-questionnaire-trace-id",
        },
    )

    body = response.json()

    assert response.status_code == 200
    assert body == {
        "code": 200,
        "message": "success",
        "data": {
            "profile_id": 1,
            "current_level": "进阶基础",
            "weak_points": ["项目部署"],
            "recommended_difficulty": "中级到进阶",
        },
        "trace_id": "update-questionnaire-trace-id",
    }

    with TestingSessionLocal() as db:
        answer_count = db.scalar(
            select(func.count()).select_from(QuestionnaireAnswer)
        )
        profile_count = db.scalar(select(func.count()).select_from(LearnerProfile))
        profile = db.scalar(select(LearnerProfile))
        log = db.scalar(select(ProfileUpdateLog))

    assert answer_count == 2
    assert profile_count == 1
    assert profile is not None
    assert profile.current_level == "进阶基础"
    assert profile.weak_points == ["项目部署"]
    assert log is not None
    assert log.user_id == 1
    assert log.profile_id == profile.id
    assert log.update_reason == "questionnaire_resubmitted"
    assert log.before_snapshot["current_level"] == "入门基础"
    assert log.after_snapshot["current_level"] == "进阶基础"
    assert log.after_snapshot["recommended_difficulty"] == "中级到进阶"


def test_submit_questionnaire_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/profile/questionnaire",
        json={"questionnaire_version": "v1.0", "answers": {}},
        headers={"X-Request-ID": "submit-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "submit-no-token-trace-id",
    }


def test_submit_questionnaire_rejects_admin_role(client: TestClient):
    with TestingSessionLocal() as db:
        admin = UserAccount(
            username="submit-admin",
            password_hash=hash_password("123456"),
            role="admin",
            status="active",
        )
        db.add(admin)
        db.commit()

    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "submit-admin", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    response = client.post(
        "/api/v1/profile/questionnaire",
        json={"questionnaire_version": "v1.0", "answers": {}},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "submit-admin-trace-id",
        },
    )

    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "forbidden",
        "error": {},
        "trace_id": "submit-admin-trace-id",
    }


def test_get_my_profile_requires_completed_questionnaire(client: TestClient):
    token = _login_user(client)

    response = client.get(
        "/api/v1/profile/me",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profile-empty-trace-id",
        },
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "profile not found, please complete questionnaire first",
        "error": {},
        "trace_id": "profile-empty-trace-id",
    }


def test_get_my_profile_returns_current_profile(client: TestClient):
    token = _login_user(client)
    _submit_questionnaire(
        client,
        token,
        major="computer science",
        skill_tags=["Python", "HTML/CSS", "AI tools"],
    )

    response = client.get(
        "/api/v1/profile/me",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profile-me-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "profile-me-trace-id"
    assert data["profile_id"] == 1
    assert data["education_level"] == "undergraduate"
    assert data["major"] == "computer science"
    assert data["skill_tags"] == ["Python", "HTML/CSS", "AI tools"]
    assert data["learning_goal"] == "build a RAG demo"
    assert isinstance(data["current_level"], str)
    assert isinstance(data["ability_scores"], dict)
    assert isinstance(data["weak_points"], list)
    assert isinstance(data["recommended_difficulty"], str)
    assert isinstance(data["updated_at"], str)
    assert data["updated_at"]


def test_build_fused_profile_combines_questionnaire_and_learning_signals(
    client: TestClient,
):
    token = _login_user(client, username="fusion-user")
    _submit_questionnaire(
        client,
        token,
        skill_tags=["Python"],
        learning_goal="学习RAG应用开发",
        target_level="能完成一个可运行Demo",
    )

    with TestingSessionLocal() as db:
        user = db.scalar(select(UserAccount).where(UserAccount.username == "fusion-user"))
        assert user is not None
        profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user.id))
        assert profile is not None
        profile_id = profile.id
        profile_current_level = profile.current_level
        course = Course(
            user_id=user.id,
            title="RAG 应用开发",
            domain="AI应用开发",
            topic="RAG",
            difficulty="中级",
            summary="完成知识库问答 Demo。",
            status="published",
        )
        db.add(course)
        db.flush()
        guide = PracticeGuide(
            course_id=course.id,
            title="完成问答 Demo",
            objective="提交一个可运行的 RAG Demo。",
            prerequisites=[],
            steps=[{"title": "运行服务", "description": "启动后端并完成检索。"}],
            acceptance_criteria=["能返回带来源的答案"],
            common_errors=[],
            troubleshooting=[],
        )
        db.add(guide)
        db.flush()
        db.add_all(
            [
                LearningRecord(
                    user_id=user.id,
                    course_id=course.id,
                    learning_time_seconds=1800,
                    completion_status="learning",
                    progress=Decimal("35.00"),
                    current_slide_no=2,
                    test_score=Decimal("48.00"),
                    weak_points=["向量检索"],
                ),
                TestSubmission(
                    user_id=user.id,
                    course_id=course.id,
                    answers={"q1": "A"},
                    score=Decimal("42.00"),
                    correct_rate=Decimal("0.42"),
                    wrong_items=[{"knowledge_point": "Embedding", "question_id": "q1"}],
                    weak_points=["Embedding"],
                ),
                PracticeSubmission(
                    user_id=user.id,
                    course_id=course.id,
                    practice_guide_id=guide.id,
                    completion_status="submitted",
                    submission_text="Demo 还不能稳定返回答案。",
                    detected_errors=[
                        {
                            "knowledge_point": "FastAPI部署",
                            "message": "接口启动失败",
                        }
                    ],
                ),
                UserFeedback(
                    user_id=user.id,
                    course_id=course.id,
                    difficulty_feedback="太难",
                    content_rating=3,
                    usefulness_rating=4,
                    feedback_text="希望多一点项目实操拆解。",
                ),
            ]
        )
        db.commit()

        fused = build_fused_profile(
            db,
            user_id=user.id,
            goal_context={
                "domain": "AI应用开发",
                "topic": "RAG",
                "target_depth": "完成一个可运行Demo",
                "intent_type": "项目实操",
            },
        )

    assert fused["profile_id"] == profile_id
    assert fused["summary"]["current_level"] == profile_current_level
    assert fused["summary"]["recommended_difficulty"] == "入门"
    assert fused["ability_scores"]["theory_assessment"] == 42
    assert fused["ability_scores"]["learning_progress"] == 35
    assert fused["ability_scores"]["practice_ability"] < 70
    assert {"questionnaire", "learner_profile", "learning_record", "test_submission", "practice_submission", "user_feedback"} <= set(
        fused["evidence_sources"]
    )
    assert "向量检索" in fused["weak_points"]
    assert "Embedding" in fused["weak_points"]
    assert "FastAPI部署" in fused["weak_points"]
    assert any(
        item["source"] == "test_submission" and item["field"] == "correct_rate"
        for item in fused["evidence"]
    )


def test_build_fused_profile_accepts_questionnaire_profile_without_derived_fields(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        user = UserAccount(
            username="fusion-null-derived-fields",
            password_hash=hash_password("123456"),
        )
        db.add(user)
        db.flush()
        answers = {
            "education_level": "bachelor",
            "major": "computer science",
            "grade": "professional",
            "skill_tags": ["Python", "FastAPI", "backend"],
            "project_experience": "backend delivery",
            "learning_goal": "build a deployable RAG service",
            "target_level": "production backend delivery",
            "learning_preference": ["hands_on", "project"],
            "weekly_time": "5-10 hours",
        }
        db.add_all(
            [
                QuestionnaireAnswer(
                    user_id=user.id,
                    questionnaire_version="v1.0",
                    answers=answers,
                ),
                LearnerProfile(
                    user_id=user.id,
                    education_level="bachelor",
                    major="computer science",
                    grade="professional",
                    skill_tags=["Python", "FastAPI", "backend"],
                    project_experience="backend delivery",
                    learning_goal="build a deployable RAG service",
                    target_level="production backend delivery",
                    learning_preference={"modes": ["hands_on", "project"]},
                    weekly_time="5-10 hours",
                    current_level=None,
                    ability_scores=None,
                    recommended_difficulty=None,
                    profile_source="questionnaire",
                ),
            ]
        )
        db.commit()

        fused = build_fused_profile(
            db,
            user_id=user.id,
            goal_context={
                "target_depth": "project delivery",
                "intent_type": "course_generation",
            },
        )

    assert fused["summary"]["current_level"] == "信息不足"
    assert fused["summary"]["recommended_difficulty"] == "入门到中级"


def test_get_my_profile_does_not_return_other_users_profile(client: TestClient):
    first_token = _login_user(client, username="profile-first-user")
    _submit_questionnaire(client, first_token, major="first-major")

    second_token = _login_user(client, username="profile-second-user")
    _submit_questionnaire(client, second_token, major="second-major")

    response = client.get(
        "/api/v1/profile/me",
        headers={"Authorization": f"Bearer {second_token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["major"] == "second-major"
    assert response.json()["data"]["major"] != "first-major"


def test_get_profile_update_logs_returns_paginated_current_user_logs(
    client: TestClient,
):
    other_token = _login_user(client, username="log-other-user")
    _submit_questionnaire(client, other_token, major="other-before")
    _submit_questionnaire(client, other_token, major="other-after")

    token = _login_user(client, username="log-current-user")
    _submit_questionnaire(client, token, major="current-before")
    _submit_questionnaire(client, token, major="current-middle")
    _submit_questionnaire(client, token, major="current-after")

    response = client.get(
        "/api/v1/profile/update-logs",
        params={"page": 1, "page_size": 1},
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "profile-logs-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["trace_id"] == "profile-logs-trace-id"
    assert data["page"] == 1
    assert data["page_size"] == 1
    assert data["total"] == 2
    assert len(data["items"]) == 1
    assert data["items"][0]["profile_id"] == 2
    assert data["items"][0]["update_type"] == "questionnaire_resubmitted"
    assert data["items"][0]["summary"] == "Profile updated from questionnaire answers"
    assert data["items"][0]["created_at"]


def test_get_profile_update_logs_requires_login(client: TestClient):
    response = client.get(
        "/api/v1/profile/update-logs",
        headers={"X-Request-ID": "profile-logs-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "profile-logs-no-token-trace-id",
    }


def test_profile_api_strips_private_seed_metadata_from_learning_preference(
    client: TestClient,
):
    token = _login_user(client, username="profile-private-meta-user")
    _submit_questionnaire(client, token)
    with TestingSessionLocal() as db:
        user = db.scalar(
            select(UserAccount).where(
                UserAccount.username == "profile-private-meta-user"
            )
        )
        profile = db.scalar(
            select(LearnerProfile).where(LearnerProfile.user_id == user.id)
        )
        assert profile is not None
        profile.learning_preference = {
            "contract_version": "phase4.rag.v1",
            "style": "visual_step_by_step",
            "_profile_meta": {
                "seed_family": "eduagent-rag-profiles",
                "seed_key": "beginner",
                "seed_version": "phase4-rag-v3",
            },
        }
        db.commit()

    response = client.get(
        "/api/v1/profile/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["learning_preference"] == {
        "style": "visual_step_by_step"
    }
