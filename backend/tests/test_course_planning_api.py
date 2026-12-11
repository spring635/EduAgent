from collections.abc import Generator
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.generation import LearningGoal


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-course-planning-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("LLM_PROVIDER", "")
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


def _login_user(client: TestClient, username: str = "course-planning-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _planning_payload() -> dict[str, object]:
    return {
        "raw_learning_goal": "我想学习 RAG 应用开发，希望能完成一个知识库问答 Demo",
        "goal_recognition_result": {
            "domain": "AI应用开发",
            "topic": "RAG应用开发",
            "target_depth": "完成一个可运行Demo",
            "intent_type": "项目实操",
            "clarification_needed": False,
            "clarification_questions": [],
            "confidence": 0.9,
        },
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "weaknesses": ["向量数据库基础"],
            "recommended_difficulty": "入门到中级",
            "learning_style_suggestions": ["采用小 Demo 任务驱动学习"],
            "diagnosis_summary": "当前适合从小 Demo 入手。",
            "confidence": 0.82,
            "need_more_info": False,
            "clarification_questions": [],
        },
        "learning_preferences": ["项目实操"],
        "estimated_learning_time": "8小时",
    }


def test_course_plan_endpoint_returns_structured_fallback_result(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/courses/plan",
        json=_planning_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "course-plan-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "course-plan-trace-id"
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True
    assert "RAG" in data["course_title"]
    assert "Demo" in data["course_title"]
    assert data["course_goal"]
    assert data["difficulty"] == "入门到中级"
    assert 3 <= len(data["modules"]) <= 5
    assert data["estimated_total_hours"] > 0
    total_chapters = sum(len(module["chapters"]) for module in data["modules"])
    assert 5 <= total_chapters <= 12
    for module_index, module in enumerate(data["modules"], start=1):
        assert {"module_id", "module_title", "module_goal", "chapters"} <= module.keys()
        assert module["module_index"] == module_index
        assert 2 <= len(module["chapters"]) <= 4
        for chapter_index, chapter in enumerate(module["chapters"], start=1):
            assert {
                "chapter_id",
                "chapter_title",
                "chapter_goal",
                "key_points",
                "estimated_minutes",
                "difficulty",
            } <= chapter.keys()
            assert chapter["chapter_index"] == chapter_index


def test_course_plan_endpoint_can_recognize_goal_when_missing_result(client: TestClient):
    token = _login_user(client, username="course-plan-auto-goal-user")

    response = client.post(
        "/api/v1/courses/plan",
        json={
            "raw_learning_goal": "我想学习 FastAPI 后端接口开发，并完成一个 Demo",
            "learning_preferences": ["图文教程"],
            "estimated_learning_time": "4-8小时",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True
    assert "FastAPI后端开发" in data["course_title"]

    with TestingSessionLocal() as db:
        goal_count = db.scalar(select(func.count()).select_from(LearningGoal))
        goal = db.scalar(select(LearningGoal))

    assert goal_count == 1
    assert goal is not None
    assert goal.topic == "FastAPI后端开发"


def test_agents_course_plan_endpoint_uses_course_planning_agent(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.agents import course_planning_agent

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)

        def chapter(
            *,
            index: int,
            title: str,
            goal: str,
            minutes: int,
            key_points: list[str],
        ) -> dict[str, object]:
            return {
                "chapter_index": index,
                "chapter_title": title,
                "chapter_goal": goal,
                "estimated_minutes": minutes,
                "key_points": key_points,
                "difficulty": "入门到进阶",
                "lecture_note_requirements": [f"讲清{title}的核心概念和应用边界"],
                "slide_requirements": [f"用结构图展示{title}的关键流程"],
                "hands_on_requirements": [f"完成一项与{title}相关的可检查任务"],
                "tiered_practice_requirements": ["包含基础、应用和挑战三个层次"],
                "quiz_requirements": ["检查章节目标和关键知识点"],
                "expected_deliverable": f"一份可检查的{title}学习产物",
                "acceptance_criteria": [f"产物能够证明已完成目标：{goal}"],
            }

        return json.dumps(
            {
                "course_title": "AI 应用开发入门到项目",
                "course_goal": "帮助有前端基础的学习者完成 AI 应用开发路线规划。",
                "target_audience": "有前端基础的初学者",
                "difficulty": "入门到进阶",
                "estimated_total_hours": 16,
                "difficulty_progression": "从基础形态和接入方式逐步进阶到完整项目规划。",
                "modules": [
                    {
                        "module_index": 1,
                        "module_title": "AI 应用基础",
                        "module_goal": "理解 AI 应用开发的基础组成",
                        "chapters": [
                            chapter(
                                index=1,
                                title="AI 应用形态",
                                goal="理解 AI 应用的常见产品形态",
                                minutes=45,
                                key_points=["LLM", "Prompt", "API"],
                            ),
                            chapter(
                                index=2,
                                title="前端接入方式",
                                goal="理解前端与 AI 服务的交互方式",
                                minutes=50,
                                key_points=["fetch", "接口", "状态管理"],
                            ),
                        ],
                    },
                    {
                        "module_index": 2,
                        "module_title": "核心流程",
                        "module_goal": "掌握 AI 应用开发的核心流程",
                        "chapters": [
                            chapter(
                                index=1,
                                title="Prompt 设计",
                                goal="完成基础 Prompt 结构设计",
                                minutes=60,
                                key_points=["角色", "任务", "输出格式"],
                            ),
                            chapter(
                                index=2,
                                title="接口联调",
                                goal="完成前后端接口联调",
                                minutes=60,
                                key_points=["API", "鉴权", "异常处理"],
                            ),
                        ],
                    },
                    {
                        "module_index": 3,
                        "module_title": "综合项目",
                        "module_goal": "规划一个可运行 AI 应用项目",
                        "chapters": [
                            chapter(
                                index=1,
                                title="项目结构",
                                goal="拆解项目页面和接口结构",
                                minutes=50,
                                key_points=["页面", "接口", "数据流"],
                            ),
                            chapter(
                                index=2,
                                title="上线复盘",
                                goal="整理项目复盘和后续优化方向",
                                minutes=45,
                                key_points=["复盘", "优化", "部署"],
                            ),
                        ],
                    },
                ],
                "learning_path_summary": "先理解 AI 应用形态，再完成接口接入，最后规划项目。",
                "prerequisites": ["HTML/CSS", "JavaScript 基础"],
                "confidence": 0.86,
                "source": "llm",
            },
            ensure_ascii=False,
        )

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(course_planning_agent, "chat", fake_chat)

    token = _login_user(client, username="agent-course-plan-user")
    response = client.post(
        "/api/v1/agents/course/plan",
        json={
            "goal_recognition_result": {
                "domain": "AI应用开发",
                "topic": "AI 应用开发",
                "target_depth": "完成项目",
                "intent_type": "course_generation",
            },
            "profile_diagnosis_result": {
                "base_level": "basic",
                "knowledge_gaps": ["后端接口经验不足"],
                "strengths": ["有前端基础"],
                "recommended_difficulty": "入门到进阶",
                "learning_style_suggestion": "项目驱动 + 分阶段练习",
                "estimated_daily_minutes": 60,
            },
            "course_duration_days": 7,
            "daily_minutes": 60,
            "preferred_style": "项目驱动",
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "llm"
    assert data["fallback_used"] is False
    assert data["course_title"] == "AI 应用开发入门到项目"
    assert data["course_goal"].startswith("帮助有前端基础")
    assert data["difficulty"] == "入门到进阶"
    assert len(data["modules"]) == 3
    assert captured["response_format"] == "json_object"


def test_agents_course_plan_endpoint_falls_back_when_ollama_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.agents import course_planning_agent

    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(course_planning_agent, "chat", unavailable_chat)

    token = _login_user(client, username="agent-course-plan-fallback-user")
    response = client.post(
        "/api/v1/agents/course/plan",
        json={
            "goal_recognition_result": {
                "domain": "数学",
                "topic": "考研数学",
                "target_depth": "入门",
                "intent_type": "考试准备",
            },
            "profile_diagnosis_result": {
                "base_level": "beginner",
                "knowledge_gaps": ["基础概念掌握不完整"],
                "recommended_difficulty": "入门",
                "estimated_daily_minutes": 60,
            },
        },
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "fallback"
    assert data["fallback_used"] is True
    assert "考研数学" in data["course_title"]
    assert data["difficulty"] == "入门"


def test_course_plan_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/courses/plan",
        json=_planning_payload(),
        headers={"X-Request-ID": "course-plan-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "course-plan-no-token-trace-id",
    }
