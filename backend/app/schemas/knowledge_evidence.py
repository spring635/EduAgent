from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


EVIDENCE_CONTRACT_VERSION = "phase6.evidence.v1"
ManifestVerificationStatus = Literal["verified", "unverified"]
CitationVerificationStatus = Literal["verified", "unverified", "isolated"]


class EvidenceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: str = Field(min_length=1)
    chunk_version: str = Field(min_length=64, max_length=64)
    title: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    verification_status: CitationVerificationStatus
    verification_reasons: tuple[str, ...] = ()


class EvidenceChunkSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    chunk_id: str = Field(min_length=1)
    chunk_version: str = Field(min_length=64, max_length=64)
    source_path: str = Field(min_length=1)
    source_version: str = Field(min_length=1)
    document_title: str = Field(min_length=1)
    heading: str = Field(min_length=1)
    heading_path: tuple[str, ...]
    occurrence_index: int = Field(ge=1)
    parser_version: str = Field(min_length=1)
    content_sha256: str = Field(min_length=64, max_length=64)
    content: str = Field(min_length=1)
    excerpt: str = ""
    verification_status: ManifestVerificationStatus
    verification_reasons: tuple[str, ...] = ()
    snapshot_sha256: str = Field(min_length=64, max_length=64)


class KnowledgeEvidenceBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["phase6.evidence.v1"] = EVIDENCE_CONTRACT_VERSION
    knowledge_base_id: str = Field(min_length=1)
    knowledge_base_version: str = Field(min_length=1)
    manifest_status: ManifestVerificationStatus
    manifest_reasons: tuple[str, ...] = ()
    query: str
    query_tags: tuple[str, ...] = ()
    knowledge_insufficient: bool
    insufficiency_reasons: tuple[str, ...] = ()
    used_chunks: tuple[EvidenceChunkSnapshot, ...] = ()
    bundle_sha256: str = Field(min_length=64, max_length=64)
