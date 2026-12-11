"""Stage 13 evaluation harness — versioned dataset loading, validation and
split consumption tracking.

The dataset is the single source of evaluation truth for stage 13 (data_scope
= test, human_authored). development is used for iteration; holdout is
single-use for acceptance and must not participate in tuning.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from evals.config import (
    DATA_SCOPES,
    DIFFICULTIES,
    GROUPS,
    PERSONAS,
    SPLITS,
)

EVAL_SET_CONTRACT = "eduagent.eval-set.v1"
EVAL_STATE_CONTRACT = "eduagent.eval-set.state.v1"
HOLDOUT_TAINTED = "TAINTED"
_STATE_LOCK_TIMEOUT_SECONDS = 10.0
_GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")


class EvaluationDataError(ValueError):
    """Dataset or state file violates its contract."""


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    persona: str
    split: str
    group: str
    difficulty: str
    query: str
    query_tags: tuple[str, ...]
    expected_answer_points: tuple[str, ...]
    knowledge_points: tuple[str, ...]
    acceptable_citation_selectors: tuple[str, ...]
    expected_knowledge_insufficient: bool
    data_scope: str
    lineage: Mapping[str, Any]

    @property
    def is_negative(self) -> bool:
        return self.expected_knowledge_insufficient


@dataclass(frozen=True)
class EvaluationSet:
    contract_version: str
    dataset_id: str
    dataset_version: str
    data_scope: str
    synthetic: bool
    human_authored: bool
    canonical_selectors: Mapping[str, Any]
    cases: tuple[EvalCase, ...]
    raw: Mapping[str, Any] = field(repr=False)

    @property
    def sha256(self) -> str:
        return dataset_sha256(self.raw)

    def split_cases(self, split: str) -> tuple[EvalCase, ...]:
        if split not in SPLITS:
            raise EvaluationDataError(f"invalid split: {split}")
        return tuple(c for c in self.cases if c.split == split)

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "dataset_id": self.dataset_id,
            "dataset_version": self.dataset_version,
            "data_scope": self.data_scope,
            "synthetic": self.synthetic,
            "human_authored": self.human_authored,
            "canonical_selectors": self.canonical_selectors,
            "cases": [case_to_dict(c) for c in self.cases],
        }


def case_to_dict(case: EvalCase) -> dict[str, Any]:
    return {
        "case_id": case.case_id,
        "persona": case.persona,
        "split": case.split,
        "group": case.group,
        "difficulty": case.difficulty,
        "query": case.query,
        "query_tags": list(case.query_tags),
        "expected_answer_points": list(case.expected_answer_points),
        "knowledge_points": list(case.knowledge_points),
        "acceptable_citation_selectors": list(case.acceptable_citation_selectors),
        "expected_knowledge_insufficient": case.expected_knowledge_insufficient,
        "data_scope": case.data_scope,
        "lineage": dict(case.lineage),
    }


def case_from_dict(raw: Mapping[str, Any]) -> EvalCase:
    try:
        return EvalCase(
            case_id=str(raw["case_id"]),
            persona=str(raw["persona"]),
            split=str(raw["split"]),
            group=str(raw["group"]),
            difficulty=str(raw["difficulty"]),
            query=str(raw["query"]),
            query_tags=tuple(str(t) for t in raw.get("query_tags", [])),
            expected_answer_points=tuple(
                str(p) for p in raw.get("expected_answer_points", [])
            ),
            knowledge_points=tuple(str(k) for k in raw.get("knowledge_points", [])),
            acceptable_citation_selectors=tuple(
                str(s) for s in raw.get("acceptable_citation_selectors", [])
            ),
            expected_knowledge_insufficient=bool(
                raw.get("expected_knowledge_insufficient", False)
            ),
            data_scope=str(raw.get("data_scope", "test")),
            lineage=dict(raw.get("lineage", {})),
        )
    except KeyError as exc:
        raise EvaluationDataError(f"case missing field: {exc}") from exc


def dataset_sha256(dataset: Mapping[str, Any]) -> str:
    """Stable canonical hash: the same hash used by the freeze file."""
    normalized = json.dumps(
        dataset,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def validate_evaluation_set(dataset: Mapping[str, Any]) -> EvaluationSet:
    """Validate contract, enums, uniqueness and negative-case citation rules."""
    if dataset.get("contract_version") != EVAL_SET_CONTRACT:
        raise EvaluationDataError(
            f"unsupported contract_version: {dataset.get('contract_version')}"
        )
    if dataset.get("data_scope") not in DATA_SCOPES:
        raise EvaluationDataError(f"invalid data_scope: {dataset.get('data_scope')}")
    canonical = dataset.get("canonical_selectors", {})
    cases = [case_from_dict(raw) for raw in dataset.get("cases", [])]
    if not cases:
        raise EvaluationDataError("dataset has no cases")

    seen_ids: set[str] = set()
    seen_queries: set[str] = set()
    for case in cases:
        if case.case_id in seen_ids:
            raise EvaluationDataError(f"duplicate case_id: {case.case_id}")
        seen_ids.add(case.case_id)
        if case.persona not in PERSONAS:
            raise EvaluationDataError(
                f"{case.case_id}: invalid persona {case.persona}"
            )
        if case.split not in SPLITS:
            raise EvaluationDataError(f"{case.case_id}: invalid split {case.split}")
        if case.group not in GROUPS:
            raise EvaluationDataError(f"{case.case_id}: invalid group {case.group}")
        if case.difficulty not in DIFFICULTIES:
            raise EvaluationDataError(
                f"{case.case_id}: invalid difficulty {case.difficulty}"
            )
        if case.query in seen_queries:
            raise EvaluationDataError(f"{case.case_id}: duplicate query")
        seen_queries.add(case.query)
        if case.data_scope not in DATA_SCOPES:
            raise EvaluationDataError(
                f"{case.case_id}: invalid data_scope {case.data_scope}"
            )
        for selector in case.acceptable_citation_selectors:
            if selector not in canonical:
                raise EvaluationDataError(
                    f"{case.case_id}: unknown citation selector {selector}"
                )
        if case.is_negative and case.acceptable_citation_selectors:
            raise EvaluationDataError(
                f"{case.case_id}: negative case must have empty citation selectors"
            )
    return EvaluationSet(
        contract_version=str(dataset["contract_version"]),
        dataset_id=str(dataset["dataset_id"]),
        dataset_version=str(dataset["dataset_version"]),
        data_scope=str(dataset["data_scope"]),
        synthetic=bool(dataset.get("synthetic", False)),
        human_authored=bool(dataset.get("human_authored", False)),
        canonical_selectors=canonical,
        cases=tuple(cases),
        raw=dict(dataset),
    )


def load_evaluation_set(path: str | Path) -> EvaluationSet:
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    return validate_evaluation_set(raw)


def check_dataset_freeze(
    dataset: EvaluationSet,
    freeze: Mapping[str, Any],
) -> None:
    """Verify the dataset hash matches its freeze; reject drift."""
    frozen_hash = freeze.get("dataset_sha256")
    if not frozen_hash:
        raise EvaluationDataError("freeze file missing dataset_sha256")
    actual = dataset.sha256
    if actual != frozen_hash:
        raise EvaluationDataError(
            f"dataset hash drift: freeze={frozen_hash} actual={actual}"
        )
    if freeze.get("dataset_version") != dataset.dataset_version:
        raise EvaluationDataError(
            "freeze/dataset version mismatch: "
            f"freeze={freeze.get('dataset_version')} dataset={dataset.dataset_version}"
        )


def load_freeze(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_state(path: str | Path) -> dict[str, Any]:
    if not Path(path).exists():
        return {"contract_version": EVAL_STATE_CONTRACT, "consumption": {}}
    with open(path, encoding="utf-8") as fh:
        state = json.load(fh)
    if not isinstance(state, dict):
        raise EvaluationDataError("state file must be a JSON object")
    return state


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_git_sha(value: str) -> bool:
    return bool(_GIT_SHA_RE.fullmatch(value))


@contextmanager
def _exclusive_state_lock(state_path: Path):
    """Lock a sidecar file so an atomic replace cannot bypass the lock.

    The state JSON is replaced atomically, therefore locking the JSON itself
    would protect the old inode only.  A stable sidecar lock protects the
    read-modify-write transaction on both Windows and POSIX systems.
    """
    lock_path = state_path.with_suffix(state_path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as lock_file:
        lock_file.seek(0, os.SEEK_END)
        if lock_file.tell() == 0:
            lock_file.write(b"\0")
            lock_file.flush()
            os.fsync(lock_file.fileno())
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + _STATE_LOCK_TIMEOUT_SECONDS
            while True:
                try:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise EvaluationDataError(
                            f"timed out acquiring evaluation state lock: {lock_path}"
                        ) from exc
                    time.sleep(0.02)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _validate_state_contract(state: Mapping[str, Any]) -> None:
    if state.get("contract_version") != EVAL_STATE_CONTRACT:
        raise EvaluationDataError("unsupported state contract")
    consumption = state.get("consumption")
    if consumption is None:
        return
    if not isinstance(consumption, dict):
        raise EvaluationDataError("state consumption must be an object")


def _state_entry(state: dict[str, Any], split: str) -> dict[str, Any]:
    consumption = state.setdefault("consumption", {})
    entry = consumption.setdefault(
        split,
        {
            "status": "NOT_STARTED",
            "first_consumed_at": None,
            "run_ids": [],
            "single_use": split == "holdout",
            "reservations": {},
        },
    )
    if not isinstance(entry, dict):
        raise EvaluationDataError(f"state entry for {split!r} must be an object")
    run_ids = entry.setdefault("run_ids", [])
    if not isinstance(run_ids, list) or not all(isinstance(run_id, str) for run_id in run_ids):
        raise EvaluationDataError(f"state entry {split!r} has invalid run_ids")
    reservations = entry.setdefault("reservations", {})
    if not isinstance(reservations, dict):
        raise EvaluationDataError(f"state entry {split!r} has invalid reservations")
    return entry


def assert_split_available(state_path: str | Path, split: str) -> None:
    """Read-only taint preflight used before a runner can select a split."""
    if split not in SPLITS:
        raise EvaluationDataError(f"invalid split: {split}")
    path = Path(state_path)
    state = load_state(path)
    _validate_state_contract(state)
    entry = _state_entry(state, split)
    if split == "holdout" and entry.get("status") == HOLDOUT_TAINTED:
        raise EvaluationDataError(
            "holdout split is TAINTED and permanently unavailable; "
            "do not reset, reproduce, or consume it"
        )


def assert_state_dataset_binding(
    state_path: str | Path, *, dataset_id: str, dataset_version: str
) -> None:
    """Prevent a mutable state file from being reused with another dataset."""
    state = load_state(state_path)
    _validate_state_contract(state)
    recorded_id = str(state.get("dataset_id") or "")
    recorded_version = str(state.get("dataset_version") or "")
    if recorded_id and recorded_id != dataset_id:
        raise EvaluationDataError(
            f"state dataset_id mismatch: {recorded_id!r} != {dataset_id!r}"
        )
    if recorded_version and recorded_version != dataset_version:
        raise EvaluationDataError(
            "state dataset_version mismatch: "
            f"{recorded_version!r} != {dataset_version!r}"
        )


def _atomic_write_state(path: Path, state: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f"{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            temp_name = fh.name
            json.dump(state, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def reserve_split(
    state_path: str | Path,
    split: str,
    run_id: str,
    *,
    force_reproduction: bool = False,
    reproduction_lineage: str | None = None,
    consumed_at: str | None = None,
    candidate_sha256: str | None = None,
    dataset_id: str | None = None,
    dataset_version: str | None = None,
) -> dict[str, Any]:
    """Atomically reserve a split before its observations are read.

    Reservations use a sidecar inter-process lock and record an explicit
    lifecycle.  A holdout reservation is single-use even when the run later
    fails; a tainted holdout is permanently unavailable.  ``force_reproduction``
    remains in the signature only to fail closed for old callers.
    """
    if split not in SPLITS:
        raise EvaluationDataError(f"invalid split: {split}")
    if not run_id or not run_id.strip():
        raise EvaluationDataError("run_id required")
    if candidate_sha256 and not _is_git_sha(candidate_sha256):
        raise EvaluationDataError("candidate_sha256 must be a full Git SHA")
    path = Path(state_path)
    with _exclusive_state_lock(path):
        state = load_state(path)
        _validate_state_contract(state)
        if dataset_id is not None or dataset_version is not None:
            if not dataset_id or not dataset_version:
                raise EvaluationDataError(
                    "dataset_id and dataset_version must be supplied together"
                )
            assert_state_dataset_binding(
                path,
                dataset_id=dataset_id,
                dataset_version=dataset_version,
            )
            state["dataset_id"] = dataset_id
            state["dataset_version"] = dataset_version
        entry = _state_entry(state, split)
        run_ids: list[str] = entry["run_ids"]
        reservations: dict[str, Any] = entry["reservations"]
        status = str(entry.get("status") or "NOT_STARTED")

        if split == "holdout" and status == HOLDOUT_TAINTED:
            raise EvaluationDataError(
                "holdout split is TAINTED and permanently unavailable; "
                "do not reset, reproduce, or consume it"
            )
        if force_reproduction:
            raise EvaluationDataError(
                "force_reproduction is disabled; holdout runs cannot bypass "
                "single-use or taint controls"
            )
        if run_id in reservations:
            return state
        if split == "holdout" and run_ids:
            raise EvaluationDataError(
                "holdout split already reserved, completed, or failed; "
                "a second use is forbidden"
            )

        now = consumed_at or _utc_now()
        if not run_ids:
            entry["first_consumed_at"] = now
        run_ids.append(run_id)
        reservations[run_id] = {
            "status": "RESERVED",
            "reserved_at": now,
            **({"candidate_sha256": candidate_sha256.lower()} if candidate_sha256 else {}),
        }
        entry["status"] = "RESERVED" if split == "holdout" else "IN_PROGRESS"
        state["updated_at"] = now
        _atomic_write_state(path, state)
        return state


def _finalize_reservation(
    state_path: str | Path,
    split: str,
    run_id: str,
    *,
    terminal_status: str,
    reason: str | None = None,
    completed_at: str | None = None,
) -> dict[str, Any]:
    if split not in SPLITS:
        raise EvaluationDataError(f"invalid split: {split}")
    if terminal_status not in {"COMPLETED", "FAILED"}:
        raise EvaluationDataError(f"invalid reservation terminal status: {terminal_status}")
    path = Path(state_path)
    with _exclusive_state_lock(path):
        state = load_state(path)
        _validate_state_contract(state)
        entry = _state_entry(state, split)
        if split == "holdout" and entry.get("status") == HOLDOUT_TAINTED:
            raise EvaluationDataError("holdout split is TAINTED and cannot be finalized")
        reservation = entry["reservations"].get(run_id)
        if not isinstance(reservation, dict):
            raise EvaluationDataError(f"no reservation found for run_id {run_id!r}")
        current_status = reservation.get("status")
        if current_status == terminal_status:
            return state
        if current_status != "RESERVED":
            raise EvaluationDataError(
                f"reservation {run_id!r} is already terminal ({current_status!r})"
            )
        now = completed_at or _utc_now()
        reservation["status"] = terminal_status
        reservation["completed_at"] = now
        if reason:
            reservation["reason"] = reason
        entry["status"] = "CONSUMED" if terminal_status == "COMPLETED" else "FAILED"
        state["updated_at"] = now
        _atomic_write_state(path, state)
        return state


def complete_split(
    state_path: str | Path,
    split: str,
    run_id: str,
    *,
    completed_at: str | None = None,
) -> dict[str, Any]:
    return _finalize_reservation(
        state_path,
        split,
        run_id,
        terminal_status="COMPLETED",
        completed_at=completed_at,
    )


def fail_split(
    state_path: str | Path,
    split: str,
    run_id: str,
    *,
    reason: str,
    completed_at: str | None = None,
) -> dict[str, Any]:
    return _finalize_reservation(
        state_path,
        split,
        run_id,
        terminal_status="FAILED",
        reason=reason,
        completed_at=completed_at,
    )


def default_dataset_paths() -> tuple[Path, Path, Path]:
    base = Path(__file__).resolve().parents[1] / "app" / "data" / "eval_sets"
    return (
        base / "eval-set-v1.json",
        base / "eval-set-v1.freeze.json",
        base / "eval-set-v1.state.json",
    )
