"""Stage 14C: PBL + STORM pilot tests.

覆盖：
- 迁移往返（20260805_1400 单头，pbl_* 四表）；
- PBL：模板种子幂等、会话创建、提交规则评分（通过/未通过）、白名单外 key 拒绝、
  重复提交拒绝、LearningEvent + LearningEventTruth 写入、掌握度重放幂等（无 mapping 返回 None 不报错）；
- STORM：无 LLM 规则大纲 + 关键词检索 chunk_refs、开关关闭 feature_disabled。

运行：python -m pytest tests/test_stage14c_pbl_storm.py -q
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import struct
import subprocess
import sys
from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.course import Course
from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexChunkMaterialization,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexPointer,
    RETRIEVAL_EMBEDDING_DIMENSIONS,
    compute_index_chunk_materialization_sha256,
)
from app.models.mastery import (
    CourseKnowledgePointMapping,
    KnowledgePoint,
    LearningEventTruth,
    MasteryProjectionRun,
)
from app.models.pbl import (
    PblEvaluation,
    PblEvaluationEvidenceBinding,
    PblEvidenceDecision,
    PblSession,
    PblSubmission,
    PblTemplate,
)
from app.models.storm import CourseKnowledgeBinding, StormResearchRun
from app.models.task7 import LearningEvent
from app.models.user import UserAccount
from app.services.pbl_service import PblError, create_pbl_session, seed_pbl_templates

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
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-stage14c-32-bytes-ok")
    get_settings.cache_clear()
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


def _seed_course_and_template() -> tuple[int, int, str]:
    """返回 (course_id, template_id, user_token)。"""
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-user")
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        template = seed_pbl_templates(db, course.id)
        db.commit()
        return course.id, template.id, _token_for(user)


def _seed_chunk(db: Session) -> None:
    """Seed a real active document revision plus its verified canonical chunk."""

    document = KnowledgeDocument(
        knowledge_base_id="rag-demo-kb",
        document_key="rag-demo-source",
        source_path="rag_knowledge_base_demo.md",
        source_format="markdown",
        data_scope="demo",
        status="active",
        title="RAG 知识库示例",
    )
    db.add(document)
    db.flush()
    version = DocumentVersion(
        document_id=document.id,
        knowledge_base_id="rag-demo-kb",
        version_key="rag-demo-v1",
        source_version="v1",
        source_sha256=H,
        source_snapshot=b"# RAG\n",
        source_size_bytes=6,
        media_type="text/markdown",
        parser_contract_version="parser.v1",
        parser_name="markdown",
        parser_version="markdown.v1",
        chunk_contract_version="chunk.v1",
        parse_status="parsed",
        parse_metadata={"knowledge_base_version": "v1"},
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    db.add(version)
    db.flush()
    db.add(
        CanonicalChunk(
            document_version_id=version.id,
            knowledge_base_id="rag-demo-kb",
            knowledge_base_version="v1",
            data_scope="demo",
            chunk_id="chunk-rag-flow",
            chunk_version="a" * 64,
            identity_version="identity-1",
            source_path="rag_knowledge_base_demo.md",
            source_version="v1",
            parser_version="markdown.v1",
            chunk_contract_version="chunk.v1",
            sequence_no=1,
            heading_path=["RAG 基础", "检索流程"],
            occurrence_index=1,
            source_locator={"line": 1},
            content="RAG 检索流程包含文档解析、切片、向量化与召回四个步骤。",
            excerpt="RAG 检索流程",
            content_sha256=hashlib.sha256(b"rag").hexdigest(),
            verification_status="verified",
        )
    )
    db.flush()


def _activate_storm_authority(db: Session, *, index: IndexVersion) -> None:
    """Create the exact active doc/index/release authority a binding requires.

    Deliberately does not create index chunk materialization: callers can use
    this helper to prove that a valid binding still produces
    ``knowledge_insufficient`` when the index has no verified source rows.
    """

    chunk = db.query(CanonicalChunk).filter_by(chunk_id="chunk-rag-flow").one()
    version = db.get(DocumentVersion, chunk.document_version_id)
    assert version is not None
    db.add(
        IndexDocumentVersion(
            index_version_id=index.id,
            document_version_id=version.id,
            knowledge_base_id="rag-demo-kb",
            data_scope="demo",
            document_order=1,
            source_sha256=version.source_sha256,
        )
    )
    db.add(
        KnowledgeIndexPointer(
            index_key=index.index_key,
            knowledge_base_id="rag-demo-kb",
            data_scope="demo",
            active_index_version_id=index.id,
            revision=1,
        )
    )
    db.flush()
    release = ContentRelease(
        release_key=f"storm-release-{index.id}",
        knowledge_base_id="rag-demo-kb",
        knowledge_base_version="v1",
        release_revision=1,
        index_version_id=index.id,
        data_scope="demo",
        status="published",
        execution_mode="offline_rule",
        provider_role="none",
    )
    db.add(release)
    db.flush()
    db.add(
        ContentReleasePointer(
            knowledge_base_id="rag-demo-kb",
            data_scope="demo",
            active_release_id=release.id,
            revision=1,
        )
    )
    db.flush()


def _enable_pbl(monkeypatch) -> None:
    monkeypatch.setenv("PBL_ENABLED", "true")
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# PBL
# ---------------------------------------------------------------------------


def test_pbl_feature_disabled(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-off")
        db.commit()
        token = _token_for(user)
    resp = client.post(
        "/api/v1/pbl/templates/1/seed",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "pbl_enabled=false" in resp.json()["detail"]


def test_seed_pbl_non_owner_forbidden(client: TestClient, monkeypatch) -> None:
    """审查 #10（P0）：非课程属主 seed PBL 模板 → 403。"""
    _enable_pbl(monkeypatch)
    course_id, _, owner_token = _seed_course_and_template()
    with TestingSessionLocal() as db:
        other = _create_user(db, "s14c-other-seed")
        db.commit()
        other_token = _token_for(other)
    resp = client.post(
        f"/api/v1/pbl/templates/{course_id}/seed",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert resp.status_code == 403


def test_pbl_template_read_contract_is_course_scoped_and_exposes_only_public_schema(
    client: TestClient, monkeypatch
) -> None:
    """学习者只能读取自己可访问课程的活动模板及其公开任务规则。"""
    _enable_pbl(monkeypatch)
    course_id, template_id, owner_token = _seed_course_and_template()
    with TestingSessionLocal() as db:
        intruder = _create_user(db, "s14c-template-reader-intruder")
        db.commit()
        intruder_token = _token_for(intruder)

    owner_response = client.get(
        f"/api/v1/pbl/templates/{course_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert owner_response.status_code == 200, owner_response.text
    payload = owner_response.json()["data"]
    assert payload["course_id"] == course_id
    assert payload["items"] == [
        {
            "template_id": template_id,
            "template_uuid": "pbl-rag-service",
            "title": "RAG 问答服务开发实战",
            "ruleset_version": "pbl.rule.v1",
            "data_scope": "demo",
            "tool_whitelist": ["artifact", "review", "checklist"],
            "milestone_schema": [
                {
                    "milestone": "m1",
                    "title": "最小可运行 RAG 服务",
                    "microtasks": [
                        {
                            "key": "m1-t1",
                            "title": "设计检索流程",
                            "expected_keys": ["flow", "components"],
                            "max_score": 5,
                            "criteria": [
                                {"name": "flow_present", "weight": 3},
                                {"name": "components_listed", "weight": 2},
                            ],
                        },
                        {
                            "key": "m1-t2",
                            "title": "实现检索函数",
                            "expected_keys": ["code_summary", "verified"],
                            "max_score": 5,
                            "criteria": [
                                {"name": "code_summary_present", "weight": 3},
                                {"name": "verified_flag", "weight": 2},
                            ],
                        },
                    ],
                },
                {
                    "milestone": "m2",
                    "title": "引用与质量检查",
                    "microtasks": [
                        {
                            "key": "m2-t1",
                            "title": "引用校验清单",
                            "expected_keys": ["citations", "checked"],
                            "max_score": 5,
                            "criteria": [
                                {"name": "citations_present", "weight": 3},
                                {"name": "checked_flag", "weight": 2},
                            ],
                        }
                    ],
                },
            ],
        }
    ]

    intruder_response = client.get(
        f"/api/v1/pbl/templates/{course_id}",
        headers={"Authorization": f"Bearer {intruder_token}"},
    )
    assert intruder_response.status_code == 403


def test_seed_pbl_response_contains_the_same_public_template_contract(
    client: TestClient, monkeypatch
) -> None:
    _enable_pbl(monkeypatch)
    course_id, template_id, owner_token = _seed_course_and_template()

    response = client.post(
        f"/api/v1/pbl/templates/{course_id}/seed",
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()["data"]
    assert payload["template_id"] == template_id
    assert payload["template"]["template_id"] == template_id
    assert payload["template"]["milestone_schema"][0]["microtasks"][0]["expected_keys"] == [
        "flow",
        "components",
    ]


def test_storm_note_non_owner_forbidden(client: TestClient, monkeypatch) -> None:
    """审查 #10（P0）：非课程属主生成 STORM 笔记 → 403。"""
    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm-owner")
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.commit()
        other = _create_user(db, "s14c-storm-other")
        db.commit()
        course_id = course.id
        other_token = _token_for(other)
    resp = client.post(
        "/api/v1/storm/notes",
        json={"course_id": course_id, "topic": "RAG 检索流程"},
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert resp.status_code == 403


def test_pbl_formal_template_is_rejected_at_the_service_boundary(client: TestClient) -> None:
    """Pilot PBL rows cannot be promoted to formal by changing their scope."""

    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-pbl-formal-owner")
        course = Course(user_id=user.id, title="Formal RAG", domain="rag", status="draft")
        db.add(course)
        db.flush()
        template = PblTemplate(
            template_id="pbl-formal-rejected",
            course_id=course.id,
            title="Formal PBL",
            milestone_schema=[
                {
                    "milestone": "m1",
                    "microtasks": [
                        {
                            "key": "m1-t1",
                            "expected_keys": ["flow"],
                            "max_score": 1,
                            "criteria": [{"name": "flow_present", "weight": 1}],
                        }
                    ],
                }
            ],
            tool_whitelist=["checklist"],
            ruleset_version="pbl.rule.formal-rejected.v1",
            status="active",
            data_scope="formal",
        )
        db.add(template)
        db.flush()
        with pytest.raises(PblError, match="formal_scope_not_available"):
            create_pbl_session(db, user_id=user.id, template_id=template.id)


def test_storm_formal_scope_is_rejected_before_binding_or_artifact_write(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("STORM_ENABLED", "true")
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm-formal-owner")
        course = Course(user_id=user.id, title="Formal RAG", domain="rag", status="draft")
        db.add(course)
        db.commit()
        course_id = course.id
        token = _token_for(user)
    response = client.post(
        "/api/v1/storm/notes",
        json={"course_id": course_id, "topic": "RAG 检索流程", "data_scope": "formal"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 409
    assert "formal_scope_not_available" in response.json()["detail"]
    with TestingSessionLocal() as db:
        assert db.query(StormResearchRun).count() == 0


def test_storm_never_guesses_course_kb_from_domain(client: TestClient, monkeypatch) -> None:
    """没有显式 Course→KB/index 绑定时，即使同域 chunk 存在也必须 abstain。"""
    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm-limit")
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        _seed_chunk(db)  # rag-demo-kb（本课程知识库）
        # 其他知识库的同主题 chunk（跨库泄漏源）
        db.add(
            CanonicalChunk(
                document_version_id=999,
                knowledge_base_id="other-course-kb",
                knowledge_base_version="v1",
                data_scope="demo",
                chunk_id="chunk-other-leak",
                chunk_version="b" * 64,
                identity_version="identity-other",
                source_path="other.md",
                source_version="v1",
                parser_version="markdown.v1",
                chunk_contract_version="chunk.v1",
                sequence_no=1,
                heading_path=["RAG 检索流程"],
                occurrence_index=1,
                source_locator={"line": 1},
                content="这是其他课程的 RAG 检索流程内容，不应被引用。",
                excerpt="other",
                content_sha256=hashlib.sha256(b"other").hexdigest(),
                verification_status="verified",
            )
        )
        db.commit()
        token = _token_for(user)
        course_id = course.id

    resp = client.post(
        "/api/v1/storm/notes",
        json={"course_id": course_id, "topic": "RAG 检索流程"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    note = resp.json()["data"]["note"]
    assert note["knowledge_base_id"] is None
    assert note["knowledge_binding_status"] == "missing"
    assert note["knowledge_insufficient"] is True
    assert all(not section["chunk_refs"] for section in note["sections"])


def test_pbl_full_flow_passed(client: TestClient, monkeypatch) -> None:
    _enable_pbl(monkeypatch)
    course_id, template_id, token = _seed_course_and_template()

    # seed 幂等
    resp = client.post(
        f"/api/v1/pbl/templates/{course_id}/seed",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["template_id"] == template_id

    # 建会话
    resp = client.post(
        "/api/v1/pbl/sessions",
        json={"template_id": template_id},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    session_uuid = resp.json()["data"]["session_uuid"]

    # 提交 m1-t1（flow + components 均非空 → 通过）
    resp = client.post(
        f"/api/v1/pbl/sessions/{session_uuid}/submissions",
        json={
            "microtask_key": "m1-t1",
            "payload": {"flow": "解析→切片→向量化→召回", "components": ["parser", "embedder"]},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["score"] == 5 and data["max_score"] == 5 and data["passed"] is True
    assert data["evaluator"] == "rule"

    # LearningEvent + LearningEventTruth 已写入
    with TestingSessionLocal() as db:
        events = db.query(LearningEvent).filter(
            LearningEvent.event_type == "pbl_artifact_evaluated"
        ).all()
        assert len(events) == 1
        assert events[0].source == "offline_rule"
        truths = db.query(LearningEventTruth).all()
        assert len(truths) == 1
        assert truths[0].event_kind == "assessment"
        # 没有已审核的 PBL→知识点映射及版本化 Decision 时，规则分数不能伪装成掌握度证据。
        assert truths[0].qualification_status == "observation_only"
        assert truths[0].eligibility_reason_code == "pbl_mapping_not_available"
        assert truths[0].is_correct is True
        # 课程无题目映射 → replay 返回 None，不生成 run 也不报错
        assert db.query(MasteryProjectionRun).count() == 0

    # 会话详情含提交
    resp = client.get(
        f"/api/v1/pbl/sessions/{session_uuid}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert len(resp.json()["data"]["submissions"]) == 1


def test_pbl_only_promotes_mastery_when_mapping_lineage_and_decision_are_bound(
    client: TestClient, monkeypatch
) -> None:
    """A rule score becomes eligible only through an immutable approved binding."""
    _enable_pbl(monkeypatch)
    course_id, template_id, token = _seed_course_and_template()
    from app.services.pbl_service import _pbl_evidence_decision_key

    with TestingSessionLocal() as db:
        template = db.get(PblTemplate, template_id)
        assert template is not None
        lineage = ArtifactSourceLineage(
            artifact_type="pbl_template",
            artifact_id=template.template_id,
            artifact_version=template.ruleset_version,
            knowledge_base_id="pbl-demo-kb",
            canonical_ref_hash=H,
            canonical_ref={"canonical_chunk_id": 1},
            document_version_id=1,
            canonical_chunk_id=1,
            index_version_id=1,
            resolution_status="resolved",
            freshness_status="fresh",
            review_status="reviewed",
            data_scope="demo",
            execution_mode="offline_rule",
            provider_role="none",
        )
        point = KnowledgePoint(
            namespace="rag",
            knowledge_key="rag-core",
            label="RAG 核心",
            data_scope="demo",
            version=1,
            status="active",
        )
        db.add_all([lineage, point])
        db.flush()
        mapping = CourseKnowledgePointMapping(
            course_id=course_id,
            knowledge_point_id=point.id,
            data_scope="demo",
            mapping_version=1,
            mapping_role="core",
            review_status="approved",
            source_lineage_id=lineage.id,
        )
        db.add(mapping)
        db.flush()
        db.add(
            PblEvidenceDecision(
                decision_key=_pbl_evidence_decision_key(
                    template=template, microtask_key="m1-t1", mapping=mapping
                ),
                decision_revision=1,
                course_id=course_id,
                data_scope="demo",
                status="approved",
                decision_sha256=H,
                reason="test approved PBL evidence chain",
            )
        )
        db.commit()

    started = client.post(
        "/api/v1/pbl/sessions",
        json={"template_id": template_id},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert started.status_code == 200, started.text
    submitted = client.post(
        f"/api/v1/pbl/sessions/{started.json()['data']['session_uuid']}/submissions",
        json={
            "microtask_key": "m1-t1",
            "payload": {"flow": "解析→切片→向量化→召回", "components": ["parser"]},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert submitted.status_code == 200, submitted.text
    with TestingSessionLocal() as db:
        truth = db.query(LearningEventTruth).one()
        binding = db.query(PblEvaluationEvidenceBinding).one()
        assert truth.qualification_status == "eligible"
        assert truth.eligibility_reason_code == "pbl_evidence_binding_approved"
        assert binding.status == "approved"
        assert binding.course_id == course_id
        assert binding.source_lineage_id is not None


def test_pbl_score_fail_and_whitelist(client: TestClient, monkeypatch) -> None:
    _enable_pbl(monkeypatch)
    _, template_id, token = _seed_course_and_template()
    resp = client.post(
        "/api/v1/pbl/sessions",
        json={"template_id": template_id},
        headers={"Authorization": f"Bearer {token}"},
    )
    session_uuid = resp.json()["data"]["session_uuid"]

    # 空 flow → 未通过
    resp = client.post(
        f"/api/v1/pbl/sessions/{session_uuid}/submissions",
        json={
            "microtask_key": "m1-t1",
            "payload": {"flow": "", "components": []},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["passed"] is False

    # 白名单外 key 拒绝
    resp = client.post(
        f"/api/v1/pbl/sessions/{session_uuid}/submissions",
        json={
            "microtask_key": "m1-t2",
            "payload": {"code_summary": "ok", "verified": True, "hack": 1},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "not in whitelist" in resp.json()["detail"]

    # 重复提交拒绝
    resp = client.post(
        f"/api/v1/pbl/sessions/{session_uuid}/submissions",
        json={
            "microtask_key": "m1-t1",
            "payload": {"flow": "a", "components": ["b"]},
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "already submitted" in resp.json()["detail"]


def test_pbl_session_requires_template_course_access(client: TestClient, monkeypatch) -> None:
    """知道全局 template 主键不能绕过课程访问控制。"""
    _enable_pbl(monkeypatch)
    _, template_id, _ = _seed_course_and_template()
    with TestingSessionLocal() as db:
        other = _create_user(db, "s14c-session-intruder")
        db.commit()
        other_token = _token_for(other)
    resp = client.post(
        "/api/v1/pbl/sessions",
        json={"template_id": template_id},
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert resp.status_code == 403


def test_pbl_components_listed_is_scored_from_payload_not_implicitly_awarded() -> None:
    """未知/未实现 criterion 不能自动计满分；components_listed 需真的有列表。"""
    from app.services.pbl_service import _rule_score

    ruleset = {
        "max_score": 2,
        "expected_keys": ["components"],
        "criteria": [{"name": "components_listed", "weight": 2}],
    }
    for components in ([], ["   "]):
        score, max_score, passed, _ = _rule_score(ruleset, {"components": components})
        assert (score, max_score, passed) == (0, 2, False)


def test_pbl_unknown_criterion_and_cross_course_seed_are_rejected_or_isolated(
    client: TestClient, monkeypatch
) -> None:
    _enable_pbl(monkeypatch)
    from app.services.pbl_service import PblError, _rule_score

    with pytest.raises(PblError, match="unsupported PBL criterion"):
        _rule_score(
            {
                "max_score": 1,
                "expected_keys": ["flow"],
                "criteria": [{"name": "always_pass", "weight": 1}],
            },
            {"flow": "anything"},
        )
    course_id, first_template_id, owner_token = _seed_course_and_template()
    with TestingSessionLocal() as db:
        owner = db.query(UserAccount).filter_by(username="s14c-user").one()
        other_course = Course(
            user_id=owner.id, title="另一门 RAG 课程", domain="rag", status="draft"
        )
        db.add(other_course)
        db.flush()
        other_course_id = other_course.id
        db.commit()
    seeded = client.post(
        f"/api/v1/pbl/templates/{other_course_id}/seed",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert seeded.status_code == 200, seeded.text
    assert seeded.json()["data"]["template_id"] != first_template_id


# ---------------------------------------------------------------------------
# STORM
# ---------------------------------------------------------------------------


def test_storm_feature_disabled(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm-off")
        db.commit()
        token = _token_for(user)
    resp = client.post(
        "/api/v1/storm/notes",
        json={"course_id": 1, "topic": "RAG 检索"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "storm_enabled=false" in resp.json()["detail"]


def test_storm_without_explicit_course_binding_is_knowledge_insufficient(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")  # 强制规则路径（无 LLM）
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm")
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        _seed_chunk(db)  # 有同域 chunk 也不能再按 domain 猜测绑定。
        db.commit()
        token = _token_for(user)
        course_id = course.id

    resp = client.post(
        "/api/v1/storm/notes",
        json={"course_id": course_id, "topic": "RAG 检索流程"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["execution_mode"] == "offline_rule"
    note = data["note"]
    assert note["contract_version"] == "storm.research-note.v1"
    assert note["knowledge_insufficient"] is True
    assert note["knowledge_binding_status"] == "missing"
    assert len(note["sections"]) == 4
    for section in note["sections"]:
        assert section["chunk_refs"] == []
        assert section["knowledge_insufficient"] is True
    assert data["artifact_uuid"]
    with TestingSessionLocal() as db:
        run = db.query(StormResearchRun).one()
        assert run.course_knowledge_binding_id is None
        assert run.status == "knowledge_insufficient"
        assert run.knowledge_insufficient is True
        assert run.provider_role == "none"
        assert run.provider_calls == 0


def test_storm_active_binding_without_verified_index_source_fails_closed_and_persists_run(
    client: TestClient, monkeypatch
) -> None:
    """An active binding is insufficient without an exact verified indexed chunk."""
    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm-no-index-source")
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        _seed_chunk(db)  # canonical row exists, but is not materialized into this index.
        index = IndexVersion(
            index_key="storm-rag",
            knowledge_base_id="rag-demo-kb",
            version_key="index-v1",
            data_scope="demo",
            status="validated",
            signature_payload={},
            signature_sha256=H,
            signature_complete=True,
            source_set_sha256=H,
            parser_signature={},
            chunker_signature={},
            embedding_signature={},
            retrieval_config={},
            execution_mode="offline_rule",
            provider_role="none",
            validated_at=datetime.now(timezone.utc),
        )
        db.add(index)
        db.flush()
        _activate_storm_authority(db, index=index)
        binding = CourseKnowledgeBinding(
            course_id=course.id,
            data_scope="demo",
            knowledge_base_id="rag-demo-kb",
            knowledge_base_version="v1",
            index_version_id=index.id,
            binding_version=1,
            status="active",
        )
        db.add(binding)
        db.commit()
        course_id = course.id
        binding_id = binding.id
        token = _token_for(user)

    response = client.post(
        "/api/v1/storm/notes",
        json={"course_id": course_id, "topic": "RAG 检索流程", "data_scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    note = response.json()["data"]["note"]
    assert note["knowledge_binding_status"] == "active_no_verified_source"
    assert note["knowledge_insufficient"] is True
    assert all(section["chunk_refs"] == [] for section in note["sections"])
    with TestingSessionLocal() as db:
        run = db.query(StormResearchRun).one()
        assert run.course_knowledge_binding_id == binding_id
        assert run.status == "knowledge_insufficient"
        assert run.knowledge_insufficient is True
        assert run.provider_calls == 0


def test_storm_persists_postverified_claim_to_canonical_chunk(
    client: TestClient, monkeypatch
) -> None:
    """A completed note records each returned excerpt against the exact chunk/hash."""
    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14c-storm-evidence")
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        _seed_chunk(db)
        chunk = db.query(CanonicalChunk).filter_by(chunk_id="chunk-rag-flow").one()
        canonical_chunk_id = chunk.id
        canonical_content_sha256 = chunk.content_sha256
        index = IndexVersion(
            index_key="storm-rag-evidence",
            knowledge_base_id="rag-demo-kb",
            version_key="index-evidence-v1",
            data_scope="demo",
            status="validated",
            signature_payload={},
            signature_sha256=H,
            signature_complete=True,
            source_set_sha256=H,
            parser_signature={},
            chunker_signature={},
            embedding_signature={},
            retrieval_config={},
            execution_mode="offline_rule",
            provider_role="none",
            validated_at=datetime.now(timezone.utc),
        )
        db.add(index)
        db.flush()
        _activate_storm_authority(db, index=index)
        vector = struct.pack("<512f", 1.0, *([0.0] * 511))
        vector_hash = hashlib.sha256(vector).hexdigest()
        frequencies = {"rag": 1, "检索": 1}
        db.add(
            IndexChunkMaterialization(
                index_version_id=index.id,
                canonical_chunk_id=chunk.id,
                document_version_id=chunk.document_version_id,
                knowledge_base_id="rag-demo-kb",
                data_scope="demo",
                document_length=2,
                term_frequencies=frequencies,
                embedding_dimensions=RETRIEVAL_EMBEDDING_DIMENSIONS,
                embedding_vector=vector,
                embedding_sha256=vector_hash,
                materialization_sha256=compute_index_chunk_materialization_sha256(
                    index_version_id=index.id,
                    canonical_chunk_id=chunk.id,
                    document_version_id=chunk.document_version_id,
                    knowledge_base_id="rag-demo-kb",
                    data_scope="demo",
                    document_length=2,
                    term_frequencies=frequencies,
                    embedding_dimensions=RETRIEVAL_EMBEDDING_DIMENSIONS,
                    embedding_sha256=vector_hash,
                ),
            )
        )
        db.flush()
        binding = CourseKnowledgeBinding(
            course_id=course.id,
            data_scope="demo",
            knowledge_base_id="rag-demo-kb",
            knowledge_base_version="v1",
            index_version_id=index.id,
            binding_version=1,
            status="active",
        )
        db.add(binding)
        db.commit()
        course_id = course.id
        token = _token_for(user)

    response = client.post(
        "/api/v1/storm/notes",
        json={"course_id": course_id, "topic": "RAG 检索流程", "data_scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    note = response.json()["data"]["note"]
    assert note["knowledge_insufficient"] is False
    assert all(section["knowledge_insufficient"] is False for section in note["sections"])
    with TestingSessionLocal() as db:
        run = db.query(StormResearchRun).one()
        assert run.status == "completed"
        from app.models.storm import StormClaimEvidence

        evidence = db.query(StormClaimEvidence).order_by(StormClaimEvidence.id).all()
        assert len(evidence) == len(note["sections"])
        assert {row.canonical_chunk_id for row in evidence} == {canonical_chunk_id}
        assert all(row.content_sha256 == canonical_content_sha256 for row in evidence)


def test_storm_rejects_a_bare_knowledge_base_id_without_typed_course_binding(
    client: TestClient, monkeypatch
) -> None:
    """A caller cannot bypass Course→KB/index provenance with a free string."""
    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    from app.services.storm_lite_service import generate_storm_note

    with TestingSessionLocal() as db:
        _seed_chunk(db)
        note = generate_storm_note(
            db,
            topic="RAG 检索流程",
            knowledge_base_id="rag-demo-kb",
        )
    assert note["knowledge_binding_status"] == "unverified"
    assert note["knowledge_base_id"] is None
    assert note["knowledge_insufficient"] is True
    assert note["provider_calls"] == 0
    assert all(section["chunk_refs"] == [] for section in note["sections"])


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
    assert {
        "pbl_template",
        "pbl_session",
        "pbl_submission",
        "pbl_evaluation",
        "pbl_evidence_decision",
        "pbl_evaluation_evidence_binding",
        "course_knowledge_binding",
        "storm_research_run",
        "storm_claim_evidence",
    } <= _tables(db)

    _run_alembic_ok(db, "downgrade", "20260805_1200")
    assert "pbl_template" not in _tables(db)
    _run_alembic_ok(db, "upgrade", "head")
    assert "pbl_template" in _tables(db)
