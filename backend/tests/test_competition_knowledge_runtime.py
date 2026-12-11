from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.services.knowledge_lifecycle_service import (
    KnowledgeLifecycleError,
    KnowledgeLifecycleService,
)
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.knowledge_runtime_service import database_knowledge_authority


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RESOURCE_ROOT = (
    REPOSITORY_ROOT
    / "docs"
    / "competition"
    / "resources"
    / "rag-main-sample-v1"
)
RUNTIME_ROOT = (
    REPOSITORY_ROOT
    / "backend"
    / "app"
    / "data"
    / "knowledge_base"
    / "competition_rag_v1"
)
GUIDE_NAMES = (
    "01-rag-foundations-and-citations.md",
    "02-fastapi-rag-practice.md",
    "03-knowledge-base-operations.md",
    "04-evaluation-and-three-persona-acceptance.md",
)


def test_competition_runtime_mirrors_only_original_chinese_guides() -> None:
    """The live KB must stay byte-identical to the four project-authored guides."""

    manifest = json.loads((RUNTIME_ROOT / "manifest.json").read_text(encoding="utf-8"))
    source_map = json.loads(
        (RUNTIME_ROOT / "runtime_source_map.json").read_text(encoding="utf-8")
    )

    assert manifest["knowledge_base_id"] == "eduagent-competition-rag-demo"
    assert manifest["manifest_version"] == "competition-rag-v1"
    assert {item["source_path"] for item in manifest["sources"]} == set(GUIDE_NAMES)
    assert {path.name for path in RUNTIME_ROOT.rglob("*.md")} == set(GUIDE_NAMES)
    assert not (RUNTIME_ROOT / "source_snapshots").exists()

    resource_manifest_sha256 = hashlib.sha256(
        (RESOURCE_ROOT / "SOURCE_MANIFEST.json").read_bytes()
    ).hexdigest()
    resource_manifest = json.loads(
        (RESOURCE_ROOT / "SOURCE_MANIFEST.json").read_text(encoding="utf-8")
    )
    assert resource_manifest["runtime_import_status"] == "runtime_mirror_present"
    assert resource_manifest["runtime_mirror"] == {
        "status": "present",
        "path": "backend/app/data/knowledge_base/competition_rag_v1",
        "source_map_contract": "eduagent.competition.runtime-source-map.v1",
        "import_policy": (
            "Only the four project-written Chinese guides may be mirrored after "
            "byte/hash/provenance validation; third-party source snapshots remain "
            "runtime-import-forbidden."
        ),
    }
    assert resource_manifest["database_provision_evidence_status"] == "not_created"
    assert resource_manifest["live_provider_evidence_status"] == "not_created"
    assert source_map["resource_manifest_sha256"] == resource_manifest_sha256
    assert set(source_map["mirrors"]) == set(GUIDE_NAMES)

    manifest_hash_by_path = {
        item["source_path"]: item["source_sha256"] for item in manifest["sources"]
    }
    for guide_name in GUIDE_NAMES:
        source = RESOURCE_ROOT / "original_chinese_guides" / guide_name
        mirror = RUNTIME_ROOT / guide_name
        assert mirror.read_bytes() == source.read_bytes()
        assert source_map["mirrors"][guide_name]["resource_path"] == (
            f"original_chinese_guides/{guide_name}"
        )
        assert source_map["mirrors"][guide_name]["resource_sha256"] == hashlib.sha256(
            source.read_bytes()
        ).hexdigest()
        assert len(manifest_hash_by_path[guide_name]) == 64


def test_runtime_identity_settings_default_to_legacy_and_can_select_demo_scope() -> None:
    """Unspecified callers retain the legacy formal identity; config selects demo."""

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    try:
        with Session(engine, future=True) as db:
            legacy = database_knowledge_authority(
                db,
                bootstrap_if_missing=False,
                detect_source_drift=False,
                settings=Settings(),
            )
            competition = database_knowledge_authority(
                db,
                bootstrap_if_missing=False,
                detect_source_drift=False,
                settings=Settings(
                    knowledge_base_id="eduagent-competition-rag-demo",
                    knowledge_data_scope="demo",
                    knowledge_index_key="competition-keyword-v1",
                ),
            )

            assert (legacy.knowledge_base_id, legacy.data_scope, legacy.index_key) == (
                "eduagent-rag-demo",
                "formal",
                "canonical-keyword",
            )
            assert (
                competition.knowledge_base_id,
                competition.data_scope,
                competition.index_key,
            ) == (
                "eduagent-competition-rag-demo",
                "demo",
                "competition-keyword-v1",
            )
            with pytest.raises(ValueError, match="knowledge_base_id is required"):
                database_knowledge_authority(
                    db,
                    knowledge_base_id="",
                    bootstrap_if_missing=False,
                    detect_source_drift=False,
                    settings=Settings(),
                )
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_runtime_identity_settings_read_the_explicit_environment_contract(
    monkeypatch,
) -> None:
    monkeypatch.setenv("KNOWLEDGE_BASE_ID", "eduagent-competition-rag-demo")
    monkeypatch.setenv("KNOWLEDGE_DATA_SCOPE", "demo")
    monkeypatch.setenv("KNOWLEDGE_INDEX_KEY", "competition-keyword-v1")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.knowledge_base_id == "eduagent-competition-rag-demo"
        assert settings.knowledge_data_scope == "demo"
        assert settings.knowledge_index_key == "competition-keyword-v1"
    finally:
        get_settings.cache_clear()


def test_legacy_root_excludes_only_the_verified_nested_competition_bundle(
    tmp_path: Path,
) -> None:
    """The new self-contained bundle cannot poison the legacy manifest scan."""

    legacy_root = tmp_path / "legacy-knowledge"
    shutil.copytree(RUNTIME_ROOT.parent, legacy_root)
    assert {
        chunk.source_path for chunk in MarkdownKnowledgeBase(legacy_root).list_chunks()
    } == {"rag_knowledge_base_demo.md"}

    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    try:
        with Session(engine, future=True) as db:
            bootstrap = KnowledgeLifecycleService(db).bootstrap_legacy_manifest(
                legacy_root
            )
            assert bootstrap.knowledge_base_id == "eduagent-rag-demo"
            assert bootstrap.chunk_count > 0
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()

    source_map_path = legacy_root / "competition_rag_v1" / "runtime_source_map.json"
    source_map = json.loads(source_map_path.read_text(encoding="utf-8"))
    source_map["resource_manifest_sha256"] = "0" * 64
    source_map_path.write_text(
        json.dumps(source_map, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    try:
        with Session(engine, future=True) as db:
            with pytest.raises(
                KnowledgeLifecycleError,
                match="manifest_source_set_mismatch",
            ):
                KnowledgeLifecycleService(db).bootstrap_legacy_manifest(legacy_root)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_runtime_bundle_rejects_a_tampered_source_version(tmp_path: Path) -> None:
    """A source version is part of the auditable runtime identity, not a label."""

    from scripts import provision_competition_rag_demo as provision

    tampered_root = tmp_path / "tampered-runtime"
    shutil.copytree(RUNTIME_ROOT, tampered_root)
    manifest_path = tampered_root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sources"][0]["source_version"] = "competition-rag-v0:01"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(
        provision.CompetitionProvisionError,
        match="runtime_manifest_source_version_invalid",
    ):
        provision.verify_competition_runtime_bundle(tampered_root)
