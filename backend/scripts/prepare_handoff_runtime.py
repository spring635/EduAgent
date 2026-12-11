from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, func, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.data.rag_demo_profiles import SEED_FAMILY, SEED_VERSION  # noqa: E402
from app.models.generation import LearningGoal  # noqa: E402
from app.models.knowledge import KnowledgeIndexEvent  # noqa: E402
from app.models.profile import LearnerProfile  # noqa: E402
from app.models.user import UserAccount  # noqa: E402
from app.services.knowledge_lifecycle_service import (  # noqa: E402
    KnowledgeLifecycleService,
)
from app.services.rag_demo_seed_service import (  # noqa: E402
    profile_seed_metadata,
    seed_rag_demo_profiles,
)
from scripts import seed_demo_data  # noqa: E402


CONTRACT_VERSION = "eduagent.handoff-runtime.v1"
KNOWLEDGE_BASE_ID = "eduagent-rag-demo"
DATA_SCOPE = "formal"
INDEX_KEY = "canonical-keyword"
BUILD_REQUEST_KEY = "handoff-runtime-v1"
HANDOFF_MARKER_REASON_CODE = "handoff_runtime_prepare"
KNOWLEDGE_ROOT = BASE_DIR / "app" / "data" / "knowledge_base"

EXPECTED_USER_ROLES = {
    "demo_admin": "admin",
    "demo_student": "user",
    "demo_rag_beginner": "user",
    "demo_rag_developer": "user",
    "demo_rag_operator": "user",
}
RAG_USERNAMES = {
    "beginner": "demo_rag_beginner",
    "backend_developer": "demo_rag_developer",
    "knowledge_operator": "demo_rag_operator",
}
REQUIRED_TABLES = {
    "agent_log",
    "canonical_chunk",
    "course",
    "course_slide",
    "course_test_item",
    "document_version",
    "generation_task",
    "index_document_version",
    "index_version",
    "knowledge_document",
    "knowledge_index_event",
    "knowledge_index_pointer",
    "learner_profile",
    "learning_goal",
    "learning_path",
    "learning_record",
    "practice_guide",
    "profile_update_log",
    "questionnaire_answer",
    "review_report",
    "user_account",
    "user_course",
}


class HandoffRuntimeError(RuntimeError):
    """A stable, credential-safe error intended for CLI JSON output."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare the offline EduAgent handoff runtime in an explicitly "
            "confirmed disposable SQLite database. No Provider or network "
            "dispatch is performed."
        )
    )
    parser.add_argument(
        "--database-url",
        required=True,
        help="Explicit file-backed SQLite URL, for example sqlite:///data/eduagent.db",
    )
    parser.add_argument(
        "--confirm-disposable-sqlite",
        action="store_true",
        help=(
            "Confirms that the SQLite target is disposable and may receive "
            "demo accounts, Seed fixtures, and a keyword index."
        ),
    )
    parser.add_argument(
        "--credential-file",
        required=True,
        help=(
            "UTF-8 or UTF-8-BOM single-line file containing the shared "
            "temporary password. Its contents are never printed."
        ),
    )
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    if not args.confirm_disposable_sqlite:
        raise HandoffRuntimeError(
            "disposable_sqlite_confirmation_required"
        )
    url = _sqlite_url(args.database_url)
    password = _read_credential(Path(args.credential_file))
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(
        dbapi_connection,
        _connection_record,
    ) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    try:
        _require_schema(engine)
        with Session(engine) as db:
            _require_safe_account_boundary(db)
            index_summary = _prepare_keyword_index(db)
            seed_summary = _seed_demo_runtime(db, password=password)
            summary = _verification_summary(
                db,
                index_summary=index_summary,
                seed_summary=seed_summary,
            )
            db.commit()
            return summary
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = run(args)
    except HandoffRuntimeError as exc:
        _write_json(
            {"status": "error", "error": exc.code},
            stream=sys.stderr,
        )
        return 2
    except Exception:
        # Never serialize exception text: database libraries and seed helpers
        # are not part of the public redaction contract.
        _write_json(
            {"status": "error", "error": "handoff_runtime_prepare_failed"},
            stream=sys.stderr,
        )
        return 1

    _write_json(summary, stream=sys.stdout)
    return 0


def _sqlite_url(raw_url: str):
    try:
        url = make_url(raw_url)
    except (ArgumentError, TypeError, ValueError) as exc:
        raise HandoffRuntimeError("database_url_invalid") from exc
    if url.get_backend_name() != "sqlite":
        raise HandoffRuntimeError("database_url_must_be_sqlite")
    if not str(url.database or "").strip() or url.database == ":memory:":
        raise HandoffRuntimeError("file_backed_sqlite_required")
    return url


def _read_credential(path: Path) -> str:
    try:
        raw_value = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise HandoffRuntimeError("credential_file_unreadable") from exc

    if raw_value.endswith("\r\n"):
        value = raw_value[:-2]
    elif raw_value.endswith(("\r", "\n")):
        value = raw_value[:-1]
    else:
        value = raw_value
    if not value.strip() or "\r" in value or "\n" in value:
        raise HandoffRuntimeError("credential_file_must_contain_one_value")
    if len(value.encode("utf-8")) > 72:
        raise HandoffRuntimeError("credential_exceeds_bcrypt_limit")
    return value


def _require_schema(engine) -> None:
    available = set(inspect(engine).get_table_names())
    if not REQUIRED_TABLES.issubset(available):
        raise HandoffRuntimeError("database_schema_not_ready")


def _require_safe_account_boundary(db: Session) -> None:
    users = list(
        db.scalars(select(UserAccount).order_by(UserAccount.username)).all()
    )
    if not users:
        return
    if not _is_complete_prepared_runtime(db, users=users):
        raise HandoffRuntimeError(
            "nonempty_database_not_prepared_by_handoff_runtime"
        )


def _is_complete_prepared_runtime(
    db: Session,
    *,
    users: list[UserAccount],
) -> bool:
    observed_roles = {user.username: user.role for user in users}
    if observed_roles != EXPECTED_USER_ROLES:
        return False
    if any(user.status != "active" for user in users):
        return False

    user_by_name = {user.username: user for user in users}
    profiles = list(db.scalars(select(LearnerProfile)).all())
    if len(profiles) != 4:
        return False
    profile_by_user_id = {profile.user_id: profile for profile in profiles}
    expected_profile_names = set(EXPECTED_USER_ROLES) - {"demo_admin"}
    if {
        user_by_name[name].id for name in expected_profile_names
    } != set(profile_by_user_id):
        return False

    for seed_key, username in RAG_USERNAMES.items():
        profile = profile_by_user_id[user_by_name[username].id]
        if profile.profile_source != "seed":
            return False
        if profile_seed_metadata(profile) != {
            "seed_family": SEED_FAMILY,
            "seed_key": seed_key,
            "seed_version": SEED_VERSION,
        }:
            return False

    rag_user_ids = {
        user_by_name[username].id for username in RAG_USERNAMES.values()
    }
    confirmed_goals = list(
        db.scalars(
            select(LearningGoal).where(
                LearningGoal.user_id.in_(rag_user_ids),
                LearningGoal.confirmed.is_(True),
            )
        ).all()
    )
    if (
        len(confirmed_goals) != 3
        or {goal.user_id for goal in confirmed_goals} != rag_user_ids
    ):
        return False

    status = KnowledgeLifecycleService(db).get_status(
        knowledge_base_id=KNOWLEDGE_BASE_ID,
        index_key=INDEX_KEY,
        data_scope=DATA_SCOPE,
        mark_drift=False,
    )
    return bool(
        status.active_index_version_id is not None
        and status.usable
        and _has_current_handoff_marker(db, status=status)
    )


def _has_current_handoff_marker(db: Session, *, status: Any) -> bool:
    if status.active_index_version_id is None:
        return False
    marker_id = db.scalar(
        select(KnowledgeIndexEvent.id)
        .where(
            KnowledgeIndexEvent.knowledge_base_id == KNOWLEDGE_BASE_ID,
            KnowledgeIndexEvent.data_scope == DATA_SCOPE,
            KnowledgeIndexEvent.index_key == INDEX_KEY,
            KnowledgeIndexEvent.event_type == "activated",
            KnowledgeIndexEvent.to_index_version_id
            == status.active_index_version_id,
            KnowledgeIndexEvent.to_revision == status.pointer_revision,
            KnowledgeIndexEvent.reason_code == HANDOFF_MARKER_REASON_CODE,
        )
        .limit(1)
    )
    return marker_id is not None


def _prepare_keyword_index(db: Session) -> dict[str, Any]:
    service = KnowledgeLifecycleService(db)
    bootstrap = service.bootstrap_legacy_manifest(
        KNOWLEDGE_ROOT,
        data_scope=DATA_SCOPE,
    )
    if bootstrap.knowledge_base_id != KNOWLEDGE_BASE_ID:
        raise HandoffRuntimeError("knowledge_base_identity_mismatch")

    build = service.build_index(
        KNOWLEDGE_BASE_ID,
        index_key=INDEX_KEY,
        data_scope=DATA_SCOPE,
        execution_mode="offline_rule",
        provider_role="none",
        build_request_key=BUILD_REQUEST_KEY,
    )
    validation = service.validate_index(build.index_version_id)
    if not validation.valid:
        raise HandoffRuntimeError("knowledge_index_validation_failed")

    status = service.get_status(
        knowledge_base_id=KNOWLEDGE_BASE_ID,
        index_key=INDEX_KEY,
        data_scope=DATA_SCOPE,
        mark_drift=False,
    )
    if (
        status.active_index_version_id != build.index_version_id
        or not _has_current_handoff_marker(db, status=status)
    ):
        service.activate_index(
            knowledge_base_id=KNOWLEDGE_BASE_ID,
            index_version_id=build.index_version_id,
            expected_revision=status.pointer_revision,
            index_key=INDEX_KEY,
            data_scope=DATA_SCOPE,
            reason_code=HANDOFF_MARKER_REASON_CODE,
        )

    active = service.get_status(
        knowledge_base_id=KNOWLEDGE_BASE_ID,
        index_key=INDEX_KEY,
        data_scope=DATA_SCOPE,
        mark_drift=False,
    )
    if (
        active.active_index_version_id != build.index_version_id
        or not active.usable
    ):
        raise HandoffRuntimeError("knowledge_index_not_usable")

    return {
        "knowledge_base_id": KNOWLEDGE_BASE_ID,
        "data_scope": DATA_SCOPE,
        "index_key": INDEX_KEY,
        "active_index_version_id": active.active_index_version_id,
        "bootstrap_chunk_count": bootstrap.chunk_count,
        "build_reused": build.reused,
        "validation_valid": validation.valid,
        "usable": active.usable,
    }


def _seed_demo_runtime(
    db: Session,
    *,
    password: str,
) -> dict[str, Any]:
    student_payload = dict(seed_demo_data.DEMO_STUDENT)
    student_payload["password"] = password
    admin_payload = dict(seed_demo_data.DEMO_ADMIN)
    admin_payload["password"] = password

    student = seed_demo_data.upsert_user(db, student_payload)
    seed_demo_data.upsert_user(db, admin_payload)
    courses = [
        seed_demo_data.upsert_demo_course(db, student.id, item)
        for item in seed_demo_data.DEMO_COURSES
    ]
    profile = seed_demo_data.upsert_demo_profile(db, student.id)
    seed_demo_data.sync_learning_records(db, student.id, courses)
    if courses:
        seed_demo_data.upsert_phase_seven_traceability(
            db,
            user_id=student.id,
            profile_id=profile.id,
            course=courses[0],
        )

    rag_bundles = seed_rag_demo_profiles(
        db,
        enabled=True,
        usernames=RAG_USERNAMES,
        password=password,
        knowledge_root=KNOWLEDGE_ROOT,
    )
    return {
        "legacy": {
            "accounts": 2,
            "courses": len(courses),
        },
        "rag_profiles": [bundle["seed_key"] for bundle in rag_bundles],
    }


def _verification_summary(
    db: Session,
    *,
    index_summary: dict[str, Any],
    seed_summary: dict[str, Any],
) -> dict[str, Any]:
    users = list(
        db.scalars(select(UserAccount).order_by(UserAccount.username)).all()
    )
    observed_roles = {user.username: user.role for user in users}
    if observed_roles != EXPECTED_USER_ROLES:
        raise HandoffRuntimeError("account_contract_not_satisfied")
    if any(user.status != "active" for user in users):
        raise HandoffRuntimeError("account_contract_not_satisfied")

    profiles = list(db.scalars(select(LearnerProfile)).all())
    expected_profile_usernames = set(EXPECTED_USER_ROLES) - {"demo_admin"}
    user_id_to_name = {user.id: user.username for user in users}
    profile_usernames = {
        user_id_to_name.get(profile.user_id) for profile in profiles
    }
    if (
        len(profiles) != 4
        or profile_usernames != expected_profile_usernames
    ):
        raise HandoffRuntimeError("profile_contract_not_satisfied")

    rag_user_ids = {
        user.id for user in users if user.username in set(RAG_USERNAMES.values())
    }
    rag_profile_count = sum(
        profile.user_id in rag_user_ids for profile in profiles
    )
    confirmed_goal_count = int(
        db.scalar(
            select(func.count())
            .select_from(LearningGoal)
            .where(
                LearningGoal.user_id.in_(rag_user_ids),
                LearningGoal.confirmed.is_(True),
            )
        )
        or 0
    )
    if rag_profile_count != 3 or confirmed_goal_count != 3:
        raise HandoffRuntimeError("rag_profile_contract_not_satisfied")

    active = KnowledgeLifecycleService(db).get_status(
        knowledge_base_id=KNOWLEDGE_BASE_ID,
        index_key=INDEX_KEY,
        data_scope=DATA_SCOPE,
        mark_drift=False,
    )
    if (
        active.active_index_version_id
        != index_summary["active_index_version_id"]
        or not active.usable
    ):
        raise HandoffRuntimeError("knowledge_index_not_usable")

    return {
        "contract_version": CONTRACT_VERSION,
        "status": "ready",
        "accounts": {
            "total": len(users),
            "admin": sum(user.role == "admin" for user in users),
            "user": sum(user.role == "user" for user in users),
            "usernames": sorted(observed_roles),
        },
        "profiles": {
            "total": len(profiles),
            "rag": rag_profile_count,
        },
        "rag_confirmed_goals": confirmed_goal_count,
        "knowledge_index": index_summary,
        "seed": seed_summary,
        "external_dispatches": 0,
    }


def _write_json(value: dict[str, Any], *, stream) -> None:
    print(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
        file=stream,
    )


if __name__ == "__main__":
    raise SystemExit(main())
