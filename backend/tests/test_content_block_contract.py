"""Stage 9 Typed Block 定向测试：合同校验、发布门禁、未知版本、legacy 适配。

运行方式（Provider-disabled）：LLM_PROVIDER=none python -m pytest tests/test_content_block_contract.py -q
适配最终冻结合同（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01）：
- body 判别联合（含 block_type 判别字段）；
- 移除 provider_roles 双写（出现即拒绝）；
- ExecutionMode 增加 unknown（legacy 无证据时使用，禁止伪标 human_authored/offline_rule）；
- required 块绑定 knowledge_point_id/version；
- optional_presentation 必须继承 anchor 或 inherits_from；
- 同一 Artifact 不得证明多个门禁；
- can_publish_formal 必须同时经 gate_resolver 与 source_resolver 证明（否则 fail closed）。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许从仓库任意 cwd 运行：将 backend 根加入 sys.path（pytest rootdir 推断不稳定）
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from pydantic import ValidationError

from app.schemas.typed_block import (
    TypedContentBlock,
    can_publish_formal,
    check_unknown_version,
    parse_knowledge_point_key,
)
from app.services.typed_block_adapter import LEGACY_FROM, adapt_course_slide_to_legacy_block


def _base_block(**overrides) -> dict:
    payload = {
        "schema_version": "typed.block.v1",
        "block_id": "rag-concept-01",
        "block_type": "concept",
        "block_category": "required_knowledge",
        "course_id": 1,
        "position": 1,
        "title": "RAG 概念",
        "body": {
            "block_type": "concept",
            "text": "Retrieval-Augmented Generation 将检索与生成结合。",
            "key_terms": [],
        },
        "difficulty": "foundational",
        "knowledge_point_key": "rag:rag_concept",
        "knowledge_point_id": 101,
        "knowledge_point_version": 1,
        "canonical_source_anchor": {"document_version_id": 1, "canonical_chunk_id": 2},
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "data_scope": "formal",
        "audit_status": "passed",
        "stale": False,
        "legacy": False,
        # 正式发布需要必需 gate PASS（可解析）与 revision_hash 证据
        "formal_gate_refs": [
            {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1},
            {"gate": "quality_gate", "status": "PASS", "artifact_id": 2},
        ],
        "revision_hash": "a" * 64,
    }
    payload.update(overrides)
    return payload


def _quiz_block(**overrides) -> dict:
    payload = _base_block(
        block_id="rag-quiz-01",
        block_type="quiz",
        block_category="required_assessment",
        title="RAG 概念自测",
        body={
            "block_type": "quiz",
            "question": "RAG 中的 R 代表？",
            "options": ["Retrieval", "Random", "Rank"],
            "answer_index": 0,
            "explanation": "R 即 Retrieval（检索）。",
        },
        formal_gate_refs=[
            {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1},
            {"gate": "quality_gate", "status": "PASS", "artifact_id": 2},
            {"gate": "assessment.v1", "status": "PASS", "artifact_id": 3},
            {"gate": "audit.v1", "status": "PASS", "artifact_id": 4},
        ],
    )
    payload.update(overrides)
    return payload


def _gate_resolver_true(ref) -> bool:
    return True


def _source_resolver_true(block: TypedContentBlock) -> list[str]:
    return []


def _publish(block: TypedContentBlock) -> tuple[bool, list[str]]:
    return can_publish_formal(
        block,
        gate_resolver=_gate_resolver_true,
        source_resolver=_source_resolver_true,
    )


class TestContractValidation:
    def test_valid_required_knowledge_block(self) -> None:
        block = TypedContentBlock.model_validate(_base_block())
        assert block.schema_version == "typed.block.v1"
        assert block.block_category == "required_knowledge"
        assert block.body.block_type == "concept"
        assert block.knowledge_point_id == 101
        assert block.knowledge_point_version == 1

    def test_extra_fields_forbidden(self) -> None:
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(unknown_field="boom"))

    def test_category_mismatch_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(block_category="optional_presentation"))

    def test_required_knowledge_without_anchor_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(canonical_source_anchor=None))

    def test_required_assessment_without_anchor_rejected(self) -> None:
        """审查 #9（P0）：必需测评块（非 legacy）必须携带 canonical 来源锚点。"""
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    block_category="required_assessment",
                    block_type="quiz",
                    canonical_source_anchor=None,
                )
            )

    def test_body_discriminator_mismatch_rejected(self) -> None:
        # body 判别联合：body.block_type 与顶层 block_type 不一致必须拒绝
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    body={
                        "block_type": "paragraph",
                        "text": "正文与类型不一致",
                    }
                )
            )

    def test_body_missing_discriminator_rejected(self) -> None:
        # 判别联合要求 body 携带 block_type
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(body={"text": "缺 block_type 判别字段"})
            )

    def test_provider_roles_dual_write_rejected(self) -> None:
        # 移除矛盾的 provider_role/provider_roles 双写：出现 provider_roles 即拒绝
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(provider_roles=["generation", "embedding"])
            )

    def test_block_id_tightened_pattern(self) -> None:
        # §9 决议 6：不允许 "ab-" / "a--b"
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(block_id="ab-"))
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(block_id="a--b"))

    def test_knowledge_point_key_segments(self) -> None:
        namespace, key = parse_knowledge_point_key("rag:rag_concept")
        assert (namespace, key) == ("rag", "rag_concept")
        with pytest.raises(ValueError):
            parse_knowledge_point_key("rag:bad:key")
        with pytest.raises(ValueError):
            parse_knowledge_point_key("bad key:x")
        # 模型层同样拒绝非法 key
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(knowledge_point_key="bad:key:with:colon"))

    def test_knowledge_gap_rules(self) -> None:
        gap = _base_block(
            block_type="knowledge_gap",
            block_category="knowledge_gap",
            canonical_source_anchor=None,
            data_scope="demo",
            execution_mode="offline_rule",
            body={
                "block_type": "knowledge_gap",
                "note": "缺口说明",
                "missing_goals": ["rag:advanced_routing"],
            },
        )
        block = TypedContentBlock.model_validate(gap)
        assert block.block_category == "knowledge_gap"
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    block_type="knowledge_gap",
                    block_category="knowledge_gap",
                    data_scope="formal",
                    body={"block_type": "knowledge_gap", "note": "缺口说明", "missing_goals": []},
                )
            )
        # knowledge_gap body 必须符合 KnowledgeGapBody（note 必填、text 为额外字段拒绝）
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    block_type="knowledge_gap",
                    block_category="knowledge_gap",
                    canonical_source_anchor=None,
                    data_scope="demo",
                    body={"block_type": "knowledge_gap", "text": "非缺口正文"},
                )
            )
        # knowledge_gap 不得携带 inherits_from
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    block_type="knowledge_gap",
                    block_category="knowledge_gap",
                    canonical_source_anchor=None,
                    data_scope="demo",
                    inherits_from={
                        "block_id": "rag-concept-01",
                        "revision_hash": "a" * 64,
                    },
                    body={"block_type": "knowledge_gap", "note": "缺口说明"},
                )
            )

    def test_required_block_without_knowledge_point_binding_rejected(self) -> None:
        # 非 legacy 必需知识/测评块必须绑定 key + id + version
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(knowledge_point_key=None))
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(knowledge_point_id=None))
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(knowledge_point_version=None))
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_quiz_block(knowledge_point_version=None))

    def test_optional_presentation_must_inherit_source(self) -> None:
        # 可选表现块必须继承 canonical 来源或已审核 Block revision
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    block_type="diagram",
                    block_category="optional_presentation",
                    canonical_source_anchor=None,
                    body={"block_type": "diagram", "description": "架构图", "caption": "RAG 架构"},
                )
            )
        # 携带 inherits_from 时合法
        block = TypedContentBlock.model_validate(
            _base_block(
                block_type="diagram",
                block_category="optional_presentation",
                canonical_source_anchor=None,
                inherits_from={"block_id": "rag-concept-01", "revision_hash": "a" * 64},
                body={"block_type": "diagram", "description": "架构图", "caption": "RAG 架构"},
            )
        )
        assert block.inherits_from.block_id == "rag-concept-01"

    def test_artifact_reuse_across_gates_rejected(self) -> None:
        # 同一 Artifact 不得证明多个独立门禁（防同一 ReviewReport 兼任多门禁）
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _quiz_block(
                    formal_gate_refs=[
                        {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1},
                        {"gate": "quality_gate", "status": "PASS", "artifact_id": 2},
                        {"gate": "assessment.v1", "status": "PASS", "artifact_id": 3},
                        {"gate": "audit.v1", "status": "PASS", "artifact_id": 3},
                    ]
                )
            )

    def test_legacy_block_anchor_and_key_exempt(self) -> None:
        # §5.1：legacy 只读投影豁免 anchor/knowledge_point 必填
        block = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=2, title="旧课件", layout_type="concept"
        )
        assert block.canonical_source_anchor is None
        assert block.knowledge_point_key is None
        assert block.knowledge_point_id is None
        assert block.legacy is True

    def test_knowledge_tags_element_length_enforced(self) -> None:
        # §3.3：每标签 1..40 字符，运行时强制
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(knowledge_tags=["x" * 41]))
        block = TypedContentBlock.model_validate(_base_block(knowledge_tags=["rag", "检索"]))
        assert block.knowledge_tags == ["rag", "检索"]

    def test_revision_hash_hex_required_when_set(self) -> None:
        # §3.6：revision_hash 为 SHA-256 hex；非 hex 拒绝，None 允许（写库前）
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(revision_hash="zz" * 32))
        block = TypedContentBlock.model_validate(
            _base_block(revision_hash="a" * 64)
        )
        assert block.revision_hash == "a" * 64

    def test_legacy_consistency(self) -> None:
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(legacy=True, legacy_from=None))
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(_base_block(legacy=False, legacy_from=LEGACY_FROM))

    def test_legacy_must_not_claim_real_provider(self) -> None:
        # legacy 投影不得伪标 real_provider/human_authored
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _base_block(
                    legacy=True,
                    legacy_from=LEGACY_FROM,
                    legacy_production_mode="legacy_unknown",
                    execution_mode="real_provider",
                )
            )


class TestPublishGate:
    def test_formal_ready_block_passes(self) -> None:
        ok, reasons = _publish(TypedContentBlock.model_validate(_base_block()))
        assert ok is True
        assert reasons == []

    def test_formal_ready_block_fails_without_resolver_proof(self) -> None:
        # 整改：现有系统无法证明 Artifact 时 fail closed（默认 resolver 恒 False）
        ok, reasons = can_publish_formal(TypedContentBlock.model_validate(_base_block()))
        assert ok is False
        assert any("cannot be resolved" in r for r in reasons)

    def test_formal_ready_block_fails_without_source_proof(self) -> None:
        # 发布判定必须调用权威来源 resolver：缺 source_resolver 时 fail closed
        ok, reasons = can_publish_formal(
            TypedContentBlock.model_validate(_base_block()),
            gate_resolver=_gate_resolver_true,
        )
        assert ok is False
        assert any("source" in r for r in reasons)

    def test_gate_fail_status_rejected(self) -> None:
        # 整改：gate status=FAIL/BLOCKED/NOT_VERIFIED 均不得发布
        for status in ("FAIL", "BLOCKED", "NOT_VERIFIED", "UNKNOWN"):
            ok, reasons = _publish(
                TypedContentBlock.model_validate(
                    _base_block(formal_gate_refs=[{"gate": "REAL_LLM", "status": status, "artifact_id": 1}])
                )
            )
            assert ok is False, status
            assert any("need PASS" in r for r in reasons)

    def test_gate_missing_rejected(self) -> None:
        ok, reasons = _publish(
            TypedContentBlock.model_validate(
                _base_block(formal_gate_refs=[{"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1}])
            )
        )
        assert ok is False
        assert any("quality_gate" in r for r in reasons)

    def test_unknown_gate_rejected(self) -> None:
        ok, reasons = _publish(
            TypedContentBlock.model_validate(
                _base_block(
                    formal_gate_refs=[
                        {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1},
                        {"gate": "quality_gate", "status": "PASS", "artifact_id": 2},
                        {"gate": "made_up_gate", "status": "PASS", "artifact_id": 3},
                    ]
                )
            )
        )
        assert ok is False
        assert any("unknown gate" in r for r in reasons)

    def test_human_authored_formal_block_passes(self) -> None:
        # §6 规则 6：human_authored 不在禁用执行方式之列（有真实来源证明时可发布）
        ok, reasons = _publish(
            TypedContentBlock.model_validate(_base_block(execution_mode="human_authored"))
        )
        assert ok is True
        assert reasons == []

    def test_unknown_execution_mode_forbidden(self) -> None:
        # 最终冻结：unknown 无法证明生产方式，禁止正式发布
        ok, reasons = _publish(
            TypedContentBlock.model_validate(_base_block(execution_mode="unknown"))
        )
        assert ok is False
        assert any("execution_mode" in r for r in reasons)

    def test_revision_hash_missing_rejected(self) -> None:
        ok, reasons = _publish(
            TypedContentBlock.model_validate(_base_block(revision_hash=None))
        )
        assert ok is False
        assert any("revision_hash" in r for r in reasons)

    def test_old_validator_version_rejected(self) -> None:
        ok, reasons = _publish(
            TypedContentBlock.model_validate(
                _base_block(validator_version="typed.block.v1.validator.1")
            )
        )
        assert ok is False
        assert any("validator_version" in r for r in reasons)

    def test_forbidden_execution_modes(self) -> None:
        for mode in ("seed", "mock", "fallback", "offline_rule", "unknown"):
            ok, reasons = _publish(
                TypedContentBlock.model_validate(_base_block(execution_mode=mode))
            )
            assert ok is False
            assert any("execution_mode" in r for r in reasons)

    def test_stale_block_rejected(self) -> None:
        ok, reasons = _publish(TypedContentBlock.model_validate(_base_block(stale=True)))
        assert ok is False
        assert any("stale" in r for r in reasons)

    def test_audit_pending_rejected(self) -> None:
        ok, reasons = _publish(
            TypedContentBlock.model_validate(_base_block(audit_status="pending"))
        )
        assert ok is False
        assert any("audit_status" in r for r in reasons)

    def test_knowledge_gap_never_published(self) -> None:
        gap = TypedContentBlock.model_validate(
            _base_block(
                block_type="knowledge_gap",
                block_category="knowledge_gap",
                canonical_source_anchor=None,
                data_scope="demo",
                execution_mode="offline_rule",
                audit_status="pending",
                body={"block_type": "knowledge_gap", "note": "缺口说明", "missing_goals": ["rag:advanced_routing"]},
            )
        )
        ok, reasons = _publish(gap)
        assert ok is False
        assert any("knowledge_gap" in r for r in reasons)

    def test_assessment_requires_gate_refs(self) -> None:
        ok, reasons = _publish(
            TypedContentBlock.model_validate(_quiz_block(formal_gate_refs=[]))
        )
        assert ok is False
        assert any("assessment.v1" in r for r in reasons)

    def test_assessment_requires_assessment_and_audit_gates(self) -> None:
        # required_assessment 必须独立 Assessment 与 Audit PASS Artifact
        ok, reasons = _publish(
            TypedContentBlock.model_validate(
                _quiz_block(
                    formal_gate_refs=[
                        {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 1},
                        {"gate": "quality_gate", "status": "PASS", "artifact_id": 2},
                    ]
                )
            )
        )
        assert ok is False
        assert any("assessment.v1" in r for r in reasons)
        assert any("audit.v1" in r for r in reasons)

    def test_quiz_without_answer_rejected_for_formal(self) -> None:
        # 正式 quiz 块必须有确定答案（answer_index 非 None）
        with pytest.raises(ValidationError):
            TypedContentBlock.model_validate(
                _quiz_block(
                    body={
                        "block_type": "quiz",
                        "question": "RAG 中的 R 代表？",
                        "options": ["Retrieval", "Random", "Rank"],
                        "answer_index": None,
                    }
                )
            )

    def test_legacy_projection_rejected(self) -> None:
        legacy = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=1, title="旧课件", layout_type="concept"
        )
        ok, reasons = can_publish_formal(legacy)
        assert ok is False
        assert any("legacy" in r for r in reasons)


class TestUnknownVersion:
    def test_required_block_unknown_version_rejected(self) -> None:
        verdict, reasons = check_unknown_version("typed.block.v99", "required_knowledge")
        assert verdict == "reject"
        assert any("unknown schema_version" in r for r in reasons)

    def test_optional_presentation_may_degrade(self) -> None:
        verdict, reasons = check_unknown_version("typed.block.v99", "optional_presentation")
        assert verdict == "degrade"
        assert any("degrade" in r for r in reasons)

    def test_knowledge_gap_unknown_version_rejects(self) -> None:
        # 只有明确 optional_presentation 可降级；缺口块不能被误归类为可选表现。
        verdict, _ = check_unknown_version("typed.block.v99", "knowledge_gap")
        assert verdict == "reject"

    def test_known_version_ok(self) -> None:
        verdict, reasons = check_unknown_version("typed.block.v1", "required_knowledge")
        assert verdict == "ok"
        assert reasons == []


class TestLegacyAdapter:
    def test_slide_to_legacy_block(self) -> None:
        block = adapt_course_slide_to_legacy_block(
            course_id=7,
            slide_no=3,
            title="RAG 检索流程",
            layout_type="process",
            difficulty_marker="intermediate",
            knowledge_tags=["rag", "检索"],
            generation_source="seed",
        )
        assert block.legacy is True
        assert block.legacy_from == LEGACY_FROM
        assert block.audit_status == "warning"
        assert block.data_scope == "demo"
        assert block.canonical_source_anchor is None
        assert block.knowledge_point_key is None
        assert block.block_type == "steps"
        assert block.body.block_type == "steps"
        # difficulty_marker 映射（§3.2）
        assert block.difficulty == "intermediate"
        # 有真实生产方式证据（EXECUTION_MODES 内）：映射真实枚举值 + unverified（禁止无证据伪写）
        assert block.execution_mode == "seed"
        assert block.legacy_production_mode == "unverified"
        # 适配块身份稳定
        assert block.block_id == "legacy-7-slide-3"

    def test_slide_without_source_evidence_uses_unknown(self) -> None:
        # 无生产方式证据：execution_mode=unknown（显式 unknown 状态，禁止伪标 human_authored/offline_rule）
        block = adapt_course_slide_to_legacy_block(
            course_id=7, slide_no=1, title="旧课件", layout_type="concept"
        )
        assert block.execution_mode == "unknown"
        assert block.legacy_production_mode == "legacy_unknown"

    def test_known_real_provider_legacy_label_stays_non_formal(self) -> None:
        block = adapt_course_slide_to_legacy_block(
            course_id=7,
            slide_no=1,
            title="已知来源课件",
            generation_source="real_provider",
            provider_role="generation",
        )
        assert block.execution_mode == "real_provider"
        assert block.provider_role == "generation"
        assert block.data_scope == "demo"
        assert block.legacy_production_mode == "unverified"
        publishable, blockers = can_publish_formal(block)
        assert publishable is False
        assert any("legacy" in blocker for blocker in blockers)

    def test_legacy_real_provider_truth_label_requires_generation_and_unverified(self) -> None:
        block = adapt_course_slide_to_legacy_block(
            course_id=7,
            slide_no=1,
            title="已知来源课件",
            generation_source="real_provider",
            provider_role="generation",
        )
        invalid_provider_role = block.model_dump(mode="json")
        invalid_provider_role["provider_role"] = "none"
        with pytest.raises(ValidationError, match="provider_role='generation'"):
            TypedContentBlock.model_validate(invalid_provider_role)

        invalid_production_mode = block.model_dump(mode="json")
        invalid_production_mode["legacy_production_mode"] = "legacy_unknown"
        with pytest.raises(ValidationError, match="legacy_production_mode='unverified'"):
            TypedContentBlock.model_validate(invalid_production_mode)

        invalid_scope = block.model_dump(mode="json")
        invalid_scope["data_scope"] = "formal"
        with pytest.raises(ValidationError, match="must not use data_scope=formal"):
            TypedContentBlock.model_validate(invalid_scope)

    def test_legacy_block_never_formal(self) -> None:
        block = adapt_course_slide_to_legacy_block(course_id=7, slide_no=3, title="旧课件")
        ok, _ = can_publish_formal(block)
        assert ok is False

    def test_legacy_adapter_old_data_tolerance(self) -> None:
        # §5.1 旧内容可读：超长 title / 超多与超长 tags / 非法 slide_no 均不抛错
        block = adapt_course_slide_to_legacy_block(
            course_id=1,
            slide_no=0,
            title="x" * 300,
            layout_type="process",
            knowledge_tags=["t" * 60] * 12,
        )
        assert block.title == "x" * 200
        assert block.position == 1
        assert len(block.knowledge_tags) == 8
        assert all(len(tag) <= 40 for tag in block.knowledge_tags)
        assert block.legacy is True

    def test_legacy_adapter_single_char_title_and_negative_slide(self) -> None:
        # §5.1：单字符 title 回退兜底；负数 slide_no 生成合法 block_id/position
        block = adapt_course_slide_to_legacy_block(
            course_id=1, slide_no=-3, title="a"
        )
        assert block.title == "Legacy item 1"
        assert block.position == 1
        assert block.block_id == "legacy-1-slide-1"
