"""Stage 9 Typed Block 权威来源与正式门禁 resolver。

这里刻意只做数据库内的只读证明，绝不根据客户端 self-report、任务状态或
``provider_request_count`` 推断正式资格。当前仓库没有可验证、已封存的正式
Provider / Assessment / Audit Artifact 绑定表；因此任何声称为 ``PASS`` 的
``FormalGateRef`` 都必须保持 fail closed，直到该证据合同真实落地。

来源证明采用 Stage 5 的持久化关系，而不是“每张表各有一行即可”：

* CanonicalChunk -> DocumentVersion -> active validated IndexVersion；
* IndexDocumentVersion 和 IndexChunkMaterialization 必须精确包含该来源；
  只有已验证的离线 keyword-baseline（其契约明确没有向量物化）例外；
* 正式 Block revision 必须有同一 revision/hash 的 immutable
  ``ArtifactSourceLineage``，并且 lineage 仍 resolved/fresh/reviewed。

本模块不写库、不派发 Provider、不修复漂移；无法证明一律返回 blocker/False。
"""

from __future__ import annotations

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.models.knowledge import (
    ArtifactSourceLineage,
    CanonicalChunk,
    DocumentVersion,
    IndexChunkMaterialization,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexPointer,
)
from app.models.mastery import KnowledgePoint
from app.schemas.typed_block import FormalGateRef, TypedContentBlock
from app.services.content_block_revision import compute_block_revision_hash
from app.services.formal_evidence_service import resolve_sealed_formal_gate_artifact


TYPED_CONTENT_BLOCK_REVISION_TABLE = "typed_content_block_revision"
TYPED_CONTENT_BLOCK_TABLE = "typed_content_block"


def resolve_gate_artifact(
    db: Session,
    ref: FormalGateRef,
    course_id: int,
    *,
    block: TypedContentBlock | None = None,
) -> bool:
    """Return whether one formal gate is backed by a verifiable sealed Artifact.

    ``GenerationTask.provider_request_count`` is budget/telemetry only.  It is
    not a Provider response receipt, does not name a formal Session and is not
    bound to a content revision.  Likewise a mutable ``ReviewReport`` alone
    cannot be reused as Assessment/Audit/quality evidence.  The repository
    currently has no persisted formal Artifact envelope that binds all of:

    ``gate + course + block_id + content revision_hash + artifact_hash +
    session_id + independently verified formal outcome``.

    We validate the caller supplied binding shape first and then return False:
    absence of the server-owned envelope is *not* permission to infer it from
    a task counter or a review metric.  This deliberately keeps the historical
    ``REAL_LLM=NOT_VERIFIED`` / formal gates blocked state truthful.
    """

    if ref.status != "PASS" or course_id < 1:
        return False
    if ref.artifact_id is None or not ref.artifact_hash or not ref.session_id:
        return False
    if block is None:
        return False
    if (
        block.course_id != course_id
        or block.data_scope != "formal"
        or block.revision_hash is None
        or block.revision_hash != compute_block_revision_hash(block)
    ):
        return False

    # Only the server-owned, immutable FormalGateArtifact ledger can make a
    # positive claim.  It rechecks the current candidate SHA, the sealed PASS
    # run, formal scope, session, exact block identity and revision hash.
    # GenerationTask and ReviewReport deliberately remain insufficient.
    return resolve_sealed_formal_gate_artifact(
        db,
        gate=ref.gate,
        course_id=course_id,
        block_id=block.block_id,
        block_revision_hash=block.revision_hash,
        artifact_id=ref.artifact_id,
        artifact_hash=ref.artifact_hash,
        session_id=ref.session_id,
    )


def _scope_blocker(
    *,
    label: str,
    actual_scope: str | None,
    expected_scope: str,
) -> str | None:
    if actual_scope != expected_scope:
        return f"{label} data_scope={actual_scope!r} != block data_scope={expected_scope!r}"
    return None


def _append_source_lineage_blockers(
    db: Session,
    block: TypedContentBlock,
    *,
    knowledge_base_id: str,
    document_version_id: int,
    canonical_chunk_id: int,
    index_version_id: int,
    blockers: list[str],
) -> None:
    """Bind a formal Block's exact content revision to its immutable lineage."""

    if block.legacy or block.data_scope != "formal":
        return
    if block.revision_hash is None:
        blockers.append("revision_hash missing for formal source lineage")
        return
    computed_hash = compute_block_revision_hash(block)
    if block.revision_hash != computed_hash:
        blockers.append(
            "revision_hash does not match Typed Block content identity"
        )
        return

    lineage = db.scalar(
        select(ArtifactSourceLineage).where(
            ArtifactSourceLineage.artifact_type == "typed_content_block_revision",
            ArtifactSourceLineage.artifact_id == block.block_id,
            ArtifactSourceLineage.artifact_version == block.revision_hash,
            ArtifactSourceLineage.knowledge_base_id == knowledge_base_id,
            ArtifactSourceLineage.document_version_id == document_version_id,
            ArtifactSourceLineage.canonical_chunk_id == canonical_chunk_id,
            ArtifactSourceLineage.index_version_id == index_version_id,
            ArtifactSourceLineage.data_scope == block.data_scope,
        )
    )
    if lineage is None:
        blockers.append(
            "typed_content_block_revision lineage missing for exact block revision"
        )
        return
    if lineage.resolution_status != "resolved":
        blockers.append(
            f"typed_content_block_revision lineage resolution_status={lineage.resolution_status!r} (need resolved)"
        )
    if lineage.freshness_status != "fresh":
        blockers.append(
            f"typed_content_block_revision lineage freshness_status={lineage.freshness_status!r} (need fresh)"
        )
    if lineage.review_status != "reviewed":
        blockers.append(
            f"typed_content_block_revision lineage review_status={lineage.review_status!r} (need reviewed)"
        )
    if lineage.execution_mode != block.execution_mode:
        blockers.append(
            "typed_content_block_revision lineage execution_mode does not match block"
        )
    if lineage.provider_role != block.provider_role:
        blockers.append(
            "typed_content_block_revision lineage provider_role does not match block"
        )


def _resolve_anchor_sources(db: Session, block: TypedContentBlock, blockers: list[str]) -> None:
    """Prove the exact canonical anchor and its active-index membership."""

    anchor = block.canonical_source_anchor
    if anchor is None:
        return

    chunk = db.get(CanonicalChunk, anchor.canonical_chunk_id)
    document = db.get(DocumentVersion, anchor.document_version_id)
    index = (
        db.get(IndexVersion, anchor.index_version_id)
        if anchor.index_version_id is not None
        else None
    )

    if chunk is None:
        blockers.append(f"canonical_chunk {anchor.canonical_chunk_id} not found")
    elif chunk.verification_status != "verified":
        blockers.append(
            f"canonical_chunk {anchor.canonical_chunk_id} verification_status={chunk.verification_status!r} (need verified)"
        )

    if document is None:
        blockers.append(f"document_version {anchor.document_version_id} not found")
    if anchor.index_version_id is None:
        blockers.append("canonical_source_anchor index_version_id missing")
    elif index is None:
        blockers.append(f"index_version {anchor.index_version_id} not found")

    # Do not compare relationships until all three rows exist; return every
    # independent blocker that can be observed without guessing.
    if chunk is None or document is None or index is None:
        return

    for label, row_scope in (
        ("canonical_chunk", chunk.data_scope),
        ("document_version", document.data_scope),
        ("index_version", index.data_scope),
    ):
        mismatch = _scope_blocker(
            label=label,
            actual_scope=row_scope,
            expected_scope=block.data_scope,
        )
        if mismatch:
            blockers.append(mismatch)

    if chunk.document_version_id != document.id:
        blockers.append(
            f"canonical_chunk {chunk.id} does not belong to document_version {document.id}"
        )
    if chunk.knowledge_base_id != document.knowledge_base_id:
        blockers.append("canonical_chunk knowledge_base_id does not match document_version")
    if index.knowledge_base_id != document.knowledge_base_id:
        blockers.append("index_version knowledge_base_id does not match document_version")
    if document.parse_status != "parsed":
        blockers.append(
            f"document_version {document.id} parse_status={document.parse_status!r} (need parsed)"
        )

    source_document = db.get(KnowledgeDocument, document.document_id)
    if source_document is None:
        blockers.append(
            f"knowledge_document {document.document_id} not found for document_version {document.id}"
        )
    else:
        if source_document.knowledge_base_id != document.knowledge_base_id:
            blockers.append("knowledge_document knowledge_base_id does not match document_version")
        mismatch = _scope_blocker(
            label="knowledge_document",
            actual_scope=source_document.data_scope,
            expected_scope=block.data_scope,
        )
        if mismatch:
            blockers.append(mismatch)
        if source_document.status != "active":
            blockers.append(
                f"knowledge_document {source_document.id} status={source_document.status!r} (need active)"
            )

    if index.status != "validated":
        blockers.append(
            f"index_version {index.id} status={index.status!r} (need validated)"
        )
    if not index.signature_complete:
        blockers.append(f"index_version {index.id} signature_complete=False")

    pointer = db.scalar(
        select(KnowledgeIndexPointer).where(
            KnowledgeIndexPointer.active_index_version_id == index.id,
            KnowledgeIndexPointer.index_key == index.index_key,
            KnowledgeIndexPointer.knowledge_base_id == index.knowledge_base_id,
            KnowledgeIndexPointer.data_scope == block.data_scope,
        )
    )
    if pointer is None:
        blockers.append(f"index_version {index.id} is not the active pointer")

    association = db.scalar(
        select(IndexDocumentVersion).where(
            IndexDocumentVersion.index_version_id == index.id,
            IndexDocumentVersion.document_version_id == document.id,
            IndexDocumentVersion.knowledge_base_id == index.knowledge_base_id,
            IndexDocumentVersion.data_scope == block.data_scope,
        )
    )
    if association is None:
        blockers.append(
            "index_document_version missing for anchored index/document_version"
        )
    elif association.source_sha256 != document.source_sha256:
        blockers.append("index_document_version source_sha256 does not match document_version")

    materialization = db.scalar(
        select(IndexChunkMaterialization).where(
            IndexChunkMaterialization.index_version_id == index.id,
            IndexChunkMaterialization.canonical_chunk_id == chunk.id,
            IndexChunkMaterialization.document_version_id == document.id,
            IndexChunkMaterialization.knowledge_base_id == index.knowledge_base_id,
            IndexChunkMaterialization.data_scope == block.data_scope,
        )
    )
    if materialization is None and not _is_verified_keyword_baseline(index):
        blockers.append(
            "index_chunk_materialization missing for anchored index/document/chunk"
        )

    _append_source_lineage_blockers(
        db,
        block,
        knowledge_base_id=document.knowledge_base_id,
        document_version_id=document.id,
        canonical_chunk_id=chunk.id,
        index_version_id=index.id,
        blockers=blockers,
    )


def _is_verified_keyword_baseline(index: IndexVersion) -> bool:
    """Whether an absent vector materialisation is intentional and provable.

    Formal preproduction runs with the approved deterministic keyword index
    while Embedding/Reranker are disabled.  Such an index has no vector row to
    materialise; demanding one would either make every formal source fail or
    tempt a caller to fabricate an embedding.  The validated active
    ``IndexDocumentVersion`` relation above still binds the exact canonical
    chunk.  Hybrid/vector indexes continue to require their per-chunk
    materialisation unchanged.
    """

    # Keep this comparison literal rather than accepting a few friendly keys.
    # The index signature commits to both values; accepting a subset here would
    # allow a hybrid/vector index to masquerade as the no-embedding baseline
    # after its materialisation rows were removed.
    from app.services.knowledge_lifecycle_service import (
        EMBEDDING_NONE_SIGNATURE,
        KEYWORD_BASELINE_CONFIG,
    )

    retrieval = index.retrieval_config if isinstance(index.retrieval_config, dict) else {}
    embedding = index.embedding_signature if isinstance(index.embedding_signature, dict) else {}
    return bool(
        index.data_scope == "formal"
        and
        index.status == "validated"
        and index.signature_complete is True
        and index.execution_mode == "offline_rule"
        and index.provider_role == "none"
        and retrieval == KEYWORD_BASELINE_CONFIG
        and embedding == EMBEDDING_NONE_SIGNATURE
    )


def _resolve_knowledge_point(db: Session, block: TypedContentBlock, blockers: list[str]) -> None:
    """Validate exact id/version/key/scope rather than a loose text tag."""

    if block.knowledge_point_id is None and block.knowledge_point_version is None:
        if block.knowledge_point_key is not None:
            blockers.append(
                "knowledge_point_key provided without knowledge_point_id/version binding"
            )
        return
    kp = None
    if block.knowledge_point_id is not None and block.knowledge_point_version is not None:
        kp = db.scalar(
            select(KnowledgePoint).where(
                KnowledgePoint.id == block.knowledge_point_id,
                KnowledgePoint.version == block.knowledge_point_version,
            )
        )
    if kp is None:
        blockers.append(
            f"knowledge_point id={block.knowledge_point_id} version={block.knowledge_point_version} not found"
        )
        return
    if kp.status != "active":
        blockers.append(
            f"knowledge_point id={kp.id} version={kp.version} status={kp.status!r} (need active)"
        )
    mismatch = _scope_blocker(
        label="knowledge_point",
        actual_scope=kp.data_scope,
        expected_scope=block.data_scope,
    )
    if mismatch:
        blockers.append(mismatch)
    if block.knowledge_point_key is not None:
        expected_key = f"{kp.namespace}:{kp.knowledge_key}"
        if expected_key != block.knowledge_point_key:
            blockers.append(
                f"knowledge_point_key {block.knowledge_point_key!r} does not match knowledge_point id={kp.id} version={kp.version} ({expected_key!r})"
            )


def _resolve_inheritance(db: Session, block: TypedContentBlock, blockers: list[str]) -> None:
    """Check optional presentation inheritance against an active same-scope revision."""

    if block.inherits_from is None:
        return
    bind = db.get_bind()
    if not (
        inspect(bind).has_table(TYPED_CONTENT_BLOCK_TABLE)
        and inspect(bind).has_table(TYPED_CONTENT_BLOCK_REVISION_TABLE)
    ):
        blockers.append(
            "inherits_from cannot be resolved before Typed Block persistence is materialized"
        )
        return

    from app.models.typed_content_block import (  # noqa: PLC0415
        TypedContentBlock as TypedContentBlockRow,
    )
    from app.models.typed_content_block import TypedContentBlockRevision  # noqa: PLC0415

    row = db.scalar(
        select(TypedContentBlockRow).where(
            TypedContentBlockRow.block_id == block.inherits_from.block_id
        )
    )
    revision = db.scalar(
        select(TypedContentBlockRevision).where(
            TypedContentBlockRevision.block_id == block.inherits_from.block_id,
            TypedContentBlockRevision.revision_hash == block.inherits_from.revision_hash,
        )
    )
    if row is None or revision is None:
        blockers.append(
            f"inherits_from block {block.inherits_from.block_id!r} revision {block.inherits_from.revision_hash!r} not found"
        )
        return
    if row.course_id != block.course_id or revision.course_id != block.course_id:
        blockers.append(
            f"inherits_from block {block.inherits_from.block_id!r} belongs to another course"
        )
    if row.data_scope != block.data_scope or revision.data_scope != block.data_scope:
        blockers.append(
            f"inherits_from block {block.inherits_from.block_id!r} data_scope does not match block"
        )
    if row.active_revision_id != revision.id:
        blockers.append(
            f"inherits_from block {block.inherits_from.block_id!r} revision is not active"
        )
    if revision.audit_status != "passed":
        blockers.append(
            f"inherits_from block {block.inherits_from.block_id!r} revision {block.inherits_from.revision_hash!r} audit_status={revision.audit_status!r} (need passed)"
        )
    if revision.stale:
        blockers.append(
            f"inherits_from block {block.inherits_from.block_id!r} revision is stale"
        )


def resolve_block_sources(db: Session, block: TypedContentBlock) -> list[str]:
    """Return every source/provenance blocker for one Typed Block.

    The caller owns publication policy.  This resolver only establishes facts;
    missing source data is never interpreted as a safe default.
    """

    blockers: list[str] = []
    _resolve_anchor_sources(db, block, blockers)
    _resolve_knowledge_point(db, block, blockers)
    _resolve_inheritance(db, block, blockers)
    return blockers
