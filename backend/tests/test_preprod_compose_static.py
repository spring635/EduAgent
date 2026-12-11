"""Static deployment-package contracts; no Docker daemon is required."""

from __future__ import annotations

from pathlib import Path


_REPO_ROOT = Path(__file__).resolve().parents[2]


def test_preprod_compose_has_internal_dependencies_and_only_nginx_public_port() -> None:
    compose = (_REPO_ROOT / "deploy" / "compose" / "preprod.compose.yml").read_text(
        encoding="utf-8"
    )

    for service in (
        "postgres:",
        "migrate:",
        "backend:",
        "worker:",
        "tts:",
        "artifact-reaper:",
        "backup:",
        "frontend-nginx:",
    ):
        assert service in compose
    assert "postgres:\n    ports:" not in compose
    assert "tts:\n    ports:" not in compose
    assert "GENERATION_WORKER_ENABLED: \"false\"" in compose
    assert "EDUAGENT_BUILD_SHA" in compose
    assert "DATABASE_URL_FILE" in compose
    assert "KOKORO_TTS_INTERNAL_TOKEN_FILE" in compose
    assert "FORMAL_V2_RECEIPT_SIGNING_KEY_FILE" in compose
    assert "FORMAL_V2_RECEIPT_PUBLIC_KEY" in compose
    assert "FORMAL_V2_EXECUTION_TICKET_SECRET_FILE" in compose
    assert "FORMAL_PROVIDER_SESSION_TICKET_SECRET_FILE" in compose
    assert 'LLM_MAX_ATTEMPTS: "1"' in compose
    assert 'LLM_STRUCTURED_MAX_MODEL_REPAIRS: "0"' in compose
    assert "FORMAL_GENERATION_PRICING_VERSION" in compose
    assert "FORMAL_GENERATION_INPUT_CNY_MICROS_PER_MILLION_TOKENS" in compose
    assert "FORMAL_GENERATION_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS" in compose


def test_preprod_images_and_nginx_enforce_local_only_tts_and_https() -> None:
    backend_dockerfile = (_REPO_ROOT / "deploy" / "docker" / "backend.Dockerfile").read_text(
        encoding="utf-8"
    )
    tts_dockerfile = (_REPO_ROOT / "deploy" / "docker" / "tts.Dockerfile").read_text(
        encoding="utf-8"
    )
    nginx = (_REPO_ROOT / "deploy" / "nginx" / "preprod.conf").read_text(
        encoding="utf-8"
    )

    assert "python:3.13" in backend_dockerfile
    assert "python:3.12" in tts_dockerfile
    assert "--no-index" in tts_dockerfile
    assert "listen 8443 ssl" in nginx
    assert "proxy_pass http://backend:8080" in nginx
    assert "ssl_certificate /run/secrets/tls_certificate" in nginx
