"""Stage 9 Typed Block fixtures / service / revision / API 定向测试（最终冻结稿适配）。

运行：python -m pytest tests/test_content_block_contracts_extra.py -q
适配要点：
- body 为判别联合对象（属性访问，非 dict 下标）；
- create_local_update 的 new_body 必须携带 block_type 判别字段；
- `scope` 必传（缺省 422）；test scope 仅管理员可读；
- 响应含课程级 course_publishable/course_publish_blockers。
"""

from __future__ import annotations

import json
import sys
from collections.abc import Generator
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1 import content_blocks as content_blocks_api
from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course, CourseSlide, UserCourse
from app.models.typed_content_block import (
    TypedContentBlock as TypedContentBlockRow,
)
from app.models.typed_content_block import TypedContentBlockRevision
from app.models.user import UserAccount
from app.schemas.typed_block import (
    TypedContentBlock,
    can_publish_formal,
    check_unknown_version,
)
from app.services.content_block_revision import (
    compute_block_revision_hash,
    create_local_update,
)
from app.services.content_block_service import (
    build_content_blocks_response,
    project_legacy_slide,
)
from app.services.personalized_rag_resource_service import build_curated_rag_package
from app.services.personalized_rag_storage_service import (
    persist_personalized_rag_package,
)

FIXTURES_PATH = Path(__file__).parent / "fixtures" / "typed_block_v1_samples.json"


def _load_fixtures() -> dict:
    return json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))


class TestFixtures:
    def test_sample_fixtures_valid(self) -> None:
        data = _load_fixtures()
        for name, payload in data["samples"].items():
            block = TypedContentBlock.model_validate(payload)
            assert block.schema_version == "typed.block.v1", name
            assert block.body.block_type == block.block_type, name
            assert block.block_category in (
                "required_knowledge",
                "required_assessment",
                "optional_presentation",
                "knowledge_gap",
            ), name

    def test_rejected_fixtures_invalid(self) -> None:
        data = _load_fixtures()
        for name, payload in data["rejected_samples"].items():
            with pytest.raises(ValidationError):
                TypedContentBlock.model_validate(payload)


class TestUnknownVersionRuntimeRoute:
    """未知合同必须在真正的入站解析路径执行分类规则，而非只留纯函数。"""

    def test_unknown_schema_only_explicit_optional_presentation_may_degrade(self) -> None:
        payload = _load_fixtures()["samples"]["valid_diagram_optional"]
        payload = {**payload, "schema_version": "typed.block.v99"}
        block = TypedContentBlock.model_validate(payload)
        verdict, reasons = check_unknown_version(
            block.schema_version, block.block_category
        )
        assert verdict == "degrade"
        assert reasons
        publishable, blockers = can_publish_formal(
            block, gate_resolver=lambda _ref: True, source_resolver=lambda _block: []
        )
        assert publishable is False
        assert any("unknown schema_version" in blocker for blocker in blockers)

    def test_unknown_schema_knowledge_gap_is_rejected_not_misclassified_optional(self) -> None:
        payload = _load_fixtures()["samples"]["valid_knowledge_gap"]
        payload = {**payload, "schema_version": "typed.block.v99"}
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(payload)


class TestOpenAPIContract:
    """OpenAPI 必须生成 Typed Block / body union components（契约可被前端 decoder 消费）。"""

    def test_openapi_generates_block_and_body_union_components(self) -> None:
        schema = app.openapi()
        components = schema.get("components", {}).get("schemas", {})
        block_schema = components.get("TypedContentBlock")
        assert block_schema is not None, "TypedContentBlock schema missing in OpenAPI"
        body = block_schema["properties"]["body"]
        # body 必须为判别联合（oneOf/anyOf + discriminator 指向 block_type）
        assert "oneOf" in body or "anyOf" in body, "body must be a union in OpenAPI"
        assert (
            body.get("discriminator", {}).get("propertyName") == "block_type"
        ), "body union discriminator must be block_type"
        for name in (
            "ParagraphBody",
            "ConceptBody",
            "ExampleBody",
            "StepsBody",
            "CodeBody",
            "SummaryBody",
            "QuizBody",
            "DiagramBody",
            "ConceptMapBody",
            "KnowledgeGapBody",
        ):
            assert name in components, f"{name} missing in OpenAPI components"

    def test_openapi_content_blocks_envelope(self) -> None:
        schema = app.openapi()
        components = schema.get("components", {}).get("schemas", {})
        envelope = components.get("ContentBlocksEnvelopeV1")
        assert envelope is not None
        data_ref = envelope["properties"]["data"]
        assert "ContentBlocksResponse" in data_ref.get("$ref", "")

    def test_openapi_scope_query_required(self) -> None:
        # scope 为必传 query 参数（缺省 422 的契约化表达）
        schema = app.openapi()
        path = schema["paths"]["/api/v1/courses/{course_id}/content-blocks"]["get"]
        scope_param = next(p for p in path["parameters"] if p["name"] == "scope")
        assert scope_param.get("required") is True


class TestService:
    def test_project_legacy_slide_not_publishable(self) -> None:
        projection = project_legacy_slide(
            course_id=1, slide_no=1, title="旧课件", layout_type="concept"
        )
        assert projection.publishable is False
        assert projection.block.legacy is True
        assert projection.block.audit_status == "warning"
        assert any("legacy" in b for b in projection.publish_blockers)

    def test_build_response_contract(self) -> None:
        response = build_content_blocks_response(
            course_id=7,
            slides=[
                {"slide_no": 1, "title": "一页", "layout_type": "concept"},
                {"slide_no": 2, "title": "二页", "layout_type": "process"},
            ],
        )
        assert response.contract_version == "typed.block.read.v1"
        assert response.course_id == 7
        assert len(response.blocks) == 2
        assert response.blocks[0].block.position == 1
        assert response.blocks[1].block.block_type == "steps"
        # 课程级字段存在；legacy 块不可发布 → course_publishable=False
        assert response.course_publishable is False
        assert response.course_publish_blockers

    def test_legacy_adapter_strips_html(self) -> None:
        # 投影层剔除 HTML 标签，防 content_md 携带脚本进入渲染层
        block = project_legacy_slide(
            course_id=1,
            slide_no=1,
            title="旧课件",
            content_md="<script>alert(1)</script>RAG 正文。",
        )
        assert "<script>" not in block.block.body.text
        assert "RAG 正文" in block.block.body.text

    def test_legacy_adapter_strips_multiline_html(self) -> None:
        # 跨行 HTML 标签（`<img`+换行+`onerror=...>`）不能被单行清理绕过
        block = project_legacy_slide(
            course_id=1,
            slide_no=1,
            title="旧课件",
            content_md="<img\nsrc=x onerror=alert(1)>RAG 正文。",
        )
        assert "<img" not in block.block.body.text
        assert "RAG 正文" in block.block.body.text


class TestRevision:
    def _block(self) -> TypedContentBlock:
        payload = _load_fixtures()["samples"]["valid_required_knowledge"]
        return TypedContentBlock.model_validate(payload)

    def test_hash_deterministic(self) -> None:
        block = self._block()
        assert compute_block_revision_hash(block) == compute_block_revision_hash(block)

    def test_hash_excludes_own_revision_hash_field(self) -> None:
        # 避免哈希自引用：revision_hash 字段不参与内容 hash
        block = self._block()
        with_hash = block.model_copy(update={"revision_hash": "a" * 64})
        assert compute_block_revision_hash(block) == compute_block_revision_hash(with_hash)

    def test_hash_excludes_governance_fields(self) -> None:
        # 最终冻结：审核/gate/stale 状态变化不改变内容 hash（进入 governance_revision）
        block = self._block()
        changed = block.model_copy(
            update={
                "audit_status": "rejected",
                "stale": True,
                "formal_gate_refs": [
                    {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1}
                ],
                "governance_revision": block.governance_revision + 1,
                "created_at": block.created_at,
                "updated_at": block.updated_at,
            }
        )
        assert compute_block_revision_hash(block) == compute_block_revision_hash(changed)

    def test_local_update_keeps_identity_and_records_hash(self) -> None:
        block = self._block()
        new_block, record = create_local_update(
            block,
            new_body={"block_type": "concept", "text": "更新后的正文。"},
            operator="tester",
        )
        assert new_block.block_id == block.block_id
        assert new_block.knowledge_point_key == block.knowledge_point_key
        assert new_block.data_scope == block.data_scope
        assert record["before_hash"] != record["after_hash"]
        assert new_block.revision_hash == record["after_hash"]
        assert record["operator"] == "tester"
        assert record["algorithm_version"] == "typed.block.revision.v1"
        assert new_block.governance_revision == block.governance_revision + 1

    def test_local_update_deepcopies_body(self) -> None:
        block = self._block()
        new_body = {"block_type": "concept", "text": "原始正文", "key_terms": ["术语"]}
        new_block, _ = create_local_update(block, new_body=new_body, operator="tester")
        new_body["text"] = "外部修改"
        new_body["key_terms"].append("外部新增")
        assert new_block.body.text == "原始正文"
        assert new_block.body.key_terms == ["术语"]

    def test_local_update_revalidates_body(self) -> None:
        # 正文更新必须重新走判别联合校验（畸形 body 拒绝）
        block = self._block()
        with pytest.raises(ValidationError):
            create_local_update(
                block,
                new_body={"block_type": "concept", "unknown_field": "boom"},
                operator="tester",
            )

    def test_local_update_resets_audit_and_clears_gates(self) -> None:
        # 整改：正文变化后 audit_status 重置 pending、formal_gate_refs 清空
        block = self._block()
        new_block, record = create_local_update(
            block,
            new_body={"block_type": "concept", "text": "更新后的正文。", "key_terms": []},
            operator="tester",
        )
        assert new_block.audit_status == "pending"
        assert new_block.formal_gate_refs == []
        assert record["audit_reset"] is True
        assert record["gate_refs_cleared"] is True
        # 更新后重新走发布判断：gate 缺失 → 不可发布
        ok, reasons = can_publish_formal(
            new_block, gate_resolver=lambda ref: True, source_resolver=lambda b: []
        )
        assert ok is False
        assert any("REAL_LLM" in r for r in reasons)


# ---------------------------------------------------------------------------
# API：GET /api/v1/courses/{course_id}/content-blocks
# ---------------------------------------------------------------------------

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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-content-blocks-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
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


def _seed_course_with_slides(status: str = "draft") -> tuple[int, int, str]:
    with TestingSessionLocal() as db:
        user = _create_user(db, "cb-owner")
        course = Course(
            user_id=user.id, title="RAG 课程", domain="rag", status=status
        )
        db.add(course)
        db.flush()
        slide = CourseSlide(
            course_id=course.id,
            slide_no=1,
            title="RAG 概览",
            layout_type="concept",
            content_md="## RAG\n\nRetrieval-Augmented Generation 概念。",
        )
        db.add(slide)
        db.commit()
        return course.id, slide.id, _token_for(user)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_active_persisted_scope_block(
    *,
    course_id: int,
    scope: str,
    block_id: str,
) -> None:
    """Seed a persisted block that must never cross a requested scope boundary."""
    # Active Scene order is unique per course, not per data scope. Keep this
    # scope-isolation fixture valid while testing both demo and test rows.
    position = {"demo": 1, "test": 2, "formal": 3}.get(scope, 4)
    with TestingSessionLocal() as db:
        row = TypedContentBlockRow(
            contract_version="typed.block.persistence.v1",
            block_id=block_id,
            course_id=course_id,
            data_scope=scope,
            legacy=True,
        )
        db.add(row)
        db.flush()
        block_payload = {
            "schema_version": "typed.block.v1",
            "block_id": block_id,
            "block_type": "concept",
            "block_category": "required_knowledge",
            "course_id": course_id,
            "position": position,
            "title": f"{scope} only",
            "body": {"block_type": "concept", "text": f"{scope} only"},
            "difficulty": "foundational",
            "execution_mode": "unknown",
            "provider_role": "none",
            "data_scope": scope,
            "audit_status": "warning",
            "validator_version": "typed.block.v1.validator.3",
            "legacy": True,
            "legacy_from": "phase5.courseware.v1",
            "legacy_production_mode": "legacy_unknown",
        }
        revision_hash = compute_block_revision_hash(
            TypedContentBlock.model_validate(block_payload)
        )
        revision = TypedContentBlockRevision(
            contract_version="typed.block.revision.persistence.v1",
            block_id=block_id,
            course_id=course_id,
            revision_no=1,
            revision_hash=revision_hash,
            schema_version="typed.block.v1",
            block_type="concept",
            block_category="required_knowledge",
            position=position,
            title=f"{scope} only",
            body={"block_type": "concept", "text": f"{scope} only"},
            difficulty="foundational",
            execution_mode="unknown",
            provider_role="none",
            data_scope=scope,
            audit_status="warning",
            validator_version="typed.block.v1.validator.3",
            legacy=True,
            legacy_from="phase5.courseware.v1",
            legacy_production_mode="legacy_unknown",
            operator="test",
        )
        db.add(revision)
        db.flush()
        row.active_revision_id = revision.id
        db.commit()


def test_content_blocks_api_requires_scope(client: TestClient) -> None:
    # scope 必传：缺省返回 422（fail closed）
    course_id, _, token = _seed_course_with_slides()
    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks", headers=_auth(token)
    )
    assert response.status_code == 422


def test_content_blocks_api_returns_legacy_projection(client: TestClient) -> None:
    course_id, _, token = _seed_course_with_slides()
    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo", headers=_auth(token)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200  # 统一 success_response 包装
    data = body["data"]
    assert data["contract_version"] == "typed.block.read.v1"
    assert data["course_id"] == course_id
    assert len(data["blocks"]) == 1
    projection = data["blocks"][0]
    assert projection["publishable"] is False
    assert projection["block"]["legacy"] is True
    assert projection["block"]["schema_version"] == "typed.block.v1"
    assert projection["block"]["body"]["block_type"] == "concept"
    assert projection["block"]["execution_mode"] == "unknown"
    assert projection["block"]["legacy_production_mode"] == "legacy_unknown"
    # content_md 已注入 legacy body.text（§5.1 旧内容可读）
    assert "Retrieval-Augmented Generation 概念" in projection["block"]["body"]["text"]
    assert any("legacy" in b for b in projection["publish_blockers"])
    # 课程级字段
    assert data["course_publishable"] is False
    assert data["course_publish_blockers"]


def test_content_blocks_api_legacy_fallback_preserves_known_handout_marker(
    client: TestClient,
) -> None:
    """An old course without Typed Block rows keeps an exact Phase 4 source label."""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "cb-marker-fallback-owner")
        course = Course(
            user_id=owner.id,
            title="marker fallback",
            domain="rag",
            status="draft",
        )
        db.add(course)
        db.flush()
        db.add(
            CourseSlide(
                course_id=course.id,
                slide_no=1,
                title="Seed handout",
                layout_type="p4rag_handout_v1__seed",
                content_md="Seed content",
            )
        )
        db.commit()
        course_id = course.id
        token = _token_for(owner)

    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo",
        headers=_auth(token),
    )
    assert response.status_code == 200
    block = response.json()["data"]["blocks"][0]["block"]
    assert block["execution_mode"] == "seed"
    assert block["provider_role"] == "none"


def test_content_blocks_api_without_typed_block_table_uses_legacy_demo_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-migration database remains readable through the old-table demo view."""
    course_id, _, token = _seed_course_with_slides()
    monkeypatch.setattr(
        content_blocks_api,
        "_typed_block_storage_available",
        lambda _db: False,
    )

    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo",
        headers=_auth(token),
    )
    assert response.status_code == 200
    blocks = response.json()["data"]["blocks"]
    assert len(blocks) == 1
    assert blocks[0]["block"]["execution_mode"] == "unknown"


def test_content_blocks_api_demo_prefers_persisted_seed_truth(client: TestClient) -> None:
    """CourseSlides must receive the persisted Seed label, not an unknown rebuild."""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "cb-persisted-seed-owner")
        course = Course(
            user_id=owner.id,
            title="placeholder",
            domain="rag",
            topic="RAG",
            status="draft",
        )
        db.add(course)
        db.flush()
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=owner.id,
            package=build_curated_rag_package("beginner", resource_source="seed"),
        )
        db.commit()
        course_id = course.id
        token = _token_for(owner)

    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo",
        headers=_auth(token),
    )
    assert response.status_code == 200
    blocks = response.json()["data"]["blocks"]
    assert blocks
    assert {item["block"]["execution_mode"] for item in blocks} == {"seed"}
    assert {item["block"]["provider_role"] for item in blocks} == {"none"}


def test_content_blocks_api_demo_does_not_fallback_from_invalid_persisted_rows(
    client: TestClient,
) -> None:
    course_id, _, token = _seed_course_with_slides()
    with TestingSessionLocal() as db:
        db.add(
            TypedContentBlockRow(
                contract_version="typed.block.persistence.v1",
                block_id="corrupt-demo-block",
                course_id=course_id,
                data_scope="demo",
                legacy=True,
            )
        )
        db.commit()

    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo",
        headers=_auth(token),
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["blocks"] == []
    assert any("integrity:" in blocker for blocker in data["course_publish_blockers"])


def test_content_blocks_api_requires_access(client: TestClient) -> None:
    course_id, _, token = _seed_course_with_slides(status="draft")
    # 匿名访问（无权）返回 404，防课程存在性枚举（与 course_service 一致）
    anonymous = client.get(f"/api/v1/courses/{course_id}/content-blocks?scope=demo")
    assert anonymous.status_code == 404
    # 其他用户（非属主/非 admin）返回 403
    with TestingSessionLocal() as db:
        other = _create_user(db, "cb-other")
        db.commit()
        other_token = _token_for(other)
    forbidden = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo", headers=_auth(other_token)
    )
    assert forbidden.status_code == 403
    # 课程不存在返回 404
    missing = client.get("/api/v1/courses/999999/content-blocks?scope=demo", headers=_auth(token))
    assert missing.status_code == 404
    # 属主可读
    ok = client.get(f"/api/v1/courses/{course_id}/content-blocks?scope=demo", headers=_auth(token))
    assert ok.status_code == 200


def test_content_blocks_api_published_course_public(client: TestClient) -> None:
    """published 课程为公开内容，匿名可读（与 course_service 一致）。"""
    course_id, _, _ = _seed_course_with_slides(status="published")
    response = client.get(f"/api/v1/courses/{course_id}/content-blocks?scope=demo")
    assert response.status_code == 200
    assert len(response.json()["data"]["blocks"]) == 1


def test_content_blocks_api_empty_course(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        user = _create_user(db, "cb-empty-owner")
        course = Course(user_id=user.id, title="空课程", domain="rag", status="published")
        db.add(course)
        db.commit()
        course_id = course.id
        token = _token_for(user)
    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo", headers=_auth(token)
    )
    assert response.status_code == 200
    assert response.json()["data"]["blocks"] == []


def test_content_blocks_api_test_scope_admin_only(client: TestClient) -> None:
    """test scope 仅管理员可读；普通用户 403（fail closed）。"""
    course_id, _, token = _seed_course_with_slides(status="published")
    # 匿名 → 403
    anon = client.get(f"/api/v1/courses/{course_id}/content-blocks?scope=test")
    assert anon.status_code == 403
    # 普通用户 → 403
    with TestingSessionLocal() as db:
        regular = _create_user(db, "cb-regular")
        db.commit()
        regular_token = _token_for(regular)
    forbidden = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=test",
        headers=_auth(regular_token),
    )
    assert forbidden.status_code == 403
    # 管理员 → 200（test 视图空块或 demo 块被过滤）
    with TestingSessionLocal() as db:
        admin = _create_user(db, "cb-admin", role="admin")
        db.commit()
        admin_token = _token_for(admin)
    ok = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=test",
        headers=_auth(admin_token),
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["data_scope"] == "test"


def test_content_blocks_api_formal_scope_returns_empty(client: TestClient) -> None:
    """§9 决议 15：formal 视图只返回 formal 块，不回退 demo 内容。"""
    course_id, _, token = _seed_course_with_slides()
    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=formal", headers=_auth(token)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["data_scope"] == "formal"
    assert data["blocks"] == []  # legacy 投影均为 demo，formal 视图必须为空

    demo_response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=demo", headers=_auth(token)
    )
    assert len(demo_response.json()["data"]["blocks"]) == 1


def test_content_blocks_api_formal_never_leaks_demo_or_test_persisted_blocks(
    client: TestClient,
) -> None:
    course_id, _, token = _seed_course_with_slides(status="published")
    _seed_active_persisted_scope_block(
        course_id=course_id,
        scope="demo",
        block_id="demo-only-persisted",
    )
    _seed_active_persisted_scope_block(
        course_id=course_id,
        scope="test",
        block_id="test-only-persisted",
    )

    formal = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=formal",
        headers=_auth(token),
    )
    assert formal.status_code == 200
    assert formal.json()["data"]["blocks"] == []

    with TestingSessionLocal() as db:
        admin = _create_user(db, "cb-scope-admin", role="admin")
        db.commit()
        admin_token = _token_for(admin)
    test_view = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=test",
        headers=_auth(admin_token),
    )
    assert test_view.status_code == 200
    assert [item["block"]["block_id"] for item in test_view.json()["data"]["blocks"]] == [
        "test-only-persisted"
    ]


def test_content_blocks_api_formal_public_read_requires_course_gate(
    client: TestClient,
) -> None:
    """An old published flag cannot make a failed formal projection public."""
    course_id, _, _ = _seed_course_with_slides(status="published")

    anonymous = client.get(f"/api/v1/courses/{course_id}/content-blocks?scope=formal")
    assert anonymous.status_code == 404

    with TestingSessionLocal() as db:
        unrelated = _create_user(db, "cb-formal-unrelated")
        db.commit()
        unrelated_token = _token_for(unrelated)
    forbidden = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=formal",
        headers=_auth(unrelated_token),
    )
    assert forbidden.status_code == 403


def test_content_blocks_api_failed_formal_is_not_an_enrolled_preview(
    client: TestClient,
) -> None:
    """Enrollment grants normal course access, never a failed-formal preview."""
    course_id, _, _ = _seed_course_with_slides(status="published")
    with TestingSessionLocal() as db:
        enrolled = _create_user(db, "cb-formal-enrolled")
        db.add(UserCourse(user_id=enrolled.id, course_id=course_id, status="saved"))
        db.commit()
        enrolled_token = _token_for(enrolled)

    response = client.get(
        f"/api/v1/courses/{course_id}/content-blocks?scope=formal",
        headers=_auth(enrolled_token),
    )

    assert response.status_code == 403
