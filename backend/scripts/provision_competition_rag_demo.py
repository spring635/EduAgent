"""Provision the isolated, local-only RAG competition demonstration fixture.

This utility intentionally creates only an audited demo knowledge-base release
and the three synthetic learner inputs.  It never creates a course, generation
task, agent trace, learning feedback, or Provider request.  Those records must
be produced by the later controlled demo runner.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.security import hash_password  # noqa: E402
from app.models.content_release import ContentRelease  # noqa: E402
from app.models.generation import LearningGoal  # noqa: E402
from app.models.profile import LearnerProfile  # noqa: E402
from app.models.user import UserAccount  # noqa: E402
from app.services.content_release_service import (  # noqa: E402
    publish_release,
    release_pointer_status,
)
from app.services.knowledge_evidence_identity import (  # noqa: E402
    compute_content_sha256,
)
from app.services.knowledge_lifecycle_service import (  # noqa: E402
    KnowledgeLifecycleError,
    KnowledgeLifecycleService,
)


COMPETITION_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
COMPETITION_MANIFEST_VERSION = "competition-rag-v1"
COMPETITION_DATA_SCOPE = "demo"
COMPETITION_INDEX_KEY = "competition-keyword-v1"
COMPETITION_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
COMPETITION_PROVISIONER_USERNAME = "competition_kb_provisioner_v1"
RUNTIME_BUNDLE_CONTRACT_VERSION = "eduagent.competition.runtime-source-map.v1"
RUNTIME_KNOWLEDGE_ROOT = (
    BACKEND_ROOT / "app" / "data" / "knowledge_base" / "competition_rag_v1"
)
RESOURCE_PACKAGE_ROOT = (
    REPOSITORY_ROOT / "docs" / "competition" / "resources" / "rag-main-sample-v1"
)
GUIDE_NAMES = (
    "01-rag-foundations-and-citations.md",
    "02-fastapi-rag-practice.md",
    "03-knowledge-base-operations.md",
    "04-evaluation-and-three-persona-acceptance.md",
)
GUIDE_SOURCE_VERSIONS = {
    guide_name: f"{COMPETITION_MANIFEST_VERSION}:{position:02d}"
    for position, guide_name in enumerate(GUIDE_NAMES, start=1)
}
_REQUIRED_TABLES = {
    "canonical_chunk",
    "content_release",
    "content_release_pointer",
    "document_version",
    "index_document_version",
    "index_version",
    "knowledge_document",
    "knowledge_index_pointer",
    "learner_profile",
    "learning_goal",
    "user_account",
}


class CompetitionProvisionError(RuntimeError):
    """Fail-closed competition fixture provisioning error."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Provision the local competition RAG KB and synthetic learner inputs. "
            "It never calls Provider, Embedding, Reranker, TTS, or the network."
        )
    )
    parser.add_argument(
        "--database-url",
        required=True,
        help="Explicit disposable SQLite URL, for example sqlite:///competition-demo.db",
    )
    parser.add_argument(
        "--fixture-password-file",
        required=True,
        help="Local ignored file containing the synthetic fixture account password.",
    )
    parser.add_argument(
        "--confirm-disposable-sqlite",
        action="store_true",
        help="Required acknowledgement before mutating a local SQLite database.",
    )
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    """Run against one explicit, already-migrated disposable SQLite database."""

    database_url = str(args.database_url or "").strip()
    if not database_url:
        raise ValueError("database_url_required")
    url = make_url(database_url)
    if not url.drivername.startswith("sqlite"):
        raise ValueError("competition_provision_requires_sqlite")
    if not bool(getattr(args, "confirm_disposable_sqlite", False)):
        raise ValueError("disposable_sqlite_confirmation_required")
    fixture_password = _read_fixture_password_file(args.fixture_password_file)

    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    try:
        with Session(engine, future=True) as db:
            result = provision_competition_rag_demo(
                db,
                fixture_password=fixture_password,
            )
            db.commit()
            return result
    except Exception:
        # The caller owns no partially committed lifecycle rows on failure.
        raise
    finally:
        engine.dispose()


def verify_competition_runtime_bundle(
    knowledge_root: str | Path | None = None,
    *,
    resource_root: str | Path | None = None,
) -> dict[str, Any]:
    """Verify the checked-in runtime mirror without writing DB state or dispatching.

    The result is deliberately safe for local preflight: it carries only public
    document identities and hashes, never a Provider credential or model output.
    """

    root = Path(knowledge_root or RUNTIME_KNOWLEDGE_ROOT).resolve()
    source_root = Path(resource_root or RESOURCE_PACKAGE_ROOT).resolve()
    runtime_manifest = _read_json(root / "manifest.json", "runtime_manifest_invalid")
    source_map = _read_json(
        root / "runtime_source_map.json", "runtime_source_map_invalid"
    )
    resource_manifest_path = source_root / "SOURCE_MANIFEST.json"
    try:
        resource_manifest_bytes = resource_manifest_path.read_bytes()
    except OSError as exc:
        raise CompetitionProvisionError("resource_manifest_unreadable") from exc
    resource_manifest = _parse_json_bytes(
        resource_manifest_bytes,
        "resource_manifest_invalid",
    )

    _assert_runtime_file_set(root)
    _assert_runtime_manifest(runtime_manifest)
    _assert_source_map(
        source_map,
        resource_manifest_sha256=hashlib.sha256(resource_manifest_bytes).hexdigest(),
    )
    original_hashes = _original_resource_hashes(resource_manifest)
    sources_by_path = _runtime_sources_by_path(runtime_manifest)
    mirrors = _mapping(source_map.get("mirrors"), "runtime_source_map_mirrors_invalid")

    documents: list[dict[str, str]] = []
    for guide_name in GUIDE_NAMES:
        mirror_path = root / guide_name
        mirror = _read_bytes(mirror_path, "runtime_source_unreadable")
        mirror_entry = _mapping(
            mirrors.get(guide_name), "runtime_source_map_entry_invalid"
        )
        resource_path = _required_text(
            mirror_entry.get("resource_path"), "runtime_resource_path_invalid"
        )
        if resource_path != f"original_chinese_guides/{guide_name}":
            raise CompetitionProvisionError("runtime_resource_path_invalid")
        if "source_snapshots" in resource_path.replace("\\", "/").split("/"):
            raise CompetitionProvisionError("runtime_source_snapshot_forbidden")
        expected_resource_hash = original_hashes.get(resource_path)
        mapped_resource_hash = _sha256(
            mirror_entry.get("resource_sha256"), "runtime_resource_hash_invalid"
        )
        if expected_resource_hash is None or mapped_resource_hash != expected_resource_hash:
            raise CompetitionProvisionError("runtime_resource_hash_mismatch")
        manifest_entry = sources_by_path[guide_name]
        expected_runtime_hash = _sha256(
            manifest_entry.get("source_sha256"), "runtime_source_hash_invalid"
        )
        actual_runtime_hash = compute_content_sha256(mirror.decode("utf-8"))
        if actual_runtime_hash != expected_runtime_hash:
            raise CompetitionProvisionError("runtime_source_hash_mismatch")
        source = _read_bytes(
            source_root / Path(resource_path), "runtime_resource_unreadable"
        )
        if hashlib.sha256(source).hexdigest() != expected_resource_hash:
            raise CompetitionProvisionError("runtime_resource_hash_mismatch")
        if mirror != source:
            raise CompetitionProvisionError("runtime_mirror_byte_mismatch")
        documents.append(
            {
                "source_path": guide_name,
                "source_sha256": expected_runtime_hash,
                "resource_sha256": expected_resource_hash,
            }
        )

    return {
        "contract_version": RUNTIME_BUNDLE_CONTRACT_VERSION,
        "knowledge_base_id": COMPETITION_KNOWLEDGE_BASE_ID,
        "manifest_version": COMPETITION_MANIFEST_VERSION,
        "resource_manifest_sha256": hashlib.sha256(resource_manifest_bytes).hexdigest(),
        "document_count": len(documents),
        "documents": documents,
    }


def validate_runtime_knowledge_base(
    knowledge_root: str | Path | None = None,
) -> dict[str, Any]:
    """Compatibility alias used by focused fixture tests and local tooling."""

    return verify_competition_runtime_bundle(knowledge_root)


def copy_runtime_knowledge_base(destination: str | Path) -> Path:
    """Copy only the verified runtime mirror for isolated test databases."""

    destination_path = Path(destination)
    if destination_path.exists():
        raise CompetitionProvisionError("runtime_copy_destination_exists")
    shutil.copytree(RUNTIME_KNOWLEDGE_ROOT, destination_path)
    return destination_path


def provision_competition_rag_demo(
    db: Session,
    *,
    fixture_password: str,
    knowledge_root: str | Path | None = None,
) -> dict[str, Any]:
    """Provision one exact demo release and three synthetic input profiles.

    This function owns a savepoint but never commits the caller's transaction.
    It therefore remains safe to use from the CLI and deterministic integration
    tests while preserving all-or-nothing semantics for this fixture.
    """

    password = str(fixture_password or "").strip()
    if not password:
        raise CompetitionProvisionError("fixture_password_required")
    root = Path(knowledge_root or RUNTIME_KNOWLEDGE_ROOT).resolve()
    bundle = verify_competition_runtime_bundle(root)
    _assert_schema_ready(db)
    definitions = _load_synthetic_profiles()

    try:
        with db.begin_nested():
            provisioner = _upsert_provisioner(db)
            lifecycle = KnowledgeLifecycleService(db)
            bootstrap = lifecycle.bootstrap_legacy_manifest(
                root,
                data_scope=COMPETITION_DATA_SCOPE,
                execution_mode="human_authored",
                provider_role="parser",
            )
            if (
                bootstrap.knowledge_base_id != COMPETITION_KNOWLEDGE_BASE_ID
                or bootstrap.knowledge_base_version != COMPETITION_MANIFEST_VERSION
            ):
                raise CompetitionProvisionError("competition_knowledge_identity_mismatch")
            build = lifecycle.build_index(
                COMPETITION_KNOWLEDGE_BASE_ID,
                index_key=COMPETITION_INDEX_KEY,
                data_scope=COMPETITION_DATA_SCOPE,
                execution_mode="offline_rule",
                provider_role="none",
                build_request_key=COMPETITION_MANIFEST_VERSION,
            )
            validation = lifecycle.validate_index(build.index_version_id)
            if not validation.valid:
                raise CompetitionProvisionError(
                    validation.failure_code or "competition_index_validation_failed"
                )
            status = lifecycle.get_status(
                knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
                data_scope=COMPETITION_DATA_SCOPE,
                index_key=COMPETITION_INDEX_KEY,
                mark_drift=False,
            )
            if status.active_index_version_id is None:
                lifecycle.activate_index(
                    knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
                    index_version_id=build.index_version_id,
                    expected_revision=status.pointer_revision,
                    index_key=COMPETITION_INDEX_KEY,
                    data_scope=COMPETITION_DATA_SCOPE,
                    reason_code="competition_rag_demo_initial_activation",
                )
            elif status.active_index_version_id != build.index_version_id:
                raise CompetitionProvisionError("competition_index_pointer_conflict")

            release = _ensure_demo_release(
                db,
                actor_user_id=provisioner.id,
                index_version_id=build.index_version_id,
            )
            synthetic_profiles = [
                _upsert_synthetic_profile(
                    db,
                    definition=definition,
                    fixture_password=password,
                )
                for definition in definitions
            ]
    except KnowledgeLifecycleError as exc:
        raise CompetitionProvisionError(str(exc)) from exc

    return {
        "contract_version": "eduagent.competition.provision.v1",
        "knowledge_base_id": COMPETITION_KNOWLEDGE_BASE_ID,
        "knowledge_base_version": COMPETITION_MANIFEST_VERSION,
        "data_scope": COMPETITION_DATA_SCOPE,
        "index_key": COMPETITION_INDEX_KEY,
        "index_version_id": build.index_version_id,
        "index_reused": build.reused,
        "runtime_bundle": bundle,
        "release": release,
        "synthetic_profiles": synthetic_profiles,
        "external_dispatches": 0,
    }


def _assert_runtime_file_set(root: Path) -> None:
    if not root.is_dir():
        raise CompetitionProvisionError("runtime_knowledge_root_missing")
    actual_files = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
    }
    allowed_files = {"manifest.json", "runtime_source_map.json", *GUIDE_NAMES}
    if actual_files != allowed_files:
        raise CompetitionProvisionError("runtime_file_set_invalid")


def _assert_runtime_manifest(manifest: Mapping[str, Any]) -> None:
    if manifest.get("contract_version") != "phase6.evidence.v1":
        raise CompetitionProvisionError("runtime_manifest_contract_invalid")
    if manifest.get("knowledge_base_id") != COMPETITION_KNOWLEDGE_BASE_ID:
        raise CompetitionProvisionError("runtime_manifest_identity_invalid")
    if manifest.get("manifest_version") != COMPETITION_MANIFEST_VERSION:
        raise CompetitionProvisionError("runtime_manifest_version_invalid")
    if manifest.get("parser_version") != "markdown-heading-v2":
        raise CompetitionProvisionError("runtime_manifest_parser_invalid")


def _assert_source_map(
    source_map: Mapping[str, Any],
    *,
    resource_manifest_sha256: str,
) -> None:
    if source_map.get("contract_version") != RUNTIME_BUNDLE_CONTRACT_VERSION:
        raise CompetitionProvisionError("runtime_source_map_contract_invalid")
    if source_map.get("knowledge_base_id") != COMPETITION_KNOWLEDGE_BASE_ID:
        raise CompetitionProvisionError("runtime_source_map_identity_invalid")
    if source_map.get("manifest_version") != COMPETITION_MANIFEST_VERSION:
        raise CompetitionProvisionError("runtime_source_map_version_invalid")
    if source_map.get("resource_package_path") != (
        "docs/competition/resources/rag-main-sample-v1"
    ):
        raise CompetitionProvisionError("runtime_source_map_resource_path_invalid")
    if source_map.get("resource_manifest_path") != "SOURCE_MANIFEST.json":
        raise CompetitionProvisionError("runtime_source_map_manifest_path_invalid")
    stored_hash = _sha256(
        source_map.get("resource_manifest_sha256"),
        "runtime_source_map_manifest_hash_invalid",
    )
    if stored_hash != resource_manifest_sha256:
        raise CompetitionProvisionError("runtime_source_map_manifest_hash_mismatch")


def _runtime_sources_by_path(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    raw_sources = manifest.get("sources")
    if not isinstance(raw_sources, list):
        raise CompetitionProvisionError("runtime_manifest_sources_invalid")
    sources: dict[str, Mapping[str, Any]] = {}
    for item in raw_sources:
        entry = _mapping(item, "runtime_manifest_source_invalid")
        source_path = _required_text(
            entry.get("source_path"), "runtime_manifest_source_path_invalid"
        )
        if source_path in sources:
            raise CompetitionProvisionError("runtime_manifest_source_duplicate")
        sources[source_path] = entry
    if set(sources) != set(GUIDE_NAMES):
        raise CompetitionProvisionError("runtime_manifest_source_set_invalid")
    for source_path, expected_source_version in GUIDE_SOURCE_VERSIONS.items():
        source_version = _required_text(
            sources[source_path].get("source_version"),
            "runtime_manifest_source_version_invalid",
        )
        if source_version != expected_source_version:
            raise CompetitionProvisionError("runtime_manifest_source_version_invalid")
    return sources


def _original_resource_hashes(resource_manifest: Mapping[str, Any]) -> dict[str, str]:
    raw_documents = resource_manifest.get("original_project_documents")
    if not isinstance(raw_documents, list):
        raise CompetitionProvisionError("resource_manifest_documents_invalid")
    hashes: dict[str, str] = {}
    for item in raw_documents:
        entry = _mapping(item, "resource_manifest_document_invalid")
        path = _required_text(entry.get("path"), "resource_manifest_document_path_invalid")
        hashes[path] = _sha256(
            entry.get("local_sha256"), "resource_manifest_document_hash_invalid"
        )
    expected_paths = {f"original_chinese_guides/{name}" for name in GUIDE_NAMES}
    if set(hashes) != expected_paths:
        raise CompetitionProvisionError("resource_manifest_document_set_invalid")
    return hashes


def _assert_schema_ready(db: Session) -> None:
    table_names = set(inspect(db.get_bind()).get_table_names())
    missing = _REQUIRED_TABLES - table_names
    if missing:
        raise CompetitionProvisionError("competition_provision_schema_unavailable")


def _upsert_provisioner(db: Session) -> UserAccount:
    user = db.scalar(
        select(UserAccount).where(
            UserAccount.username == COMPETITION_PROVISIONER_USERNAME
        )
    )
    if user is None:
        user = UserAccount(
            username=COMPETITION_PROVISIONER_USERNAME,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            nickname="比赛资料包初始化账户",
            role="admin",
            status="active",
        )
        db.add(user)
        db.flush()
        return user
    if user.role != "admin" or user.status != "active":
        raise CompetitionProvisionError("competition_provisioner_identity_conflict")
    return user


def _ensure_demo_release(
    db: Session,
    *,
    actor_user_id: int,
    index_version_id: int,
) -> dict[str, Any]:
    pointer = release_pointer_status(
        db,
        knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
        data_scope=COMPETITION_DATA_SCOPE,
    )
    active_release_id = pointer["active_release_id"]
    if active_release_id is None:
        return publish_release(
            db,
            actor_user_id=actor_user_id,
            knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
            data_scope=COMPETITION_DATA_SCOPE,
            index_version_id=index_version_id,
            knowledge_base_version=COMPETITION_MANIFEST_VERSION,
            expected_revision=int(pointer["pointer_revision"]),
            execution_mode="offline_rule",
            provider_role="none",
            note=(
                "competition-local synthetic-profile fixture; "
                "not a formal knowledge release"
            ),
        )
    release = db.get(ContentRelease, int(active_release_id))
    if (
        release is None
        or release.status != "published"
        or release.knowledge_base_id != COMPETITION_KNOWLEDGE_BASE_ID
        or release.data_scope != COMPETITION_DATA_SCOPE
        or release.knowledge_base_version != COMPETITION_MANIFEST_VERSION
        or release.index_version_id != index_version_id
    ):
        raise CompetitionProvisionError("competition_release_pointer_conflict")
    return {
        "id": release.id,
        "release_key": release.release_key,
        "knowledge_base_id": release.knowledge_base_id,
        "knowledge_base_version": release.knowledge_base_version,
        "release_revision": release.release_revision,
        "index_version_id": release.index_version_id,
        "data_scope": release.data_scope,
        "status": release.status,
        "is_active": True,
        "pointer_revision": pointer["pointer_revision"],
        "execution_mode": release.execution_mode,
        "provider_role": release.provider_role,
    }


def _load_synthetic_profiles() -> list[Mapping[str, Any]]:
    raw = _read_json(
        RESOURCE_PACKAGE_ROOT / "synthetic_profiles" / "profiles.json",
        "synthetic_profiles_invalid",
    )
    if raw.get("contract_version") != "eduagent.competition.synthetic-profiles.v1":
        raise CompetitionProvisionError("synthetic_profiles_contract_invalid")
    if raw.get("data_classification") != "synthetic_only":
        raise CompetitionProvisionError("synthetic_profiles_not_synthetic")
    profiles = raw.get("profiles")
    if not isinstance(profiles, list) or len(profiles) != 3:
        raise CompetitionProvisionError("synthetic_profiles_count_invalid")
    definitions = [_mapping(item, "synthetic_profile_invalid") for item in profiles]
    profile_ids = {
        _required_text(item.get("profile_id"), "synthetic_profile_id_invalid")
        for item in definitions
    }
    if len(profile_ids) != 3:
        raise CompetitionProvisionError("synthetic_profile_id_duplicate")
    return definitions


def _upsert_synthetic_profile(
    db: Session,
    *,
    definition: Mapping[str, Any],
    fixture_password: str,
) -> dict[str, Any]:
    profile_id = _required_text(
        definition.get("profile_id"), "synthetic_profile_id_invalid"
    )
    persona = _required_text(definition.get("persona"), "synthetic_profile_persona_invalid")
    label = _required_text(
        definition.get("display_label"), "synthetic_profile_label_invalid"
    )
    learning_goal = _required_text(
        definition.get("learning_goal"), "synthetic_profile_goal_invalid"
    )
    preferences = _mapping(
        definition.get("resource_preferences"), "synthetic_profile_preferences_invalid"
    )
    difficulty = _required_text(
        preferences.get("difficulty"), "synthetic_profile_difficulty_invalid"
    )
    username = f"competition_{persona}_v1"
    user = db.scalar(select(UserAccount).where(UserAccount.username == username))
    if user is None:
        user = UserAccount(
            username=username,
            password_hash=hash_password(fixture_password),
            nickname=label,
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        profile = LearnerProfile(user_id=user.id)
        db.add(profile)
    else:
        if user.role != "user" or user.status != "active":
            raise CompetitionProvisionError("synthetic_fixture_user_conflict")
        profile = db.scalar(
            select(LearnerProfile).where(LearnerProfile.user_id == user.id)
        )
        if profile is None or not _is_owned_synthetic_profile(profile, profile_id):
            raise CompetitionProvisionError("synthetic_fixture_profile_conflict")

    _apply_synthetic_profile(
        profile,
        definition=definition,
        profile_id=profile_id,
        persona=persona,
        learning_goal=learning_goal,
        difficulty=difficulty,
    )
    db.flush()
    goal = _upsert_synthetic_goal(
        db,
        user_id=user.id,
        learning_goal=learning_goal,
        target_depth=difficulty,
    )
    return {
        "fixture_profile_id": profile_id,
        "persona": persona,
        "username": username,
        "user_id": user.id,
        "profile_id": profile.id,
        "learning_goal_id": goal.id,
        "data_classification": "synthetic_only",
        "profile_source": "seed",
    }


def _is_owned_synthetic_profile(profile: LearnerProfile, profile_id: str) -> bool:
    preference = profile.learning_preference
    metadata = preference.get("_profile_meta") if isinstance(preference, Mapping) else None
    return bool(
        profile.profile_source == "seed"
        and isinstance(metadata, Mapping)
        and metadata.get("fixture_family") == COMPETITION_FIXTURE_FAMILY
        and metadata.get("fixture_profile_id") == profile_id
        and metadata.get("fixture_version") == COMPETITION_MANIFEST_VERSION
        and metadata.get("competition_synthetic_fixture") is True
    )


def _apply_synthetic_profile(
    profile: LearnerProfile,
    *,
    definition: Mapping[str, Any],
    profile_id: str,
    persona: str,
    learning_goal: str,
    difficulty: str,
) -> None:
    prior_knowledge = _mapping(
        definition.get("prior_knowledge"), "synthetic_profile_prior_knowledge_invalid"
    )
    preferences = _mapping(
        definition.get("resource_preferences"), "synthetic_profile_preferences_invalid"
    )
    target_points = _string_list(
        definition.get("target_knowledge_points"), "synthetic_profile_points_invalid"
    )
    constraints = _string_list(
        definition.get("constraints"), "synthetic_profile_constraints_invalid"
    )
    format_order = _string_list(
        preferences.get("format_order"), "synthetic_profile_format_order_invalid"
    )
    profile.education_level = "competition_synthetic"
    profile.major = persona
    profile.grade = "synthetic_fixture"
    profile.skill_tags = target_points
    profile.project_experience = json.dumps(
        dict(prior_knowledge), ensure_ascii=False, sort_keys=True
    )
    profile.learning_goal = learning_goal
    profile.target_level = difficulty
    profile.learning_preference = {
        "format_order": format_order,
        "estimated_session_minutes": preferences.get("estimated_session_minutes"),
        "constraints": constraints,
        "feedback_rule": str(definition.get("feedback_rule") or "").strip(),
        "_profile_meta": {
            "fixture_family": COMPETITION_FIXTURE_FAMILY,
            "fixture_profile_id": profile_id,
            "fixture_version": COMPETITION_MANIFEST_VERSION,
            "competition_synthetic_fixture": True,
            "data_classification": "synthetic_only",
        },
    }
    profile.weekly_time = "competition_synthetic"
    profile.current_level = difficulty
    profile.ability_scores = dict(prior_knowledge)
    profile.weak_points = target_points
    profile.strong_points = ["synthetic_fixture_not_measured"]
    profile.recommended_difficulty = difficulty
    # ``seed`` is an existing, explicitly recognized source value.  The
    # metadata above preserves the narrower synthetic-fixture provenance.
    profile.profile_source = "seed"


def _upsert_synthetic_goal(
    db: Session,
    *,
    user_id: int,
    learning_goal: str,
    target_depth: str,
) -> LearningGoal:
    goals = list(
        db.scalars(
            select(LearningGoal).where(
                LearningGoal.user_id == user_id,
                LearningGoal.raw_input == learning_goal,
            )
        )
    )
    if len(goals) > 1:
        raise CompetitionProvisionError("synthetic_fixture_goal_duplicate")
    goal = goals[0] if goals else LearningGoal(user_id=user_id, raw_input=learning_goal)
    if not goals:
        db.add(goal)
    goal.domain = "RAG 知识工程"
    goal.topic = "RAG"
    goal.target_depth = target_depth
    goal.intent_type = "competition_synthetic_fixture"
    goal.clarification_needed = False
    goal.clarification_questions = []
    goal.clarification_answers = {}
    goal.confirmed = True
    db.flush()
    return goal


def _read_fixture_password_file(value: str | Path) -> str:
    try:
        password = Path(value).read_text(encoding="utf-8-sig").strip()
    except OSError as exc:
        raise CompetitionProvisionError("fixture_password_file_unreadable") from exc
    if not password:
        raise CompetitionProvisionError("fixture_password_file_empty")
    return password


def _read_json(path: Path, error_code: str) -> Mapping[str, Any]:
    return _parse_json_bytes(_read_bytes(path, error_code), error_code)


def _parse_json_bytes(value: bytes, error_code: str) -> Mapping[str, Any]:
    try:
        parsed = json.loads(value.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CompetitionProvisionError(error_code) from exc
    return _mapping(parsed, error_code)


def _read_bytes(path: Path, error_code: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise CompetitionProvisionError(error_code) from exc


def _mapping(value: Any, error_code: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CompetitionProvisionError(error_code)
    return value


def _required_text(value: Any, error_code: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise CompetitionProvisionError(error_code)
    return normalized


def _sha256(value: Any, error_code: str) -> str:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        raise CompetitionProvisionError(error_code)
    return normalized


def _string_list(value: Any, error_code: str) -> list[str]:
    if not isinstance(value, list):
        raise CompetitionProvisionError(error_code)
    values = [str(item or "").strip() for item in value]
    if not values or any(not item for item in values):
        raise CompetitionProvisionError(error_code)
    return values


def main() -> int:
    args = build_parser().parse_args()
    result = run(args)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
