"""Fail-closed orchestration contracts for the local competition demo.

This module deliberately has no import-time Provider client, HTTP call, or
database mutation.  Its validation functions are shared by the zero-dispatch
preflight and the later server-owned live runner.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import sys
from threading import Event, Thread
from typing import Any

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


# The Windows launcher invokes this file directly from ``backend``.  In that
# form the interpreter starts with ``backend/scripts`` on sys.path, not the
# parent containing ``app`` and ``scripts``.  Keep this local bootstrap
# explicit so preflight remains self-contained and does not rely on PYTHONPATH.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

COMPETITION_DEMO_CONTRACT_VERSION = "eduagent.competition-demo.v1"
COMPETITION_LOCAL_APP_ENV = "competition_local"
COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS = 30_000_000
COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT = 72
COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT = 24
COMPETITION_DEMO_MODEL_REPAIR_LIMIT = 6
COMPETITION_DEMO_MULTI_AGENT_DISPATCHES_PER_PERSONA = 10
COMPETITION_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
COMPETITION_KNOWLEDGE_DATA_SCOPE = "demo"
COMPETITION_KNOWLEDGE_INDEX_KEY = "competition-keyword-v1"
REQUIRED_PERSONAS = (
    "beginner_student",
    "backend_developer",
    "knowledge_operator",
)
_COMPETITION_SESSION_ID_PATTERN = re.compile(
    r"^competition-local-[a-z0-9][a-z0-9-]{2,96}$"
)
_COMPETITION_PERSONA_RUN_SLUG_PATTERN = re.compile(
    r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
)
_REQUIRED_RESOURCE_TYPES = frozenset(
    {"lecture", "practice", "assessment", "learning_path"}
)
_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
_FIXTURE_VERSION = "competition-rag-v1"
_TASK_META_CONTRACT_VERSION = "1.0"


class CompetitionDemoBlocked(RuntimeError):
    """Raised before a competition-local runner can produce misleading output."""

    def __init__(
        self,
        reason: str,
        *,
        failure_ledger: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(reason)
        self.failure_ledger = (
            dict(failure_ledger) if isinstance(failure_ledger, Mapping) else None
        )


def build_competition_task_options(
    *,
    session_id: str,
    persona: str,
    knowledge_binding: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the internal-only preview task marker for one live-demo persona.

    The normal HTTP creation schema never exposes this marker.  A generic
    worker also refuses to claim a marker-bearing task unless its server-owned
    worker identity matches the exact session and persona.
    """

    normalized_session_id = str(session_id or "").strip().lower()
    _require(
        bool(_COMPETITION_SESSION_ID_PATTERN.fullmatch(normalized_session_id)),
        "competition_session_id_invalid",
    )
    normalized_persona = str(persona or "").strip()
    _require(
        normalized_persona in REQUIRED_PERSONAS,
        "competition_persona_invalid",
    )
    from app.services.competition_planning_evidence_service import (
        build_competition_knowledge_binding,
        valid_competition_knowledge_binding_shape,
    )

    _require(
        valid_competition_knowledge_binding_shape(knowledge_binding),
        "competition_knowledge_binding_invalid",
    )
    normalized_knowledge_binding = build_competition_knowledge_binding(
        knowledge_binding
    )
    return {
        "generation_mode": "project_fast",
        "course_variant": "preview",
        "is_preview": True,
        "_competition_demo": {
            "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
            "data_scope": "demo",
            "fixture_family": "competition-rag-synthetic-fixture",
            "fixture_version": "competition-rag-v1",
            "session_id": normalized_session_id,
            "persona": normalized_persona,
            "knowledge_binding": normalized_knowledge_binding,
        },
    }


@dataclass(slots=True)
class CompetitionDemoLedger:
    """Fail-closed ledger for the three serial competition-local personas.

    It consumes only server-derived, redaction-safe outcome receipts.  It is
    deliberately distinct from the formal gate/evidence ledger: a sealed
    result always remains ``data_scope=demo`` and ``formal_gate=NOT_VERIFIED``.
    """

    settings: Any
    _personas: list[dict[str, Any]] = field(default_factory=list, init=False)
    _physical_dispatches: int = field(default=0, init=False)
    _actual_cost_cny_micros: int = field(default=0, init=False)
    _budget_envelope: dict[str, int | str | bool] = field(
        default_factory=dict,
        init=False,
    )

    def __post_init__(self) -> None:
        # Use the shared isolation validator, but key-file presence is checked
        # by the actual live entry point before a Provider client is created.
        validate_competition_demo_settings(self.settings, live=False)
        _require(
            _value(self.settings, "llm_provider")
            in {"openai_compatible", "openai-compatible"},
            "competition_live_openai_compatible_required",
        )
        _require(
            bool(_value(self.settings, "competition_demo_pricing_version")),
            "competition_live_pricing_required",
        )
        _require(
            _int_value(
                self.settings,
                "competition_demo_input_cny_micros_per_million_tokens",
            )
            > 0,
            "competition_live_pricing_required",
        )
        _require(
            _int_value(
                self.settings,
                "competition_demo_output_cny_micros_per_million_tokens",
            )
            > 0,
            "competition_live_pricing_required",
        )
        self._budget_envelope = validate_competition_live_budget_configuration(
            self.settings
        )

    def record(self, value: Mapping[str, Any]) -> None:
        """Validate and append one whole persona outcome, or fail closed."""

        outcome = dict(value)
        expected_persona = REQUIRED_PERSONAS[len(self._personas)] if len(self._personas) < len(REQUIRED_PERSONAS) else None
        persona = str(outcome.get("persona") or "").strip()
        _require(
            expected_persona is not None and persona == expected_persona,
            "competition_live_persona_order_invalid",
        )
        _require(
            outcome.get("content_source") == "real_llm"
            and outcome.get("execution_mode") == "live",
            "competition_live_real_llm_required",
        )
        _require(
            outcome.get("fallback_used") is False,
            "competition_live_fallback_forbidden",
        )
        task_dispatches = _positive_int(outcome.get("physical_dispatches"))
        _require(
            task_dispatches is not None
            and task_dispatches <= COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT,
            "competition_live_task_dispatch_limit_exceeded",
        )
        actual_cost = _nonnegative_int(outcome.get("actual_cost_cny_micros"))
        _require(
            actual_cost is not None,
            "competition_live_cost_receipt_required",
        )
        canonical_chunk_ids = outcome.get("canonical_chunk_ids")
        _require(
            isinstance(canonical_chunk_ids, list)
            and bool(canonical_chunk_ids)
            and all(isinstance(item, str) and item.strip() for item in canonical_chunk_ids),
            "competition_live_canonical_citation_required",
        )
        _validate_competition_evidence_coverage_summary(
            outcome.get("competition_evidence_coverage")
        )
        self._validate_multi_agent(outcome.get("multi_agent"))
        self._validate_resources(outcome.get("resources"))
        self._validate_feedback(outcome.get("feedback"))

        next_dispatches = self._physical_dispatches + task_dispatches
        next_cost = self._actual_cost_cny_micros + actual_cost
        _require(
            next_dispatches <= COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT,
            "competition_live_dispatch_budget_exceeded",
        )
        _require(
            next_cost <= COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
            "competition_live_budget_exceeded",
        )
        self._personas.append(_safe_persona_outcome(outcome))
        self._physical_dispatches = next_dispatches
        self._actual_cost_cny_micros = next_cost

    def seal(self) -> dict[str, Any]:
        """Return a safe non-formal session summary after all three pass."""

        _require(
            len(self._personas) == len(REQUIRED_PERSONAS),
            "competition_live_three_personas_required",
        )
        return {
            "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
            "status": "passed",
            "data_scope": "demo",
            "formal_gate": "NOT_VERIFIED",
            "content_source": "real_llm",
            "execution_mode": "live",
            "physical_dispatches": self._physical_dispatches,
            "actual_cost_cny_micros": self._actual_cost_cny_micros,
            "budget_limit_cny_micros": COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
            "physical_dispatch_limit": COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT,
            "personas": [dict(item) for item in self._personas],
            "metrics": {
                "hallucination_rate": "not_measured",
                "difficulty_match_rate": "not_measured",
                "core_knowledge_coverage_rate": "not_measured",
            },
        }

    @staticmethod
    def _validate_multi_agent(value: Any) -> None:
        multi_agent = value if isinstance(value, Mapping) else {}
        protocol_counts = _multi_agent_protocol_counts(multi_agent)
        _require(
            multi_agent.get("state") == "FINALIZED"
            and multi_agent.get("accepted") is True
            and multi_agent.get("execution_mode") == "real_provider"
            and multi_agent.get("provider_role") == "generation"
            and protocol_counts is not None
            and _sha256(multi_agent.get("trace_sha256")) is not None
            and _sha256(multi_agent.get("evidence_sha256")) is not None,
            "competition_live_multi_agent_required",
        )

    @staticmethod
    def _validate_resources(value: Any) -> None:
        resources = value if isinstance(value, Mapping) else {}
        _require(
            set(resources) == _REQUIRED_RESOURCE_TYPES
            and all(isinstance(resources.get(key), Mapping) for key in resources),
            "competition_live_four_resources_required",
        )

    @staticmethod
    def _validate_feedback(value: Any) -> None:
        feedback = value if isinstance(value, Mapping) else {}
        _require(
            feedback.get("status") == "projected"
            and feedback.get("feedback_kind") == "synthetic_fixture_feedback"
            and feedback.get("formal_gate") == "NOT_VERIFIED"
            and _positive_int(feedback.get("recommendation_id")) is not None,
            "competition_live_feedback_projection_required",
        )


def validate_competition_live_budget_configuration(settings: Any) -> dict[str, int | str | bool]:
    """Fail closed when known local token ceilings cannot fit ¥30.

    This is a zero-dispatch calculation.  Its input/output caps are enforced
    again around every generic agent call and every protocol-owned multi-agent
    call by ``CompetitionProviderCostGuard``; it is therefore a reservation,
    not a best-effort cost estimate.
    """

    from app.services.competition_multi_agent_executor import (
        COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL,
        COMPETITION_LIVE_MAX_OUTPUT_TOKENS_PER_CALL,
        COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL,
    )

    input_rate = _int_value(
        settings,
        "competition_demo_input_cny_micros_per_million_tokens",
    )
    output_rate = _int_value(
        settings,
        "competition_demo_output_cny_micros_per_million_tokens",
    )
    configured_output_cap = _int_value(settings, "llm_max_tokens")
    _require(input_rate > 0 and output_rate > 0, "competition_live_pricing_required")
    _require(
        1 <= configured_output_cap <= COMPETITION_LIVE_MAX_OUTPUT_TOKENS_PER_CALL,
        "competition_live_output_token_limit_invalid",
    )
    # Reserve the largest generic completion cap for every one of the fixed
    # 72 physical calls.  The actual multi-agent calls use a smaller 1,024
    # output cap, so the aggregate is deliberately conservative.
    per_dispatch_reserved_cost = _cost_micros(
        input_tokens=COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL,
        output_tokens=COMPETITION_LIVE_MAX_OUTPUT_TOKENS_PER_CALL,
        input_rate=input_rate,
        output_rate=output_rate,
    )
    per_persona_reserved_cost = (
        per_dispatch_reserved_cost * COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT
    )
    session_reserved_cost = (
        per_persona_reserved_cost * len(REQUIRED_PERSONAS)
    )
    _require(
        session_reserved_cost <= COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
        "competition_live_budget_envelope_exceeded",
    )
    return {
        "status": "ready",
        "pre_dispatch_bound": True,
        "physical_dispatch_limit": COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT,
        "per_persona_dispatch_limit": COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT,
        "multi_agent_dispatches_per_persona": (
            COMPETITION_DEMO_MULTI_AGENT_DISPATCHES_PER_PERSONA
        ),
        "input_token_limit_per_dispatch": COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL,
        "output_token_limit_per_dispatch": COMPETITION_LIVE_MAX_OUTPUT_TOKENS_PER_CALL,
        "multi_agent_output_token_limit_per_dispatch": (
            COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL
        ),
        "per_dispatch_reserved_cost_cny_micros": per_dispatch_reserved_cost,
        "per_persona_reserved_cost_cny_micros": per_persona_reserved_cost,
        "session_reserved_cost_cny_micros": session_reserved_cost,
        "budget_limit_cny_micros": COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
    }


def validate_competition_demo_settings(
    settings: Any,
    *,
    live: bool = False,
    provider_key_file: str | Path | None = None,
) -> dict[str, Any]:
    """Validate the non-formal competition profile without dispatching.

    A green return is only a configuration preflight.  It is intentionally not
    a Provider or formal-gate result.
    """

    _require(
        _value(settings, "app_env") == COMPETITION_LOCAL_APP_ENV,
        "competition_local_app_env_required",
    )
    _require(
        _value(settings, "knowledge_retrieval_mode") == "keyword",
        "competition_local_keyword_required",
    )
    _require(
        _value(settings, "knowledge_base_id") == COMPETITION_KNOWLEDGE_BASE_ID,
        "competition_local_knowledge_base_required",
    )
    _require(
        _value(settings, "knowledge_data_scope") == COMPETITION_KNOWLEDGE_DATA_SCOPE,
        "competition_local_knowledge_scope_required",
    )
    _require(
        _value(settings, "knowledge_index_key") == COMPETITION_KNOWLEDGE_INDEX_KEY,
        "competition_local_knowledge_index_required",
    )
    _require(
        _value(settings, "embedding_provider") == "none",
        "competition_local_embedding_disabled",
    )
    _require(
        _bool_value(settings, "tts_enabled") is False,
        "competition_local_tts_disabled",
    )
    _require(
        _value(settings, "tts_provider") == "none",
        "competition_local_tts_disabled",
    )
    _require(
        _value(settings, "voice_provider") == "none",
        "competition_local_voice_disabled",
    )
    _require(
        _value(settings, "tutor_provider") == "none",
        "competition_local_tutor_disabled",
    )
    _require(
        _int_value(settings, "llm_max_attempts") == 1,
        "competition_local_retries_forbidden",
    )
    _require(
        _int_value(settings, "llm_task_max_model_repairs")
        == COMPETITION_DEMO_MODEL_REPAIR_LIMIT,
        "competition_local_task_model_repair_limit_invalid",
    )
    _require(
        _int_value(settings, "llm_structured_max_model_repairs") == 0,
        "competition_local_model_repairs_forbidden",
    )
    _require(
        _int_value(settings, "llm_structured_max_local_repairs") >= 1,
        "competition_local_local_repair_required",
    )
    _require(
        _int_value(settings, "llm_structured_max_local_repairs") == 1,
        "competition_local_local_repair_limit_invalid",
    )
    _require(
        _int_value(settings, "llm_task_max_provider_requests")
        == COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT,
        "competition_local_task_dispatch_limit_invalid",
    )
    _require(
        _int_value(settings, "competition_demo_budget_cny_micros")
        == COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
        "competition_local_budget_limit_invalid",
    )
    _require(
        _int_value(settings, "competition_demo_max_physical_dispatches")
        == COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT,
        "competition_local_dispatch_limit_invalid",
    )

    result: dict[str, Any] = {
        "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
        "mode": "live" if live else "preflight",
        "provider_dispatches": 0,
        "formal_gate": "NOT_VERIFIED",
        "data_scope": "demo",
        "required_personas": list(REQUIRED_PERSONAS),
        "budget_limit_cny_micros": COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
        "physical_dispatch_limit": COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT,
    }
    if not live:
        return result

    _require(
        _value(settings, "llm_provider")
        in {"openai_compatible", "openai-compatible"},
        "competition_live_openai_compatible_required",
    )
    _require(
        bool(_value(settings, "openai_compatible_base_url")),
        "competition_live_provider_base_url_required",
    )
    _require(
        bool(_value(settings, "openai_compatible_model")),
        "competition_live_provider_model_required",
    )
    configured_key = getattr(settings, "openai_compatible_api_key", None)
    if configured_key is not None:
        _require(
            bool(str(configured_key).strip()),
            "competition_live_provider_key_file_required",
        )
    _require(
        bool(_value(settings, "competition_demo_pricing_version")),
        "competition_live_pricing_required",
    )
    _require(
        _int_value(settings, "competition_demo_input_cny_micros_per_million_tokens")
        > 0,
        "competition_live_pricing_required",
    )
    _require(
        _int_value(settings, "competition_demo_output_cny_micros_per_million_tokens")
        > 0,
        "competition_live_pricing_required",
    )
    _validate_provider_key_file(provider_key_file)
    result["budget_envelope"] = validate_competition_live_budget_configuration(
        settings
    )
    result["provider_key_file_configured"] = True
    return result


def inspect_competition_demo_database(
    db: Session,
    *,
    settings: Any,
) -> dict[str, Any]:
    """Read and validate the provisioned, local-only competition fixture.

    The check deliberately receives a live SQLAlchemy session rather than a
    caller-supplied summary.  It re-derives the active keyword authority,
    release pointer and three synthetic profile targets from durable records.
    It neither creates tasks nor opens a Provider transport.
    """

    validate_competition_demo_settings(settings, live=False)
    from app.models.content_release import ContentRelease, ContentReleasePointer
    from app.models.generation import LearningGoal
    from app.models.knowledge import KnowledgeDocument
    from app.models.profile import LearnerProfile
    from app.models.user import UserAccount
    from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
    from app.services.knowledge_runtime_service import database_knowledge_authority

    authority = database_knowledge_authority(
        db,
        knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
        data_scope=COMPETITION_KNOWLEDGE_DATA_SCOPE,
        index_key=COMPETITION_KNOWLEDGE_INDEX_KEY,
        bootstrap_if_missing=False,
        detect_source_drift=True,
        settings=settings,
    )
    lifecycle = KnowledgeLifecycleService(db)
    status = lifecycle.get_status(
        knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
        data_scope=COMPETITION_KNOWLEDGE_DATA_SCOPE,
        index_key=COMPETITION_KNOWLEDGE_INDEX_KEY,
        mark_drift=False,
    )
    _require(
        status.usable is True
        and _positive_int(status.active_index_version_id) is not None
        and _positive_int(status.pointer_revision) is not None,
        "competition_live_keyword_index_unavailable",
    )
    pointer = db.scalar(
        select(ContentReleasePointer).where(
            ContentReleasePointer.knowledge_base_id == COMPETITION_KNOWLEDGE_BASE_ID,
            ContentReleasePointer.data_scope == COMPETITION_KNOWLEDGE_DATA_SCOPE,
        )
    )
    _require(
        pointer is not None
        and _positive_int(pointer.active_release_id) is not None
        and _positive_int(pointer.revision) is not None,
        "competition_live_demo_release_unavailable",
    )
    release = db.get(ContentRelease, int(pointer.active_release_id))
    _require(
        release is not None
        and release.status == "published"
        and release.knowledge_base_id == COMPETITION_KNOWLEDGE_BASE_ID
        and release.data_scope == COMPETITION_KNOWLEDGE_DATA_SCOPE
        and release.knowledge_base_version == _FIXTURE_VERSION
        and release.index_version_id == status.active_index_version_id,
        "competition_live_demo_release_unavailable",
    )

    chunks = authority.list_chunks()
    chunk_ids = [str(chunk.chunk_id) for chunk in chunks if str(chunk.chunk_id).strip()]
    _require(
        len(chunk_ids) >= 4 and len(set(chunk_ids)) == len(chunk_ids),
        "competition_live_canonical_chunks_unavailable",
    )
    document_count = int(
        db.scalar(
            select(func.count())
            .select_from(KnowledgeDocument)
            .where(
                KnowledgeDocument.knowledge_base_id == COMPETITION_KNOWLEDGE_BASE_ID,
                KnowledgeDocument.data_scope == COMPETITION_KNOWLEDGE_DATA_SCOPE,
                KnowledgeDocument.status == "active",
            )
        )
        or 0
    )
    _require(document_count == 4, "competition_live_document_count_invalid")

    targets: list[dict[str, int | str]] = []
    for persona in REQUIRED_PERSONAS:
        profiles = list(
            db.scalars(
                select(LearnerProfile).where(LearnerProfile.major == persona)
            )
        )
        _require(len(profiles) == 1, "competition_live_synthetic_profile_invalid")
        profile = profiles[0]
        metadata = (
            profile.learning_preference.get("_profile_meta")
            if isinstance(profile.learning_preference, Mapping)
            else None
        )
        _require(
            profile.profile_source == "seed"
            and isinstance(metadata, Mapping)
            and metadata.get("fixture_family") == _FIXTURE_FAMILY
            and metadata.get("fixture_version") == _FIXTURE_VERSION
            and metadata.get("competition_synthetic_fixture") is True,
            "competition_live_synthetic_profile_invalid",
        )
        user = db.get(UserAccount, profile.user_id)
        _require(
            user is not None and user.role == "user" and user.status == "active",
            "competition_live_synthetic_profile_invalid",
        )
        goals = list(
            db.scalars(
                select(LearningGoal).where(
                    LearningGoal.user_id == user.id,
                    LearningGoal.confirmed.is_(True),
                    LearningGoal.intent_type == "competition_synthetic_fixture",
                    LearningGoal.raw_input == profile.learning_goal,
                )
            )
        )
        _require(len(goals) == 1, "competition_live_synthetic_goal_invalid")
        targets.append(
            {
                "persona": persona,
                "user_id": int(user.id),
                "profile_id": int(profile.id),
                "learning_goal_id": int(goals[0].id),
            }
        )
    return {
        "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
        "status": "ready",
        "data_scope": "demo",
        "formal_gate": "NOT_VERIFIED",
        "knowledge_base_id": COMPETITION_KNOWLEDGE_BASE_ID,
        "knowledge_base_version": _FIXTURE_VERSION,
        "index_key": COMPETITION_KNOWLEDGE_INDEX_KEY,
        "index_version_id": int(status.active_index_version_id),
        "index_pointer_revision": int(status.pointer_revision),
        "release_id": int(release.id),
        "release_revision": int(release.release_revision),
        "release_pointer_revision": int(pointer.revision),
        "document_count": document_count,
        "canonical_chunk_ids": sorted(chunk_ids),
        "targets": targets,
        "provider_dispatches": 0,
    }


def prepare_competition_demo_session(
    db: Session,
    *,
    settings: Any,
    session_id: str,
) -> dict[str, Any]:
    """Atomically create the exact three server-owned live-demo tasks.

    This is intentionally separate from dispatch: callers can review the
    created task identities during zero-call preparation, while session reuse
    is permanently rejected before any Provider transport is possible.
    """

    # Build once first so malformed session/persona values never touch the DB.
    normalized_session_id = _normalized_session_id(session_id)
    readiness = inspect_competition_demo_database(db, settings=settings)
    from app.services.competition_planning_evidence_service import (
        build_competition_knowledge_binding,
    )

    knowledge_binding = build_competition_knowledge_binding(readiness)
    _assert_session_unconsumed(db, session_id=normalized_session_id)
    targets = readiness["targets"]
    _require(isinstance(targets, list) and len(targets) == len(REQUIRED_PERSONAS), "competition_live_targets_invalid")

    from app.models.generation import GenerationTask
    from app.services.generation_runtime import (
        generation_request_fingerprint,
        initialize_task_runtime,
    )
    from app.services.generation_source_service import CONTRACT_VERSION

    created: list[dict[str, int | str]] = []
    try:
        with db.begin_nested():
            for raw_target, persona in zip(targets, REQUIRED_PERSONAS, strict=True):
                _require(isinstance(raw_target, Mapping), "competition_live_targets_invalid")
                user_id = _positive_int(raw_target.get("user_id"))
                goal_id = _positive_int(raw_target.get("learning_goal_id"))
                profile_id = _positive_int(raw_target.get("profile_id"))
                _require(
                    raw_target.get("persona") == persona
                    and user_id is not None
                    and goal_id is not None
                    and profile_id is not None,
                    "competition_live_targets_invalid",
                )
                options = build_competition_task_options(
                    session_id=normalized_session_id,
                    persona=persona,
                    knowledge_binding=knowledge_binding,
                )
                options["_task_meta"] = {
                    "contract_version": CONTRACT_VERSION,
                    "current_stage": "target_recognition",
                    "execution_mode": "live",
                    "profile_source": "seed",
                    "metrics_status": "not_measured",
                }
                idempotency_key = f"competition-local:{normalized_session_id}:{persona}"
                task = GenerationTask(
                    user_id=user_id,
                    learning_goal_id=goal_id,
                    status="created",
                    current_stage="target_recognition",
                    generation_options=options,
                )
                db.add(task)
                initialize_task_runtime(
                    db,
                    task=task,
                    idempotency_key=idempotency_key,
                    request_fingerprint=generation_request_fingerprint(
                        learning_goal_id=goal_id,
                        generation_options=options,
                    ),
                    provider_request_limit=COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT,
                    model_repair_limit=COMPETITION_DEMO_MODEL_REPAIR_LIMIT,
                    commit=False,
                )
                created.append(
                    {
                        "persona": persona,
                        "user_id": user_id,
                        "profile_id": profile_id,
                        "learning_goal_id": goal_id,
                        "generation_task_id": int(task.id),
                    }
                )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
        "status": "prepared",
        "session_id": normalized_session_id,
        "data_scope": "demo",
        "formal_gate": "NOT_VERIFIED",
        "knowledge_base_id": readiness["knowledge_base_id"],
        "knowledge_base_version": readiness["knowledge_base_version"],
        "index_key": readiness["index_key"],
        "index_version_id": readiness["index_version_id"],
        "index_pointer_revision": readiness["index_pointer_revision"],
        "release_id": readiness["release_id"],
        "release_revision": readiness["release_revision"],
        "release_pointer_revision": readiness["release_pointer_revision"],
        "knowledge": {
            "knowledge_base_id": readiness["knowledge_base_id"],
            "index_version_id": readiness["index_version_id"],
            "release_id": readiness["release_id"],
        },
        "targets": created,
        "provider_dispatches": 0,
    }


def execute_competition_demo_live(
    db: Session,
    *,
    settings: Any,
    session_id: str,
    provider_key_file: str | Path | None,
    evidence_directory: str | Path | None = None,
) -> dict[str, Any]:
    """Run the three serial, non-formal real-Provider competition personas.

    It is deliberately a server/CLI-only entry point.  The initial validation
    consumes no task or Provider call.  Once the first task is created, any
    failure terminates the session immediately and is reported only with a
    fixed safe reason; no fallback, retry, or second attempt is made.
    """

    validate_competition_demo_settings(
        settings,
        live=True,
        provider_key_file=provider_key_file,
    )
    normalized_session_id = _normalized_session_id(session_id)
    prepared = prepare_competition_demo_session(
        db,
        settings=settings,
        session_id=normalized_session_id,
    )
    ledger = CompetitionDemoLedger(settings=settings)
    for target in prepared["targets"]:
        _require(isinstance(target, Mapping), "competition_live_targets_invalid")
        persona = str(target.get("persona") or "")
        task_id = _positive_int(target.get("generation_task_id"))
        _require(task_id is not None, "competition_live_targets_invalid")
        outcome: Mapping[str, Any] | None = None
        try:
            outcome = _execute_live_persona(
                db,
                settings=settings,
                session_id=normalized_session_id,
                persona=persona,
                task_id=task_id,
                remaining_budget_cny_micros=(
                    COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS
                    - ledger._actual_cost_cny_micros
                ),
            )
            ledger.record(outcome)
        except CompetitionDemoBlocked as exc:
            _commit_existing_safe_failure(db)
            raise _competition_live_failure(
                db,
                session_id=normalized_session_id,
                ledger=ledger,
                reason=str(exc),
                task_id=task_id,
                outcome=outcome,
            ) from exc
        except Exception as exc:  # noqa: BLE001 - do not leak Provider details
            _commit_existing_safe_failure(db)
            raise _competition_live_failure(
                db,
                session_id=normalized_session_id,
                ledger=ledger,
                reason="competition_live_execution_failed",
                task_id=task_id,
                outcome=outcome,
            ) from exc

    result = ledger.seal()
    result["session_id"] = normalized_session_id
    if evidence_directory is not None:
        result["evidence"] = _export_safe_competition_evidence(
            result,
            directory=evidence_directory,
        )
    return result


def _execute_live_persona(
    db: Session,
    *,
    settings: Any,
    session_id: str,
    persona: str,
    task_id: int,
    remaining_budget_cny_micros: int,
) -> dict[str, Any]:
    """Claim, execute once, record fixture feedback and derive a safe receipt."""

    _require(persona in REQUIRED_PERSONAS, "competition_live_persona_order_invalid")
    _require(remaining_budget_cny_micros > 0, "competition_live_budget_exceeded")
    from app.models.generation import GenerationTask
    from app.services.competition_demo_feedback_service import (
        record_competition_synthetic_fixture_feedback,
    )
    from app.services.competition_multi_agent_executor import (
        CompetitionProviderCostGuard,
        load_competition_multi_agent_evidence,
        run_competition_generation_task,
    )
    from app.services.generation_runtime import claim_generation_task

    lease_seconds = _positive_setting(
        settings,
        "generation_worker_lease_seconds",
        60,
    )
    heartbeat_seconds = _positive_setting(
        settings,
        "generation_worker_heartbeat_seconds",
        15,
    )
    _require(
        heartbeat_seconds < lease_seconds,
        "competition_live_heartbeat_interval_invalid",
    )
    guard = claim_generation_task(
        db,
        task_id=task_id,
        worker_owner=f"competition-local:{session_id}:{persona}",
        lease_seconds=lease_seconds,
        max_recoveries=_nonnegative_setting(
            settings,
            "generation_worker_max_recoveries",
            0,
        ),
    )
    _require(guard is not None, "competition_live_task_claim_unavailable")
    cost_guard = CompetitionProviderCostGuard.from_settings(
        settings,
        max_cost_cny_micros=remaining_budget_cny_micros,
    )
    with _competition_live_lease_heartbeat(
        db,
        guard=guard,
        lease_seconds=lease_seconds,
        heartbeat_seconds=heartbeat_seconds,
    ):
        with _competition_live_cost_guard(cost_guard):
            run_competition_generation_task(
                db,
                task_id=task_id,
                runtime_guard=guard,
                max_cost_cny_micros=remaining_budget_cny_micros,
            )
            cost_receipt = cost_guard.require_sealed_receipt()
    db.commit()
    task = db.get(GenerationTask, task_id)
    _require(
        task is not None
        and task.status == "completed"
        and _positive_int(task.result_course_id) is not None,
        "competition_live_generation_not_completed",
    )
    feedback = record_competition_synthetic_fixture_feedback(
        db,
        generation_task_id=task_id,
    )
    db.commit()
    evidence = load_competition_multi_agent_evidence(db, task_id=task_id)
    return _derive_live_persona_outcome(
        db,
        task=task,
        persona=persona,
        multi_agent_evidence=evidence,
        feedback=feedback,
        settings=settings,
        cost_receipt=cost_receipt,
    )


@dataclass(slots=True)
class _CompetitionLeaseHeartbeatHandle:
    thread: Thread


@contextmanager
def _competition_live_lease_heartbeat(
    db: Session,
    *,
    guard: Any,
    lease_seconds: int,
    heartbeat_seconds: float,
):
    """Renew one claimed competition task without sharing its runner Session."""

    _require(
        0 < heartbeat_seconds < lease_seconds,
        "competition_live_heartbeat_interval_invalid",
    )
    from app.services import generation_runtime

    stop = Event()
    failures: list[Exception] = []
    bind = db.get_bind()
    heartbeat_bind = getattr(bind, "engine", bind)

    def heartbeat_loop() -> None:
        while not stop.wait(heartbeat_seconds):
            try:
                with Session(heartbeat_bind, future=True) as heartbeat_db:
                    generation_runtime.heartbeat_generation_task(
                        heartbeat_db,
                        guard=guard,
                        lease_seconds=lease_seconds,
                    )
            except generation_runtime.GenerationRuntimeError:
                # The final guarded transaction makes the task terminal before
                # the synchronous executor returns.  Its last overlapping
                # heartbeat is therefore expected to observe a closed lease.
                # The caller still verifies the terminal task immediately.
                stop.set()
                return
            except Exception as exc:  # noqa: BLE001 - surfaced fail-closed below
                failures.append(exc)
                stop.set()
                return

    thread = Thread(
        target=heartbeat_loop,
        name=f"competition-live-heartbeat-{guard.task_id}",
        daemon=True,
    )
    handle = _CompetitionLeaseHeartbeatHandle(thread=thread)
    body_failed = False
    thread.start()
    try:
        yield handle
    except BaseException:
        body_failed = True
        raise
    finally:
        stop.set()
        thread.join(timeout=max(1.0, min(float(lease_seconds), 5.0)))
        if thread.is_alive() and not body_failed:
            raise CompetitionDemoBlocked("competition_live_heartbeat_stop_failed")
    if failures:
        raise CompetitionDemoBlocked("competition_live_heartbeat_failed") from failures[0]


@contextmanager
def _competition_live_cost_guard(cost_guard: Any):
    """Install a temporary, process-local pre-dispatch guard for live agents.

    The competition launcher runs a single local worker and this context is
    active only around one server-owned task.  It patches the four agent
    modules that bind ``llm_service.chat`` at construction time, while the
    multi-agent adapter consumes the same guard directly.  No prompt, response
    or secret is retained by the guard.
    """

    from app.agents import (
        assessment_agent,
        course_content_agent,
        course_planning_agent,
        profile_diagnosis_agent,
        quality_audit_agent,
    )
    from app.services.competition_multi_agent_executor import (
        activate_competition_provider_cost_guard,
        get_active_competition_provider_cost_guard,
        reset_competition_provider_cost_guard,
    )
    from app.services.llm_service import get_last_llm_trace

    modules = (
        assessment_agent,
        course_content_agent,
        course_planning_agent,
        profile_diagnosis_agent,
        quality_audit_agent,
    )
    originals: list[tuple[Any, Any]] = []
    token = activate_competition_provider_cost_guard(cost_guard)
    try:
        for module in modules:
            original_chat = module.chat
            originals.append((module, original_chat))

            async def guarded_chat(
                *args: Any,
                _original_chat: Any = original_chat,
                **kwargs: Any,
            ) -> Any:
                messages = kwargs.get("messages")
                if messages is None and args:
                    messages = args[0]
                max_tokens = kwargs.get("max_tokens", 1024)
                active_guard = get_active_competition_provider_cost_guard()
                if active_guard is None:
                    return await _original_chat(*args, **kwargs)
                reservation = active_guard.reserve_provider_call(
                    messages=messages,
                    max_output_tokens=max_tokens,
                )
                try:
                    response = await _original_chat(*args, **kwargs)
                except BaseException:
                    # A Provider can have accepted a request even when no
                    # usable receipt returns.  Preserve the reservation and
                    # terminate instead of freeing money speculatively.
                    active_guard.mark_provider_call_unsettled(reservation)
                    raise
                active_guard.settle_provider_call(
                    reservation,
                    usage=get_last_llm_trace(),
                )
                return response

            module.chat = guarded_chat
        yield
    finally:
        for module, original_chat in reversed(originals):
            module.chat = original_chat
        reset_competition_provider_cost_guard(token)


def _derive_live_persona_outcome(
    db: Session,
    *,
    task: Any,
    persona: str,
    multi_agent_evidence: Mapping[str, Any],
    feedback: Mapping[str, Any],
    settings: Any,
    cost_receipt: Mapping[str, Any],
) -> dict[str, Any]:
    """Project completed durable records into a ledger-safe outcome.

    There is deliberately no caller-supplied success tuple here.  The runner
    reads agent logs, the materializer receipt, multi-agent ledger and feedback
    projection after completion and rejects any mismatch.
    """

    from app.models.generation import AgentLog
    from app.models.multi_agent import MultiAgentTask
    from app.services.generation_source_service import (
        REQUIRED_LLM_STAGES,
        canonical_stage_code,
        generation_source_for_task,
    )

    source = generation_source_for_task(db, task, output_complete=True)
    task_repair_count = _nonnegative_int(task.model_repair_count)
    source_repair_count = _nonnegative_int(source.get("repair_count"))
    _require(
        source.get("content_source") == "real_llm"
        and source.get("execution_mode") == "live"
        and source.get("output_complete") is True
        and source.get("fallback_used") is False
        and source.get("seed_involved") is False
        and source.get("synthetic_trace") is False
        and _nonnegative_int(source.get("retry_count")) == 0
        and task_repair_count is not None
        and task_repair_count <= COMPETITION_DEMO_MODEL_REPAIR_LIMIT
        and source_repair_count == task_repair_count,
        "competition_live_real_llm_required",
    )
    source_breakdown = source.get("source_breakdown")
    _require(isinstance(source_breakdown, Mapping), "competition_live_real_llm_required")
    for stage_code in REQUIRED_LLM_STAGES:
        receipt = source_breakdown.get(stage_code)
        _require(
            isinstance(receipt, Mapping)
            and receipt.get("source") == "llm"
            and receipt.get("execution_mode") == "live"
            and bool(receipt.get("provider"))
            and bool(receipt.get("model"))
            and _positive_int(receipt.get("final_attempt_count")) is not None
            and _nonnegative_int(receipt.get("retry_count")) == 0
            and _bounded_competition_repair_count(receipt.get("repair_count"))
            and receipt.get("fallback_used") is False
            and receipt.get("output_complete") is True
            and receipt.get("synthetic_trace") is False,
            "competition_live_real_llm_required",
        )

    logs = list(
        db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task.id)
            .order_by(AgentLog.id)
        )
    )
    main_usage = _collect_main_generation_usage(
        logs,
        required_stages=set(REQUIRED_LLM_STAGES) - {"decision"},
        canonical_stage_code=canonical_stage_code,
    )
    materialization = _materialization_receipt(logs)
    competition_evidence_coverage = _competition_evidence_coverage_summary(
        materialization.get("competition_evidence_coverage")
    )
    canonical_evidence = materialization.get("canonical_evidence")
    _require(
        isinstance(canonical_evidence, list) and bool(canonical_evidence),
        "competition_live_canonical_citation_required",
    )
    canonical_chunk_ids: list[str] = []
    for item in canonical_evidence:
        _require(isinstance(item, Mapping), "competition_live_canonical_citation_required")
        chunk_id = str(item.get("chunk_id") or "").strip()
        _require(bool(chunk_id), "competition_live_canonical_citation_required")
        canonical_chunk_ids.append(chunk_id)
    _require(
        len(set(canonical_chunk_ids)) == len(canonical_chunk_ids),
        "competition_live_canonical_citation_required",
    )

    multi_task_id = _positive_int(multi_agent_evidence.get("multi_agent_task_id"))
    multi_task = db.get(MultiAgentTask, multi_task_id) if multi_task_id is not None else None
    _require(
        multi_task is not None
        and multi_task.generation_task_id == task.id
        and multi_task.data_scope == "demo"
        and multi_task.execution_mode == "real_provider"
        and multi_task.provider_role == "generation",
        "competition_live_multi_agent_required",
    )
    provider_cost = multi_agent_evidence.get("provider_cost")
    _require(isinstance(provider_cost, Mapping), "competition_live_cost_receipt_required")
    pricing_version = str(
        getattr(settings, "competition_demo_pricing_version", "") or ""
    ).strip()
    _require(
        provider_cost.get("pricing_version") == pricing_version,
        "competition_live_pricing_receipt_invalid",
    )
    multi_agent_counts = _multi_agent_protocol_counts(multi_agent_evidence)
    multi_dispatches = multi_agent_counts[2] if multi_agent_counts is not None else None
    multi_cost = _nonnegative_int(provider_cost.get("actual_cost_cny_micros"))
    _require(
        multi_agent_counts is not None and multi_cost is not None,
        "competition_live_multi_agent_required",
    )
    _assert_usage_total(
        provider_cost,
        input_rate=_positive_setting(
            settings,
            "competition_demo_input_cny_micros_per_million_tokens",
            0,
        ),
        output_rate=_positive_setting(
            settings,
            "competition_demo_output_cny_micros_per_million_tokens",
            0,
        ),
    )
    input_rate = _positive_setting(
        settings,
        "competition_demo_input_cny_micros_per_million_tokens",
        0,
    )
    output_rate = _positive_setting(
        settings,
        "competition_demo_output_cny_micros_per_million_tokens",
        0,
    )
    physical_dispatches = main_usage["physical_dispatches"] + multi_dispatches
    _require(
        _positive_int(task.provider_request_count) == physical_dispatches,
        "competition_live_dispatch_receipt_invalid",
    )
    _require(
        physical_dispatches <= COMPETITION_DEMO_PER_PERSONA_DISPATCH_LIMIT,
        "competition_live_task_dispatch_limit_exceeded",
    )
    guarded_dispatches = _nonnegative_int(cost_receipt.get("physical_dispatches"))
    guarded_input_tokens = _nonnegative_int(cost_receipt.get("input_tokens"))
    guarded_output_tokens = _nonnegative_int(cost_receipt.get("output_tokens"))
    guarded_actual_cost = _nonnegative_int(
        cost_receipt.get("actual_cost_cny_micros")
    )
    _require(
        cost_receipt.get("cost_status") == "observed"
        and _nonnegative_int(cost_receipt.get("unsettled_dispatches")) == 0
        and guarded_dispatches == physical_dispatches
        and guarded_input_tokens
        == main_usage["input_tokens"] + _nonnegative_int(provider_cost.get("input_tokens"))
        and guarded_output_tokens
        == main_usage["output_tokens"] + _nonnegative_int(provider_cost.get("output_tokens"))
        and guarded_actual_cost
        == _cost_micros(
            input_tokens=guarded_input_tokens or 0,
            output_tokens=guarded_output_tokens or 0,
            input_rate=input_rate,
            output_rate=output_rate,
        ),
        "competition_live_pricing_receipt_invalid",
    )
    resource_ids = materialization.get("resource_ids")
    _require(isinstance(resource_ids, Mapping), "competition_live_four_resources_required")
    resources = {
        "lecture": {"ids": list(resource_ids.get("slide_ids") or [])},
        "practice": {"ids": list(resource_ids.get("practice_guide_ids") or [])},
        "assessment": {"ids": list(resource_ids.get("test_item_ids") or [])},
        "learning_path": {"id": resource_ids.get("learning_path_id")},
    }
    _require(
        all(resources[key]["ids"] for key in ("lecture", "practice", "assessment"))
        and _positive_int(resources["learning_path"]["id"]) is not None,
        "competition_live_four_resources_required",
    )
    safe_multi = {
        "state": multi_agent_evidence.get("state"),
        "accepted": multi_agent_evidence.get("accepted") is True,
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "physical_dispatches": multi_dispatches,
        "logical_actions": multi_agent_counts[0],
        "repair_dispatches": multi_agent_counts[1],
        "trace_sha256": multi_agent_evidence.get("trace_sha256"),
        "evidence_sha256": multi_agent_evidence.get("evidence_sha256"),
    }
    return {
        "persona": persona,
        "task_id": int(task.id),
        "course_id": int(task.result_course_id),
        "content_source": "real_llm",
        "execution_mode": "live",
        "fallback_used": False,
        "physical_dispatches": physical_dispatches,
        "actual_cost_cny_micros": guarded_actual_cost,
        "canonical_chunk_ids": canonical_chunk_ids,
        "competition_evidence_coverage": competition_evidence_coverage,
        "multi_agent": safe_multi,
        "resources": resources,
        "feedback": dict(feedback),
    }


def _collect_main_generation_usage(
    logs: list[Any],
    *,
    required_stages: set[str],
    canonical_stage_code: Any,
) -> dict[str, int]:
    covered: set[str] = set()
    input_tokens = 0
    output_tokens = 0
    dispatches = 0
    for log in logs:
        output = getattr(log, "output_data", None)
        meta = output.get("_agent_meta") if isinstance(output, Mapping) else None
        stage = canonical_stage_code(getattr(log, "agent_key", ""))
        if stage not in required_stages:
            continue
        _require(isinstance(meta, Mapping), "competition_live_usage_receipt_invalid")
        traces = meta.get("formal_usage_traces")
        _require(
            isinstance(traces, list) and bool(traces),
            "competition_live_usage_receipt_invalid",
        )
        covered.add(stage)
        for trace in traces:
            _require(isinstance(trace, Mapping), "competition_live_usage_receipt_invalid")
            attempted = _positive_int(trace.get("attempt_count"))
            input_value = _nonnegative_int(trace.get("input_tokens"))
            output_value = _nonnegative_int(trace.get("output_tokens"))
            total_value = _nonnegative_int(trace.get("total_tokens"))
            _require(
                attempted == 1
                and trace.get("usage_complete") is True
                and input_value is not None
                and output_value is not None
                and total_value == input_value + output_value,
                "competition_live_usage_receipt_invalid",
            )
            input_tokens += input_value
            output_tokens += output_value
            dispatches += attempted
    _require(covered == required_stages and dispatches > 0, "competition_live_usage_receipt_invalid")
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "physical_dispatches": dispatches,
    }


def _materialization_receipt(logs: list[Any]) -> Mapping[str, Any]:
    for log in logs:
        if getattr(log, "agent_key", "") != "course_generation":
            continue
        output = getattr(log, "output_data", None)
        materialization = (
            output.get("competition_materialization")
            if isinstance(output, Mapping)
            else None
        )
        if isinstance(materialization, Mapping):
            _require(
                materialization.get("data_scope") == "demo"
                and materialization.get("formal_gate") == "NOT_VERIFIED",
                "competition_live_materialization_receipt_invalid",
            )
            return materialization
    raise CompetitionDemoBlocked("competition_live_materialization_receipt_invalid")


def _competition_evidence_coverage_summary(value: Any) -> dict[str, Any]:
    """Validate a body-free planning/evidence receipt and project safe counts.

    The materializer has already resolved each selected identity against the
    current canonical authority.  The runner independently checks that every
    planned chapter tag is represented by one to three verified identities
    before allowing a persona to enter the session ledger.
    """

    reason = "competition_live_planning_evidence_coverage_required"
    receipt = value if isinstance(value, Mapping) else {}
    _require(
        receipt.get("contract_version")
        == "competition.planning-evidence-cover.v1"
        and receipt.get("status") == "covered"
        and receipt.get("missing_tags") == [],
        reason,
    )
    raw_bindings = receipt.get("chapter_bindings")
    _require(isinstance(raw_bindings, list) and bool(raw_bindings), reason)

    normalized_bindings: list[dict[str, Any]] = []
    chapter_ids: set[str] = set()
    required_tag_count = 0
    selected_ref_count = 0
    for raw_binding in raw_bindings:
        _require(isinstance(raw_binding, Mapping), reason)
        chapter_id = str(raw_binding.get("chapter_id") or "").strip()
        required_tags = _coverage_tag_sequence(raw_binding.get("required_tags"))
        covered_tags = _coverage_tag_sequence(raw_binding.get("covered_tags"))
        _require(
            bool(chapter_id)
            and chapter_id not in chapter_ids
            and required_tags is not None
            and covered_tags is not None
            and set(required_tags) == set(covered_tags)
            and raw_binding.get("missing_tags") == [],
            reason,
        )
        chapter_ids.add(chapter_id)
        raw_refs = raw_binding.get("selected_refs")
        _require(
            isinstance(raw_refs, list) and 1 <= len(raw_refs) <= 3,
            reason,
        )
        normalized_refs: list[dict[str, Any]] = []
        seen_ref_identities: set[tuple[str, str, str]] = set()
        supported_tag_union: set[str] = set()
        for raw_ref in raw_refs:
            _require(isinstance(raw_ref, Mapping), reason)
            chunk_id = str(raw_ref.get("chunk_id") or "").strip()
            chunk_version = _sha256(raw_ref.get("chunk_version"))
            content_sha256 = _sha256(raw_ref.get("content_sha256"))
            supported_tags = _coverage_tag_sequence(
                raw_ref.get("supported_tags")
            )
            identity = (chunk_id, chunk_version or "", content_sha256 or "")
            _require(
                chunk_id.startswith("knowledge://")
                and chunk_version is not None
                and content_sha256 is not None
                and identity not in seen_ref_identities
                and supported_tags is not None
                and set(supported_tags).issubset(set(required_tags)),
                reason,
            )
            seen_ref_identities.add(identity)
            supported_tag_union.update(supported_tags)
            normalized_refs.append(
                {
                    "chunk_id": chunk_id,
                    "chunk_version": chunk_version,
                    "content_sha256": content_sha256,
                    "supported_tags": list(supported_tags),
                }
            )
        _require(supported_tag_union == set(required_tags), reason)
        normalized_bindings.append(
            {
                "chapter_id": chapter_id,
                "required_tags": list(required_tags),
                "covered_tags": list(covered_tags),
                "missing_tags": [],
                "selected_refs": normalized_refs,
            }
        )
        required_tag_count += len(required_tags)
        selected_ref_count += len(normalized_refs)

    normalized_receipt = {
        "contract_version": "competition.planning-evidence-cover.v1",
        "status": "covered",
        "missing_tags": [],
        "chapter_bindings": normalized_bindings,
    }
    provided_receipt_sha256 = receipt.get("receipt_sha256")
    if provided_receipt_sha256 is not None:
        from app.services.canonical_hash_service import canonical_sha256

        normalized_provided_sha256 = _sha256(provided_receipt_sha256)
        unsigned_receipt = dict(receipt)
        unsigned_receipt.pop("receipt_sha256", None)
        _require(
            normalized_provided_sha256 is not None
            and normalized_provided_sha256
            == canonical_sha256(unsigned_receipt),
            reason,
        )
        receipt_sha256 = normalized_provided_sha256
    else:
        receipt_sha256 = hashlib.sha256(
            json.dumps(
                normalized_receipt,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
    return {
        "contract_version": "competition.planning-evidence-cover.v1",
        "status": "covered",
        "chapter_count": len(normalized_bindings),
        "required_tag_count": required_tag_count,
        "selected_ref_count": selected_ref_count,
        "receipt_sha256": receipt_sha256,
    }


def _coverage_tag_sequence(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not value:
        return None
    normalized = tuple(str(item).strip() for item in value)
    if any(not item for item in normalized) or len(set(normalized)) != len(normalized):
        return None
    return normalized


def _validate_competition_evidence_coverage_summary(value: Any) -> None:
    reason = "competition_live_planning_evidence_coverage_required"
    summary = value if isinstance(value, Mapping) else {}
    chapter_count = _positive_int(summary.get("chapter_count"))
    required_tag_count = _positive_int(summary.get("required_tag_count"))
    selected_ref_count = _positive_int(summary.get("selected_ref_count"))
    _require(
        summary.get("contract_version")
        == "competition.planning-evidence-cover.v1"
        and summary.get("status") == "covered"
        and chapter_count is not None
        and required_tag_count is not None
        and required_tag_count >= chapter_count
        and selected_ref_count is not None
        and chapter_count <= selected_ref_count <= chapter_count * 3
        and _sha256(summary.get("receipt_sha256")) is not None,
        reason,
    )


def _assert_usage_total(
    receipt: Mapping[str, Any],
    *,
    input_rate: int,
    output_rate: int,
) -> None:
    input_tokens = _nonnegative_int(receipt.get("input_tokens"))
    output_tokens = _nonnegative_int(receipt.get("output_tokens"))
    actual_cost = _nonnegative_int(receipt.get("actual_cost_cny_micros"))
    _require(
        input_tokens is not None
        and output_tokens is not None
        and actual_cost is not None
        and actual_cost
        == _cost_micros(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            input_rate=input_rate,
            output_rate=output_rate,
        ),
        "competition_live_pricing_receipt_invalid",
    )


def _cost_micros(
    *,
    input_tokens: int,
    output_tokens: int,
    input_rate: int,
    output_rate: int,
) -> int:
    _require(input_tokens >= 0 and output_tokens >= 0, "competition_live_cost_receipt_required")
    _require(input_rate > 0 and output_rate > 0, "competition_live_pricing_required")
    return (
        (input_tokens * input_rate + 999_999) // 1_000_000
        + (output_tokens * output_rate + 999_999) // 1_000_000
    )


def _assert_session_unconsumed(db: Session, *, session_id: str) -> None:
    from app.models.generation import GenerationTask

    # JSON filtering has inconsistent semantics across SQLite/PostgreSQL; this
    # narrow local fixture scan is portable and treats malformed markers as
    # consumed rather than allowing a collision to be retried under the same ID.
    for task in db.scalars(select(GenerationTask)):
        options = task.generation_options
        marker = options.get("_competition_demo") if isinstance(options, Mapping) else None
        if isinstance(marker, Mapping) and str(marker.get("session_id") or "").strip().lower() == session_id:
            raise CompetitionDemoBlocked("competition_live_session_already_consumed")


def _normalized_session_id(value: str) -> str:
    normalized = str(value or "").strip().lower()
    _require(
        bool(_COMPETITION_SESSION_ID_PATTERN.fullmatch(normalized)),
        "competition_session_id_invalid",
    )
    return normalized


def _competition_persona_run_slug(value: Any) -> str:
    """Map one exact canonical persona to a filesystem-safe run suffix."""

    canonical = value if isinstance(value, str) else ""
    _require(
        canonical in REQUIRED_PERSONAS
        and bool(re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", canonical)),
        "competition_live_evidence_invalid",
    )
    slug = canonical.replace("_", "-")
    _require(
        bool(_COMPETITION_PERSONA_RUN_SLUG_PATTERN.fullmatch(slug))
        and slug.replace("-", "_") == canonical,
        "competition_live_evidence_invalid",
    )
    return slug


def _positive_setting(settings: Any, field: str, default: int) -> int:
    value = _int_value(settings, field)
    return value if value > 0 else int(default)


def _nonnegative_setting(settings: Any, field: str, default: int) -> int:
    value = _int_value(settings, field)
    return value if value >= 0 else int(default)


def _commit_existing_safe_failure(db: Session) -> None:
    """Keep any executor-written safe trace without leaking exception details."""

    try:
        db.commit()
    except Exception:  # noqa: BLE001 - a failed transaction has no safe receipt
        db.rollback()


def _competition_live_failure(
    db: Session,
    *,
    session_id: str,
    ledger: CompetitionDemoLedger,
    reason: str,
    task_id: int,
    outcome: Mapping[str, Any] | None,
) -> CompetitionDemoBlocked:
    """Persist an append-only safe failure ledger after any live attempt.

    A session that has already reached a Provider must never be rendered as a
    zero-dispatch configuration block.  This keeps the durable task records
    intact, appends a redacted event, and attaches the same safe ledger to the
    CLI exception without including prompts, responses, URLs or secrets.
    """

    from app.models.generation import GenerationTask, GenerationTaskEvent

    normalized_reason = _safe_failure_reason(reason)
    task_summaries: list[dict[str, Any]] = []
    observed_dispatches = 0
    for task in db.scalars(select(GenerationTask).order_by(GenerationTask.id)):
        options = task.generation_options
        marker = options.get("_competition_demo") if isinstance(options, Mapping) else None
        if not isinstance(marker, Mapping):
            continue
        if str(marker.get("session_id") or "").strip().lower() != session_id:
            continue
        count = _nonnegative_int(task.provider_request_count) or 0
        observed_dispatches += count
        task_summaries.append(
            {
                "task_id": int(task.id),
                "persona": str(marker.get("persona") or ""),
                "status": str(task.status or ""),
                "physical_dispatches": count,
            }
        )

    failed_outcome_dispatches = (
        _positive_int(outcome.get("physical_dispatches"))
        if isinstance(outcome, Mapping)
        else None
    )
    failed_outcome_cost = (
        _nonnegative_int(outcome.get("actual_cost_cny_micros"))
        if isinstance(outcome, Mapping)
        else None
    )
    known_dispatches = ledger._physical_dispatches + (failed_outcome_dispatches or 0)
    physical_dispatches = max(observed_dispatches, known_dispatches)
    known_cost = ledger._actual_cost_cny_micros
    cost_complete = physical_dispatches == known_dispatches
    if failed_outcome_dispatches is not None and failed_outcome_cost is not None:
        known_cost += failed_outcome_cost
    elif physical_dispatches > ledger._physical_dispatches:
        cost_complete = False
    if physical_dispatches == 0:
        cost_status = "not_dispatched"
        actual_cost: int | None = 0
    elif cost_complete:
        cost_status = "observed"
        actual_cost = known_cost
    else:
        cost_status = "usage_incomplete"
        actual_cost = None
    failure_ledger = {
        "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
        "status": "failed",
        "reason": normalized_reason,
        "data_scope": "demo",
        "formal_gate": "NOT_VERIFIED",
        "session_id": session_id,
        "physical_dispatches": physical_dispatches,
        "actual_cost_cny_micros": actual_cost,
        "cost_status": cost_status,
        "budget_limit_cny_micros": COMPETITION_DEMO_BUDGET_LIMIT_CNY_MICROS,
        "physical_dispatch_limit": COMPETITION_DEMO_PHYSICAL_DISPATCH_LIMIT,
        "tasks": task_summaries,
    }
    failed_task = db.get(GenerationTask, task_id)
    if failed_task is not None:
        db.add(
            GenerationTaskEvent(
                task_id=int(failed_task.id),
                event_type="competition_live_failed",
                stage_code=str(failed_task.current_stage or "")[:64] or None,
                reason_code=normalized_reason,
                lease_epoch=_nonnegative_int(failed_task.lease_epoch),
                public_metadata={
                    "contract_version": COMPETITION_DEMO_CONTRACT_VERSION,
                    "session_id": session_id,
                    "physical_dispatches": physical_dispatches,
                    "actual_cost_cny_micros": actual_cost,
                    "cost_status": cost_status,
                },
            )
        )
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - evidence must never mask failure
            db.rollback()
    return CompetitionDemoBlocked(
        normalized_reason,
        failure_ledger=failure_ledger,
    )


def _safe_failure_reason(value: str) -> str:
    normalized = str(value or "").strip()
    if re.fullmatch(r"[a-z0-9_]{3,64}", normalized):
        return normalized
    return "competition_live_execution_failed"


def _export_safe_competition_evidence(
    result: Mapping[str, Any],
    *,
    directory: str | Path,
) -> dict[str, Any]:
    """Write three redacted examples under an explicitly local output path."""

    output_directory = Path(directory).resolve()
    _require(
        ".competition-runtime" in {part.lower() for part in output_directory.parts},
        "competition_live_evidence_directory_invalid",
    )
    session_id = str(result.get("session_id") or "")
    _require(
        bool(_COMPETITION_SESSION_ID_PATTERN.fullmatch(session_id)),
        "competition_live_evidence_invalid",
    )
    raw_persona_results = result.get("personas")
    _require(
        isinstance(raw_persona_results, list)
        and len(raw_persona_results) == len(REQUIRED_PERSONAS),
        "competition_live_evidence_invalid",
    )
    validated_personas: list[tuple[Mapping[str, Any], str, str]] = []
    for expected_persona, persona_result in zip(
        REQUIRED_PERSONAS,
        raw_persona_results,
        strict=True,
    ):
        _require(isinstance(persona_result, Mapping), "competition_live_evidence_invalid")
        persona = persona_result.get("persona")
        _require(persona == expected_persona, "competition_live_evidence_invalid")
        persona_slug = _competition_persona_run_slug(persona)
        validated_personas.append((persona_result, expected_persona, persona_slug))

    # Import and writes happen only after the complete server-owned persona set
    # has passed exact validation, so a forged later item cannot leave a
    # partial evidence directory behind.
    from scripts.export_competition_examples import export_competition_example

    written: list[dict[str, str]] = []
    for persona_result, persona, persona_slug in validated_personas:
        example = {
            "run": {
                "session_id": f"{session_id}-{persona_slug}",
                "content_source": "real_llm",
                "execution_mode": "live",
                "data_scope": "demo",
                "formal_gate": "NOT_VERIFIED",
                "provider_dispatches": persona_result.get("physical_dispatches"),
                "actual_cost_cny_micros": persona_result.get("actual_cost_cny_micros"),
            },
            "profile": {
                "persona": persona,
                "synthetic_fixture": True,
            },
            "knowledge": {
                "knowledge_base_id": COMPETITION_KNOWLEDGE_BASE_ID,
                "canonical_chunk_ids": persona_result.get("canonical_chunk_ids"),
            },
            "multi_agent": dict(persona_result.get("multi_agent") or {}),
            "resources": dict(persona_result.get("resources") or {}),
            "feedback": dict(persona_result.get("feedback") or {}),
            "metrics": dict(result.get("metrics") or {}),
        }
        raw_receipt = export_competition_example(
            output_dir=output_directory,
            example=example,
        )
        _require(
            isinstance(raw_receipt, Mapping),
            "competition_live_evidence_invalid",
        )
        raw_path = raw_receipt.get("path")
        receipt_sha256 = _sha256(raw_receipt.get("sha256"))
        _require(
            isinstance(raw_path, str) and bool(raw_path.strip())
            and receipt_sha256 is not None,
            "competition_live_evidence_invalid",
        )
        reported_path = Path(raw_path)
        try:
            resolved_path = (
                reported_path
                if reported_path.is_absolute()
                else output_directory / reported_path
            ).resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise CompetitionDemoBlocked(
                "competition_live_evidence_invalid"
            ) from exc
        expected_filename = f"{session_id}-{persona_slug}.json"
        _require(
            resolved_path.parent == output_directory
            and resolved_path.name == expected_filename
            and resolved_path.name.isascii()
            and resolved_path.is_file(),
            "competition_live_evidence_invalid",
        )
        written.append(
            {
                "path": expected_filename,
                "sha256": receipt_sha256,
            }
        )
    _require(len(written) == len(REQUIRED_PERSONAS), "competition_live_evidence_invalid")
    _require(
        (output_directory / "manifest.json").is_file(),
        "competition_live_evidence_invalid",
    )
    return {"status": "written", "examples": written}


def run_competition_demo_database_preflight(
    db: Session,
    *,
    settings: Any,
) -> dict[str, Any]:
    """Return the database portion of a zero-dispatch local readiness check."""

    receipt = inspect_competition_demo_database(db, settings=settings)
    return {
        "status": "ready",
        "data_scope": "demo",
        "formal_gate": "NOT_VERIFIED",
        "knowledge_base_id": receipt["knowledge_base_id"],
        "index_version_id": receipt["index_version_id"],
        "release_id": receipt["release_id"],
        "document_count": receipt["document_count"],
        "canonical_chunk_count": len(receipt["canonical_chunk_ids"]),
        "target_personas": [item["persona"] for item in receipt["targets"]],
        "provider_dispatches": 0,
    }


def _open_local_sqlite_session(database_url: str) -> tuple[Any, Session]:
    """Open only the explicit competition-local SQLite database."""

    normalized_url = str(database_url or "").strip()
    try:
        url = make_url(normalized_url)
    except Exception as exc:  # noqa: BLE001 - no URL details in public result
        raise CompetitionDemoBlocked("competition_local_database_url_invalid") from exc
    _require(url.drivername.startswith("sqlite"), "competition_local_sqlite_required")
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    return engine, Session(engine, future=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "EduAGent competition-local runner. It never creates a formal "
            "gate or updates docs/reports/STATUS.json."
        )
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--preflight",
        action="store_true",
        help="Validate a provisioned local SQLite fixture with zero Provider dispatches.",
    )
    action.add_argument(
        "--live",
        action="store_true",
        help="Run exactly three serial competition-local real-Provider personas.",
    )
    parser.add_argument(
        "--session-id",
        required=True,
        help="New local session ID, e.g. competition-local-20260809-001.",
    )
    parser.add_argument(
        "--provider-key-file",
        help="Ignored local key file; required only by --live and never printed.",
    )
    parser.add_argument(
        "--evidence-directory",
        help="Ignored directory below .competition-runtime for redacted live evidence.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI wrapper with sanitized error output and no implicit live action."""

    args = build_parser().parse_args(argv)
    from app.core.config import get_settings
    from scripts.provision_competition_rag_demo import verify_competition_runtime_bundle

    engine = None
    db = None
    try:
        settings = get_settings()
        engine, db = _open_local_sqlite_session(str(settings.database_url))
        if args.preflight:
            config = validate_competition_demo_settings(settings, live=False)
            if _value(settings, "llm_provider") in {
                "openai_compatible",
                "openai-compatible",
            }:
                # The Windows Start path already configures pricing before this
                # zero-dispatch database preflight.  Validate its fixed 72-call
                # reservation here without reading the key file or opening a
                # Provider transport.
                config["live_budget_envelope"] = (
                    validate_competition_live_budget_configuration(settings)
                )
            bundle = verify_competition_runtime_bundle()
            database = run_competition_demo_database_preflight(db, settings=settings)
            result = {
                **config,
                "status": "ready",
                "runtime_bundle": bundle,
                "database": database,
                "provider_dispatches": 0,
            }
        else:
            _require(args.provider_key_file is not None, "competition_live_provider_key_file_required")
            result = execute_competition_demo_live(
                db,
                settings=settings,
                session_id=args.session_id,
                provider_key_file=args.provider_key_file,
                evidence_directory=args.evidence_directory,
            )
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except CompetitionDemoBlocked as exc:
        failure_ledger = getattr(exc, "failure_ledger", None)
        provider_dispatches = (
            failure_ledger.get("physical_dispatches")
            if isinstance(failure_ledger, Mapping)
            else 0
        )
        result: dict[str, Any] = {
            "status": (
                failure_ledger.get("status")
                if isinstance(failure_ledger, Mapping)
                else "blocked"
            ),
            "reason": str(exc),
            "formal_gate": "NOT_VERIFIED",
            "provider_dispatches": provider_dispatches,
        }
        if isinstance(failure_ledger, Mapping):
            result["failure_ledger"] = dict(failure_ledger)
        print(
            json.dumps(result, ensure_ascii=False, sort_keys=True)
        )
        return 2
    except Exception:  # noqa: BLE001 - do not expose provider/database details
        print(
            json.dumps(
                {
                    "status": "failed",
                    "reason": "competition_local_runner_failed",
                    "formal_gate": "NOT_VERIFIED",
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 1
    finally:
        if db is not None:
            db.close()
        if engine is not None:
            engine.dispose()


def _validate_provider_key_file(value: str | Path | None) -> None:
    if value is None:
        raise CompetitionDemoBlocked("competition_live_provider_key_file_required")
    path = Path(value)
    try:
        # Deliberately discard the value.  It must never appear in the return
        # payload, exception message, evidence, or logs.
        configured = path.is_file() and bool(path.read_text(encoding="utf-8").strip())
    except OSError:
        configured = False
    _require(configured, "competition_live_provider_key_file_required")


def _value(settings: Any, field: str) -> str:
    return str(getattr(settings, field, "") or "").strip().lower()


def _int_value(settings: Any, field: str) -> int:
    value = getattr(settings, field, None)
    if isinstance(value, bool):
        return -1
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _bool_value(settings: Any, field: str) -> bool | None:
    value = getattr(settings, field, None)
    return value if isinstance(value, bool) else None


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _bounded_competition_repair_count(value: Any) -> bool:
    count = _nonnegative_int(value)
    return count is not None and count <= COMPETITION_DEMO_MODEL_REPAIR_LIMIT


def _multi_agent_protocol_counts(
    value: Any,
) -> tuple[int, int, int] | None:
    """Return logical, repair and physical counts for a sealed protocol trace.

    Ten legacy no-repair dispatches remain readable.  Any trace that declares
    the new counters must provide both and satisfy the exact physical identity;
    malformed or partially upgraded receipts fail closed.
    """

    if not isinstance(value, Mapping):
        return None
    physical_dispatches = _positive_int(value.get("physical_dispatches"))
    if (
        "logical_actions" not in value
        and "repair_dispatches" not in value
        and physical_dispatches == COMPETITION_DEMO_MULTI_AGENT_DISPATCHES_PER_PERSONA
    ):
        return (
            COMPETITION_DEMO_MULTI_AGENT_DISPATCHES_PER_PERSONA,
            0,
            physical_dispatches,
        )
    logical_actions = _positive_int(value.get("logical_actions"))
    repair_dispatches = _nonnegative_int(value.get("repair_dispatches"))
    if (
        logical_actions != COMPETITION_DEMO_MULTI_AGENT_DISPATCHES_PER_PERSONA
        or repair_dispatches is None
        or repair_dispatches > COMPETITION_DEMO_MODEL_REPAIR_LIMIT
        or physical_dispatches != logical_actions + repair_dispatches
    ):
        return None
    return logical_actions, repair_dispatches, physical_dispatches


def _sha256(value: Any) -> str | None:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        return None
    return normalized


def _safe_persona_outcome(value: Mapping[str, Any]) -> dict[str, Any]:
    """Project an outcome to IDs, hashes and counters suitable for evidence."""

    multi_agent = value.get("multi_agent")
    feedback = value.get("feedback")
    resources = value.get("resources")
    competition_evidence_coverage = value.get(
        "competition_evidence_coverage"
    )
    multi_agent_counts = _multi_agent_protocol_counts(multi_agent)
    return {
        "persona": str(value.get("persona") or ""),
        "task_id": _positive_int(value.get("task_id")),
        "course_id": _positive_int(value.get("course_id")),
        "content_source": "real_llm",
        "execution_mode": "live",
        "fallback_used": False,
        "physical_dispatches": _positive_int(value.get("physical_dispatches")),
        "actual_cost_cny_micros": _nonnegative_int(
            value.get("actual_cost_cny_micros")
        ),
        "canonical_chunk_ids": list(value.get("canonical_chunk_ids") or []),
        "competition_evidence_coverage": {
            "contract_version": competition_evidence_coverage.get(
                "contract_version"
            ),
            "status": competition_evidence_coverage.get("status"),
            "chapter_count": _positive_int(
                competition_evidence_coverage.get("chapter_count")
            ),
            "required_tag_count": _positive_int(
                competition_evidence_coverage.get("required_tag_count")
            ),
            "selected_ref_count": _positive_int(
                competition_evidence_coverage.get("selected_ref_count")
            ),
            "receipt_sha256": _sha256(
                competition_evidence_coverage.get("receipt_sha256")
            ),
        }
        if isinstance(competition_evidence_coverage, Mapping)
        else {},
        "multi_agent": {
            "state": multi_agent.get("state") if isinstance(multi_agent, Mapping) else None,
            "accepted": multi_agent.get("accepted") if isinstance(multi_agent, Mapping) else None,
            "execution_mode": (
                multi_agent.get("execution_mode") if isinstance(multi_agent, Mapping) else None
            ),
            "provider_role": (
                multi_agent.get("provider_role") if isinstance(multi_agent, Mapping) else None
            ),
            "physical_dispatches": (
                multi_agent_counts[2]
                if multi_agent_counts is not None
                else None
            ),
            "logical_actions": (
                multi_agent_counts[0]
                if multi_agent_counts is not None
                else None
            ),
            "repair_dispatches": (
                multi_agent_counts[1]
                if multi_agent_counts is not None
                else None
            ),
            "trace_sha256": (
                _sha256(multi_agent.get("trace_sha256"))
                if isinstance(multi_agent, Mapping)
                else None
            ),
            "evidence_sha256": (
                _sha256(multi_agent.get("evidence_sha256"))
                if isinstance(multi_agent, Mapping)
                else None
            ),
        },
        "resources": {
            key: dict(resources[key])
            for key in sorted(_REQUIRED_RESOURCE_TYPES)
            if isinstance(resources, Mapping) and isinstance(resources.get(key), Mapping)
        },
        "feedback": {
            "status": feedback.get("status") if isinstance(feedback, Mapping) else None,
            "feedback_kind": (
                feedback.get("feedback_kind") if isinstance(feedback, Mapping) else None
            ),
            "formal_gate": (
                feedback.get("formal_gate") if isinstance(feedback, Mapping) else None
            ),
            "recommendation_id": (
                _positive_int(feedback.get("recommendation_id"))
                if isinstance(feedback, Mapping)
                else None
            ),
        },
    }


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise CompetitionDemoBlocked(reason)


if __name__ == "__main__":
    raise SystemExit(main())
