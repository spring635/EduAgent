"""Server-only gateway for formal Provider generation.

The historical orchestration module remains reusable for offline/demo work,
but it is not a formal acceptance entrypoint.  This boundary verifies the
server-persisted task contract before dispatch and rechecks the complete
provenance summary before any formal result can be committed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import PROTECTED_APP_ENVS, REAL_LLM_PROVIDERS, get_settings
from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.services.course_variant import (
    FORMAL_GENERATION_MODE,
    FORMAL_VARIANT,
    metadata_from_task,
)
from app.services.generation_source_service import REQUIRED_LLM_STAGES


class FormalGenerationRejected(ValueError):
    """A formal run attempted to use a non-formal execution path."""


@dataclass(frozen=True)
class FormalGenerationKnowledgeTarget:
    """Server-bound KB/index target for one formal task.

    The target is deliberately a reference to a persisted
    ``CourseKnowledgeBinding``.  A task cannot select the default knowledge
    base by merely changing request JSON: both target construction and every
    read below revalidate the active formal release/index binding.
    """

    reservation_id: str
    persona: str
    formal_session_task_binding_id: int
    course_id: int
    course_knowledge_binding_id: int
    knowledge_base_id: str
    knowledge_base_version: str
    index_version_id: int
    index_key: str


@dataclass(frozen=True)
class FormalGenerationTargetPreparation:
    """A server-created draft shell prepared before a Provider reservation.

    A zero-call preflight needs durable course/binding identities to inspect,
    but a reservation must not be able to nominate either identity.  This
    value is therefore returned only by the internal bundle preparer; the
    later evidence binder re-derives every field from the database again.
    """

    persona: str
    generation_task_id: int
    course_id: int
    course_knowledge_binding_id: int
    knowledge_base_id: str
    knowledge_base_version: str
    index_version_id: int


def _run_generation_task(
    db: Session,
    *,
    task_id: int,
    runtime_guard: Any | None,
    strict_formal_execution: bool,
    formal_reservation_id: str | None,
    formal_persona: str | None,
    formal_knowledge_target: FormalGenerationKnowledgeTarget | None,
) -> GenerationTask:
    """Late-bind generic orchestration to keep this gateway import-safe."""

    from app.agents.mock_orchestrator import run_generation_task

    return run_generation_task(
        db,
        task_id=task_id,
        runtime_guard=runtime_guard,
        strict_formal_execution=strict_formal_execution,
        formal_reservation_id=formal_reservation_id,
        formal_persona=formal_persona,
        formal_knowledge_target=formal_knowledge_target,
    )


def run_formal_generation_task(
    db: Session,
    *,
    task_id: int,
    reservation_id: str | None = None,
    persona: str | None = None,
    runtime_guard: Any | None = None,
) -> GenerationTask:
    """Execute one server-owned formal task with no mock/seed/fallback route.

    This function has no HTTP exposure.  The formal coordinator calls it only
    after it has created and claimed a server-owned task.  It performs no
    Provider dispatch until the preconditions below pass.
    """

    if not isinstance(reservation_id, str) or not reservation_id.strip():
        raise FormalGenerationRejected("formal_session_task_binding_required")
    if not isinstance(persona, str) or not persona.strip():
        raise FormalGenerationRejected("formal_session_task_binding_required")
    if runtime_guard is None:
        # The Stage 4 runtime counter is the only durable physical-dispatch
        # ledger.  Without its lease/fencing boundary a formal task could make
        # a call which cannot later be reconciled to the safe usage receipt.
        raise FormalGenerationRejected("formal_generation_runtime_guard_required")
    task = db.get(GenerationTask, task_id)
    if task is None:
        raise FormalGenerationRejected("formal_generation_task_not_found")
    # A strict formal task must already have been claimed by the Stage 4
    # worker.  The evidence resolver below validates that live lease/fencing
    # guard and, in the same write transaction, proves that no Provider call
    # has happened yet.  Accepting ``created`` here would permit a caller to
    # bypass the physical-dispatch ledger.
    if str(getattr(task, "status", "") or "") != "running":
        raise FormalGenerationRejected("formal_generation_runtime_guard_required")
    try:
        target = resolve_formal_generation_knowledge_target_for_dispatch(
            db,
            task=task,
            reservation_id=reservation_id,
            persona=persona,
            runtime_guard=runtime_guard,
        )
    except FormalGenerationRejected:
        raise
    except Exception as exc:
        raise FormalGenerationRejected("formal_generation_runtime_guard_invalid") from exc
    assert_formal_generation_task_preconditions(
        task,
        settings=get_settings(),
        db=db,
        reservation_id=reservation_id,
        persona=persona,
        formal_knowledge_target=target,
    )
    return _run_generation_task(
        db,
        task_id=task_id,
        runtime_guard=runtime_guard,
        strict_formal_execution=True,
        formal_reservation_id=reservation_id,
        formal_persona=persona,
        formal_knowledge_target=target,
    )


def requires_formal_generation_gateway(task: GenerationTask | Any, *, settings: Any) -> bool:
    """Route production/formal full tasks through the strict gateway only."""

    metadata = metadata_from_task(task)
    app_env = str(getattr(settings, "app_env", "") or "").strip().lower()
    return bool(
        app_env in PROTECTED_APP_ENVS
        and metadata.get("course_variant") == FORMAL_VARIANT
        and metadata.get("generation_mode") == FORMAL_GENERATION_MODE
    )


def assert_formal_generation_task_preconditions(
    task: GenerationTask | Any,
    *,
    settings: Any,
    db: Session | None = None,
    reservation_id: str | None = None,
    persona: str | None = None,
    formal_knowledge_target: FormalGenerationKnowledgeTarget | None = None,
) -> None:
    """Reject client-visible demo/seed/test-double metadata before dispatch."""

    metadata = metadata_from_task(task)
    options = (
        dict(task.generation_options)
        if isinstance(getattr(task, "generation_options", None), Mapping)
        else {}
    )
    task_meta = options.get("_task_meta")
    if (
        metadata.get("course_variant") != FORMAL_VARIANT
        or metadata.get("generation_mode") != FORMAL_GENERATION_MODE
        or options.get("is_preview") is True
    ):
        raise FormalGenerationRejected("formal_generation_task_contract_invalid")
    if _positive_int(options.get("source_preview_course_id")) is not None:
        raise FormalGenerationRejected("formal_generation_demo_lineage_forbidden")
    if not isinstance(task_meta, Mapping):
        raise FormalGenerationRejected("formal_generation_server_metadata_missing")
    if str(task_meta.get("execution_mode") or "").strip().lower() != "live":
        raise FormalGenerationRejected("formal_generation_non_live_execution_forbidden")
    if str(task_meta.get("profile_source") or "").strip().lower() == "seed":
        raise FormalGenerationRejected("formal_generation_seed_profile_forbidden")
    for key in ("content_source", "source", "provider_role"):
        value = str(task_meta.get(key) or "").strip().lower()
        if value in {"mock", "seed", "demo", "fallback", "rule_fallback", "test_double"}:
            raise FormalGenerationRejected("formal_generation_non_provider_source_forbidden")
    provider = str(getattr(settings, "llm_provider", "") or "").strip().lower()
    if (
        provider not in REAL_LLM_PROVIDERS
        or getattr(settings, "llm_enabled", False) is not True
        or not str(getattr(settings, "llm_base_url", "") or "").strip()
        or not str(getattr(settings, "llm_model", "") or "").strip()
    ):
        raise FormalGenerationRejected("formal_provider_unavailable")
    if getattr(settings, "llm_max_attempts", None) != 1:
        raise FormalGenerationRejected("formal_provider_retry_configuration_forbidden")
    if getattr(settings, "llm_structured_max_model_repairs", None) != 0:
        raise FormalGenerationRejected("formal_provider_repair_configuration_forbidden")
    # A normal public formal-looking task has no target.  The coordinator must
    # first bind a draft course shell to a verified formal release/index using
    # a server-owned formal-session row.  Task JSON is never an authority.
    if db is not None:
        if formal_knowledge_target is not None:
            _revalidate_formal_generation_knowledge_target(
                db,
                task=task,
                target=formal_knowledge_target,
            )
        else:
            # This compatibility path is intentionally usable only before a
            # Stage-4 claim.  A running strict task must use the guarded
            # resolver in ``run_formal_generation_task`` above.
            resolve_formal_generation_knowledge_target(
                db,
                task=task,
                reservation_id=reservation_id,
                persona=persona,
            )


_FORMAL_PERSONAS = frozenset(
    {"beginner", "backend_developer", "knowledge_operator"}
)
_FORMAL_TARGET_FIELDS = frozenset({"persona", "generation_task_id"})


def prepare_formal_generation_target_bundle(
    db: Session,
    *,
    targets: Sequence[Mapping[str, object]],
) -> dict[str, FormalGenerationTargetPreparation]:
    """Prepare all three server-owned formal course targets before reservation.

    This is the *only* zero-call preparation path.  It accepts the frozen
    persona label and a GenerationTask identity, then derives the profile,
    course owner, sole current formal ContentRelease, release receipt and
    active index from server rows.  It deliberately accepts no course, KB,
    index, profile or receipt input.

    The returned shells are still draft and cannot dispatch.  After a Provider
    reservation exists, :func:`bind_prepared_formal_generation_target_bundle`
    atomically turns these same three rows into the evidence-authorized
    execution bundle.
    """

    normalized_targets = _normalize_formal_target_bundle(targets)
    authority = _resolve_single_current_formal_knowledge_authority(db)
    prepared: dict[str, FormalGenerationTargetPreparation] = {}
    # A nested transaction makes a failed three-persona preflight leave no
    # half-created shell or binding.  The coordinator owns the outer commit,
    # so preflight may record the three IDs in its zero-call manifest.
    with db.begin_nested():
        for target in normalized_targets:
            preparation = _prepare_formal_generation_target(
                db,
                persona=str(target["persona"]),
                task_id=int(target["generation_task_id"]),
                authority=authority,
            )
            prepared[preparation.persona] = preparation
        db.flush()
    return prepared


def bind_prepared_formal_generation_target_bundle(
    db: Session,
    *,
    reservation_id: str,
    targets: Sequence[Mapping[str, object]],
) -> dict[str, FormalGenerationKnowledgeTarget]:
    """Atomically evidence-bind the previously prepared three-persona plan.

    The evidence service receives only ``persona`` and ``generation_task_id``;
    it independently re-derives the learner profile, draft shell and active
    formal CourseKnowledgeBinding.  A coordinator cannot bind an arbitrary
    course by putting an ID in a plan or client JSON.
    """

    normalized_targets = _normalize_formal_target_bundle(targets)
    try:
        from app.services.formal_evidence_service import (
            bind_formal_session_task_bundle,
        )

        session_bindings = bind_formal_session_task_bundle(
            db,
            reservation_id=reservation_id,
            targets=normalized_targets,
        )
    except Exception as exc:
        raise FormalGenerationRejected("formal_session_task_bundle_binding_failed") from exc

    resolved: dict[str, FormalGenerationKnowledgeTarget] = {}
    for target in normalized_targets:
        persona = str(target["persona"])
        task = db.get(GenerationTask, int(target["generation_task_id"]))
        binding = session_bindings.get(persona)
        if task is None or binding is None:
            raise FormalGenerationRejected("formal_session_task_bundle_binding_failed")
        resolved[persona] = _target_from_session_binding(
            db,
            task=task,
            reservation_id=reservation_id,
            persona=persona,
            session_binding=binding,
        )
    return resolved


def assert_prepared_formal_generation_target_bundle(
    db: Session,
    *,
    targets: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Verify the committed three-target preflight immediately before reserve.

    The coordinator may retain only this safe, server-derived manifest hash.
    It supplies no course, profile, KB, index or receipt identity: each edge
    is re-derived from the three task rows created by
    :func:`prepare_formal_generation_target_bundle`.
    """

    normalized_targets = _normalize_formal_target_bundle(targets)
    authority = _resolve_single_current_formal_knowledge_authority(db)
    from app.services.course_knowledge_binding_service import (
        resolve_active_course_knowledge_binding,
    )

    verified_targets: list[dict[str, object]] = []
    for raw_target in normalized_targets:
        persona = str(raw_target["persona"])
        task_id = int(raw_target["generation_task_id"])
        task = db.get(GenerationTask, task_id)
        if (
            task is None
            or task.status != "created"
            or _nonnegative_int(task.provider_request_count) != 0
            or _nonnegative_int(task.model_repair_count) != 0
            or task.result_course_id is None
        ):
            raise FormalGenerationRejected("formal_preflight_target_not_fresh")
        metadata = metadata_from_task(task)
        if (
            metadata.get("course_variant") != FORMAL_VARIANT
            or metadata.get("generation_mode") != FORMAL_GENERATION_MODE
        ):
            raise FormalGenerationRejected("formal_generation_task_contract_invalid")
        course = db.get(Course, task.result_course_id)
        if (
            course is None
            or course.generation_task_id != task.id
            or course.user_id != task.user_id
            or course.status != "draft"
        ):
            raise FormalGenerationRejected("formal_preflight_course_shell_invalid")
        binding = resolve_active_course_knowledge_binding(
            db,
            course_id=course.id,
            data_scope="formal",
        )
        if (
            binding is None
            or binding.knowledge_base_id != authority.index.knowledge_base_id
            or binding.knowledge_base_version != authority.release.knowledge_base_version
            or binding.index_version_id != authority.index.id
        ):
            raise FormalGenerationRejected("formal_preflight_course_binding_invalid")
        verified_targets.append(
            {
                "persona": persona,
                "generation_task_id": task.id,
                "course_id": course.id,
                "course_knowledge_binding_id": binding.id,
                "knowledge_base_id": binding.knowledge_base_id,
                "knowledge_base_version": binding.knowledge_base_version,
                "index_version_id": binding.index_version_id,
            }
        )
    from app.services.canonical_hash_service import canonical_sha256

    manifest = {
        "contract_version": "formal-generation-target-preflight.v1",
        "candidate_authority": {
            "knowledge_base_id": authority.index.knowledge_base_id,
            "knowledge_base_version": authority.release.knowledge_base_version,
            "index_version_id": authority.index.id,
        },
        "targets": verified_targets,
    }
    return {
        **manifest,
        "bundle_sha256": canonical_sha256(manifest),
    }


def prepare_formal_generation_session_target(*_args: Any, **_kwargs: Any) -> None:
    """Retired unsafe single-target/receipt compatibility symbol.

    A one-persona target or caller-supplied release identity cannot establish
    the mandatory three-persona formal acceptance plan.  Keeping an explicit
    rejection prevents a stale coordinator from silently retaining that path.
    """

    raise FormalGenerationRejected("formal_target_bundle_required")


def _normalize_formal_target_bundle(
    raw_targets: Sequence[Mapping[str, object]],
) -> list[dict[str, object]]:
    if isinstance(raw_targets, (str, bytes)) or not isinstance(raw_targets, Sequence):
        raise FormalGenerationRejected("formal_target_bundle_invalid")
    normalized: list[dict[str, object]] = []
    for raw in raw_targets:
        if not isinstance(raw, Mapping) or set(raw) != _FORMAL_TARGET_FIELDS:
            raise FormalGenerationRejected("formal_target_bundle_invalid")
        persona = raw.get("persona")
        task_id = _positive_int(raw.get("generation_task_id"))
        if not isinstance(persona, str) or persona not in _FORMAL_PERSONAS or task_id is None:
            raise FormalGenerationRejected("formal_target_bundle_invalid")
        normalized.append({"persona": persona, "generation_task_id": task_id})
    personas = {str(item["persona"]) for item in normalized}
    task_ids = {int(item["generation_task_id"]) for item in normalized}
    if len(normalized) != len(_FORMAL_PERSONAS) or personas != _FORMAL_PERSONAS or len(task_ids) != len(normalized):
        raise FormalGenerationRejected("formal_target_bundle_requires_three_personas")
    return sorted(normalized, key=lambda item: str(item["persona"]))


def _resolve_single_current_formal_knowledge_authority(db: Session):
    """Derive the sole current formal release/index without plan input."""

    from app.models.content_release import ContentRelease, ContentReleasePointer
    from app.services.course_knowledge_binding_service import (
        assert_course_knowledge_authority,
    )

    pointers = list(
        db.scalars(
            select(ContentReleasePointer).where(
                ContentReleasePointer.data_scope == "formal",
                ContentReleasePointer.active_release_id.is_not(None),
            )
        )
    )
    if not pointers:
        raise FormalGenerationRejected("formal_knowledge_target_active_release_missing")
    if len(pointers) != 1:
        raise FormalGenerationRejected("formal_knowledge_target_active_release_ambiguous")
    pointer = pointers[0]
    release = db.get(ContentRelease, pointer.active_release_id)
    if (
        release is None
        or release.status != "published"
        or release.data_scope != "formal"
        or release.knowledge_base_id != pointer.knowledge_base_id
        or release.index_version_id is None
    ):
        raise FormalGenerationRejected("formal_knowledge_target_active_release_invalid")
    try:
        return assert_course_knowledge_authority(
            db,
            knowledge_base_id=release.knowledge_base_id,
            knowledge_base_version=release.knowledge_base_version,
            index_version_id=release.index_version_id,
            data_scope="formal",
        )
    except Exception as exc:
        raise FormalGenerationRejected("formal_knowledge_target_authority_invalid") from exc


def _prepare_formal_generation_target(
    db: Session,
    *,
    persona: str,
    task_id: int,
    authority: Any,
) -> FormalGenerationTargetPreparation:
    """Create exactly one draft shell from a server-derived release authority."""

    from app.services.course_knowledge_binding_service import bind_course_knowledge

    task = db.get(GenerationTask, task_id)
    if task is None:
        raise FormalGenerationRejected("formal_generation_task_not_found")
    if (
        task.status != "created"
        or _nonnegative_int(task.provider_request_count) != 0
        or _nonnegative_int(task.model_repair_count) != 0
    ):
        raise FormalGenerationRejected("formal_knowledge_target_task_not_created")
    if task.result_course_id is not None:
        # A plan must not nominate a pre-existing course.  The only accepted
        # course identity is the shell this service creates in this call.
        raise FormalGenerationRejected("formal_knowledge_target_course_already_set")
    metadata = metadata_from_task(task)
    if (
        metadata.get("course_variant") != FORMAL_VARIANT
        or metadata.get("generation_mode") != FORMAL_GENERATION_MODE
    ):
        raise FormalGenerationRejected("formal_generation_task_contract_invalid")
    goal = db.get(LearningGoal, task.learning_goal_id)
    if goal is None:
        raise FormalGenerationRejected("formal_generation_goal_not_found")

    shell = Course(
        user_id=task.user_id,
        generation_task_id=task.id,
        title="Formal generation pending",
        domain=str(getattr(goal, "domain", "") or "rag"),
        topic=str(getattr(goal, "topic", "") or "formal-generation"),
        status="draft",
    )
    db.add(shell)
    db.flush()
    try:
        binding_result = bind_course_knowledge(
            db,
            actor_user_id=task.user_id,
            course_id=shell.id,
            knowledge_base_id=authority.index.knowledge_base_id,
            knowledge_base_version=authority.release.knowledge_base_version,
            index_version_id=authority.index.id,
            data_scope="formal",
            expected_revision=0,
        )
    except Exception as exc:
        raise FormalGenerationRejected("formal_knowledge_target_binding_failed") from exc
    if binding_result.binding.course_id != shell.id:
        raise FormalGenerationRejected("formal_knowledge_target_binding_failed")

    task.result_course_id = shell.id
    db.flush()
    return FormalGenerationTargetPreparation(
        persona=persona,
        generation_task_id=task.id,
        course_id=shell.id,
        course_knowledge_binding_id=binding_result.binding.id,
        knowledge_base_id=authority.index.knowledge_base_id,
        knowledge_base_version=authority.release.knowledge_base_version,
        index_version_id=authority.index.id,
    )


def prepare_formal_generation_knowledge_target(*_args: Any, **_kwargs: Any) -> None:
    """Retired unsafe target constructor.

    This compatibility symbol deliberately rejects rather than retaining the
    former task-JSON target path.  Coordinators must call
    :func:`prepare_formal_generation_session_target` with a reservation and
    persona so the formal evidence service can bind durable identities.
    """

    raise FormalGenerationRejected("formal_session_task_binding_required")


def resolve_formal_generation_knowledge_target(
    db: Session,
    *,
    task: GenerationTask | Any,
    reservation_id: str | None,
    persona: str | None,
) -> FormalGenerationKnowledgeTarget:
    """Resolve only a current, persisted formal course binding.

    The task metadata is an identity hint, never source-of-truth.  A stale
    release, altered index pointer, missing shell, or cross-task shell fails
    before retrieval or Provider dispatch.
    """

    if not isinstance(reservation_id, str) or not reservation_id.strip():
        raise FormalGenerationRejected("formal_session_task_binding_required")
    if not isinstance(persona, str) or not persona.strip():
        raise FormalGenerationRejected("formal_session_task_binding_required")
    try:
        from app.services.formal_evidence_service import (
            resolve_formal_session_task_binding,
        )

        session_binding = resolve_formal_session_task_binding(
            db,
            reservation_id=reservation_id,
            persona=persona,
        )
    except Exception as exc:
        raise FormalGenerationRejected("formal_session_task_binding_required") from exc
    if session_binding.generation_task_id != getattr(task, "id", None):
        raise FormalGenerationRejected("formal_session_task_binding_task_mismatch")
    return _target_from_session_binding(
        db,
        task=task,
        reservation_id=reservation_id,
        persona=persona,
        session_binding=session_binding,
    )


def resolve_formal_generation_knowledge_target_for_dispatch(
    db: Session,
    *,
    task: GenerationTask | Any,
    reservation_id: str | None,
    persona: str | None,
    runtime_guard: Any | None,
) -> FormalGenerationKnowledgeTarget:
    """Resolve a target exactly at the Stage-4 pre-dispatch fence.

    This is intentionally separate from the historical nonterminal resolver:
    a task is ``running`` by the time a worker possesses its lease, whereas
    the normal resolver is correctly restricted to an unclaimed ``created``
    task.  The evidence service performs the fenced ``running``/zero-counter
    check; this wrapper then derives the immutable KB/index target from that
    server-owned binding.
    """

    if runtime_guard is None:
        raise FormalGenerationRejected("formal_generation_runtime_guard_required")
    if not isinstance(reservation_id, str) or not reservation_id.strip():
        raise FormalGenerationRejected("formal_session_task_binding_required")
    if not isinstance(persona, str) or not persona.strip():
        raise FormalGenerationRejected("formal_session_task_binding_required")
    try:
        from app.services.formal_evidence_service import (
            resolve_formal_session_task_binding_for_dispatch,
        )

        session_binding = resolve_formal_session_task_binding_for_dispatch(
            db,
            reservation_id=reservation_id,
            persona=persona,
            runtime_guard=runtime_guard,
        )
    except Exception as exc:
        raise FormalGenerationRejected("formal_generation_runtime_guard_invalid") from exc
    if session_binding.generation_task_id != getattr(task, "id", None):
        raise FormalGenerationRejected("formal_session_task_binding_task_mismatch")
    return _target_from_session_binding(
        db,
        task=task,
        reservation_id=reservation_id,
        persona=persona,
        session_binding=session_binding,
    )


def formal_generation_target_context(
    target: FormalGenerationKnowledgeTarget,
) -> dict[str, object]:
    """Serialize only server-issued target identities for a checkpoint.

    The context is never an authority: every use goes through
    :func:`_revalidate_formal_generation_knowledge_target`.  Keeping a scalar
    snapshot permits the strict worker to re-read its target after a local
    checkpoint without falling back to the database-wide knowledge authority.
    """

    return {
        "reservation_id": target.reservation_id,
        "persona": target.persona,
        "formal_session_task_binding_id": target.formal_session_task_binding_id,
        "course_id": target.course_id,
        "course_knowledge_binding_id": target.course_knowledge_binding_id,
        "knowledge_base_id": target.knowledge_base_id,
        "knowledge_base_version": target.knowledge_base_version,
        "index_version_id": target.index_version_id,
        "index_key": target.index_key,
    }


def formal_generation_target_from_context(
    db: Session,
    *,
    task: GenerationTask | Any,
    raw_target: Mapping[str, object] | object,
) -> FormalGenerationKnowledgeTarget:
    """Decode and revalidate a checkpoint target without trusting its JSON."""

    if not isinstance(raw_target, Mapping):
        raise FormalGenerationRejected("formal_generation_target_context_missing")
    required_fields = {
        "reservation_id",
        "persona",
        "formal_session_task_binding_id",
        "course_id",
        "course_knowledge_binding_id",
        "knowledge_base_id",
        "knowledge_base_version",
        "index_version_id",
        "index_key",
    }
    if set(raw_target) != required_fields:
        raise FormalGenerationRejected("formal_generation_target_context_invalid")
    reservation_id = raw_target.get("reservation_id")
    persona = raw_target.get("persona")
    knowledge_base_id = raw_target.get("knowledge_base_id")
    knowledge_base_version = raw_target.get("knowledge_base_version")
    index_key = raw_target.get("index_key")
    numeric_fields = {
        name: _positive_int(raw_target.get(name))
        for name in (
            "formal_session_task_binding_id",
            "course_id",
            "course_knowledge_binding_id",
            "index_version_id",
        )
    }
    if (
        not isinstance(reservation_id, str)
        or not reservation_id.strip()
        or not isinstance(persona, str)
        or persona not in _FORMAL_PERSONAS
        or not isinstance(knowledge_base_id, str)
        or not knowledge_base_id.strip()
        or not isinstance(knowledge_base_version, str)
        or not knowledge_base_version.strip()
        or not isinstance(index_key, str)
        or not index_key.strip()
        or any(value is None for value in numeric_fields.values())
    ):
        raise FormalGenerationRejected("formal_generation_target_context_invalid")
    target = FormalGenerationKnowledgeTarget(
        reservation_id=reservation_id,
        persona=persona,
        formal_session_task_binding_id=int(
            numeric_fields["formal_session_task_binding_id"]
        ),
        course_id=int(numeric_fields["course_id"]),
        course_knowledge_binding_id=int(
            numeric_fields["course_knowledge_binding_id"]
        ),
        knowledge_base_id=knowledge_base_id,
        knowledge_base_version=knowledge_base_version,
        index_version_id=int(numeric_fields["index_version_id"]),
        index_key=index_key,
    )
    return _revalidate_formal_generation_knowledge_target(
        db,
        task=task,
        target=target,
    )


def formal_generation_knowledge_authority(
    db: Session,
    *,
    task: GenerationTask | Any,
    reservation_id: str | None,
    persona: str | None,
    target_context: Mapping[str, object] | object | None = None,
):
    """Return the target-scoped DB authority without legacy bootstrap."""

    if target_context is None:
        target = resolve_formal_generation_knowledge_target(
            db,
            task=task,
            reservation_id=reservation_id,
            persona=persona,
        )
    else:
        target = formal_generation_target_from_context(
            db,
            task=task,
            raw_target=target_context,
        )
    from app.services.knowledge_runtime_service import database_knowledge_authority

    return database_knowledge_authority(
        db,
        knowledge_base_id=target.knowledge_base_id,
        data_scope="formal",
        index_key=target.index_key,
        bootstrap_if_missing=False,
        detect_source_drift=True,
    )


def collect_formal_provider_cost(
    db: Session,
    *,
    task_id: int,
    settings: Any | None = None,
    expected_physical_dispatches: int | None = None,
) -> dict[str, object]:
    """Verify every dispatched formal call has a safe priceable usage receipt.

    This consumes only AgentLog's server-written safe metadata.  Missing,
    replayed, retried, repaired, or incomplete traces are errors; the caller
    must not substitute a zero-cost claim or an aggregate supplied by a
    client.  The return value contains only scalar totals and a hash, so it is
    suitable for the later formal evidence ledger.
    """
    active_settings = settings or get_settings()
    if getattr(active_settings, "llm_max_attempts", None) != 1:
        raise FormalGenerationRejected("formal_provider_retry_configuration_forbidden")
    if getattr(active_settings, "llm_structured_max_model_repairs", None) != 0:
        raise FormalGenerationRejected("formal_provider_repair_configuration_forbidden")

    logs = list(
        db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task_id)
            .order_by(AgentLog.id.asc())
        )
    )
    required_seen: set[str] = set()
    safe_traces: list[Mapping[str, object]] = []
    for log in logs:
        output = log.output_data if isinstance(log.output_data, Mapping) else {}
        meta = output.get("_agent_meta")
        if not isinstance(meta, Mapping):
            continue
        stage_code = str(meta.get("stage_code") or "").strip()
        traces = meta.get("formal_usage_traces")
        attempt_count = _nonnegative_int(meta.get("attempt_count"))
        if attempt_count > 0:
            if (
                meta.get("source") != "llm"
                or meta.get("execution_mode") != "live"
                or meta.get("fallback_used") is True
                or meta.get("synthetic_trace") is True
                or not isinstance(traces, list)
                or not traces
            ):
                raise FormalGenerationRejected("formal_provider_usage_trace_invalid")
            trace_attempts = sum(
                _nonnegative_int(item.get("attempt_count"))
                for item in traces
                if isinstance(item, Mapping)
            )
            if trace_attempts != attempt_count or len(traces) != sum(
                1 for item in traces if isinstance(item, Mapping)
            ):
                raise FormalGenerationRejected("formal_provider_usage_trace_invalid")
            safe_traces.extend(
                item for item in traces if isinstance(item, Mapping)
            )
        if stage_code in REQUIRED_LLM_STAGES:
            required_seen.add(stage_code)
            if attempt_count < 1:
                raise FormalGenerationRejected("formal_provider_usage_trace_missing")

    if required_seen != set(REQUIRED_LLM_STAGES):
        raise FormalGenerationRejected("formal_provider_usage_trace_missing")
    try:
        from app.services.formal_provider_cost_service import (
            FormalProviderCostError,
            calculate_formal_provider_cost,
        )

        receipt = calculate_formal_provider_cost(safe_traces, settings=active_settings)
    except FormalProviderCostError as exc:
        raise FormalGenerationRejected(f"formal_provider_cost_{exc}") from exc
    if expected_physical_dispatches is not None:
        expected = _nonnegative_int(expected_physical_dispatches)
        if expected != receipt.physical_dispatches:
            raise FormalGenerationRejected("formal_provider_usage_dispatch_mismatch")
    return {
        "pricing_version": receipt.pricing_version,
        "input_cny_micros_per_million_tokens": receipt.input_cny_micros_per_million_tokens,
        "output_cny_micros_per_million_tokens": receipt.output_cny_micros_per_million_tokens,
        "input_tokens": receipt.input_tokens,
        "output_tokens": receipt.output_tokens,
        "physical_dispatches": receipt.physical_dispatches,
        "actual_cost_cny_micros": receipt.actual_cost_cny_micros,
        "usage_sha256": receipt.usage_sha256,
    }


def verify_persisted_formal_provider_receipt(
    task: GenerationTask | Any,
    *,
    initial_provider_request_count: int,
    initial_model_repair_count: int,
) -> dict[str, int | str]:
    """Recheck the strict server-written receipt retained on a formal task.

    ``collect_formal_provider_cost`` is called before the generation result is
    persisted.  Subsequent controlled consumers (post-seal promotion and
    LearningEventTruth projection) need the same fail-closed invariants without
    reconstructing or exposing raw AgentLog content.  This verifier therefore
    accepts neither a client supplied total nor an aggregate with a missing
    price snapshot: the exact physical/logical delta, usage hash, token totals,
    rates, and rounded cost all have to agree.
    """

    if (
        isinstance(initial_provider_request_count, bool)
        or not isinstance(initial_provider_request_count, int)
        or initial_provider_request_count < 0
        or isinstance(initial_model_repair_count, bool)
        or not isinstance(initial_model_repair_count, int)
        or initial_model_repair_count < 0
    ):
        raise FormalGenerationRejected("formal_provider_receipt_initial_state_invalid")
    task_provider_count = _receipt_nonnegative_int(
        getattr(task, "provider_request_count", None)
    )
    task_repair_count = _receipt_nonnegative_int(
        getattr(task, "model_repair_count", None)
    )
    if task_provider_count is None or task_repair_count is None:
        raise FormalGenerationRejected("formal_provider_receipt_task_counter_invalid")
    if task_repair_count != initial_model_repair_count:
        raise FormalGenerationRejected("formal_provider_receipt_model_repair_observed")

    options = getattr(task, "generation_options", None)
    task_meta = options.get("_task_meta") if isinstance(options, Mapping) else None
    if not isinstance(task_meta, Mapping):
        raise FormalGenerationRejected("formal_provider_receipt_source_summary_missing")
    assert_formal_generation_completion(task_meta)
    ledger = task_meta.get("formal_provider_dispatch_ledger")
    receipt = task_meta.get("formal_provider_cost")
    if not isinstance(ledger, Mapping) or not isinstance(receipt, Mapping):
        raise FormalGenerationRejected("formal_provider_receipt_missing")

    initial = _receipt_nonnegative_int(ledger.get("initial_provider_request_count"))
    final = _receipt_nonnegative_int(ledger.get("final_provider_request_count"))
    logical = _receipt_nonnegative_int(ledger.get("logical_dispatches"))
    physical = _receipt_nonnegative_int(ledger.get("physical_dispatches"))
    receipt_physical = _receipt_nonnegative_int(receipt.get("physical_dispatches"))
    input_rate = _receipt_positive_int(
        receipt.get("input_cny_micros_per_million_tokens")
    )
    output_rate = _receipt_positive_int(
        receipt.get("output_cny_micros_per_million_tokens")
    )
    input_tokens = _receipt_positive_int(receipt.get("input_tokens"))
    output_tokens = _receipt_nonnegative_int(receipt.get("output_tokens"))
    actual_cost = _receipt_nonnegative_int(receipt.get("actual_cost_cny_micros"))
    pricing_version = receipt.get("pricing_version")
    usage_sha256 = receipt.get("usage_sha256")
    if (
        initial is None
        or final is None
        or logical is None
        or physical is None
        or receipt_physical is None
        or input_rate is None
        or output_rate is None
        or input_tokens is None
        or output_tokens is None
        or actual_cost is None
        or not isinstance(pricing_version, str)
        or not pricing_version.strip()
        or not isinstance(usage_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", usage_sha256) is None
    ):
        raise FormalGenerationRejected("formal_provider_receipt_invalid")
    expected_cost = (
        (input_tokens * input_rate + 999_999) // 1_000_000
        + (output_tokens * output_rate + 999_999) // 1_000_000
    )
    if (
        initial != initial_provider_request_count
        or final != task_provider_count
        or final <= initial
        or logical != final - initial
        or physical != logical
        or receipt_physical != physical
        or actual_cost != expected_cost
    ):
        raise FormalGenerationRejected("formal_provider_receipt_dispatch_or_cost_mismatch")
    return {
        "logical_dispatches": logical,
        "physical_dispatches": physical,
        "actual_cost_cny_micros": actual_cost,
        "pricing_version": pricing_version.strip(),
        "usage_sha256": usage_sha256,
    }


def resolve_formal_generation_course_shell(
    db: Session,
    *,
    task: GenerationTask | Any,
    reservation_id: str | None,
    persona: str | None,
    target_context: Mapping[str, object] | object | None = None,
) -> Course:
    """Return the pre-bound shell after re-validating target authority."""

    if target_context is None:
        target = resolve_formal_generation_knowledge_target(
            db,
            task=task,
            reservation_id=reservation_id,
            persona=persona,
        )
    else:
        target = formal_generation_target_from_context(
            db,
            task=task,
            raw_target=target_context,
        )
    course = db.get(Course, target.course_id)
    if (
        course is None
        or course.generation_task_id != getattr(task, "id", None)
        or course.user_id != getattr(task, "user_id", None)
        or course.status != "draft"
    ):
        raise FormalGenerationRejected("formal_knowledge_target_course_invalid")
    return course


def _options_for_task(task: GenerationTask | Any) -> dict[str, object]:
    raw = getattr(task, "generation_options", None)
    return dict(raw) if isinstance(raw, Mapping) else {}


def _target_from_session_binding(
    db: Session,
    *,
    task: GenerationTask | Any,
    reservation_id: str,
    persona: str,
    session_binding: Any,
) -> FormalGenerationKnowledgeTarget:
    course_id = _positive_int(getattr(session_binding, "course_id", None))
    binding_id = _positive_int(
        getattr(session_binding, "course_knowledge_binding_id", None)
    )
    evidence_binding_id = _positive_int(getattr(session_binding, "id", None))
    if course_id is None or binding_id is None or evidence_binding_id is None:
        raise FormalGenerationRejected("formal_session_task_binding_invalid")

    course = db.get(Course, course_id)
    if (
        course is None
        or course.generation_task_id != getattr(task, "id", None)
        or course.user_id != getattr(task, "user_id", None)
    ):
        raise FormalGenerationRejected("formal_knowledge_target_course_invalid")
    try:
        from app.models.storm import CourseKnowledgeBinding
        from app.services.course_knowledge_binding_service import (
            resolve_active_course_knowledge_binding,
        )

        binding = db.get(CourseKnowledgeBinding, binding_id)
        active = resolve_active_course_knowledge_binding(
            db,
            course_id=course_id,
            data_scope="formal",
        )
    except Exception as exc:
        raise FormalGenerationRejected("formal_knowledge_target_authority_invalid") from exc
    if binding is None or active is None or active.id != binding.id:
        raise FormalGenerationRejected("formal_knowledge_target_authority_invalid")
    knowledge_base_id = str(binding.knowledge_base_id or "").strip()
    knowledge_base_version = str(binding.knowledge_base_version or "").strip()
    index_version_id = _positive_int(binding.index_version_id)
    if not knowledge_base_id or not knowledge_base_version or index_version_id is None:
        raise FormalGenerationRejected("formal_knowledge_target_authority_invalid")

    from app.models.knowledge import IndexVersion

    index = db.get(IndexVersion, index_version_id)
    if (
        index is None
        or index.knowledge_base_id != knowledge_base_id
        or index.data_scope != "formal"
    ):
        raise FormalGenerationRejected("formal_knowledge_target_authority_invalid")
    return FormalGenerationKnowledgeTarget(
        reservation_id=reservation_id,
        persona=persona,
        formal_session_task_binding_id=evidence_binding_id,
        course_id=course_id,
        course_knowledge_binding_id=binding.id,
        knowledge_base_id=knowledge_base_id,
        knowledge_base_version=knowledge_base_version,
        index_version_id=index_version_id,
        index_key=index.index_key,
    )


def _revalidate_formal_generation_knowledge_target(
    db: Session,
    *,
    task: GenerationTask | Any,
    target: FormalGenerationKnowledgeTarget,
) -> FormalGenerationKnowledgeTarget:
    """Re-prove a previously dispatched target without reopening dispatch.

    Once a Provider call has advanced ``provider_request_count``, using the
    pre-dispatch resolver again would incorrectly fail the task.  This helper
    instead checks the immutable binding identity, current candidate and live
    CourseKnowledgeBinding, then rebuilds the target from database rows.  It
    is used for retrieval and final materialisation only after the guarded
    resolver authorized the first physical dispatch.
    """

    try:
        from app.models.formal_evidence import (
            FormalSessionReservation,
            FormalSessionTaskBinding,
        )
        from app.services.formal_evidence_service import current_candidate_sha

        binding = db.get(
            FormalSessionTaskBinding,
            target.formal_session_task_binding_id,
        )
        if binding is None:
            raise FormalGenerationRejected("formal_session_task_binding_required")
        reservation = db.get(FormalSessionReservation, binding.reservation_id)
        current_candidate = current_candidate_sha()
    except FormalGenerationRejected:
        raise
    except Exception as exc:
        raise FormalGenerationRejected("formal_session_task_binding_required") from exc
    if (
        reservation is None
        or current_candidate is None
        or binding.generation_task_id != getattr(task, "id", None)
        or binding.persona != target.persona
        or binding.course_id != target.course_id
        or binding.course_knowledge_binding_id != target.course_knowledge_binding_id
        or binding.candidate_sha != current_candidate
        or reservation.reservation_id != target.reservation_id
        or reservation.candidate_sha != current_candidate
        or binding.data_scope != "formal"
    ):
        raise FormalGenerationRejected("formal_session_task_binding_required")
    rebuilt = _target_from_session_binding(
        db,
        task=task,
        reservation_id=target.reservation_id,
        persona=target.persona,
        session_binding=binding,
    )
    if (
        rebuilt.course_id != target.course_id
        or rebuilt.course_knowledge_binding_id != target.course_knowledge_binding_id
        or rebuilt.knowledge_base_id != target.knowledge_base_id
        or rebuilt.knowledge_base_version != target.knowledge_base_version
        or rebuilt.index_version_id != target.index_version_id
        or rebuilt.index_key != target.index_key
    ):
        raise FormalGenerationRejected("formal_knowledge_target_authority_invalid")
    return rebuilt


def assert_formal_generation_completion(summary: Mapping[str, object]) -> None:
    """Fail closed unless every contributing formal stage is live real LLM.

    Deterministic support stages are intentionally not enumerated here.  The
    required LLM stage set is the existing source contract that establishes
    whether output is genuinely Provider-derived.
    """

    if not isinstance(summary, Mapping):
        raise FormalGenerationRejected("formal_generation_source_summary_invalid")
    if summary.get("content_source") != "real_llm":
        raise FormalGenerationRejected("formal_generation_not_real_provider")
    if summary.get("execution_mode") != "live" or summary.get("output_complete") is not True:
        raise FormalGenerationRejected("formal_generation_completion_incomplete")
    if (
        summary.get("fallback_used") is True
        or summary.get("seed_involved") is True
        or summary.get("synthetic_trace") is True
    ):
        raise FormalGenerationRejected("formal_generation_fallback_observed")
    breakdown = summary.get("source_breakdown")
    if not isinstance(breakdown, Mapping):
        raise FormalGenerationRejected("formal_generation_source_summary_invalid")
    for stage in REQUIRED_LLM_STAGES:
        record = breakdown.get(stage)
        if not isinstance(record, Mapping):
            raise FormalGenerationRejected("formal_generation_required_stage_missing")
        if (
            record.get("source") != "llm"
            or record.get("execution_mode") != "live"
            or record.get("fallback_used") is True
            or record.get("synthetic_trace") is True
            or record.get("output_complete") is not True
            or _nonnegative_int(record.get("final_attempt_count")) < 1
            or not str(record.get("provider") or "").strip()
            or not str(record.get("model") or "").strip()
        ):
            raise FormalGenerationRejected("formal_generation_fallback_observed")


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        result = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    try:
        result = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return result if result >= 0 else 0


def _receipt_nonnegative_int(value: object) -> int | None:
    """Parse persisted accounting data without silently normalising it."""

    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _receipt_positive_int(value: object) -> int | None:
    parsed = _receipt_nonnegative_int(value)
    return parsed if parsed is not None and parsed > 0 else None
