"""Independent-process zero-dispatch regression for the local competition fixture.

This is intentionally a CLI-level test: the provisioner, runner preflight and
settings loading each run in separate Python processes against one disposable
SQLite database.  It must never create a task or turn an offline preflight into
an exportable real-Provider example.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from scripts import export_competition_examples as exporter


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _competition_env(database_path: Path) -> dict[str, str]:
    """Return a complete offline ``competition_local`` subprocess environment."""

    # Do not inherit unrelated Provider/proxy credentials into a test
    # subprocess.  Besides proving isolation, this keeps pytest diagnostics
    # safe if a command fails and its local environment is rendered.
    environment = {
        key: os.environ[key]
        for key in (
            "APPDATA",
            "COMSPEC",
            "LOCALAPPDATA",
            "PATH",
            "SYSTEMROOT",
            "SystemRoot",
            "TEMP",
            "TMP",
            "USERPROFILE",
        )
        if key in os.environ
    }
    environment.update(
        {
            "PYTHONUTF8": "1",
            "APP_ENV": "competition_local",
            "DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
            "KNOWLEDGE_BASE_ID": "eduagent-competition-rag-demo",
            "KNOWLEDGE_DATA_SCOPE": "demo",
            "KNOWLEDGE_INDEX_KEY": "competition-keyword-v1",
            "KNOWLEDGE_BASE_PATH": str(
                BACKEND_ROOT
                / "app"
                / "data"
                / "knowledge_base"
                / "competition_rag_v1"
            ),
            "KNOWLEDGE_RETRIEVAL_MODE": "keyword",
            "EMBEDDING_PROVIDER": "none",
            "RERANKER_PROVIDER": "none",
            "TTS_ENABLED": "false",
            "TTS_PROVIDER": "none",
            "VOICE_PROVIDER": "none",
            "TUTOR_PROVIDER": "none",
            "PBL_ENABLED": "false",
            "STORM_ENABLED": "false",
            "LLM_PROVIDER": "none",
            # An unreachable endpoint makes accidental provider construction
            # visible without supplying a credential or permitting a dispatch.
            "OPENAI_COMPATIBLE_BASE_URL": "http://127.0.0.1:9/never",
            "OPENAI_COMPATIBLE_MODEL": "must-not-run",
            "LLM_MAX_ATTEMPTS": "1",
            "LLM_TASK_MAX_MODEL_REPAIRS": "6",
            "LLM_STRUCTURED_MAX_LOCAL_REPAIRS": "1",
            "LLM_STRUCTURED_MAX_MODEL_REPAIRS": "0",
            "LLM_TASK_MAX_PROVIDER_REQUESTS": "24",
            "COMPETITION_DEMO_BUDGET_CNY_MICROS": "30000000",
            "COMPETITION_DEMO_MAX_PHYSICAL_DISPATCHES": "72",
            "COMPETITION_DEMO_PRICING_VERSION": "offline-test-price",
            "COMPETITION_DEMO_INPUT_CNY_MICROS_PER_MILLION_TOKENS": "1000000",
            "COMPETITION_DEMO_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS": "2000000",
        }
    )
    return environment


def _run_exit_zero(
    *arguments: str,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    process = subprocess.run(
        [sys.executable, *arguments],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert process.returncode == 0, (
        f"command={arguments!r}\nstdout={process.stdout}\nstderr={process.stderr}"
    )
    return process


def _run_json_cli(*arguments: str, environment: dict[str, str]) -> dict[str, object]:
    process = _run_exit_zero(*arguments, environment=environment)
    return json.loads(process.stdout.strip().splitlines()[-1])


def test_provision_then_cli_preflight_isolated_sqlite_and_zero_dispatch(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "competition-demo.sqlite3"
    fixture_password_path = tmp_path / "fixture-password.txt"
    fixture_password_path.write_text("test-only-synthetic-password", encoding="utf-8")
    environment = _competition_env(database_path)

    _run_exit_zero("-m", "alembic", "upgrade", "head", environment=environment)
    provisioned = _run_json_cli(
        "scripts/provision_competition_rag_demo.py",
        "--database-url",
        environment["DATABASE_URL"],
        "--fixture-password-file",
        str(fixture_password_path),
        "--confirm-disposable-sqlite",
        environment=environment,
    )
    preflight = _run_json_cli(
        "scripts/competition_demo_preflight.py",
        "--api-port",
        "0",
        environment=environment,
    )
    database_preflight = _run_json_cli(
        "scripts/competition_demo_runner.py",
        "--preflight",
        "--session-id",
        "competition-local-offline-e2e-001",
        environment=environment,
    )

    assert provisioned["external_dispatches"] == 0
    assert preflight["status"] == "ready"
    assert preflight["provider_dispatches"] == 0
    assert database_preflight["status"] == "ready"
    assert database_preflight["provider_dispatches"] == 0
    assert database_preflight["database"]["target_personas"] == [
        "beginner_student",
        "backend_developer",
        "knowledge_operator",
    ]

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM generation_task").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM agent_log").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM course").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM learner_profile").fetchone() == (3,)
        assert connection.execute("SELECT COUNT(*) FROM learning_goal").fetchone() == (3,)

    # A zero-dispatch preflight contains useful readiness information, but must
    # never be laundered into a submission example that claims a real Provider.
    unsafe_preflight_example = {
        "run": {
            "session_id": "competition-local-offline-e2e-001",
            "content_source": "offline_rule",
            "execution_mode": "preflight",
            "data_scope": "demo",
            "formal_gate": "NOT_VERIFIED",
            "provider_dispatches": 0,
            "actual_cost_cny_micros": 0,
        },
        "profile": {"synthetic_fixture": True},
        "knowledge": {"canonical_chunk_ids": ["offline-readiness-only"]},
        "multi_agent": {
            "state": "NOT_STARTED",
            "execution_mode": "offline_rule",
            "provider_role": "none",
        },
        "resources": {},
        "feedback": {},
        "metrics": {
            "hallucination_rate": "not_measured",
            "difficulty_match_rate": "not_measured",
            "core_knowledge_coverage_rate": "not_measured",
        },
    }
    evidence_directory = tmp_path / "evidence"
    with pytest.raises(
        exporter.CompetitionExampleRejected,
        match="competition_example_not_real_llm",
    ):
        exporter.export_competition_example(
            output_dir=evidence_directory,
            example=unsafe_preflight_example,
        )
    assert not evidence_directory.exists()
