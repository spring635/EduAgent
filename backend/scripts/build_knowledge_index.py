from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.services.knowledge_lifecycle_service import (  # noqa: E402
    DEFAULT_INDEX_KEY,
    KnowledgeLifecycleError,
    KnowledgeLifecycleService,
)
from app.services.knowledge_retrieval_service import (  # noqa: E402
    HYBRID_RETRIEVAL_CONFIG,
    LocalBgeEmbeddingProvider,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Offline SQLite lifecycle utility. It never calls an LLM, "
            "Reranker, external parser, web fetcher, or external model service. "
            "Hybrid mode may run an explicitly configured local-only Embedding."
        )
    )
    parser.add_argument(
        "--database-url",
        required=True,
        help="Explicit temporary SQLite URL, for example sqlite:///stage5.db",
    )
    parser.add_argument(
        "--confirm-disposable-sqlite",
        action="store_true",
        help=(
            "Required for every mutating command. Confirms that the target is "
            "a disposable SQLite database authorized for offline validation."
        ),
    )
    parser.add_argument("--data-scope", choices=("formal", "demo", "test"), default="formal")
    parser.add_argument("--index-key", default=DEFAULT_INDEX_KEY)
    parser.add_argument(
        "--retrieval-mode",
        choices=("keyword", "hybrid"),
        default="keyword",
        help=(
            "Defaults to the unchanged Stage 5 keyword signature. Hybrid mode "
            "requires the pinned local BGE snapshot."
        ),
    )
    parser.add_argument(
        "--embedding-provider",
        choices=("none", "local_bge"),
        default="none",
    )
    parser.add_argument(
        "--embedding-model-path",
        default="",
        help=(
            "Local model snapshot path. It is used only in hybrid mode and is "
            "never persisted in an index or retrieval trace."
        ),
    )
    parser.add_argument(
        "--embedding-device",
        choices=("cpu", "cuda"),
        default="cpu",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    bootstrap = subparsers.add_parser("bootstrap")
    bootstrap.add_argument("--knowledge-root", required=True)

    build = subparsers.add_parser("build")
    build.add_argument("--knowledge-base-id", required=True)
    build.add_argument(
        "--build-request-key",
        default="default",
        help=(
            "Idempotency key for one materialized index build. Use a new "
            "explicit key only when a distinct rollback candidate is needed."
        ),
    )

    validate = subparsers.add_parser("validate")
    validate.add_argument("--index-version-id", required=True, type=int)

    activate = subparsers.add_parser("activate")
    activate.add_argument("--knowledge-base-id", required=True)
    activate.add_argument("--index-version-id", required=True, type=int)
    activate.add_argument("--expected-revision", required=True, type=int)

    rollback = subparsers.add_parser("rollback")
    rollback.add_argument("--knowledge-base-id", required=True)
    rollback.add_argument("--target-index-version-id", required=True, type=int)
    rollback.add_argument("--expected-revision", required=True, type=int)

    status = subparsers.add_parser("status")
    status.add_argument("--knowledge-base-id", required=True)

    drift = subparsers.add_parser("drift")
    drift.add_argument("--knowledge-base-id", required=True)
    drift.add_argument("--knowledge-root", required=True)

    backfill = subparsers.add_parser("backfill")
    backfill.add_argument(
        "--source-data-scope",
        required=True,
        choices=("formal", "demo", "test"),
        help="Explicit scope assertion for historical sidecars.",
    )
    backfill.add_argument(
        "--knowledge-base-id",
        required=True,
        help=(
            "Trusted knowledge-base identity, required to preserve unresolved "
            "bindings that have no canonical refs."
        ),
    )
    return parser


def run(args: argparse.Namespace) -> Any:
    url = make_url(args.database_url)
    if not url.drivername.startswith("sqlite"):
        raise ValueError("offline lifecycle CLI only accepts an explicit SQLite URL")
    if args.command != "status" and not args.confirm_disposable_sqlite:
        raise ValueError("disposable_sqlite_confirmation_required")
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    try:
        with Session(engine) as db:
            service = KnowledgeLifecycleService(db)
            provider, retrieval_config, runtime_signature = (
                _retrieval_runtime(args)
            )
            if args.command == "bootstrap":
                result = service.bootstrap_legacy_manifest(
                    args.knowledge_root,
                    data_scope=args.data_scope,
                )
            elif args.command == "build":
                build_kwargs: dict[str, Any] = {
                    "index_key": args.index_key,
                    "data_scope": args.data_scope,
                    "build_request_key": args.build_request_key,
                }
                if provider is not None and retrieval_config is not None:
                    build_kwargs.update(
                        {
                            "execution_mode": "real_provider",
                            "provider_role": "embedding",
                            "embedding_signature": dict(provider.signature),
                            "retrieval_config": retrieval_config,
                            "embedding_provider": provider,
                        }
                    )
                result = service.build_index(
                    args.knowledge_base_id,
                    **build_kwargs,
                )
            elif args.command == "validate":
                result = service.validate_index(args.index_version_id)
            elif args.command == "activate":
                activate_kwargs: dict[str, Any] = {
                    "knowledge_base_id": args.knowledge_base_id,
                    "index_version_id": args.index_version_id,
                    "expected_revision": args.expected_revision,
                    "index_key": args.index_key,
                    "data_scope": args.data_scope,
                }
                if runtime_signature is not None:
                    activate_kwargs["runtime_signature"] = runtime_signature
                result = service.activate_index(**activate_kwargs)
            elif args.command == "rollback":
                rollback_kwargs: dict[str, Any] = {
                    "knowledge_base_id": args.knowledge_base_id,
                    "target_index_version_id": args.target_index_version_id,
                    "expected_revision": args.expected_revision,
                    "index_key": args.index_key,
                    "data_scope": args.data_scope,
                }
                if runtime_signature is not None:
                    rollback_kwargs["runtime_signature"] = runtime_signature
                result = service.rollback_index(**rollback_kwargs)
            elif args.command == "status":
                status_kwargs: dict[str, Any] = {
                    "knowledge_base_id": args.knowledge_base_id,
                    "index_key": args.index_key,
                    "data_scope": args.data_scope,
                    "mark_drift": False,
                }
                if runtime_signature is not None:
                    status_kwargs["runtime_signature"] = runtime_signature
                result = service.get_status(**status_kwargs)
            elif args.command == "drift":
                drift_kwargs: dict[str, Any] = {
                    "knowledge_base_id": args.knowledge_base_id,
                    "data_scope": args.data_scope,
                }
                if runtime_signature is not None:
                    drift_kwargs["runtime_signature"] = runtime_signature
                result = service.detect_source_drift(
                    args.knowledge_root,
                    **drift_kwargs,
                )
            elif args.command == "backfill":
                result = service.backfill_evidence_sidecar_lineage(
                    data_scope=args.source_data_scope,
                    knowledge_base_id=args.knowledge_base_id,
                )
            else:  # pragma: no cover - argparse guarantees the command
                raise ValueError("unsupported command")
            if args.command != "status":
                db.commit()
            return result
    finally:
        engine.dispose()


def _retrieval_runtime(
    args: argparse.Namespace,
) -> tuple[
    LocalBgeEmbeddingProvider | None,
    dict[str, Any] | None,
    dict[str, Any] | None,
]:
    mode = str(getattr(args, "retrieval_mode", "keyword") or "keyword")
    provider_name = str(
        getattr(args, "embedding_provider", "none") or "none"
    )
    if mode == "keyword":
        if provider_name != "none":
            raise ValueError(
                "embedding_provider_requires_hybrid_retrieval_mode"
            )
        return None, None, None
    if provider_name != "local_bge":
        raise ValueError(
            "hybrid_retrieval_requires_local_bge_embedding_provider"
        )
    model_path = str(
        getattr(args, "embedding_model_path", "") or ""
    ).strip()
    if not model_path:
        raise ValueError("hybrid_retrieval_requires_embedding_model_path")
    provider = LocalBgeEmbeddingProvider(
        model_path,
        device=str(getattr(args, "embedding_device", "cpu") or "cpu"),
    )
    retrieval_config = dict(HYBRID_RETRIEVAL_CONFIG)
    return (
        provider,
        retrieval_config,
        {
            "embedding": dict(provider.signature),
            "retrieval": retrieval_config,
        },
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = run(args)
    except (KnowledgeLifecycleError, ValueError) as exc:
        code = getattr(exc, "code", "invalid_request")
        print(
            json.dumps(
                {"ok": False, "error_code": code},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2
    payload = asdict(result) if is_dataclass(result) else result
    print(
        json.dumps(
            {"ok": True, "result": payload},
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
