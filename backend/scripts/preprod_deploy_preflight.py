"""Zero-dispatch preflight for the pre-production runtime package.

It checks only local settings and optional Compose syntax. It never imports a
Provider client, reads a holdout, synthesizes audio, or starts a container.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from app.core.config import Settings, get_settings


def zero_dispatch_violations(settings: Settings) -> list[str]:
    violations: list[str] = []
    if settings.llm_provider != "none":
        violations.append("llm_provider_must_be_none")
    if settings.tutor_provider != "none":
        violations.append("tutor_provider_must_be_none")
    if settings.embedding_provider != "none":
        violations.append("embedding_provider_must_be_none")
    # Formal pre-production is deliberately constrained to the validated
    # keyword baseline.  A hybrid/vector mode can introduce a materializer or
    # embedding runtime even when the current provider selector says `none`.
    if settings.knowledge_retrieval_mode != "keyword":
        violations.append("formal_retrieval_must_be_keyword")
    if settings.tts_enabled:
        violations.append("tts_must_be_disabled")
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="EduAGent zero-dispatch preflight")
    parser.add_argument(
        "--compose",
        type=Path,
        default=None,
        help="Optionally validate this Compose file with `docker compose config --quiet`.",
    )
    args = parser.parse_args()
    settings = get_settings()
    violations = zero_dispatch_violations(settings)
    if violations:
        print(json.dumps({"status": "failed", "violations": violations}, sort_keys=True))
        return 2
    if args.compose is not None:
        result = subprocess.run(
            ["docker", "compose", "-f", str(args.compose), "config", "--quiet"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            # Compose errors may include host paths but never secrets. Do not
            # forward an arbitrary environment dump into formal evidence.
            print(json.dumps({"status": "failed", "violations": ["compose_invalid"]}))
            return 2
    print(json.dumps({"status": "ok", "dispatches": 0}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
