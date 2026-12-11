from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password
from app.core.security import verify_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.profile import LearnerProfile
from app.models.user import UserAccount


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-auth-tests-32-bytes")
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


def test_register_saves_hashed_password(client: TestClient):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": "xiaoming",
            "password": "123456",
            "email": "test@example.com",
            "phone": "13800000000",
        },
        headers={"X-Request-ID": "register-trace-id"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "code": 200,
        "message": "success",
        "data": {"user_id": 1, "username": "xiaoming"},
        "trace_id": "register-trace-id",
    }

    with TestingSessionLocal() as db:
        user = db.scalar(
            select(UserAccount).where(UserAccount.username == "xiaoming")
        )
        assert user is not None
        assert user.password_hash != "123456"
        assert verify_password("123456", user.password_hash)


def test_register_duplicate_username_returns_409(client: TestClient):
    payload = {"username": "xiaoming", "password": "123456"}
    client.post("/api/v1/auth/register", json=payload)

    response = client.post(
        "/api/v1/auth/register",
        json=payload,
        headers={"X-Request-ID": "duplicate-trace-id"},
    )

    body = response.json()
    assert response.status_code == 409
    assert body["code"] == 409
    assert body["message"] == "username already exists"
    assert body["trace_id"] == "duplicate-trace-id"
    assert body["error"] == {"field": "username"}


def test_login_returns_token_and_user_data(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={
            "username": "xiaoming",
            "password": "123456",
            "email": "test@example.com",
        },
    )

    response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
        headers={"X-Request-ID": "login-trace-id"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "login-trace-id"
    assert body["data"]["access_token"]
    assert body["data"]["token_type"] == "Bearer"
    assert body["data"]["expires_in"] == 7200
    assert body["data"]["user"] == {
        "id": 1,
        "username": "xiaoming",
        "role": "user",
        "nickname": None,
    }
    assert body["data"]["is_first_login"] is True
    assert body["data"]["need_profile_questionnaire"] is True


def test_login_keeps_questionnaire_required_until_profile_exists(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={"username": "xiaoming", "password": "123456"},
    )

    first_response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    )
    second_response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    )

    first_data = first_response.json()["data"]
    second_data = second_response.json()["data"]
    assert first_data["is_first_login"] is True
    assert first_data["need_profile_questionnaire"] is True
    assert second_data["is_first_login"] is False
    assert second_data["need_profile_questionnaire"] is True


def test_login_skips_questionnaire_when_profile_exists(client: TestClient):
    with TestingSessionLocal() as db:
        user = UserAccount(
            username="xiaoming",
            password_hash=hash_password("123456"),
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        db.add(LearnerProfile(user_id=user.id))
        db.commit()

    response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    )

    data = response.json()["data"]
    assert data["is_first_login"] is True
    assert data["need_profile_questionnaire"] is False


def test_login_rejects_wrong_password(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={"username": "xiaoming", "password": "123456"},
    )

    response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json()["code"] == 401


def test_me_requires_jwt_and_returns_current_user(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={"username": "xiaoming", "password": "123456"},
    )
    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    unauthorized_response = client.get("/api/v1/auth/me")
    assert unauthorized_response.status_code == 401
    assert unauthorized_response.json()["code"] == 401

    response = client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "me-trace-id",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "code": 200,
        "message": "success",
        "data": {
            "id": 1,
            "username": "xiaoming",
            "nickname": None,
            "role": "user",
            "avatar_url": None,
            "email": None,
            "phone": None,
        },
        "trace_id": "me-trace-id",
    }


def test_update_current_user_and_change_password(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={"username": "xiaoming", "password": "123456"},
    )
    token = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    updated = client.patch(
        "/api/v1/auth/me",
        json={"nickname": "小明", "email": "xiaoming@example.com", "phone": "13800000000"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["nickname"] == "小明"
    assert updated.json()["data"]["email"] == "xiaoming@example.com"

    bad_change = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "wrong", "new_password": "abcdef"},
        headers=headers,
    )
    assert bad_change.status_code == 401
    changed = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "123456", "new_password": "abcdef"},
        headers=headers,
    )
    assert changed.status_code == 200
    assert client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "abcdef"},
    ).status_code == 200


def test_logout_requires_jwt_and_returns_success(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={"username": "xiaoming", "password": "123456"},
    )
    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "logout-trace-id",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "code": 200,
        "message": "success",
        "data": {},
        "trace_id": "logout-trace-id",
    }


def test_admin_ping_rejects_normal_user(client: TestClient):
    client.post(
        "/api/v1/auth/register",
        json={"username": "xiaoming", "password": "123456"},
    )
    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "xiaoming", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    response = client.get(
        "/api/v1/admin/ping",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "normal-user-admin-trace-id",
        },
    )

    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "forbidden",
        "error": {},
        "trace_id": "normal-user-admin-trace-id",
    }


def test_admin_ping_allows_admin_user(client: TestClient):
    with TestingSessionLocal() as db:
        admin = UserAccount(
            username="admin",
            password_hash=hash_password("123456"),
            role="admin",
            status="active",
        )
        db.add(admin)
        db.commit()

    login_response = client.post(
        "/api/v1/auth/login",
        json={"account": "admin", "password": "123456"},
    )
    token = login_response.json()["data"]["access_token"]

    response = client.get(
        "/api/v1/admin/ping",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "admin-trace-id",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "code": 200,
        "message": "success",
        "data": {"status": "ok"},
        "trace_id": "admin-trace-id",
    }
