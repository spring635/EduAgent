from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
from typing import Any

from pydantic import BaseModel


def canonical_json_value(value: Any) -> Any:
    """Return the JSON value used by Phase6 integrity hashes.

    Models and dataclasses are normalized without omitting defaults or ``None``.
    Lists and tuples retain their order. Unordered collections are rejected
    instead of being assigned an accidental process-dependent order.
    """

    if isinstance(value, BaseModel):
        return canonical_json_value(value.model_dump(mode="json"))
    if is_dataclass(value) and not isinstance(value, type):
        return canonical_json_value(asdict(value))
    if isinstance(value, Mapping):
        return {
            str(key): canonical_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [canonical_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        raise TypeError("canonical JSON cannot contain an unordered collection")
    return value


def canonical_json_bytes(value: Any) -> bytes:
    normalized = canonical_json_value(value)
    return json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()
