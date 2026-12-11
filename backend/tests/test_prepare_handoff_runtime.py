from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401  # Register the complete migrated metadata.
from app.core.security import hash_password, verify_password
from app.db.base import Base
from app.models.course import Course
from app.models.generation import GenerationTask, LearningGoal
from app.models.knowledge import (
    IndexVersion,
    KnowledgeIndexEvent,
    KnowledgeIndexPointer,
)
from app.models.profile import LearnerProfile, QuestionnaireAnswer
from app.models.user import UserAccount
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from scripts import prepare_handoff_runtime as cli
from scripts.seed_demo_data import DEMO_COURSES


EXPECTED_USERS = {
    "demo_admin": "admin",
    "demo_student": "user",
    "demo_rag_beginner": "user",
    "demo_rag_developer": "user",
    "demo_rag_operator": "user",
}
RAG_USERS = {
    "demo_rag_beginner",
    "demo_rag_developer",
    "demo_rag_operator",
}


def _database_url(tmp_path) -> str:
    return f"sqlite:///{(tmp_path / 'handoff.db').as_posix()}"


def _create_schema(database_url: str) -> None:
    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    try:
        Base.metadata.create_all(bind=engine)
    finally:
        engine.dispose()


def _args(cli_args: list[str]):
    return cli.build_parser().parse_args(cli_args)


def _row_counts(db: Session) -> dict[str, int]:
    return {
        "users": db.scalar(select(func.count()).select_from(UserAccount)),
        "profiles": db.scalar(select(func.count()).select_from(LearnerProfile)),
        "goals": db.scalar(select(func.count()).select_from(LearningGoal)),
        "courses": db.scalar(select(func.count()).select_from(Course)),
        "tasks": db.scalar(select(func.count()).select_from(GenerationTask)),
        "questionnaires": db.scalar(
            select(func.count()).select_from(QuestionnaireAnswer)
        ),
        "index_versions": db.scalar(
            select(func.count()).select_from(IndexVersion)
        ),
        "index_pointers": db.scalar(
            select(func.count()).select_from(KnowledgeIndexPointer)
        ),
        "index_events": db.scalar(
            select(func.count()).select_from(KnowledgeIndexEvent)
        ),
    }


def test_parser_requires_explicit_database_and_credential_file():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--confirm-disposable-sqlite"])


@pytest.mark.parametrize(
    ("arguments", "expected_error"),
    [
        (
            [
                "--database-url",
                "sqlite:///handoff.db",
                "--credential-file",
                "credential.txt",
            ],
            "disposable_sqlite_confirmation_required",
        ),
        (
            [
                "--database-url",
                "postgresql://example.invalid/eduagent",
                "--confirm-disposable-sqlite",
                "--credential-file",
                "credential.txt",
            ],
            "database_url_must_be_sqlite",
        ),
    ],
)
def test_mutating_runtime_requires_confirmed_sqlite(
    arguments,
    expected_error,
):
    with pytest.raises(cli.HandoffRuntimeError) as exc_info:
        cli.run(_args(arguments))

    assert exc_info.value.code == expected_error


def test_same_name_account_without_handoff_marker_is_never_rotated(
    tmp_path,
):
    database_url = _database_url(tmp_path)
    _create_schema(database_url)
    credential_file = tmp_path / "credential.txt"
    original_password = "existing-account-only-2026!"
    requested_password = "must-not-be-applied-2026!"
    credential_file.write_text(requested_password, encoding="utf-8")
    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    try:
        with SessionLocal() as db:
            account = UserAccount(
                username="demo_admin",
                email="existing-owner@example.com",
                nickname="Existing owner",
                password_hash=hash_password(original_password),
                role="user",
                status="inactive",
            )
            db.add(account)
            db.commit()
            account_id = account.id
            original_hash = account.password_hash
            before_counts = _row_counts(db)

        with pytest.raises(cli.HandoffRuntimeError) as exc_info:
            cli.run(
                _args(
                    [
                        "--database-url",
                        database_url,
                        "--confirm-disposable-sqlite",
                        "--credential-file",
                        str(credential_file),
                    ]
                )
            )

        assert exc_info.value.code == (
            "nonempty_database_not_prepared_by_handoff_runtime"
        )
        with SessionLocal() as db:
            account = db.get(UserAccount, account_id)
            assert account is not None
            assert account.email == "existing-owner@example.com"
            assert account.nickname == "Existing owner"
            assert account.role == "user"
            assert account.status == "inactive"
            assert account.password_hash == original_hash
            assert verify_password(original_password, account.password_hash)
            assert not verify_password(requested_password, account.password_hash)
            assert _row_counts(db) == before_counts
    finally:
        engine.dispose()


def test_handoff_marker_does_not_authorize_a_partial_runtime_contract(
    tmp_path,
):
    database_url = _database_url(tmp_path)
    _create_schema(database_url)
    credential_file = tmp_path / "credential.txt"
    initial_password = "prepared-runtime-only-2026!"
    requested_password = "partial-runtime-must-not-rotate!"
    credential_file.write_text(initial_password, encoding="utf-8")
    argv = [
        "--database-url",
        database_url,
        "--confirm-disposable-sqlite",
        "--credential-file",
        str(credential_file),
    ]
    cli.run(_args(argv))

    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    try:
        with SessionLocal() as db:
            account = db.scalar(
                select(UserAccount).where(
                    UserAccount.username == "demo_student"
                )
            )
            assert account is not None
            account.email = "partial-owner@example.com"
            account.role = "admin"
            account.status = "inactive"
            db.commit()
            account_id = account.id
            original_hash = account.password_hash
            before_counts = _row_counts(db)

        credential_file.write_text(requested_password, encoding="utf-8")
        with pytest.raises(cli.HandoffRuntimeError) as exc_info:
            cli.run(_args(argv))

        assert exc_info.value.code == (
            "nonempty_database_not_prepared_by_handoff_runtime"
        )
        with SessionLocal() as db:
            account = db.get(UserAccount, account_id)
            assert account is not None
            assert account.email == "partial-owner@example.com"
            assert account.role == "admin"
            assert account.status == "inactive"
            assert account.password_hash == original_hash
            assert verify_password(initial_password, account.password_hash)
            assert not verify_password(requested_password, account.password_hash)
            assert _row_counts(db) == before_counts
    finally:
        engine.dispose()


def test_prepare_runtime_is_bom_safe_redacted_rotatable_and_idempotent(
    tmp_path,
    capsys,
):
    database_url = _database_url(tmp_path)
    _create_schema(database_url)
    credential_file = tmp_path / "credential.txt"
    first_password = "handoff-first-only-2026!"
    second_password = "handoff-rotated-only-2026!"
    credential_file.write_bytes(
        b"\xef\xbb\xbf" + first_password.encode("utf-8") + b"\r\n"
    )
    argv = [
        "--database-url",
        database_url,
        "--confirm-disposable-sqlite",
        "--credential-file",
        str(credential_file),
    ]

    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert len(captured.out.splitlines()) == 1
    first_summary = json.loads(captured.out)
    rendered = json.dumps(first_summary, ensure_ascii=False).lower()
    assert first_password.lower() not in rendered
    assert "password" not in rendered
    assert "hash" not in rendered
    assert first_summary["contract_version"] == "eduagent.handoff-runtime.v1"
    assert first_summary["status"] == "ready"
    assert first_summary["accounts"] == {
        "total": 5,
        "admin": 1,
        "user": 4,
        "usernames": sorted(EXPECTED_USERS),
    }
    assert first_summary["profiles"] == {"total": 4, "rag": 3}
    assert first_summary["rag_confirmed_goals"] == 3
    assert first_summary["knowledge_index"]["knowledge_base_id"] == (
        "eduagent-rag-demo"
    )
    assert first_summary["knowledge_index"]["data_scope"] == "formal"
    assert first_summary["knowledge_index"]["index_key"] == (
        "canonical-keyword"
    )
    assert first_summary["knowledge_index"]["validation_valid"] is True
    assert first_summary["knowledge_index"]["usable"] is True
    assert first_summary["external_dispatches"] == 0

    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    try:
        with SessionLocal() as db:
            users = db.scalars(select(UserAccount).order_by(UserAccount.id)).all()
            assert {user.username: user.role for user in users} == EXPECTED_USERS
            assert all(
                verify_password(first_password, user.password_hash)
                for user in users
            )
            first_user_ids = {user.username: user.id for user in users}
            first_counts = _row_counts(db)
            assert first_counts == {
                "users": 5,
                "profiles": 4,
                "goals": 4,
                "courses": 6,
                "tasks": 4,
                "questionnaires": 1,
                "index_versions": 1,
                "index_pointers": 1,
                "index_events": 1,
            }
            assert {
                course.title
                for course in db.scalars(
                    select(Course).where(
                        Course.user_id == first_user_ids["demo_student"]
                    )
                )
            } == {item["course"]["title"] for item in DEMO_COURSES}
            rag_ids = [first_user_ids[username] for username in RAG_USERS]
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(LearningGoal)
                    .where(
                        LearningGoal.user_id.in_(rag_ids),
                        LearningGoal.confirmed.is_(True),
                    )
                )
                == 3
            )
            status = KnowledgeLifecycleService(db).get_status(
                knowledge_base_id="eduagent-rag-demo",
                index_key="canonical-keyword",
                data_scope="formal",
                mark_drift=False,
            )
            assert status.active_index_version_id == first_summary[
                "knowledge_index"
            ]["active_index_version_id"]
            assert status.usable is True

        credential_file.write_bytes(
            b"\xef\xbb\xbf" + second_password.encode("utf-8") + b"\n"
        )
        second_summary = cli.run(_args(argv))

        with SessionLocal() as db:
            users = db.scalars(select(UserAccount).order_by(UserAccount.id)).all()
            assert {user.username: user.id for user in users} == first_user_ids
            assert all(
                verify_password(second_password, user.password_hash)
                for user in users
            )
            assert all(
                not verify_password(first_password, user.password_hash)
                for user in users
            )
            assert _row_counts(db) == first_counts
            assert second_summary["accounts"] == first_summary["accounts"]
            assert second_summary["profiles"] == first_summary["profiles"]
            assert second_summary["rag_confirmed_goals"] == 3
            assert second_summary["knowledge_index"][
                "active_index_version_id"
            ] == first_summary["knowledge_index"]["active_index_version_id"]
            assert second_summary["knowledge_index"]["build_reused"] is True
            second_rendered = json.dumps(
                second_summary,
                ensure_ascii=False,
            ).lower()
            assert second_password.lower() not in second_rendered
            assert "password" not in second_rendered
            assert "hash" not in second_rendered
    finally:
        engine.dispose()


def test_cli_errors_are_structured_and_do_not_echo_credentials(
    tmp_path,
    capsys,
):
    secret = "must-never-appear-in-cli-output"
    credential_file = tmp_path / "credential.txt"
    credential_file.write_text(secret, encoding="utf-8")

    exit_code = cli.main(
        [
            "--database-url",
            "postgresql://example.invalid/eduagent",
            "--confirm-disposable-sqlite",
            "--credential-file",
            str(credential_file),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert json.loads(captured.err) == {
        "status": "error",
        "error": "database_url_must_be_sqlite",
    }
    assert secret not in captured.err
    assert str(credential_file) not in captured.err
