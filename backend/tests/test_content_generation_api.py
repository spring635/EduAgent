from collections.abc import Generator
import json

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-content-generation-32-bytes")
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


def _login_user(client: TestClient, username: str = "content-generation-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _payload() -> dict[str, object]:
    return {
        "course_plan": {
            "course_title": "Python 数据分析入门到实践",
            "course_goal": "帮助学习者完成数据分析入门学习。",
            "modules": [
                {
                    "module_index": 1,
                    "module_title": "Python 数据分析基础",
                    "module_goal": "完成基础工具和概念学习",
                    "chapters": [
                        {
                            "chapter_index": 1,
                            "chapter_title": "数据分析环境搭建",
                            "chapter_goal": "完成 Python 与 Jupyter 的基础配置",
                            "estimated_minutes": 45,
                            "key_points": ["Jupyter Notebook", "pip", "pandas"],
                        }
                    ],
                }
            ],
        },
        "target_chapter": {
            "module_index": 1,
            "chapter_index": 1,
            "chapter_title": "数据分析环境搭建",
            "chapter_goal": "完成 Python 与 Jupyter 的基础配置",
            "estimated_minutes": 45,
            "key_points": ["Jupyter Notebook", "pip", "pandas"],
        },
        "profile_diagnosis_result": {},
    }


def _llm_result() -> dict[str, object]:
    return {
        "course_title": "Python 数据分析入门到实践",
        "module_title": "Python 数据分析基础",
        "chapter_title": "数据分析环境搭建",
        "learning_objectives": [
            "理解数据分析环境的作用",
            "完成 Python 与 Jupyter 的基础配置",
        ],
        "content_blocks": [
            {
                "block_type": "explanation",
                "title": "环境的作用",
                "content": "数据分析环境用于集中完成代码编写、数据读取和过程记录。先搭建稳定工具，可以让后续学习更顺畅。",
            },
            {
                "block_type": "example",
                "title": "工具组合",
                "content": "常见组合是 Python、Jupyter Notebook 和 pandas。学习时可以先运行简单单元格，再逐步读取表格数据。",
            },
        ],
        "key_terms": [
            {
                "term": "pandas",
                "definition": "Python 中常用的数据处理库。",
            }
        ],
        "practice_tasks": [
            {
                "task_title": "新建 Notebook",
                "task_description": "打开 Jupyter Notebook 并新建一个练习文件。",
                "difficulty": "easy",
            }
        ],
        "chapter_summary": "本章完成了环境搭建的基础认识。",
        "next_step_suggestion": "下一章可以进入 pandas 基础操作。",
        "source": "llm",
    }


def test_agents_content_generate_chapter_endpoint_returns_fallback_result(
    client: TestClient,
):
    token = _login_user(client)

    response = client.post(
        "/api/v1/agents/content/generate-chapter",
        json=_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "content-generation-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "content-generation-trace-id"
    assert data["source"] == "fallback"
    assert data["course_title"] == "Python 数据分析入门到实践"
    assert data["module_title"] == "Python 数据分析基础"
    assert data["chapter_title"] == "数据分析环境搭建"
    assert 2 <= len(data["content_blocks"]) <= 4
    assert len(data["practice_tasks"]) >= 1


def test_agents_content_generate_chapter_endpoint_can_use_llm(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.agents.content_generation_agent as content_generation_agent

    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_result(), ensure_ascii=False)

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()
    monkeypatch.setattr(content_generation_agent, "chat", fake_chat)

    token = _login_user(client, username="content-generation-llm-user")
    response = client.post(
        "/api/v1/agents/content/generate-chapter",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["source"] == "llm"
    assert data["chapter_title"] == "数据分析环境搭建"
    assert captured["response_format"] == "json_object"


def test_agents_content_generate_chapter_endpoint_requires_login(
    client: TestClient,
):
    response = client.post(
        "/api/v1/agents/content/generate-chapter",
        json=_payload(),
        headers={"X-Request-ID": "content-generation-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "content-generation-no-token-trace-id",
    }
