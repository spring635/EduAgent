from __future__ import annotations

import ast
import hashlib
from pathlib import Path
import re


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RAG_PACKAGE_ADAPTER_DISPLAY_NAME = "RAG Package Adapter"
RAG_PACKAGE_ADAPTER_REPOSITORY_PATH = Path(
    "backend/app/services/personalized_rag_resource_service.py"
)
RAG_PACKAGE_ADAPTER_SYMBOL = "build_rag_package_from_agent_outputs"
RAG_PACKAGE_ADAPTER_HASH_INPUT_RULE = "python_module_symbol_source_utf8_lf"


class FrozenHashError(RuntimeError):
    pass


def _resolve_repository_file(worktree: Path, repository_path: Path) -> Path:
    try:
        resolved_worktree = worktree.resolve(strict=True)
        resolved_file = (resolved_worktree / repository_path).resolve(strict=True)
    except OSError as exc:
        raise FrozenHashError("frozen_hash_path_unavailable") from exc
    if not resolved_file.is_file() or resolved_worktree not in resolved_file.parents:
        raise FrozenHashError("frozen_hash_path_invalid")
    return resolved_file


def _normalized_utf8_source(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeDecodeError) as exc:
        raise FrozenHashError("frozen_hash_source_unavailable") from exc


def sha256_python_module_symbol_source(
    path: Path,
    *,
    symbol: str,
) -> str:
    source = _normalized_utf8_source(path)
    try:
        module = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        raise FrozenHashError("frozen_hash_source_invalid") from exc
    target = next(
        (
            node
            for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == symbol
        ),
        None,
    )
    if target is None:
        raise FrozenHashError("frozen_hash_symbol_missing")
    start_line = min(
        [target.lineno, *(decorator.lineno for decorator in target.decorator_list)]
    )
    lines = source.splitlines(keepends=True)
    source_bytes = "".join(lines[start_line - 1 : target.end_lineno]).encode("utf-8")
    return hashlib.sha256(source_bytes).hexdigest()


def rag_package_adapter_frozen_hash(worktree: Path) -> str:
    source_path = _resolve_repository_file(
        worktree,
        RAG_PACKAGE_ADAPTER_REPOSITORY_PATH,
    )
    return sha256_python_module_symbol_source(
        source_path,
        symbol=RAG_PACKAGE_ADAPTER_SYMBOL,
    )


def validate_expected_hash(value: str) -> str:
    normalized = str(value or "").lower()
    if SHA256_RE.fullmatch(normalized) is None:
        raise FrozenHashError("frozen_hash_expected_invalid")
    return normalized
