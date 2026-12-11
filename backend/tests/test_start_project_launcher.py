from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_launcher_does_not_override_database_url_before_app_env_load() -> None:
    script = (ROOT / "start-project.bat").read_text(
        encoding="utf-8-sig"
    )

    assert 'if not defined DATABASE_URL set "DATABASE_URL=' not in script
