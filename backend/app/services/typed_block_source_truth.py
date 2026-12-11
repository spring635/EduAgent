"""Pure source-truth mapping for legacy Typed Block projections.

The Phase 4 resource contract records a resource source independently from
formal acceptance evidence.  This module translates only those known source
labels for Stage 9's read-only legacy projections; it never marks a block
formal or publishable.
"""

from __future__ import annotations


_RESOURCE_SOURCE_TYPED_BLOCK_TRUTH: dict[str, tuple[str, str]] = {
    "real_llm": ("real_provider", "generation"),
    "rule_fallback": ("fallback", "none"),
    "seed": ("seed", "none"),
    "mock": ("mock", "none"),
}


def typed_block_truth_for_resource_source(
    resource_source: str | None,
) -> tuple[str, str] | None:
    """Return execution/provider truth only for an exact known source label.

    ``None`` deliberately means the caller has no admissible source proof and
    must retain the legacy adapter's ``unknown`` default.  Do not infer
    ``offline_rule`` or a provider role from arbitrary old-table text.
    """
    if not isinstance(resource_source, str):
        return None
    return _RESOURCE_SOURCE_TYPED_BLOCK_TRUTH.get(resource_source)
