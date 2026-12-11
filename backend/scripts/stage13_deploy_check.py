"""Stage 13 deployment reproducibility check — offline, no external calls.

Validates (per docs/ops/stage13-runbook.md):
1. alembic migration head is a single head (resolved dynamically instead of
   hard-coding a revision id, so the check stays valid as migrations evolve).
2. Settings boundary validation loads (LLM_PROVIDER=none, retrieval mode
   keyword/hybrid both accepted).
3. Evaluation dataset + freeze integrity (hash matches).
4. Offline evaluation runner dry-run works end to end.

Exit code 0 = reproducible baseline; non-zero = deployment evidence FAIL.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def check_migration_head() -> bool:
    env = dict(os.environ, DATABASE_URL="sqlite:///:memory:")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        print(f"[FAIL] alembic heads: {result.stderr.strip()}")
        return False
    heads = (result.stdout + result.stderr).strip()
    head_ids = re.findall(r"^(\S+)\s+\(head\)", heads, flags=re.MULTILINE)
    if len(head_ids) != 1:
        print(f"[FAIL] expected single head, got: {heads!r}")
        return False
    print(f"[PASS] alembic heads: single head {head_ids[0]}")
    return True


def check_settings_boundary() -> bool:
    from app.core.config import Settings

    ok = True
    for provider in ("none", "ollama"):
        try:
            Settings(llm_provider=provider, knowledge_retrieval_mode="keyword")
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] Settings(llm_provider={provider}): {exc}")
            ok = False
    for mode in ("keyword", "hybrid"):
        try:
            kwargs = {"llm_provider": "none", "knowledge_retrieval_mode": mode}
            if mode == "hybrid":
                kwargs["embedding_provider"] = "local_bge"
                kwargs["embedding_model_path"] = "models/bge-small-zh-v1.5"
            Settings(**kwargs)
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] Settings(knowledge_retrieval_mode={mode}): {exc}")
            ok = False
    try:
        Settings(llm_provider="unsupported", knowledge_retrieval_mode="keyword")
        print("[FAIL] unsupported llm_provider accepted")
        ok = False
    except Exception:  # noqa: BLE001
        print("[PASS] unsupported llm_provider rejected")
    if ok:
        print("[PASS] settings boundary validation")
    return ok


def check_dataset_freeze() -> bool:
    from evals.datasets import (
        check_dataset_freeze,
        default_dataset_paths,
        load_evaluation_set,
        load_freeze,
    )

    dataset_path, freeze_path, _ = default_dataset_paths()
    dataset = load_evaluation_set(dataset_path)
    freeze = load_freeze(freeze_path)
    check_dataset_freeze(dataset, freeze)
    print(
        f"[PASS] eval dataset {dataset.dataset_id} v{dataset.dataset_version} "
        f"sha256={dataset.sha256}"
    )
    return True


def check_offline_runner() -> bool:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals.runner",
            "--dimension",
            "retrieval",
            "--split",
            "development",
            "--dry-run",
        ],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        print(f"[FAIL] offline runner dry-run: {result.stderr.strip()}")
        return False
    print(f"[PASS] offline runner dry-run: {result.stdout.strip()}")
    return True


def main() -> int:
    checks = {
        "migration_head": check_migration_head,
        "settings_boundary": check_settings_boundary,
        "dataset_freeze": check_dataset_freeze,
        "offline_runner": check_offline_runner,
    }
    results = {name: fn() for name, fn in checks.items()}
    for name, ok in results.items():
        if not ok:
            print(f"[FAIL] {name}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
