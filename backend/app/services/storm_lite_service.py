"""Stage 14C STORM 轻量裁剪服务（docs/designs/stage14-14c-... §3.2）。

以"固定领域视角模板 + 本地关键词检索 + 大纲 schema + 本地 ollama（可选）"
复刻 STORM 的两阶段思想（pre-writing 多视角提问 → 带引用分节输出），
有限主题/有限轮数/安全模板。LLM 仅限本地 ollama（llm_provider=ollama）；
未配置或失败 → 规则模板大纲（fallback 标识），绝不伪装 LLM 生成。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.llm.factory import get_llm_client
from app.models.export_artifact import ExportArtifact
from app.models.knowledge import CanonicalChunk, IndexChunkMaterialization, IndexVersion
from app.models.storm import (
    CourseKnowledgeBinding,
    StormClaimEvidence,
    StormResearchRun,
)
from app.services.knowledge_retrieval_service import (
    tokenize_retrieval_query,
    tokenize_retrieval_text,
)

STORM_RESEARCH_CONTRACT = "storm.research-note.v1"
DEFAULT_VIEWPOINTS = (
    ("zero_basic", "零基础学生视角：如何用一句话理解并用最小 Demo 跑通"),
    ("backend_dev", "后端开发者视角：接口、检索、嵌入与部署实现要点"),
    ("knowledge_ops", "知识运营视角：资料、切片、索引与质检流程"),
    ("engineering", "工程实现视角：架构、错误处理与可观测性"),
)


class StormSection(BaseModel):
    """大纲分节（schema 校验失败即重试/回退规则模板）。"""

    model_config = {"extra": "forbid"}

    heading: str = Field(min_length=2, max_length=200)
    viewpoint: str = Field(min_length=2, max_length=64)
    key_points: list[str] = Field(min_length=1, max_length=10)
    chunk_refs: list[str] = Field(default_factory=list, max_length=10)


class StormOutline(BaseModel):
    """研究任务大纲合同 v1。"""

    model_config = {"extra": "forbid"}

    contract_version: str = STORM_RESEARCH_CONTRACT
    topic: str = Field(min_length=2, max_length=200)
    execution_mode: str
    sections: list[StormSection] = Field(min_length=1, max_length=8)


def _binding_is_usable(db: Session, binding: object | None) -> bool:
    """Verify the typed Course→KB/index authority at each service boundary."""
    if not isinstance(binding, CourseKnowledgeBinding):
        return False
    if binding.status != "active" or binding.data_scope not in {"demo", "formal", "test"}:
        return False
    index = db.get(IndexVersion, binding.index_version_id)
    return bool(
        index
        and index.status == "validated"
        and index.signature_complete
        and index.knowledge_base_id == binding.knowledge_base_id
        and index.data_scope == binding.data_scope
    )


def _keyword_retrieve(
    db: Session,
    query: str,
    *,
    binding: CourseKnowledgeBinding,
    top_k: int = 5,
) -> list[dict]:
    """Retrieve only verified canonical chunks materialized in this binding's index."""
    if not _binding_is_usable(db, binding):
        return []
    query_tokens = frozenset(tokenize_retrieval_query(query))
    if not query_tokens:
        return []
    stmt = (
        select(CanonicalChunk)
        .join(
            IndexChunkMaterialization,
            and_(
                IndexChunkMaterialization.canonical_chunk_id == CanonicalChunk.id,
                IndexChunkMaterialization.index_version_id == binding.index_version_id,
                IndexChunkMaterialization.document_version_id
                == CanonicalChunk.document_version_id,
                IndexChunkMaterialization.knowledge_base_id
                == CanonicalChunk.knowledge_base_id,
                IndexChunkMaterialization.data_scope == CanonicalChunk.data_scope,
            ),
        )
        .where(
            CanonicalChunk.knowledge_base_id == binding.knowledge_base_id,
            CanonicalChunk.knowledge_base_version == binding.knowledge_base_version,
            CanonicalChunk.data_scope == binding.data_scope,
            CanonicalChunk.verification_status == "verified",
        )
    )
    chunks = db.scalars(stmt.order_by(CanonicalChunk.id)).all()
    scored: list[tuple[int, dict]] = []
    for chunk in chunks:
        text = f"{chunk.content} {' '.join(chunk.heading_path or [])}"
        chunk_tokens = set(tokenize_retrieval_text(text))
        score = len(query_tokens & chunk_tokens)
        if score == 0:
            continue
        scored.append(
            (
                score,
                {
                    "canonical_chunk_id": chunk.id,
                    "chunk_id": chunk.chunk_id,
                    "document_version_id": chunk.document_version_id,
                    "content_sha256": chunk.content_sha256,
                    "heading_path": chunk.heading_path,
                    "content": chunk.content[:400],
                },
            )
        )
    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:top_k]]


def _rule_outline(topic: str, viewpoints: list[tuple[str, str]]) -> StormOutline:
    """规则模板大纲（fallback/无 LLM 路径；确定性可重放）。"""
    sections = []
    for code, label in viewpoints:
        sections.append(
            StormSection(
                heading=f"{label.split('：')[0]}：{topic}",
                viewpoint=code,
                key_points=[
                    f"从{label}收集背景与核心概念",
                    "列出关键步骤与常见误区",
                    "给出下一步学习/实践建议",
                ],
                chunk_refs=[],
            )
        )
    return StormOutline(
        contract_version=STORM_RESEARCH_CONTRACT,
        topic=topic,
        execution_mode="offline_rule",
        sections=sections,
    )


def _knowledge_insufficient_outline(
    topic: str, viewpoints: list[tuple[str, str]]
) -> StormOutline:
    """Safe output when the course has no validated KB/index binding."""
    return StormOutline(
        contract_version=STORM_RESEARCH_CONTRACT,
        topic=topic,
        execution_mode="offline_rule",
        sections=[
            StormSection(
                heading=f"{label.split('：')[0]}：{topic}",
                viewpoint=code,
                key_points=["知识不足：当前课程没有可验证的知识库与索引绑定。"],
                chunk_refs=[],
            )
            for code, label in viewpoints
        ],
    )


def _llm_outline(
    db: Session,
    topic: str,
    viewpoints: list[tuple[str, str]],
    retrieval_context: str = "",
) -> StormOutline | None:
    """本地 ollama 生成大纲（JSON schema 输出）；任何失败返回 None。

    审查 #10（P0）修复：先检索后生成——prompt 携带该课程知识库的检索片段，
    LLM 只能基于给定证据组织大纲，不得凭空编造引用。
    """
    settings = get_settings()
    if settings.llm_provider != "ollama":
        return None
    try:
        client = get_llm_client(settings=settings)
        viewpoint_lines = "\n".join(f"- {code}: {label}" for code, label in viewpoints)
        evidence_block = (
            f"\n以下是从课程知识库检索到的证据片段（引用这些片段组织要点，不要编造来源）：\n"
            f"{retrieval_context}\n"
            if retrieval_context
            else "\n（课程知识库未检索到证据；请明确标注知识不足，不得编造来源。）\n"
        )
        prompt = (
            f"你是课程研究规划助手。主题：{topic}\n"
            f"{evidence_block}"
            f"请按以下视角生成研究大纲，严格输出 JSON（不要多余文字）：\n"
            f"{viewpoint_lines}\n"
            f'JSON 格式：{{"sections":[{{"heading":"...","viewpoint":"视角代码",'
            f'"key_points":["..."],"chunk_refs":[]}}]}}\n'
            f"每个视角一节，共 {len(viewpoints)} 节。"
        )
        raw = client.chat_text(
            [{"role": "user", "content": prompt}],
            max_tokens=1600,
            temperature=0.2,
        )
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return None
        data = json.loads(raw[start : end + 1])
        outline = StormOutline(
            contract_version=STORM_RESEARCH_CONTRACT,
            topic=topic,
            execution_mode="local_llm",
            sections=[StormSection.model_validate(s) for s in data["sections"]],
        )
        if len(outline.sections) < 2:
            return None
        return outline
    except (ValidationError, ValueError, KeyError, json.JSONDecodeError):
        return None


def generate_storm_note(
    db: Session,
    *,
    topic: str,
    viewpoints: list[tuple[str, str]] | None = None,
    binding: CourseKnowledgeBinding | None = None,
    knowledge_base_id: str | None = None,
) -> dict:
    """Produce only direct, post-verifiable source excerpts for a typed binding.

    A free-form model outline cannot prove that every claim is supported by a
    canonical chunk.  Until a separately authorized provider validation path
    exists, this endpoint emits deterministic excerpts from verified indexed
    chunks, and returns ``knowledge_insufficient`` for every other case.
    ``knowledge_base_id`` remains a compatibility argument and is deliberately
    rejected unless a typed binding accompanies it.
    """
    settings = get_settings()
    if not settings.storm_enabled:
        raise StormDisabledError("feature_disabled: storm_enabled=false")
    if isinstance(binding, CourseKnowledgeBinding) and binding.data_scope == "formal":
        raise StormDisabledError(
            "formal_scope_not_available: STORM is Pilot/Test-Demo only"
        )
    vps = viewpoints or DEFAULT_VIEWPOINTS
    vps = vps[: settings.storm_viewpoints]
    usable_binding = _binding_is_usable(db, binding)
    if not usable_binding:
        reason = (
            "typed_course_knowledge_binding_required"
            if knowledge_base_id is not None
            else "knowledge_binding_missing"
        )
        return _knowledge_insufficient_note(
            topic,
            viewpoints=vps,
            binding_status="unverified" if knowledge_base_id is not None else "missing",
            fallback_reason=reason,
        )

    assert binding is not None  # narrowed by _binding_is_usable
    chunks = _keyword_retrieve(db, topic, binding=binding)
    if not chunks:
        return _knowledge_insufficient_note(
            topic,
            viewpoints=vps,
            binding_status="active_no_verified_source",
            fallback_reason="verified_indexed_source_missing",
            binding=binding,
        )

    sections: list[dict] = []
    for position, (viewpoint, label) in enumerate(vps):
        chunk = chunks[position % len(chunks)]
        excerpt = " ".join(str(chunk["content"]).split())[:400]
        if not excerpt:
            return _knowledge_insufficient_note(
                topic,
                viewpoints=vps,
                binding_status="active_no_verified_source",
                fallback_reason="verified_indexed_source_empty",
                binding=binding,
            )
        claim = f"课程证据摘录：{excerpt}"
        sections.append(
            {
                "heading": f"{label.split('：')[0]}：{topic}",
                "viewpoint": viewpoint,
                "key_points": [claim],
                "chunk_refs": [
                    {
                        "canonical_chunk_id": chunk["canonical_chunk_id"],
                        "chunk_id": chunk["chunk_id"],
                        "document_version_id": chunk["document_version_id"],
                        "content_sha256": chunk["content_sha256"],
                    }
                ],
                "knowledge_insufficient": False,
            }
        )
    return {
        "contract_version": STORM_RESEARCH_CONTRACT,
        "topic": topic,
        "data_scope": binding.data_scope,
        "execution_mode": "offline_rule",
        "knowledge_base_id": binding.knowledge_base_id,
        "knowledge_base_version": binding.knowledge_base_version,
        "knowledge_binding_status": "active",
        "knowledge_insufficient": False,
        "provider_role": "none",
        "provider_calls": 0,
        "estimated_cost_micros": 0,
        "attempts": 1,
        "fallback_used": False,
        "fallback_reason": None,
        "sections": sections,
    }


def _knowledge_insufficient_note(
    topic: str,
    *,
    viewpoints: list[tuple[str, str]],
    binding_status: str,
    fallback_reason: str,
    binding: CourseKnowledgeBinding | None = None,
) -> dict:
    outline = _knowledge_insufficient_outline(topic, viewpoints)
    return {
        "contract_version": STORM_RESEARCH_CONTRACT,
        "topic": topic,
        "data_scope": binding.data_scope if binding is not None else "demo",
        "execution_mode": "offline_rule",
        "knowledge_base_id": binding.knowledge_base_id if binding is not None else None,
        "knowledge_base_version": (
            binding.knowledge_base_version if binding is not None else None
        ),
        "knowledge_binding_status": binding_status,
        "knowledge_insufficient": True,
        "provider_role": "none",
        "provider_calls": 0,
        "estimated_cost_micros": 0,
        "attempts": 1,
        "fallback_used": False,
        "fallback_reason": fallback_reason,
        "sections": [
            {
                "heading": section.heading,
                "viewpoint": section.viewpoint,
                "key_points": list(section.key_points),
                "chunk_refs": [],
                "knowledge_insufficient": True,
            }
            for section in outline.sections
        ],
    }


class StormDisabledError(Exception):
    """STORM 开关关闭。"""


def persist_storm_note(
    db: Session,
    *,
    course_id: int,
    topic: str,
    note: dict,
    ttl_days: int = 30,
    owner_user_id: int | None = None,
    binding: CourseKnowledgeBinding | None = None,
) -> ExportArtifact:
    """Persist the note plus a typed run/evidence ledger in one transaction."""
    verified_claims = _post_verify_claim_evidence(db, binding=binding, note=note)
    if not note.get("knowledge_insufficient") and not verified_claims:
        _redact_unverified_note(note)
    raw = json.dumps(note, ensure_ascii=False, sort_keys=True)
    artifact_uuid = uuid.uuid4().hex
    data_scope = note.get("data_scope")
    if data_scope not in {"demo", "test"}:
        raise ValueError("storm note data scope is invalid")
    now = datetime.now(timezone.utc)
    row = ExportArtifact(
        artifact_uuid=artifact_uuid,
        artifact_kind="research_note",
        course_id=course_id,
        content_revision_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        file_path=None,
        storage_key=None,
        checksum_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        provider="local_llm" if note.get("execution_mode") == "local_llm" else "offline_rule",
        status="generated",
        # The note content is audit metadata, never an authorization or
        # filesystem capability.  Lifecycle/scope/owner stay typed columns.
        meta_json={"research_note": note},
        owner_user_id=owner_user_id,
        data_scope=data_scope,
        lifecycle_status="active",
        expires_at=now + timedelta(days=ttl_days),
    )
    db.add(row)
    db.flush()
    run = StormResearchRun(
        run_uuid=uuid.uuid4().hex,
        course_id=course_id,
        course_knowledge_binding_id=(binding.id if _binding_is_usable(db, binding) else None),
        topic=topic,
        topic_sha256=hashlib.sha256(topic.encode("utf-8")).hexdigest(),
        data_scope=data_scope,
        execution_mode="local_llm" if note.get("execution_mode") == "local_llm" else "offline_rule",
        provider_role="generation" if note.get("provider_role") == "generation" else "none",
        attempts=max(0, int(note.get("attempts", 1))),
        provider_calls=max(0, int(note.get("provider_calls", 0))),
        estimated_cost_micros=max(0, int(note.get("estimated_cost_micros", 0))),
        fallback_used=bool(note.get("fallback_used", False)),
        fallback_reason=(
            str(note["fallback_reason"])
            if note.get("fallback_reason") is not None
            else None
        ),
        knowledge_insufficient=bool(note.get("knowledge_insufficient")),
        status=(
            "knowledge_insufficient"
            if note.get("knowledge_insufficient")
            else "completed"
        ),
        artifact_id=row.id,
        started_at=now,
        completed_at=now,
    )
    db.add(run)
    db.flush()
    for section_index, claim_index, claim_text, chunk in verified_claims:
        db.add(
            StormClaimEvidence(
                storm_run_id=run.id,
                section_index=section_index,
                claim_index=claim_index,
                claim_text_sha256=hashlib.sha256(claim_text.encode("utf-8")).hexdigest(),
                canonical_chunk_id=chunk.id,
                document_version_id=chunk.document_version_id,
                content_sha256=chunk.content_sha256,
                index_version_id=binding.index_version_id,
                verification_status="verified",
                verified_at=now,
            )
        )
    db.flush()
    return row


def _post_verify_claim_evidence(
    db: Session,
    *,
    binding: CourseKnowledgeBinding | None,
    note: dict,
) -> list[tuple[int, int, str, CanonicalChunk]]:
    """Verify every returned claim against the current canonical/index state."""
    if note.get("knowledge_insufficient") or not _binding_is_usable(db, binding):
        return []
    assert binding is not None
    verified: list[tuple[int, int, str, CanonicalChunk]] = []
    sections = note.get("sections")
    if not isinstance(sections, list) or not sections:
        return []
    for section_index, section in enumerate(sections):
        if not isinstance(section, dict):
            return []
        claims = section.get("key_points")
        refs = section.get("chunk_refs")
        if not isinstance(claims, list) or not isinstance(refs, list) or len(claims) != len(refs):
            return []
        for claim_index, (claim, ref) in enumerate(zip(claims, refs, strict=True)):
            if not isinstance(claim, str) or not claim.strip() or not isinstance(ref, dict):
                return []
            canonical_chunk_id = ref.get("canonical_chunk_id")
            if not isinstance(canonical_chunk_id, int) or isinstance(canonical_chunk_id, bool):
                return []
            chunk = db.scalar(
                select(CanonicalChunk)
                .join(
                    IndexChunkMaterialization,
                    and_(
                        IndexChunkMaterialization.canonical_chunk_id == CanonicalChunk.id,
                        IndexChunkMaterialization.index_version_id == binding.index_version_id,
                        IndexChunkMaterialization.document_version_id
                        == CanonicalChunk.document_version_id,
                        IndexChunkMaterialization.knowledge_base_id
                        == CanonicalChunk.knowledge_base_id,
                        IndexChunkMaterialization.data_scope == CanonicalChunk.data_scope,
                    ),
                )
                .where(
                    CanonicalChunk.id == canonical_chunk_id,
                    CanonicalChunk.knowledge_base_id == binding.knowledge_base_id,
                    CanonicalChunk.knowledge_base_version == binding.knowledge_base_version,
                    CanonicalChunk.data_scope == binding.data_scope,
                    CanonicalChunk.verification_status == "verified",
                    CanonicalChunk.document_version_id == ref.get("document_version_id"),
                    CanonicalChunk.content_sha256 == ref.get("content_sha256"),
                    CanonicalChunk.chunk_id == ref.get("chunk_id"),
                )
            )
            if chunk is None:
                return []
            excerpt = " ".join(chunk.content.split())[:400]
            if claim != f"课程证据摘录：{excerpt}":
                return []
            verified.append((section_index, claim_index, claim, chunk))
    return verified


def _redact_unverified_note(note: dict) -> None:
    """Do not persist or return claims that fail post-retrieval verification."""
    note["knowledge_insufficient"] = True
    note["knowledge_binding_status"] = "active_claim_verification_failed"
    note["fallback_used"] = False
    note["fallback_reason"] = "claim_evidence_post_verification_failed"
    sections = note.get("sections")
    if not isinstance(sections, list):
        note["sections"] = []
        return
    for section in sections:
        if not isinstance(section, dict):
            continue
        section["key_points"] = ["知识不足：未检索到可验证的课程证据。"]
        section["chunk_refs"] = []
        section["knowledge_insufficient"] = True
