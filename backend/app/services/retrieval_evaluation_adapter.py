from __future__ import annotations

import atexit
import hashlib
import json
import os
import socket
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401 - register every table with Base metadata
from app.db.base import Base
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.markdown_knowledge_service import knowledge_base_path
from app.services.knowledge_retrieval_service import HYBRID_RETRIEVAL_CONFIG
from app.services.knowledge_retrieval_service import LocalBgeEmbeddingProvider
from app.services.knowledge_retrieval_service import RetrievalRequestV1
from app.services.knowledge_retrieval_service import file_sha256
from app.services.knowledge_retrieval_service import normalized_retrieval_config
from app.services.retrieval_evaluation_service import EvaluationQuery


_CANDIDATE_IMPLEMENTATION_FILES = (
    "alembic/versions/20260731_1300_add_hybrid_retrieval_materialization.py",
    "app/models/knowledge.py",
    "app/services/knowledge_authority.py",
    "app/services/knowledge_lifecycle_service.py",
    "app/services/knowledge_retrieval_service.py",
    "app/services/knowledge_term_policy.py",
    "app/services/markdown_knowledge_service.py",
    "app/services/retrieval_evaluation_adapter.py",
    "app/services/retrieval_evaluation_service.py",
    "scripts/run_retrieval_evaluation.py",
)


class LocalHybridEvaluationAdapter:
    """One-process, disposable SQLite adapter for the real CPU candidate.

    The model must already exist in the user cache. Every model/build/query
    operation is surrounded by a socket-forbidden guard. The same provider,
    Session, active index, and five materializations are reused for all cases.
    """

    def __init__(self) -> None:
        raw_model_path = os.getenv("EMBEDDING_MODEL_PATH", "").strip()
        if not raw_model_path:
            raise RuntimeError("EMBEDDING_MODEL_PATH is required")
        device = os.getenv("EMBEDDING_DEVICE", "cpu").strip().lower()
        if device != "cpu":
            raise RuntimeError("Stage 6 acceptance requires EMBEDDING_DEVICE=cpu")

        self._temporary = tempfile.TemporaryDirectory(
            prefix="eduagent-stage6-retrieval-eval-"
        )
        database_path = Path(self._temporary.name) / "retrieval-eval.sqlite3"
        self._engine = create_engine(
            f"sqlite:///{database_path.as_posix()}",
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(self._engine, "connect")
        def _enable_sqlite_foreign_keys(
            dbapi_connection: object,
            _connection_record: object,
        ) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

        Base.metadata.create_all(self._engine)
        session_factory = sessionmaker(
            bind=self._engine,
            class_=Session,
            expire_on_commit=False,
            future=True,
        )
        self._db = session_factory()
        self._provider = LocalBgeEmbeddingProvider(
            raw_model_path,
            device="cpu",
        )
        self.index_build_seconds = 0.0
        self.candidate_signature = ""
        self._closed = False
        self._prepare_candidate()
        atexit.register(self.close)

    def _prepare_candidate(self) -> None:
        service = KnowledgeLifecycleService(self._db)
        runtime_signature = {
            "embedding": dict(self._provider.signature),
            "retrieval": dict(HYBRID_RETRIEVAL_CONFIG),
        }
        with _network_forbidden():
            bootstrap = service.bootstrap_legacy_manifest(
                knowledge_base_path(),
                data_scope="test",
            )
            # The five-chunk acceptance metric covers warmed index
            # construction, not the one-time local model deserialization.
            # Exercise both document and query serialization paths before the
            # timer while the same socket-forbidden guard remains in force.
            _prewarm_local_embedding_provider(self._provider)
            started = time.perf_counter()
            build = service.build_index(
                bootstrap.knowledge_base_id,
                data_scope="test",
                # A real pinned local embedding model performs this build even
                # though the socket guard proves zero external dispatch.
                execution_mode="real_provider",
                provider_role="embedding",
                build_request_key="retrieval-eval-hybrid-candidate",
                embedding_provider=self._provider,
                retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            )
            validation = service.validate_index(build.index_version_id)
            self.index_build_seconds = round(time.perf_counter() - started, 3)
            if not validation.valid:
                raise RuntimeError(
                    validation.failure_code or "hybrid_index_validation_failed"
                )
            status = service.get_status(
                knowledge_base_id=bootstrap.knowledge_base_id,
                data_scope="test",
                runtime_signature=runtime_signature,
                mark_drift=False,
            )
            service.activate_index(
                knowledge_base_id=bootstrap.knowledge_base_id,
                index_version_id=build.index_version_id,
                expected_revision=status.pointer_revision,
                data_scope="test",
                reason_code="retrieval_eval_candidate",
                runtime_signature=runtime_signature,
            )
        self.candidate_signature = _derive_candidate_signature(
            provider_signature=dict(self._provider.signature),
            retrieval_config=dict(HYBRID_RETRIEVAL_CONFIG),
            index_signature_sha256=build.signature_sha256,
        )
        self._db.commit()
        self._authority = DatabaseKnowledgeAuthority(
            self._db,
            knowledge_base_id=bootstrap.knowledge_base_id,
            data_scope="test",
            runtime_signature=runtime_signature,
            embedding_provider=self._provider,
            retrieval_config=HYBRID_RETRIEVAL_CONFIG,
            allow_keyword_fallback=False,
        )

    def search(self, query: EvaluationQuery):
        request = RetrievalRequestV1(
            query=query.query,
            # Dataset required_points are evaluation truth and must never cross
            # this adapter boundary. Production generation/Tutor currently
            # provide no explicit evidence requirements, so the candidate is
            # evaluated with the same request shape.
            required_points=(),
            top_k=5,
            purpose="retrieval_evaluation",
            subject_type="retrieval_eval_case",
            subject_id=query.case_id,
            allow_keyword_fallback=False,
        )
        try:
            with _network_forbidden():
                trace = self._authority.search_with_trace(
                    request,
                    embedding_provider=self._provider,
                )
            self._db.commit()
            return trace
        except Exception:
            self._db.rollback()
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._db.close()
        self._engine.dispose()
        self._temporary.cleanup()


def create_local_hybrid_evaluation_adapter() -> LocalHybridEvaluationAdapter:
    return LocalHybridEvaluationAdapter()


def _prewarm_local_embedding_provider(
    provider: LocalBgeEmbeddingProvider,
) -> None:
    """Load and warm the fixed local encoder outside the build-time metric.

    This deliberately performs no persistence, network I/O, or candidate
    search.  It only makes the one-time CPU model load and the two serialization
    paths explicit before ``LocalHybridEvaluationAdapter`` starts timing the
    five-chunk index construction.
    """

    provider.embed_documents(("EduAGent retrieval index build warmup",))
    provider.embed_query("EduAGent 检索构建预热")


def _derive_candidate_signature(
    *,
    provider_signature: dict[str, object],
    retrieval_config: dict[str, object],
    index_signature_sha256: str,
) -> str:
    backend_root = Path(__file__).resolve().parents[2]
    implementation_hashes = {
        relative_path: file_sha256(backend_root / relative_path)
        for relative_path in _CANDIDATE_IMPLEMENTATION_FILES
    }
    payload = {
        "contract_version": "knowledge.retrieval-candidate-signature.v1",
        "provider_signature": provider_signature,
        "retrieval_config": normalized_retrieval_config(retrieval_config),
        "index_signature_sha256": index_signature_sha256,
        "implementation_sha256": implementation_hashes,
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


@contextmanager
def _network_forbidden() -> Iterator[None]:
    def _blocked(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("runtime_network_dispatch_forbidden")

    with (
        patch.object(socket.socket, "connect", _blocked),
        patch.object(socket.socket, "connect_ex", _blocked),
        patch.object(socket, "create_connection", _blocked),
    ):
        yield
