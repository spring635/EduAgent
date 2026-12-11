"""Tokenizer admission gate for Tutor Provider dispatches.

There is intentionally no production tokenizer registered in this repository.
Task7 must fail closed before HTTP until an approved provider/model-exact
tokenizer is supplied by a later, separately authorized deployment change.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from app.core.config import Settings
from app.core.exceptions import AppException


@dataclass(frozen=True)
class TutorTokenizer:
    provider: str
    model: str
    tokenizer_id: str
    count_text: Callable[[str], int] | None = None

    def count(self, text: str) -> int:
        """Use the registered exact tokenizer; never fall back to characters."""

        if self.count_text is None:
            raise _tokenizer_error()
        count = self.count_text(text)
        if not isinstance(count, int) or count < 0:
            raise _tokenizer_error()
        return count


def require_tutor_tokenizer(
    settings: Settings,
    *,
    registry: Mapping[tuple[str, str], TutorTokenizer] | None = None,
) -> TutorTokenizer:
    """Return only a provider+model-exact tokenizer, never a character proxy."""

    tokenizers = registry or {}
    candidate = tokenizers.get((settings.tutor_provider, settings.tutor_model))
    if candidate is None or candidate.tokenizer_id != settings.tutor_tokenizer_id:
        raise _tokenizer_error()
    # Force validation at admission time; a registry label without an executable
    # exact counter is not a tokenizer configuration.
    candidate.count("")
    return candidate


def _tokenizer_error() -> AppException:
    return AppException(
        code=503,
        message="tutor_tokenizer_unconfigured",
        error={"error_code": "tutor_tokenizer_unconfigured"},
    )
