"""Export redacted, versioned examples for the competition submission bundle."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping


EXAMPLE_CONTRACT_VERSION = "eduagent.competition-example.v1"
_RUN_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{2,127}$")
_SENSITIVE_FIELD_NAMES = frozenset(
    {
        "api_key",
        "authorization",
        "cookie",
        "credential",
        "headers",
        "password",
        "raw_prompt",
        "raw_response",
        "secret",
        "token",
    }
)


class CompetitionExampleRejected(ValueError):
    """The proposed evidence is unsafe or makes an unsupported claim."""


def export_competition_example(
    *,
    output_dir: str | Path,
    example: Mapping[str, object],
) -> dict[str, str]:
    """Validate and atomically write one submission-safe example plus manifest."""

    clean = _validated_example(example)
    run = clean["run"]
    run_id = str(run["session_id"])
    encoded = _canonical_json(clean)
    digest = hashlib.sha256(encoded).hexdigest()
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    example_path = destination / f"{run_id}.json"
    _atomic_write(example_path, encoded)

    manifest_path = destination / "manifest.json"
    manifest = _load_manifest(manifest_path)
    entries = [
        item
        for item in manifest["examples"]
        if isinstance(item, dict) and item.get("session_id") != run_id
    ]
    entries.append(
        {
            "session_id": run_id,
            "path": example_path.name,
            "sha256": digest,
            "content_source": "real_llm",
            "data_scope": "demo",
            "formal_gate": "NOT_VERIFIED",
        }
    )
    entries.sort(key=lambda item: str(item["session_id"]))
    manifest = {
        "contract_version": EXAMPLE_CONTRACT_VERSION,
        "examples": entries,
    }
    _atomic_write(manifest_path, _canonical_json(manifest))
    return {"path": str(example_path), "sha256": digest}


def _validated_example(example: Mapping[str, object]) -> dict[str, Any]:
    if not isinstance(example, Mapping):
        raise CompetitionExampleRejected("competition_example_payload_invalid")
    _reject_sensitive_fields(example)
    expected = {
        "run",
        "profile",
        "knowledge",
        "multi_agent",
        "resources",
        "feedback",
        "metrics",
    }
    if set(example) != expected:
        raise CompetitionExampleRejected("competition_example_shape_invalid")
    clean = {key: _mapping(example[key], key) for key in expected}
    run = clean["run"]
    session_id = str(run.get("session_id") or "")
    if not _RUN_ID_PATTERN.fullmatch(session_id):
        raise CompetitionExampleRejected("competition_example_session_id_invalid")
    if run.get("content_source") != "real_llm" or run.get("execution_mode") != "live":
        raise CompetitionExampleRejected("competition_example_not_real_llm")
    if run.get("data_scope") != "demo":
        raise CompetitionExampleRejected("competition_example_scope_invalid")
    if run.get("formal_gate") != "NOT_VERIFIED":
        raise CompetitionExampleRejected("competition_example_formal_gate_invalid")
    if not _positive_int(run.get("provider_dispatches")):
        raise CompetitionExampleRejected("competition_example_provider_dispatches_invalid")
    if not _nonnegative_int(run.get("actual_cost_cny_micros")):
        raise CompetitionExampleRejected("competition_example_cost_invalid")

    profile = clean["profile"]
    if profile.get("synthetic_fixture") is not True:
        raise CompetitionExampleRejected("competition_example_profile_provenance_invalid")
    knowledge = clean["knowledge"]
    chunks = knowledge.get("canonical_chunk_ids")
    if not isinstance(chunks, list) or not chunks or not all(isinstance(item, str) and item for item in chunks):
        raise CompetitionExampleRejected("competition_example_canonical_evidence_required")
    multi_agent = clean["multi_agent"]
    if (
        multi_agent.get("state") != "FINALIZED"
        or multi_agent.get("execution_mode") != "real_provider"
        or multi_agent.get("provider_role") != "generation"
    ):
        raise CompetitionExampleRejected("competition_example_multi_agent_not_real_provider")
    if set(clean["resources"]) != {"lecture", "practice", "assessment", "learning_path"}:
        raise CompetitionExampleRejected("competition_example_resources_incomplete")
    for metric in (
        "hallucination_rate",
        "difficulty_match_rate",
        "core_knowledge_coverage_rate",
    ):
        if clean["metrics"].get(metric) != "not_measured":
            raise CompetitionExampleRejected("competition_example_unmeasured_metric_required")
    return clean


def _reject_sensitive_fields(value: object) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if str(key).strip().lower() in _SENSITIVE_FIELD_NAMES:
                raise CompetitionExampleRejected("competition_example_sensitive_field")
            _reject_sensitive_fields(nested)
    elif isinstance(value, list):
        for nested in value:
            _reject_sensitive_fields(nested)


def _mapping(value: object, section: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise CompetitionExampleRejected(f"competition_example_{section}_invalid")
    return dict(value)


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _nonnegative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _load_manifest(path: Path) -> dict[str, list[dict[str, Any]]]:
    if not path.exists():
        return {"examples": []}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CompetitionExampleRejected("competition_example_manifest_invalid") from exc
    if not isinstance(value, Mapping) or not isinstance(value.get("examples"), list):
        raise CompetitionExampleRejected("competition_example_manifest_invalid")
    return {"examples": list(value["examples"])}


def _canonical_json(value: Mapping[str, object]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")


def _atomic_write(path: Path, content: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()
