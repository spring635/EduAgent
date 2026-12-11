from datetime import timedelta
import os
from pathlib import Path
import subprocess
import sys

import jwt
import pytest

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


@pytest.fixture(autouse=True)
def security_settings(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-security-tests-32-bytes")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_hash_password_returns_non_plaintext_hash():
    password = "secure-password-123"

    hashed = hash_password(password)

    assert hashed != password
    assert verify_password(password, hashed) is True


def test_verify_password_rejects_wrong_password():
    hashed = hash_password("correct-password")

    assert verify_password("wrong-password", hashed) is False


def test_verify_password_accepts_legacy_passlib_bcrypt_hash():
    # Generated before the direct bcrypt adapter replaced passlib.  Existing
    # account rows must remain readable without a password migration.
    legacy_hash = "$2b$12$iYLLmJSSGat0jYG/s5GTfeZx00jQA5e1VuLXQd1afGfiQ54iEhvzC"

    assert verify_password("legacy-passlib-password", legacy_hash) is True
    assert verify_password("wrong-password", legacy_hash) is False


def test_password_hashing_does_not_emit_passlib_bcrypt_compatibility_trace():
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from app.core.security import hash_password, verify_password; "
                "hashed = hash_password('fresh-password'); "
                "assert verify_password('fresh-password', hashed); "
                "print('password-hash-ok')"
            ),
        ],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "LLM_PROVIDER": "none"},
        capture_output=True,
        text=True,
        errors="replace",
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "password-hash-ok"
    assert "trapped) error reading bcrypt version" not in completed.stderr


def test_create_and_decode_access_token():
    token = create_access_token(
        subject=1,
        role="admin",
        expires_delta=timedelta(minutes=5),
    )

    payload = decode_access_token(token)

    assert payload["sub"] == "1"
    assert payload["role"] == "admin"
    assert "exp" in payload


def test_decode_expired_access_token_raises_error():
    token = create_access_token(
        subject="expired-user",
        role="user",
        expires_delta=timedelta(seconds=-1),
    )

    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(token)
