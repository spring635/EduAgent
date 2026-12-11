from app.services.markdown_knowledge_service import KnowledgeChunk
from app.services.knowledge_retrieval_service import (
    EMBEDDING_SIGNATURE_CONTRACT_VERSION,
    HYBRID_RETRIEVAL_CONFIG,
    materialize_chunks,
    serialize_embedding_document,
)
from app.services.retrieval_evaluation_adapter import (
    _prewarm_local_embedding_provider,
)


def test_local_embedding_prewarm_exercises_document_and_query_paths():
    class FakeLocalProvider:
        def __init__(self) -> None:
            self.calls: list[tuple[str, object]] = []

        def embed_documents(self, texts):
            self.calls.append(("documents", tuple(texts)))
            return [[0.0]]

        def embed_query(self, text):
            self.calls.append(("query", text))
            return [0.0]

    provider = FakeLocalProvider()

    _prewarm_local_embedding_provider(provider)  # type: ignore[arg-type]

    assert provider.calls == [
        ("documents", ("EduAGent retrieval index build warmup",)),
        ("query", "EduAGent 检索构建预热"),
    ]


def test_materialization_batches_all_five_documents_into_one_embedding_call():
    class CapturingProvider:
        @property
        def signature(self):
            return {
                "contract_version": EMBEDDING_SIGNATURE_CONTRACT_VERSION,
                "provider_role": "embedding",
                "dimensions": 512,
            }

        def __init__(self) -> None:
            self.document_batches: list[tuple[str, ...]] = []

        def embed_documents(self, texts):
            batch = tuple(texts)
            self.document_batches.append(batch)
            return [[1.0, *([0.0] * 511)] for _ in batch]

    def chunk(index: int) -> KnowledgeChunk:
        return KnowledgeChunk(
            chunk_id=f"chunk-{index}",
            chunk_version=f"version-{index}",
            identity_version="canonical-chunk-id.v1",
            document_title="RAG Demo",
            heading=f"Heading {index}",
            source_path="rag_demo.md",
            domain="RAG",
            difficulty="beginner",
            knowledge_tags=[],
            prerequisites=[],
            excerpt=f"excerpt {index}",
            content=f"content {index}",
            heading_path=[f"Heading {index}"],
            occurrence_index=1,
            parser_version="test-parser-v1",
            source_version="test-source-v1",
            source_sha256="a" * 64,
            content_sha256="b" * 64,
            knowledge_base_id="test-kb",
            knowledge_base_version="test-kb-v1",
            verification_status="verified",
            verification_reasons=[],
        )

    provider = CapturingProvider()
    chunks = tuple(chunk(index) for index in range(5))

    result = materialize_chunks(
        chunks,
        provider,  # type: ignore[arg-type]
        retrieval_config=HYBRID_RETRIEVAL_CONFIG,
    )

    assert len(result) == 5
    assert provider.document_batches == [
        tuple(serialize_embedding_document(item) for item in chunks)
    ]
