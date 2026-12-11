"""Stage 13 evaluation harness package (offline, zero external dependencies).

Layout:
- config: frozen metric thresholds and gate policy
- datasets: versioned three-persona evaluation set + split consumption
- metrics: pure metric computation (denominator includes all outcomes)
- judges: injectable LLM judge protocol with offline rule/mock implementations
- runner: CLI entry point
- report: reproducible JSON/Markdown reports
- matrix: two-dimensional evidence matrix (execution mode x provider role x
  participant authenticity)
"""

from __future__ import annotations

__all__ = ["config", "datasets", "metrics", "judges", "runner", "report", "matrix"]
