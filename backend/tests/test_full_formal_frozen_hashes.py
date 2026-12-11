from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


BACKEND_DIR = Path(__file__).resolve().parents[1]
WORKTREE_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import full_formal_frozen_hashes as frozen_hashes
from scripts import full_formal_live_acceptance as runner


def _write_adapter(worktree: Path, source: bytes) -> Path:
    target = worktree / frozen_hashes.RAG_PACKAGE_ADAPTER_REPOSITORY_PATH
    target.parent.mkdir(parents=True)
    target.write_bytes(source)
    return target


def test_rag_adapter_legacy_freeze_hash_matches_current_symbol_source():
    assert frozen_hashes.rag_package_adapter_frozen_hash(WORKTREE_ROOT) == (
        "0358395ce0cec41d8007daa7fe48303718a49390bcead0377eff6d96d41ba8e5"
    )


def test_symbol_hash_normalizes_lf_and_crlf(tmp_path):
    source = (
        b"def build_rag_package_from_agent_outputs():\n"
        b"    return {'status': 'ok'}\n"
    )
    lf_path = _write_adapter(tmp_path / "lf", source)
    crlf_path = _write_adapter(tmp_path / "crlf", source.replace(b"\n", b"\r\n"))

    assert frozen_hashes.sha256_python_module_symbol_source(
        lf_path,
        symbol=frozen_hashes.RAG_PACKAGE_ADAPTER_SYMBOL,
    ) == frozen_hashes.sha256_python_module_symbol_source(
        crlf_path,
        symbol=frozen_hashes.RAG_PACKAGE_ADAPTER_SYMBOL,
    )


def test_worktree_path_and_symbol_change_are_verified(tmp_path):
    worktree = tmp_path / "candidate"
    source = (
        b"def build_rag_package_from_agent_outputs():\n"
        b"    return {'status': 'ok'}\n"
    )
    target = _write_adapter(worktree, source)
    initial_hash = frozen_hashes.rag_package_adapter_frozen_hash(worktree.resolve())

    target.write_bytes(source.replace(b"'ok'", b"'changed'"))

    assert frozen_hashes.rag_package_adapter_frozen_hash(worktree) != initial_hash
    with pytest.raises(frozen_hashes.FrozenHashError, match="frozen_hash_path_unavailable"):
        frozen_hashes.rag_package_adapter_frozen_hash(tmp_path / "wrong-worktree")


def test_docs_only_commit_preserves_adapter_hash(tmp_path):
    repository = tmp_path / "repository"
    repository.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repository, check=True)
    subprocess.run(["git", "config", "user.name", "Frozen Hash Test"], cwd=repository, check=True)
    _write_adapter(
        repository,
        b"def build_rag_package_from_agent_outputs():\n    return {'status': 'ok'}\n",
    )
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "code"], cwd=repository, check=True)
    initial_hash = frozen_hashes.rag_package_adapter_frozen_hash(repository)

    report = repository / "docs" / "reviews" / "report.md"
    report.parent.mkdir(parents=True)
    report.write_text("docs-only\n", encoding="utf-8")
    subprocess.run(["git", "add", "docs/reviews/report.md"], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-qm", "docs"], cwd=repository, check=True)

    assert frozen_hashes.rag_package_adapter_frozen_hash(repository) == initial_hash


def test_runner_prestart_uses_shared_rag_adapter_hash(monkeypatch):
    monkeypatch.setattr(runner, "_validate_candidate", lambda **_kwargs: None)
    args = runner.build_parser().parse_args(
        [
            "verify-frozen-hashes",
            "--worktree",
            str(WORKTREE_ROOT),
            "--expected-head",
            "a" * 40,
            "--expected-runner-sha256",
            "b" * 64,
            "--expected-rag-package-adapter-sha256",
            "0358395ce0cec41d8007daa7fe48303718a49390bcead0377eff6d96d41ba8e5",
        ]
    )

    payload = runner.verify_frozen_hashes(args)

    assert payload["result"] == "PASS"
    assert payload["status"] == "PRESTART_VALIDATED"
    assert payload["frozen_hash"]["sha256"] == (
        "0358395ce0cec41d8007daa7fe48303718a49390bcead0377eff6d96d41ba8e5"
    )
    assert payload["frozen_hash"]["repository_path"] == (
        "backend/app/services/personalized_rag_resource_service.py"
    )


def test_runner_prestart_rejects_changed_adapter_hash(monkeypatch):
    monkeypatch.setattr(runner, "_validate_candidate", lambda **_kwargs: None)
    monkeypatch.setattr(
        runner.frozen_hash_helpers,
        "rag_package_adapter_frozen_hash",
        lambda _worktree: "a" * 64,
    )
    args = runner.build_parser().parse_args(
        [
            "verify-frozen-hashes",
            "--worktree",
            str(WORKTREE_ROOT),
            "--expected-head",
            "b" * 40,
            "--expected-runner-sha256",
            "c" * 64,
            "--expected-rag-package-adapter-sha256",
            "d" * 64,
        ]
    )

    with pytest.raises(
        runner.FullLiveSafeError,
        match="full_live_rag_package_adapter_hash_mismatch",
    ):
        runner.verify_frozen_hashes(args)
