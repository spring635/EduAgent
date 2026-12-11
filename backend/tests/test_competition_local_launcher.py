"""Static contracts for the Windows-native competition launch script."""

from __future__ import annotations

from pathlib import Path


def test_launcher_is_localhost_only_and_never_installs_or_reloads() -> None:
    root = Path(__file__).resolve().parents[2]
    script = (root / "scripts" / "Start-CompetitionLocal.ps1").read_text(
        encoding="utf-8"
    )

    assert "competition_demo_preflight.py" in script
    assert "competition_demo_runner.py --preflight" in script
    assert "scripts.run_generation_worker" in script
    assert "127.0.0.1" in script
    assert "--reload" not in script
    assert "npm install" not in script.lower()
    assert "pip install" not in script.lower()
    assert "start-project.bat" not in script
    assert "LLM_MAX_ATTEMPTS" in script
    assert "LLM_STRUCTURED_MAX_LOCAL_REPAIRS" in script
    assert "$env:LLM_STRUCTURED_MAX_LOCAL_REPAIRS = '1'" in script
    assert "LLM_STRUCTURED_MAX_MODEL_REPAIRS" in script
    assert "$env:LLM_TASK_MAX_MODEL_REPAIRS = '6'" in script
    assert "$env:LLM_TASK_MAX_PROVIDER_REQUESTS = '24'" in script
    assert "$env:COMPETITION_DEMO_MAX_PHYSICAL_DISPATCHES = '72'" in script
    assert "CompetitionDemoPricingVersion" in script
    assert "CompetitionDemoInputCnyMicrosPerMillionTokens" in script
    assert "CompetitionDemoOutputCnyMicrosPerMillionTokens" in script
    assert "COMPETITION_DEMO_PRICING_VERSION" in script
    assert "KNOWLEDGE_BASE_ID" in script
    assert "KNOWLEDGE_DATA_SCOPE" in script
    assert "KNOWLEDGE_INDEX_KEY" in script
    assert "KNOWLEDGE_BASE_PATH" in script
    assert "& $python -m alembic upgrade head" in script
    assert "--confirm-disposable-sqlite" in script
    assert "-RedirectStandardOutput $backendStdout" in script
    assert "-RedirectStandardError $backendStderr" in script
    assert "-RedirectStandardOutput $workerStdout" in script
    assert "-RedirectStandardError $workerStderr" in script


def test_launcher_points_vite_proxy_at_the_selected_api_port() -> None:
    root = Path(__file__).resolve().parents[2]
    script = (root / "scripts" / "Start-CompetitionLocal.ps1").read_text(
        encoding="utf-8"
    )

    proxy_assignment = (
        '$env:VITE_API_PROXY_TARGET = "http://127.0.0.1:$ApiPort"'
    )
    frontend_start = "Start-Process -FilePath $npm"

    assert proxy_assignment in script
    assert script.index(proxy_assignment) < script.index(frontend_start)


def test_launcher_starts_worker_from_the_backend_module_root() -> None:
    root = Path(__file__).resolve().parents[2]
    script = (root / "scripts" / "Start-CompetitionLocal.ps1").read_text(
        encoding="utf-8"
    )

    assert "ArgumentList @('-m', 'scripts.run_generation_worker'" in script
    assert "ArgumentList @('scripts/run_generation_worker.py'" not in script


def test_launcher_uses_project_venv_and_creates_artifact_storage() -> None:
    root = Path(__file__).resolve().parents[2]
    script = (root / "scripts" / "Start-CompetitionLocal.ps1").read_text(
        encoding="utf-8"
    )

    assert "Get-Command python" not in script
    assert "'.venv\\Scripts\\python.exe'" in script
    assert "Test-Path -LiteralPath $venvPython -PathType Leaf" in script
    assert "$env:ARTIFACT_STORAGE_ROOT = $artifactRoot" in script
    assert "New-Item -ItemType Directory -Path $artifactRoot -Force" in script
