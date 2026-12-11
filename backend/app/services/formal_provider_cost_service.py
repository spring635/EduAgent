"""Fail-closed accounting for real-Provider formal execution.

The normal generation budget records dispatch counts.  It intentionally does
not claim a monetary cost because a transport retry or a provider response
without usage cannot be priced safely.  This module accepts only the safe
token envelopes emitted by :mod:`app.services.llm_service`, snapshots the
configured price version, and produces an immutable-safe receipt payload for
the formal-session ledger.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence


class FormalProviderCostError(ValueError):
    """A formal Provider cost cannot be proven from safe telemetry."""


@dataclass(frozen=True)
class FormalProviderCostReceipt:
    pricing_version: str
    input_cny_micros_per_million_tokens: int
    output_cny_micros_per_million_tokens: int
    input_tokens: int
    output_tokens: int
    physical_dispatches: int
    actual_cost_cny_micros: int
    usage_sha256: str


def calculate_formal_provider_cost(
    traces: Sequence[Mapping[str, Any]],
    *,
    settings: Any,
) -> FormalProviderCostReceipt:
    """Calculate only when every physical dispatch has exact token usage.

    Strict formal generation sets a single transport attempt.  A retry is
    rejected instead of guessing whether a failed request was billable.  The
    caller may seal the returned scalar/hash receipt, but never raw traces.
    """

    pricing_version = str(
        getattr(settings, "formal_generation_pricing_version", "") or ""
    ).strip()
    input_rate = _positive_int(
        getattr(
            settings,
            "formal_generation_input_cny_micros_per_million_tokens",
            None,
        )
    )
    output_rate = _positive_int(
        getattr(
            settings,
            "formal_generation_output_cny_micros_per_million_tokens",
            None,
        )
    )
    if not pricing_version or input_rate is None or output_rate is None:
        raise FormalProviderCostError("pricing_unconfigured")
    if not traces:
        raise FormalProviderCostError("usage_incomplete")

    safe_rows: list[dict[str, int]] = []
    for trace in traces:
        attempts = _nonnegative_int(trace.get("attempt_count"))
        if attempts != 1:
            raise FormalProviderCostError("retry_forbidden")
        if trace.get("usage_complete") is not True:
            raise FormalProviderCostError("usage_incomplete")
        input_tokens = _nonnegative_int_or_none(trace.get("input_tokens"))
        output_tokens = _nonnegative_int_or_none(trace.get("output_tokens"))
        total_tokens = _nonnegative_int_or_none(trace.get("total_tokens"))
        if (
            input_tokens is None
            or output_tokens is None
            or total_tokens is None
            or total_tokens != input_tokens + output_tokens
        ):
            raise FormalProviderCostError("usage_incomplete")
        safe_rows.append(
            {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
            }
        )

    input_tokens = sum(item["input_tokens"] for item in safe_rows)
    output_tokens = sum(item["output_tokens"] for item in safe_rows)
    actual_cost = _cost_micros(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        input_rate=input_rate,
        output_rate=output_rate,
    )
    usage_hash = hashlib.sha256(
        json.dumps(
            {"pricing_version": pricing_version, "traces": safe_rows},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return FormalProviderCostReceipt(
        pricing_version=pricing_version,
        input_cny_micros_per_million_tokens=input_rate,
        output_cny_micros_per_million_tokens=output_rate,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        physical_dispatches=len(safe_rows),
        actual_cost_cny_micros=actual_cost,
        usage_sha256=usage_hash,
    )


def _cost_micros(
    *,
    input_tokens: int,
    output_tokens: int,
    input_rate: int,
    output_rate: int,
) -> int:
    # Currency budget enforcement must be exact even for a malformed or
    # unexpectedly large provider usage value.  Float division silently loses
    # integer precision above 2**53 and could understate a formal-session cost.
    divisor = 1_000_000
    return (
        (input_tokens * input_rate + divisor - 1) // divisor
        + (output_tokens * output_rate + divisor - 1) // divisor
    )


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return -1
    return value


def _nonnegative_int_or_none(value: object) -> int | None:
    parsed = _nonnegative_int(value)
    return parsed if parsed >= 0 else None
