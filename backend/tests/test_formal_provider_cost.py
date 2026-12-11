"""Fail-closed accounting contracts for formal Provider execution."""

from types import SimpleNamespace

import pytest


def _settings(**overrides):
    values = {
        "formal_generation_pricing_version": "formal-price-v1",
        "formal_generation_input_cny_micros_per_million_tokens": 1_000_000,
        "formal_generation_output_cny_micros_per_million_tokens": 2_000_000,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_formal_provider_cost_requires_complete_usage_for_every_dispatch() -> None:
    from app.services.formal_provider_cost_service import (
        FormalProviderCostError,
        calculate_formal_provider_cost,
    )

    with pytest.raises(FormalProviderCostError, match="usage_incomplete"):
        calculate_formal_provider_cost(
            [
                {
                    "attempt_count": 1,
                    "usage_complete": False,
                    "input_tokens": None,
                    "output_tokens": None,
                }
            ],
            settings=_settings(),
        )


def test_formal_provider_cost_calculates_micros_from_safe_token_totals() -> None:
    from app.services.formal_provider_cost_service import (
        calculate_formal_provider_cost,
    )

    receipt = calculate_formal_provider_cost(
        [
            {
                "attempt_count": 1,
                "usage_complete": True,
                "input_tokens": 11,
                "output_tokens": 7,
                "total_tokens": 18,
            },
            {
                "attempt_count": 1,
                "usage_complete": True,
                "input_tokens": 2,
                "output_tokens": 3,
                "total_tokens": 5,
            },
        ],
        settings=_settings(),
    )

    assert receipt.pricing_version == "formal-price-v1"
    assert receipt.input_tokens == 13
    assert receipt.output_tokens == 10
    assert receipt.physical_dispatches == 2
    # 13 input tokens at CNY 1/token + 10 output tokens at CNY 2/token.
    assert receipt.actual_cost_cny_micros == 33


def test_formal_provider_cost_rejects_retry_or_missing_price_snapshot() -> None:
    from app.services.formal_provider_cost_service import (
        FormalProviderCostError,
        calculate_formal_provider_cost,
    )

    complete_trace = {
        "attempt_count": 1,
        "usage_complete": True,
        "input_tokens": 1,
        "output_tokens": 1,
        "total_tokens": 2,
    }
    with pytest.raises(FormalProviderCostError, match="pricing_unconfigured"):
        calculate_formal_provider_cost([complete_trace], settings=_settings(formal_generation_pricing_version=""))
    with pytest.raises(FormalProviderCostError, match="retry_forbidden"):
        calculate_formal_provider_cost(
            [{**complete_trace, "attempt_count": 2}], settings=_settings()
        )


def test_formal_provider_cost_uses_exact_integer_ceiling_not_float_rounding() -> None:
    from app.services.formal_provider_cost_service import (
        calculate_formal_provider_cost,
    )

    input_tokens = 10**15 + 1
    input_rate = 10**9 + 1
    output_tokens = 10**15 + 3
    output_rate = 10**9 + 3
    receipt = calculate_formal_provider_cost(
        [
            {
                "attempt_count": 1,
                "usage_complete": True,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            }
        ],
        settings=_settings(
            formal_generation_input_cny_micros_per_million_tokens=input_rate,
            formal_generation_output_cny_micros_per_million_tokens=output_rate,
        ),
    )

    assert receipt.actual_cost_cny_micros == (
        (input_tokens * input_rate + 999_999) // 1_000_000
        + (output_tokens * output_rate + 999_999) // 1_000_000
    )
