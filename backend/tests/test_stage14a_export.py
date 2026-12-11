"""Stage 14A: PPTX export + offline package tests.

覆盖：
- PPTX 渲染纯函数（页数 / 版式 / 引用页脚 / 讲者备注 / knowledge_gap 不伪造来源）；
- 导出快照收集（scene+blocks 组装、block 缺失 fail-closed）；
- API：开关关闭 feature_disabled、生成与下载、离线包模板缺失 503、权限/scope；
- 迁移往返（20260805_1100，单头，downgrade 移除表）。

运行：python -m pytest tests/test_stage14a_export.py -q
"""

from __future__ import annotations

import hashlib
import io
import os
import sqlite3
import subprocess
import sys
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from fastapi.testclient import TestClient
from pptx import Presentation
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course
from app.models.export_artifact import ArtifactDeletionAttempt, ExportArtifact
from app.models.typed_content_block import TypedContentBlock, TypedContentBlockRevision
from app.models.user import UserAccount
from app.schemas.scene import TypedScene, TypedSceneAction
from app.services.export_snapshot_service import (
    ExportBlockedError,
    SceneExportSnapshot,
    collect_course_export_snapshot,
)
from app.services.pptx_export_service import render_pptx_bytes
from app.services.scene_service import (
    compute_action_content_hash_for_action,
    compute_scene_hash,
    materialize_actions,
    materialize_scene,
)

H = hashlib.sha256(b"content").hexdigest()

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, class_=Session, future=True
)


@pytest.fixture()
def client(monkeypatch, tmp_path: Path) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-stage14a-32-bytes-ok")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts")
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def _create_user(db: Session, username: str, role: str = "user") -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role=role,
        status="active",
    )
    db.add(user)
    db.flush()
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _seed_block(
    db: Session,
    course_id: int,
    block_id: str,
    *,
    block_type: str = "concept",
    title: str = "概念块",
    body: dict | None = None,
    anchor: dict | None = None,
) -> str:
    """插入 TypedContentBlock 稳定行 + append-only revision，返回 revision_hash。"""
    block = TypedContentBlock(
        block_id=block_id,
        course_id=course_id,
        data_scope="demo",
        legacy=False,
    )
    db.add(block)
    db.flush()
    revision_hash = hashlib.sha256(block_id.encode("utf-8")).hexdigest()
    revision = TypedContentBlockRevision(
        block_id=block_id,
        course_id=course_id,
        revision_no=1,
        revision_hash=revision_hash,
        schema_version="typed.block.v1",
        block_type=block_type,
        block_category="required_knowledge",
        position=1,
        title=title,
        body=body
        or {"block_type": block_type, "text": f"{title}正文", "key_terms": ["术语A"]},
        difficulty="easy",
        display_hint=None,
        knowledge_point_key="rag-core",
        knowledge_point_id=None,
        knowledge_point_version=None,
        canonical_source_anchor=anchor
        or {"document_version_id": 1, "canonical_chunk_id": 2, "index_version_id": 3},
        inherits_from=None,
        knowledge_tags=["rag"],
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
        formal_gate_refs=None,
        audit_status="passed",
        validator_version="typed.block.v1.validator.3",
        stale=False,
        governance_revision=0,
        legacy=False,
        operator="test",
    )
    db.add(revision)
    db.flush()
    block.active_revision_id = revision.id
    return revision_hash


def _seed_course_with_scene(
    *, with_block: bool = True, status: str = "published"
) -> tuple[int, str]:
    """返回 (course_id, owner_token)。"""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "s14a-owner")
        course = Course(user_id=owner.id, title="RAG 主课程", domain="rag", status=status)
        db.add(course)
        db.flush()
        if with_block:
            rev_hash = _seed_block(db, course.id, "block-concept")
            speech_payload = {"action_type": "speech", "text": "大家好，今天讲 RAG。"}
            draft_action = TypedSceneAction(
                action_id="act-speech-1",
                action_type="speech",
                scene_id="scene-rag-intro",
                scene_revision_hash="0" * 64,
                position=1,
                payload=speech_payload,
                bind_block_id="block-concept",
                canonical_source_anchor={
                    "document_version_id": 1,
                    "canonical_chunk_id": 2,
                    "index_version_id": 3,
                },
                execution_mode="offline_rule",
                provider_role="none",
                data_scope="demo",
            )
            action_hash = compute_action_content_hash_for_action(draft_action)
            scene = TypedScene(
                scene_id="scene-rag-intro",
                course_id=course.id,
                position=1,
                title="RAG 简介",
                blocks=[
                    {"block_id": "block-concept", "revision_hash": rev_hash, "role": "primary"}
                ],
                actions=[
                    {
                        "action_id": "act-speech-1",
                        "position": 1,
                        "content_hash": action_hash,
                    }
                ],
                execution_mode="offline_rule",
                provider_role="none",
                data_scope="demo",
            )
            # Scene 必须先物化，Action 才能取得当前 scene_row_id 和 revision 绑定。
            scene_hash = compute_scene_hash(scene)
            materialize_scene(db, scene, operator="api-test")
            materialize_actions(
                db,
                scene,
                [
                    draft_action.model_copy(
                        update={
                            "scene_revision_hash": scene_hash,
                            "content_hash": action_hash,
                            "operator": "api-test",
                        }
                    )
                ],
                operator="api-test",
            )
        db.commit()
        return course.id, _token_for(owner)


def _seed_speech_action(db, course_id, scene, rev_hash) -> None:
    from app.models.scene import SceneAction

    db.add(
        SceneAction(
            scene_id=scene.scene_id,
            course_id=course_id,
            action_id="act-speech-1",
            scene_revision_hash=rev_hash,
            position=1,
            action_type="speech",
            payload={"action_type": "speech", "text": "大家好，今天讲 RAG。"},
            bind_block_id="block-concept",
            canonical_source_anchor={
                "document_version_id": 1,
                "canonical_chunk_id": 2,
                "index_version_id": 3,
            },
            knowledge_insufficient=False,
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            content_hash=hashlib.sha256(b"speech").hexdigest(),
            operator="api-test",
        )
    )


# ---------------------------------------------------------------------------
# PPTX 渲染纯函数
# ---------------------------------------------------------------------------


def _snapshot_fixture() -> SceneExportSnapshot:
    return SceneExportSnapshot(
        scene={
            "scene_id": "scene-1",
            "title": "RAG 简介",
            "position": 1,
            "data_scope": "demo",
        },
        actions=[
            {
                "action_type": "speech",
                "payload": {"action_type": "speech", "text": "讲解文本"},
            }
        ],
        blocks=[
            {
                "block_id": "block-concept",
                "title": "概念：检索增强生成",
                "block_type": "concept",
                "body": {
                    "block_type": "concept",
                    "text": "RAG 通过检索外部知识增强生成。",
                    "key_terms": ["检索", "生成"],
                },
                "canonical_source_anchor": {
                    "document_version_id": 1,
                    "canonical_chunk_id": 2,
                    "index_version_id": 3,
                },
                "knowledge_point_key": "rag-core",
                "stale": False,
            },
            {
                "block_id": "block-gap",
                "title": "知识缺口",
                "block_type": "knowledge_gap",
                "body": {
                    "block_type": "knowledge_gap",
                    "note": "该主题暂无知识来源",
                    "missing_goals": ["目标X"],
                },
                "canonical_source_anchor": None,
                "knowledge_point_key": None,
                "stale": False,
            },
        ],
    )


def test_pptx_render_pure_function() -> None:
    data = render_pptx_bytes([_snapshot_fixture()])
    assert isinstance(data, bytes) and len(data) > 1000
    prs = Presentation(io.BytesIO(data))
    assert len(prs.slides) == 1
    slide = prs.slides[0]
    texts = [s.text_frame.text for s in slide.shapes if s.has_text_frame]
    joined = "\n".join(texts)
    assert "概念：检索增强生成" in joined
    assert "RAG 通过检索外部知识增强生成" in joined
    assert "关键术语：检索、生成" in joined
    # 引用页脚：canonical 来源与知识点
    assert "来源:canonical_chunk_id=2" in joined
    assert "知识点:rag-core" in joined
    # knowledge_gap 块不伪造来源
    assert "【知识缺口】该主题暂无知识来源" in joined
    assert "【知识不足】本页未补充无来源内容" in joined
    # 讲者备注 = speech 文本
    assert slide.notes_slide.notes_text_frame.text == "讲解文本"


def test_pptx_render_multipage_pagination() -> None:
    snap = _snapshot_fixture()
    # 2 个 block × 13 = 26 个 → 5 页（6/页）
    snap.blocks = snap.blocks * 13
    prs = Presentation(io.BytesIO(render_pptx_bytes([snap])))
    assert len(prs.slides) == 5
    # 第二页标题带"（续）"
    title2 = next(
        s.text_frame.text for s in prs.slides[1].shapes if s.has_text_frame
    )
    assert "（续）" in title2


def test_pptx_render_empty_scene_title_only() -> None:
    snap = SceneExportSnapshot(
        scene={"scene_id": "scene-empty", "title": "空场景", "position": 2},
        actions=[],
        blocks=[],
    )
    prs = Presentation(io.BytesIO(render_pptx_bytes([snap])))
    assert len(prs.slides) == 1
    texts = [s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame]
    assert "空场景" in "".join(texts)


# ---------------------------------------------------------------------------
# 快照收集（DB 只读）
# ---------------------------------------------------------------------------


def test_collect_course_export_snapshot(client: TestClient) -> None:
    course_id, _ = _seed_course_with_scene()
    with TestingSessionLocal() as db:
        snap = collect_course_export_snapshot(db, course_id, "demo")
        assert len(snap.scenes) == 1
        scene = snap.scenes[0]
        assert scene.scene["scene_id"] == "scene-rag-intro"
        assert len(scene.blocks) == 1
        assert scene.blocks[0]["block_id"] == "block-concept"
        assert scene.blocks[0]["canonical_source_anchor"]["canonical_chunk_id"] == 2
        assert len(snap.content_hash()) == 64
        # 同源：snapshot_to_json 的 content_revision_hash == content_hash()
        from app.services.export_snapshot_service import snapshot_to_json

        import json

        payload = json.loads(snapshot_to_json(snap))
        assert payload["content_revision_hash"] == snap.content_hash()


def test_collect_missing_block_fails_closed(client: TestClient) -> None:
    course_id, _ = _seed_course_with_scene()
    with TestingSessionLocal() as db:
        # 伪造一个引用不存在 block 的 scene
        fake_hash = hashlib.sha256(b"missing").hexdigest()
        scene = TypedScene(
            scene_id="scene-broken",
            course_id=course_id,
            position=9,
            title="损坏场景",
            blocks=[{"block_id": "block-missing", "revision_hash": fake_hash, "role": "primary"}],
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
        )
        materialize_scene(db, scene, operator="api-test")
        db.commit()
        with pytest.raises(ExportBlockedError):
            collect_course_export_snapshot(db, course_id, "demo")


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_api_pptx_feature_disabled(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "false")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "feature_disabled" in resp.json()["detail"]


def test_api_pptx_export_and_download(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["artifact_kind"] == "pptx"
    assert data["status"] == "generated"
    assert data["provider"] == "offline_rule"
    assert len(data["content_revision_hash"]) == 64

    # 审查 #3（P0）修复：下载需登录（带属主 token）
    download = client.get(
        data["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert download.status_code == 200
    assert download.headers["content-type"].startswith(
        "application/vnd.openxmlformats"
    )
    # 产物记录落库
    with TestingSessionLocal() as db:
        row = (
            db.query(ExportArtifact)
            .filter(ExportArtifact.artifact_uuid == data["artifact_uuid"])
            .one()
        )
        assert row.status == "generated"
        assert row.checksum_sha256 and len(row.checksum_sha256) == 64
        course = db.get(Course, course_id)
        assert course is not None
        assert row.owner_user_id == course.user_id
        # The safety contract is typed persistence, not mutable metadata.  New
        # records never reuse the legacy file_path column as an access key.
        assert row.file_path is None
        assert row.storage_key and not Path(row.storage_key).is_absolute()
        assert row.data_scope == "demo"
        assert row.lifecycle_status == "active"
        assert row.integrity_checked_at is not None


def test_api_offline_template_missing(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_OFFLINE_ENABLED", "true")
    get_settings.cache_clear()
    from app.api.v1 import exports as exports_module

    monkeypatch.setattr(
        exports_module,
        "OFFLINE_TEMPLATE_PATH",
        Path(__file__).resolve().parent / "not-exists-template.html",
    )
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/offline",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    # 模板缺失 → 503 明确错误
    assert resp.status_code == 503
    assert "offline player template" in resp.json()["detail"]


def test_api_offline_export_injects_json(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_OFFLINE_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/offline",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["artifact_kind"] == "offline_html"
    assert data["status"] == "generated"

    download = client.get(
        data["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert download.status_code == 200
    html = download.text
    # 占位符已被替换为真实 JSON；无占位符残留；course-data 元素存在
    assert "__EDUAGENT_COURSE_JSON__" not in html
    assert "course-data" in html
    assert "scene-rag-intro" in html


def test_api_scope_admin_only(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, _ = _seed_course_with_scene()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14a-user")
        db.commit()
        user_token = _token_for(user)
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "test"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 403


@pytest.mark.parametrize(
    ("endpoint", "feature_flag"),
    [
        ("pptx", "EXPORT_PPTX_ENABLED"),
        ("offline", "EXPORT_OFFLINE_ENABLED"),
    ],
)
def test_export_creation_requires_authenticated_owner_and_leaves_no_artifact(
    client: TestClient,
    monkeypatch,
    tmp_path: Path,
    endpoint: str,
    feature_flag: str,
) -> None:
    """Published courses remain readable anonymously, but exports are owned writes."""

    monkeypatch.setenv(feature_flag, "true")
    get_settings.cache_clear()
    course_id, _owner_token = _seed_course_with_scene(status="published")
    with TestingSessionLocal() as db:
        before = db.query(ExportArtifact).count()

    response = client.post(
        f"/api/v1/courses/{course_id}/exports/{endpoint}",
        params={"scope": "demo"},
    )
    assert response.status_code == 401

    with TestingSessionLocal() as db:
        assert db.query(ExportArtifact).count() == before
    storage_root = tmp_path / "artifacts"
    assert not storage_root.exists() or not any(path.is_file() for path in storage_root.rglob("*"))


# ---------------------------------------------------------------------------
# 审查 #3（P0）：导出产物下载/删除鉴权
# ---------------------------------------------------------------------------


def test_artifact_download_anonymous_401(client: TestClient, monkeypatch) -> None:
    """审查 #3（P0）：匿名下载产物 → 401（需登录）。"""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    url = resp.json()["data"]["download_url"]
    resp2 = client.get(url)
    assert resp2.status_code == 401


def test_artifact_delete_non_owner_403(client: TestClient, monkeypatch) -> None:
    """审查 #3（P0）：非属主/非课程属主/非 admin 删除 → 403。"""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    artifact_uuid = resp.json()["data"]["artifact_uuid"]
    with TestingSessionLocal() as db:
        other = _create_user(db, "s14a-other")
        db.commit()
        other_token = _token_for(other)
    resp2 = client.delete(
        f"/api/v1/courses/exports/{artifact_uuid}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert resp2.status_code == 403


def test_artifact_delete_owner_ok(client: TestClient, monkeypatch) -> None:
    """审查 #3（P0）：属主可删除自己的产物。"""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    artifact_uuid = resp.json()["data"]["artifact_uuid"]
    resp2 = client.delete(
        f"/api/v1/courses/exports/{artifact_uuid}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp2.status_code == 200
    with TestingSessionLocal() as db:
        row = (
            db.query(ExportArtifact)
            .filter(ExportArtifact.artifact_uuid == artifact_uuid)
            .one()
        )
        assert row.status == "deleted"


def test_artifact_delete_anonymous_401(client: TestClient, monkeypatch) -> None:
    """审查 #3（P0）：匿名删除产物 → 401（需登录）。"""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    artifact_uuid = resp.json()["data"]["artifact_uuid"]
    resp2 = client.delete(f"/api/v1/courses/exports/{artifact_uuid}")
    assert resp2.status_code == 401


def test_artifacts_are_independent_relative_and_fail_closed_on_integrity_or_ttl(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    """每份导出必须有独立受控的相对存储键，篡改和过期均不可下载。"""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts")
    course_id, token = _seed_course_with_scene()
    first = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    second = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert first.status_code == 200 and second.status_code == 200
    first_uuid = first.json()["data"]["artifact_uuid"]
    second_data = second.json()["data"]

    with TestingSessionLocal() as db:
        first_row = db.query(ExportArtifact).filter_by(artifact_uuid=first_uuid).one()
        second_row = (
            db.query(ExportArtifact)
            .filter_by(artifact_uuid=second_data["artifact_uuid"])
            .one()
        )
        assert first_row.storage_key is not None and second_row.storage_key is not None
        assert not Path(first_row.storage_key).is_absolute()
        assert not Path(second_row.storage_key).is_absolute()
        assert first_row.storage_key != second_row.storage_key

        # 相对根以外的路径，即使校验和正确，也不能被 FileResponse 服务。
        escaped = tmp_path / "outside.pptx"
        escaped.write_bytes(b"not a course artifact")
        second_row.storage_key = str(escaped)
        second_row.checksum_sha256 = hashlib.sha256(escaped.read_bytes()).hexdigest()
        db.commit()

    escaped_download = client.get(
        second_data["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert escaped_download.status_code == 410

    with TestingSessionLocal() as db:
        first_row = db.query(ExportArtifact).filter_by(artifact_uuid=first_uuid).one()
        first_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    expired_download = client.get(
        f"/api/v1/courses/exports/{first_uuid}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert expired_download.status_code == 410

    third = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert third.status_code == 200
    third_data = third.json()["data"]
    with TestingSessionLocal() as db:
        third_row = db.query(ExportArtifact).filter_by(
            artifact_uuid=third_data["artifact_uuid"]
        ).one()
        assert third_row.storage_key
        file_path = tmp_path / "artifacts" / Path(third_row.storage_key)
        file_path.write_bytes(b"tampered")
    tampered_download = client.get(
        third_data["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert tampered_download.status_code == 410


def test_artifact_download_requires_record_owner_or_course_owner(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, owner_token = _seed_course_with_scene(status="published")
    created = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert created.status_code == 200
    with TestingSessionLocal() as db:
        other = _create_user(db, "s14a-download-other")
        db.commit()
        other_token = _token_for(other)
    denied = client.get(
        created.json()["data"]["download_url"],
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert denied.status_code == 403


def test_artifact_storage_key_is_unique_and_cannot_be_shared_between_records(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    """A valid sibling artifact cannot be substituted into another record."""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts")
    course_id, token = _seed_course_with_scene()
    first = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    second = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert first.status_code == 200 and second.status_code == 200

    with TestingSessionLocal() as db:
        first_row = db.query(ExportArtifact).filter_by(
            artifact_uuid=first.json()["data"]["artifact_uuid"]
        ).one()
        second_row = db.query(ExportArtifact).filter_by(
            artifact_uuid=second.json()["data"]["artifact_uuid"]
        ).one()
        # A record compromise cannot make two independently deletable records
        # point at one file: the strong storage key has a database unique key.
        first_row.storage_key = second_row.storage_key
        first_row.checksum_sha256 = second_row.checksum_sha256
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_failed_export_deletion_stays_failed_and_can_be_retried(
    client: TestClient, monkeypatch
) -> None:
    """A locked artifact must never be reported deleted or lose its retry key."""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_scene()
    created = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 200
    artifact_uuid = created.json()["data"]["artifact_uuid"]

    from app.api.v1 import exports as exports_api

    original_delete = exports_api.delete_stored_file

    def _cannot_delete(**_kwargs) -> None:
        raise OSError("simulated locked file")

    monkeypatch.setattr(exports_api, "delete_stored_file", _cannot_delete)
    failed = client.delete(
        f"/api/v1/courses/exports/{artifact_uuid}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert failed.status_code == 503
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_uuid=artifact_uuid).one()
        assert row.status == "deletion_failed"
        assert row.storage_key is not None
        assert row.lifecycle_status == "deletion_failed"
        assert row.deletion_attempts == 1
        assert row.deletion_failure_code == "user_delete"
        attempts = db.query(ArtifactDeletionAttempt).filter_by(artifact_id=row.id).all()
        assert len(attempts) == 1 and attempts[0].status == "failed"

    monkeypatch.setattr(exports_api, "delete_stored_file", original_delete)
    retried = client.delete(
        f"/api/v1/courses/exports/{artifact_uuid}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert retried.status_code == 200
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_uuid=artifact_uuid).one()
        assert row.status == "deleted"
        assert row.lifecycle_status == "deleted"
        assert row.storage_key is not None
        attempts = db.query(ArtifactDeletionAttempt).filter_by(artifact_id=row.id).all()
        assert [attempt.status for attempt in attempts] == ["failed", "completed"]


def test_missing_artifact_file_is_not_reported_as_a_verified_deletion(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    """Deletion needs a current checksum check; a missing file remains retriable."""
    monkeypatch.setenv("EXPORT_PPTX_ENABLED", "true")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts")
    course_id, token = _seed_course_with_scene()
    created = client.post(
        f"/api/v1/courses/{course_id}/exports/pptx",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 200
    artifact_uuid = created.json()["data"]["artifact_uuid"]
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_uuid=artifact_uuid).one()
        assert row.storage_key is not None
        (tmp_path / "artifacts" / Path(row.storage_key)).unlink()

    deleted = client.delete(
        f"/api/v1/courses/exports/{artifact_uuid}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert deleted.status_code == 503
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_uuid=artifact_uuid).one()
        assert row.status == "deletion_failed"
        assert row.lifecycle_status == "deletion_failed"
        assert row.deletion_attempts == 1


# ---------------------------------------------------------------------------
# 迁移往返
# ---------------------------------------------------------------------------


def _run_alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_path.as_posix()}")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _run_alembic_ok(db_path: Path, *args: str) -> str:
    result = _run_alembic(db_path, *args)
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout + result.stderr


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def test_migration_roundtrip_single_head(tmp_path) -> None:
    db = tmp_path / "fresh.db"
    _run_alembic_ok(db, "upgrade", "head")
    out = _run_alembic_ok(db, "heads").strip()
    assert "20260822_1800 (head)" in out
    assert out.count("(head)") == 1
    check = _run_alembic_ok(db, "check")
    assert "No new upgrade operations detected" in check
    assert {"export_artifact", "artifact_deletion_attempt"} <= _tables(db)

    # downgrade 到阶段 14A 自身（20260805_1100）→ export_artifact 仍存在（被 14B 依赖前）
    _run_alembic_ok(db, "downgrade", "20260805_1000")
    assert "export_artifact" not in _tables(db)
    # 再升级可恢复
    _run_alembic_ok(db, "upgrade", "head")
    assert "export_artifact" in _tables(db)
