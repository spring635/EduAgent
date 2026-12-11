from __future__ import annotations

from sqlalchemy import text

from scripts import build_knowledge_index as cli


def test_mutating_cli_requires_explicit_disposable_sqlite_confirmation(
    tmp_path,
):
    args = cli.build_parser().parse_args(
        [
            "--database-url",
            f"sqlite:///{tmp_path / 'stage5.db'}",
            "bootstrap",
            "--knowledge-root",
            str(tmp_path),
        ]
    )
    try:
        cli.run(args)
    except ValueError as exc:
        assert str(exc) == "disposable_sqlite_confirmation_required"
    else:  # pragma: no cover
        raise AssertionError("mutating CLI accepted an unconfirmed database")


def test_confirmed_cli_enables_foreign_keys_and_disposes_engine(
    tmp_path, monkeypatch
):
    observed: dict[str, object] = {}
    real_create_engine = cli.create_engine

    def tracked_create_engine(*args, **kwargs):
        engine = real_create_engine(*args, **kwargs)
        original_dispose = engine.dispose

        def tracked_dispose(*dispose_args, **dispose_kwargs):
            observed["disposed"] = True
            return original_dispose(*dispose_args, **dispose_kwargs)

        engine.dispose = tracked_dispose
        return engine

    def fake_bootstrap(self, _root, **_kwargs):
        observed["foreign_keys"] = self.db.scalar(
            text("PRAGMA foreign_keys")
        )
        return {"status": "ok"}

    monkeypatch.setattr(cli, "create_engine", tracked_create_engine)
    monkeypatch.setattr(
        cli.KnowledgeLifecycleService,
        "bootstrap_legacy_manifest",
        fake_bootstrap,
    )
    args = cli.build_parser().parse_args(
        [
            "--database-url",
            f"sqlite:///{tmp_path / 'stage5.db'}",
            "--confirm-disposable-sqlite",
            "bootstrap",
            "--knowledge-root",
            str(tmp_path),
        ]
    )
    assert cli.run(args) == {"status": "ok"}
    assert observed == {"foreign_keys": 1, "disposed": True}


def test_status_cli_is_read_only_and_never_marks_runtime_drift(
    tmp_path,
    monkeypatch,
):
    observed: dict[str, object] = {}

    def fake_status(self, **kwargs):
        observed.update(kwargs)
        return {"status": "degraded"}

    monkeypatch.setattr(
        cli.KnowledgeLifecycleService,
        "get_status",
        fake_status,
    )
    args = cli.build_parser().parse_args(
        [
            "--database-url",
            f"sqlite:///{tmp_path / 'stage5.db'}",
            "status",
            "--knowledge-base-id",
            "stage5-kb",
        ]
    )
    assert cli.run(args) == {"status": "degraded"}
    assert observed["knowledge_base_id"] == "stage5-kb"
    assert observed["mark_drift"] is False


def test_build_cli_forwards_explicit_idempotent_build_request_key(
    tmp_path,
    monkeypatch,
):
    observed: dict[str, object] = {}

    def fake_build(self, knowledge_base_id, **kwargs):
        observed["knowledge_base_id"] = knowledge_base_id
        observed.update(kwargs)
        return {"status": "built"}

    monkeypatch.setattr(
        cli.KnowledgeLifecycleService,
        "build_index",
        fake_build,
    )
    args = cli.build_parser().parse_args(
        [
            "--database-url",
            f"sqlite:///{tmp_path / 'stage5.db'}",
            "--confirm-disposable-sqlite",
            "build",
            "--knowledge-base-id",
            "stage5-kb",
            "--build-request-key",
            "deployment-b",
        ]
    )
    assert cli.run(args) == {"status": "built"}
    assert observed == {
        "knowledge_base_id": "stage5-kb",
        "index_key": "canonical-keyword",
        "data_scope": "formal",
        "build_request_key": "deployment-b",
    }


def test_hybrid_build_cli_forwards_explicit_local_runtime(
    tmp_path,
    monkeypatch,
):
    observed: dict[str, object] = {}

    def fake_build(self, knowledge_base_id, **kwargs):
        observed["knowledge_base_id"] = knowledge_base_id
        observed.update(kwargs)
        return {"status": "built"}

    monkeypatch.setattr(
        cli.KnowledgeLifecycleService,
        "build_index",
        fake_build,
    )
    model_path = tmp_path / "models" / cli.LocalBgeEmbeddingProvider(
        tmp_path
    ).signature["revision"]
    args = cli.build_parser().parse_args(
        [
            "--database-url",
            f"sqlite:///{tmp_path / 'stage6.db'}",
            "--confirm-disposable-sqlite",
            "--data-scope",
            "test",
            "--retrieval-mode",
            "hybrid",
            "--embedding-provider",
            "local_bge",
            "--embedding-model-path",
            str(model_path),
            "--embedding-device",
            "cpu",
            "build",
            "--knowledge-base-id",
            "stage6-kb",
            "--build-request-key",
            "hybrid-a",
        ]
    )

    assert cli.run(args) == {"status": "built"}
    assert observed["knowledge_base_id"] == "stage6-kb"
    assert observed["index_key"] == "canonical-keyword"
    assert observed["data_scope"] == "test"
    assert observed["build_request_key"] == "hybrid-a"
    assert observed["execution_mode"] == "real_provider"
    assert observed["provider_role"] == "embedding"
    provider = observed["embedding_provider"]
    assert isinstance(provider, cli.LocalBgeEmbeddingProvider)
    assert observed["embedding_signature"] == dict(provider.signature)
    assert observed["retrieval_config"] == cli.HYBRID_RETRIEVAL_CONFIG
