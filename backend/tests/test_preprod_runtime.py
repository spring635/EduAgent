"""Offline contracts for the Linux pre-production runtime package.

These tests intentionally use fakes/local temporary files only.  They must
never dispatch to a Provider, download a Kokoro model, or require Docker.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import _read_secret_file, get_settings
from app.db.base import Base
from app.models.export_artifact import ArtifactDeletionAttempt, ExportArtifact
from app.services import artifact_storage_service


def _clear_preprod_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "APP_ENV",
        "DATABASE_URL",
        "DATABASE_URL_FILE",
        "SECRET_KEY",
        "SECRET_KEY_FILE",
        "LLM_PROVIDER",
        "OPENAI_COMPATIBLE_API_KEY",
        "OPENAI_COMPATIBLE_API_KEY_FILE",
        "LLM_API_KEY",
        "LLM_API_KEY_FILE",
        "TTS_ENABLED",
        "TTS_PROVIDER",
        "KOKORO_TTS_URL",
        "KOKORO_TTS_INTERNAL_TOKEN",
        "KOKORO_TTS_INTERNAL_TOKEN_FILE",
        "FORMAL_V2_RECEIPT_SIGNING_KEY",
        "FORMAL_V2_RECEIPT_SIGNING_KEY_FILE",
        "FORMAL_V2_RECEIPT_PUBLIC_KEY",
        "FORMAL_V2_EXECUTION_TICKET_SECRET",
        "FORMAL_V2_EXECUTION_TICKET_SECRET_FILE",
        "FORMAL_PROVIDER_SESSION_TICKET_SECRET",
        "FORMAL_PROVIDER_SESSION_TICKET_SECRET_FILE",
        "ARTIFACT_STORAGE_ROOT",
    ):
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


def _write_secret(tmp_path: Path, name: str, value: str) -> Path:
    path = tmp_path / name
    path.write_text(f"{value}\n", encoding="utf-8")
    return path


def test_secret_file_reader_accepts_windows_utf8_bom(tmp_path: Path) -> None:
    path = tmp_path / "windows-powershell-secret.txt"
    path.write_bytes(b"\xef\xbb\xbfhandoff-secret\r\n")

    assert _read_secret_file(key="SECRET_KEY", path_value=str(path)) == "handoff-secret"


def test_formal_configuration_reads_sensitive_values_only_from_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_preprod_env(monkeypatch)
    database_url = "postgresql+psycopg://eduagent:private@postgres:5432/eduagent"
    jwt_secret = "s" * 48
    monkeypatch.setenv("APP_ENV", "formal")
    monkeypatch.setenv(
        "DATABASE_URL_FILE", str(_write_secret(tmp_path, "database_url", database_url))
    )
    monkeypatch.setenv(
        "SECRET_KEY_FILE", str(_write_secret(tmp_path, "jwt_secret", jwt_secret))
    )
    monkeypatch.setenv(
        "FORMAL_V2_RECEIPT_SIGNING_KEY_FILE",
        str(_write_secret(tmp_path, "formal_v2_receipt_signing_key", "test-signing-key")),
    )
    monkeypatch.setenv("FORMAL_V2_RECEIPT_PUBLIC_KEY", "test-public-key")
    monkeypatch.setenv(
        "FORMAL_V2_EXECUTION_TICKET_SECRET_FILE",
        str(
            _write_secret(
                tmp_path,
                "formal_v2_execution_ticket_secret",
                "formal-v2-execution-ticket-secret-for-test",
            )
        ),
    )
    monkeypatch.setenv(
        "FORMAL_PROVIDER_SESSION_TICKET_SECRET_FILE",
        str(
            _write_secret(
                tmp_path,
                "formal_provider_session_ticket_secret",
                "provider-session-ticket-secret-for-test",
            )
        ),
    )
    monkeypatch.setenv("LLM_PROVIDER", "none")

    settings = get_settings()

    assert settings.database_url == database_url
    assert settings.secret_key == jwt_secret
    assert (
        settings.formal_provider_session_ticket_secret
        == "provider-session-ticket-secret-for-test"
    )
    assert (
        settings.formal_v2_execution_ticket_secret
        == "formal-v2-execution-ticket-secret-for-test"
    )
    assert database_url not in repr(settings)
    assert jwt_secret not in repr(settings)


def test_formal_configuration_requires_a_distinct_provider_session_ticket_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_preprod_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "formal")
    monkeypatch.setenv(
        "DATABASE_URL_FILE",
        str(
            _write_secret(
                tmp_path,
                "database_url",
                "postgresql+psycopg://eduagent:private@postgres:5432/eduagent",
            )
        ),
    )
    monkeypatch.setenv(
        "SECRET_KEY_FILE", str(_write_secret(tmp_path, "jwt_secret", "s" * 48))
    )
    monkeypatch.setenv(
        "FORMAL_V2_RECEIPT_SIGNING_KEY_FILE",
        str(_write_secret(tmp_path, "formal_v2_receipt_signing_key", "v2-key")),
    )
    monkeypatch.setenv("FORMAL_V2_RECEIPT_PUBLIC_KEY", "test-public-key")
    monkeypatch.setenv(
        "FORMAL_PROVIDER_SESSION_TICKET_SECRET_FILE",
        str(
            _write_secret(
                tmp_path,
                "formal_provider_session_ticket_secret",
                "provider-session-ticket-secret-for-test",
            )
        ),
    )
    monkeypatch.setenv("LLM_PROVIDER", "none")

    with pytest.raises(
        ValueError,
        match="FORMAL_V2_EXECUTION_TICKET_SECRET",
    ):
        get_settings()


def test_formal_configuration_rejects_plaintext_or_missing_secret_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_preprod_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "formal")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unsafe")
    monkeypatch.setenv("SECRET_KEY", "x" * 48)

    with pytest.raises(ValueError, match="Docker secret file"):
        get_settings()


def test_artifact_storage_root_is_configurable_without_legacy_path_leakage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_preprod_env(monkeypatch)
    configured_root = tmp_path / "persistent-artifacts"
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(configured_root))
    get_settings.cache_clear()

    storage_key = artifact_storage_service.new_storage_key(
        artifact_uuid="a" * 32,
        artifact_kind="audio",
        suffix=".wav",
    )
    resolved = artifact_storage_service.resolve_record_storage_key(
        artifact_uuid="a" * 32,
        artifact_kind="audio",
        storage_key=storage_key,
    )

    assert resolved == (configured_root / "audio" / ("a" * 32 + ".wav")).resolve()


def test_sidecar_client_writes_verified_wav_without_subprocess_or_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_preprod_env(monkeypatch)
    monkeypatch.setenv("KOKORO_TTS_URL", "http://tts:8088")
    monkeypatch.setenv("KOKORO_TTS_INTERNAL_TOKEN", "internal-token-for-test")
    get_settings.cache_clear()

    from app.services import kokoro_tts_service

    seen: dict[str, object] = {}

    def fake_request(**kwargs):
        seen.update(kwargs)
        return b"RIFF\x24\x00\x00\x00WAVEfmt ", {
            "x-eduagent-tts-duration-seconds": "1.25",
            "x-eduagent-tts-request-id": "artifact-request-1",
        }

    monkeypatch.setattr(kokoro_tts_service, "_post_sidecar_synthesis", fake_request)
    destination = tmp_path / "output.wav"

    result = kokoro_tts_service.synthesize_local_tts(
        "仅用于离线单元测试",
        destination,
        voice="zf_xiaobei",
        request_id="artifact-request-1",
    )

    assert destination.read_bytes().startswith(b"RIFF")
    assert result["status"] == "generated"
    assert result["duration_seconds"] == 1.25
    assert seen["payload"] == {
        "text": "仅用于离线单元测试",
        "voice": "zf_xiaobei",
        "speed": 1.0,
        "request_id": "artifact-request-1",
    }
    assert seen["token"] == "internal-token-for-test"


def test_sidecar_client_refuses_non_internal_tts_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_preprod_env(monkeypatch)
    monkeypatch.setenv("KOKORO_TTS_URL", "http://public.example.invalid:8088")
    monkeypatch.setenv("KOKORO_TTS_INTERNAL_TOKEN", "internal-token-for-test")
    get_settings.cache_clear()

    from app.services.kokoro_tts_service import TtsUnavailableError, _validated_sidecar_url

    with pytest.raises(TtsUnavailableError, match="internal sidecar host"):
        _validated_sidecar_url("http://public.example.invalid:8088")


def test_artifact_reaper_requires_postgresql_in_production(
    tmp_path: Path,
) -> None:
    from app.services.artifact_reaper_service import (
        ArtifactReaperError,
        run_artifact_reaper,
    )

    engine = create_engine("sqlite://", poolclass=StaticPool, future=True)
    sessions = sessionmaker(bind=engine, class_=Session, future=True)
    Base.metadata.create_all(bind=engine)
    try:
        with pytest.raises(ArtifactReaperError, match="PostgreSQL"):
            run_artifact_reaper(sessions)
    finally:
        Base.metadata.drop_all(bind=engine)


def test_artifact_reaper_marks_expired_file_deleted_and_keeps_attempt_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.services.artifact_reaper_service import run_artifact_reaper

    _clear_preprod_env(monkeypatch)
    monkeypatch.setenv("ARTIFACT_STORAGE_ROOT", str(tmp_path / "artifacts"))
    get_settings.cache_clear()
    engine = create_engine("sqlite://", poolclass=StaticPool, future=True)
    sessions = sessionmaker(bind=engine, class_=Session, future=True)
    Base.metadata.create_all(bind=engine)
    try:
        artifact_uuid = "b" * 32
        storage_key = artifact_storage_service.new_storage_key(
            artifact_uuid=artifact_uuid,
            artifact_kind="audio",
            suffix=".wav",
        )
        path = artifact_storage_service.write_bytes_atomically(
            artifact_kind="audio",
            storage_key=storage_key,
            content=b"RIFF\x24\x00\x00\x00WAVEfmt ",
        )
        with sessions() as db:
            db.add(
                ExportArtifact(
                    artifact_uuid=artifact_uuid,
                    artifact_kind="audio",
                    course_id=1,
                    provider="local_tts",
                    status="generated",
                    data_scope="test",
                    lifecycle_status="active",
                    storage_key=storage_key,
                    checksum_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
                )
            )
            db.commit()

        summary = run_artifact_reaper(
            sessions,
            allow_non_postgresql_for_tests=True,
        )

        assert summary.deleted == 1
        assert not path.exists()
        with sessions() as db:
            row = db.query(ExportArtifact).one()
            attempt = db.query(ArtifactDeletionAttempt).one()
            assert row.status == "deleted"
            assert row.lifecycle_status == "deleted"
            assert attempt.reason_code == "ttl_expired"
            assert attempt.status == "completed"
    finally:
        Base.metadata.drop_all(bind=engine)


def test_live_and_ready_health_endpoints_report_only_dependency_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(
        "app.api.v1.health._database_readiness",
        lambda _db: {"status": "ready", "reason": "query_ok"},
    )
    monkeypatch.setattr(
        "app.api.v1.health._migration_readiness",
        lambda _db: {"status": "ready", "reason": "single_head"},
    )
    monkeypatch.setattr(
        "app.api.v1.health._worker_readiness",
        lambda _settings: {"status": "ready", "reason": "external_worker"},
    )
    monkeypatch.setattr(
        "app.api.v1.health.artifact_storage_health",
        lambda: {"status": "ready", "reason": "configured"},
    )
    monkeypatch.setattr(
        "app.api.v1.health.tts_sidecar_health",
        lambda: {"status": "disabled", "reason": "tts_disabled"},
    )

    client = TestClient(app)
    assert client.get("/api/v1/health/live").status_code == 200
    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    assert ready.json()["data"]["status"] == "ready"
    assert ready.json()["data"]["components"]["tts"]["status"] == "disabled"


def test_ready_health_returns_503_when_persistent_artifact_volume_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(
        "app.api.v1.health._database_readiness",
        lambda _db: {"status": "ready", "reason": "query_ok"},
    )
    monkeypatch.setattr(
        "app.api.v1.health._migration_readiness",
        lambda _db: {"status": "ready", "reason": "single_head"},
    )
    monkeypatch.setattr(
        "app.api.v1.health._worker_readiness",
        lambda _settings: {"status": "ready", "reason": "external_worker"},
    )
    monkeypatch.setattr(
        "app.api.v1.health.artifact_storage_health",
        lambda: {"status": "not_ready", "reason": "artifact_storage_root_missing"},
    )
    monkeypatch.setattr(
        "app.api.v1.health.tts_sidecar_health",
        lambda: {"status": "disabled", "reason": "tts_disabled"},
    )

    response = TestClient(app).get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["data"]["status"] == "not_ready"


def test_external_worker_health_payload_is_ready_only_while_lease_worker_runs() -> None:
    from types import SimpleNamespace

    from scripts.run_generation_worker import worker_health_payload

    assert worker_health_payload(SimpleNamespace(running=True)) == {
        "status": "ready",
        "reason": "generation_worker_running",
    }
    assert worker_health_payload(SimpleNamespace(running=False)) == {
        "status": "not_ready",
        "reason": "generation_worker_not_running",
    }


def test_zero_dispatch_preflight_rejects_provider_embedding_tts_and_nonkeyword_retrieval() -> None:
    from app.core.config import Settings
    from scripts.preprod_deploy_preflight import zero_dispatch_violations

    assert zero_dispatch_violations(
        Settings(
            llm_provider="none",
            embedding_provider="none",
            tts_enabled=False,
            tts_provider="none",
            knowledge_retrieval_mode="keyword",
        )
    ) == []
    assert set(
        zero_dispatch_violations(
            Settings(
                llm_provider="openai_compatible",
                embedding_provider="local_bge",
                tts_enabled=True,
                tts_provider="local_tts",
                knowledge_retrieval_mode="hybrid",
                embedding_model_path="/offline/test-model",
            )
        )
    ) == {
        "llm_provider_must_be_none",
        "embedding_provider_must_be_none",
        "tts_must_be_disabled",
        "formal_retrieval_must_be_keyword",
    }


def test_tts_sidecar_health_requires_internal_token_and_protocol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.services import kokoro_tts_sidecar

    monkeypatch.setattr(kokoro_tts_sidecar, "_tts_runtime_enabled", lambda: False)
    monkeypatch.setattr(kokoro_tts_sidecar, "_expected_token", lambda: "internal-test-token")
    with TestClient(kokoro_tts_sidecar.app) as client:
        kokoro_tts_sidecar.app.state.runtime_status = "ready"
        missing = client.get("/internal/v1/health")
        assert missing.status_code == 401
        protocol = client.get(
            "/internal/v1/health",
            headers={"X-EduAGent-TTS-Token": "internal-test-token"},
        )
        assert protocol.status_code == 400
        ready = client.get(
            "/internal/v1/health",
            headers={
                "X-EduAGent-TTS-Token": "internal-test-token",
                "X-EduAGent-TTS-Protocol": "eduagent.kokoro.sidecar.v1",
            },
        )
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
