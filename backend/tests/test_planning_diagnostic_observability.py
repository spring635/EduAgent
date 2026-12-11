import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.canonical_hash_service import canonical_sha256
from app.core.config import Settings
from app.services import llm_service, planning_diagnostic_observability
from app.services.llm_service import parse_and_validate_structured_output
from app.services.planning_diagnostic_observability import (
    PLANNING_DIAGNOSTIC_FIXTURE_MAX_BYTES,
    PlanningDiagnosticError,
    PlanningDiagnosticSession,
)


class _StrictPlanningProbe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    modules: list[dict[str, object]] = Field(min_length=4, max_length=4)
    learner_segment: str


class _DefaultedPlanningProbe(BaseModel):
    course_goal: str = "must-not-be-synthesized"


def _assert_no_private_markers(value: str, markers: tuple[str, ...]) -> None:
    if any(marker in value for marker in markers):
        pytest.fail("planning_diagnostic_privacy_scan_failed", pytrace=False)


def _session(
    tmp_path: Path,
    *,
    task_id: int = 17,
    planning_structure_only: bool = False,
) -> PlanningDiagnosticSession:
    return PlanningDiagnosticSession.create(
        feature_allowed=True,
        diagnostic_session_id="planning-diag-session-001",
        task_id=task_id,
        output_directory=tmp_path,
        planning_structure_only=planning_structure_only,
    )


def _record_structure_call(
    session: PlanningDiagnosticSession,
    *,
    invocation_kind: str,
    schema_valid: bool,
) -> None:
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    raw = '{"modules": []}'
    handle = context.reserve_provider_dispatch(
        payload={
            "model": "diagnostic-model",
            "messages": [{"role": "user", "content": "private prompt"}],
            "stream": False,
        },
        invocation_kind=invocation_kind,
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content=raw,
        finish_reason="stop",
        usage={"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    )
    context.record_structured_result(
        invocation_kind=invocation_kind,
        raw_text=raw,
        extracted_text=raw,
        parsed_value={"modules": []},
        normalized_value={"modules": []},
        validation_error=None,
        parser_unclosed_json=False,
        schema_valid=schema_valid,
    )


def test_diagnostic_session_requires_explicit_task_binding(tmp_path: Path):
    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_feature_not_allowed",
    ):
        PlanningDiagnosticSession.create(
            feature_allowed=False,
            diagnostic_session_id="planning-diag-session-disabled",
            task_id=17,
            output_directory=tmp_path,
        )

    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )

    assert context.task_id == 17
    assert context.diagnostic_session_id == "planning-diag-session-001"

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_task_session_mismatch",
    ):
        session.bind(
            task_id=18,
            generation_unit_id="phase4.planning.structure.v1",
        )

    assert session.status == "failed"


def test_structure_only_scope_rejects_node_before_dispatch(tmp_path: Path):
    session = _session(tmp_path, planning_structure_only=True)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_generation_unit_not_allowed",
    ):
        session.bind(
            task_id=17,
            generation_unit_id="phase4.planning.node.01.v1",
        )

    assert session.status == "failed"
    assert session.physical_dispatch_count == 0
    assert session.transport_dispatch_count == 0


def test_structure_only_session_stops_after_valid_initial(tmp_path: Path):
    session = _session(tmp_path, planning_structure_only=True)
    _record_structure_call(session, invocation_kind="initial", schema_valid=True)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_failure_not_reproduced",
    ):
        session.stop_after_planning_structure(
            task_id=17,
            generation_unit_id="phase4.planning.structure.v1",
            outcome="provider_accepted",
        )

    assert session.status == "not_reproduced"
    assert session.physical_dispatch_count == 1


def test_structure_only_session_stops_after_valid_repair(tmp_path: Path):
    session = _session(tmp_path, planning_structure_only=True)
    _record_structure_call(session, invocation_kind="initial", schema_valid=False)
    _record_structure_call(session, invocation_kind="repair", schema_valid=True)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_structure_repair_accepted",
    ):
        session.stop_after_planning_structure(
            task_id=17,
            generation_unit_id="phase4.planning.structure.v1",
            outcome="provider_accepted",
        )

    assert session.status == "not_reproduced"
    assert session.physical_dispatch_count == 2


def test_structure_only_session_rejects_repair_after_valid_initial(tmp_path: Path):
    session = _session(tmp_path, planning_structure_only=True)
    _record_structure_call(session, invocation_kind="initial", schema_valid=True)
    _record_structure_call(session, invocation_kind="repair", schema_valid=True)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_observation_failed",
    ):
        session.stop_after_planning_structure(
            task_id=17,
            generation_unit_id="phase4.planning.structure.v1",
            outcome="provider_accepted",
        )

    assert session.status == "failed"


def test_structure_only_session_stops_after_rule_fallback(tmp_path: Path):
    session = _session(tmp_path, planning_structure_only=True)
    _record_structure_call(session, invocation_kind="initial", schema_valid=False)
    _record_structure_call(session, invocation_kind="repair", schema_valid=False)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_structure_fallback_observed",
    ):
        session.stop_after_planning_structure(
            task_id=17,
            generation_unit_id="phase4.planning.structure.v1",
            outcome="rule_fallback",
        )

    assert session.status == "failed"
    assert session.physical_dispatch_count == 2


def test_default_diagnostic_scope_preserves_node_observation_after_structure_fallback(
    tmp_path: Path,
):
    session = _session(tmp_path, planning_structure_only=False)
    _record_structure_call(session, invocation_kind="initial", schema_valid=False)
    _record_structure_call(session, invocation_kind="repair", schema_valid=False)

    session.stop_after_planning_structure(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
        outcome="rule_fallback",
    )
    node_context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.node.01.v1",
    )

    assert session.status == "active"
    assert node_context.generation_unit_id == "phase4.planning.node.01.v1"


def test_fixture_export_rejects_output_directory_identity_change_before_write(
    tmp_path: Path,
):
    session = _session(tmp_path)
    session._output_directory_identity = (-1, -1)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        session.export_fixture()

    assert not (tmp_path / "planning-diag-session-001.json").exists()
    assert not (tmp_path / ".planning-diag-session-001.tmp").exists()


def test_fixture_export_revalidates_directory_after_temp_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    session = _session(tmp_path)
    original = session._revalidate_output_directory_locked
    calls = 0

    def reject_before_rename() -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            session._fail_locked("planning_diagnostic_output_path_forbidden")
        original()

    monkeypatch.setattr(session, "_revalidate_output_directory_locked", reject_before_rename)
    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_export_failed",
    ):
        session.export_fixture()

    assert not (tmp_path / "planning-diag-session-001.json").exists()
    assert not (tmp_path / ".planning-diag-session-001.tmp").exists()


def test_fixture_export_does_not_delete_preexisting_temporary_file(tmp_path: Path):
    session = _session(tmp_path)
    temporary_path = tmp_path / ".planning-diag-session-001.tmp"
    temporary_path.write_text("EXTERNAL_FILE_MUST_SURVIVE", encoding="utf-8")

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_export_failed",
    ):
        session.export_fixture()

    assert temporary_path.read_text(encoding="utf-8") == "EXTERNAL_FILE_MUST_SURVIVE"


def test_fixture_cleanup_refuses_replaced_output_file(tmp_path: Path):
    session = _session(tmp_path)
    output_path = session.export_fixture()
    output_path.unlink()
    output_path.write_text("EXTERNAL_FILE_MUST_SURVIVE", encoding="utf-8")

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        session.cleanup()

    assert output_path.read_text(encoding="utf-8") == "EXTERNAL_FILE_MUST_SURVIVE"


def test_fixture_cleanup_refuses_changed_output_directory_identity(tmp_path: Path):
    session = _session(tmp_path)
    output_path = session.export_fixture()
    original_identity = session._output_directory_identity
    session._output_directory_identity = (-1, -1)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        session.cleanup()

    assert output_path.is_file()
    session._output_directory_identity = original_identity
    session.cleanup()
    assert not output_path.exists()


def test_fixture_export_closes_descriptor_and_cleans_tracked_temp_on_identity_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    session = _session(tmp_path)
    opened_descriptors: list[int] = []
    if os.name == "nt":
        original_create = (
            planning_diagnostic_observability._windows_create_relative_file_descriptor
        )

        def tracked_create(*args, **kwargs):
            result = original_create(*args, **kwargs)
            opened_descriptors.append(result[0])
            return result

        monkeypatch.setattr(
            planning_diagnostic_observability,
            "_windows_create_relative_file_descriptor",
            tracked_create,
        )
    else:
        original_open = planning_diagnostic_observability.os.open

        def tracked_open(*args, **kwargs):
            descriptor = original_open(*args, **kwargs)
            opened_descriptors.append(descriptor)
            return descriptor

        monkeypatch.setattr(planning_diagnostic_observability.os, "open", tracked_open)

    def fail_descriptor_identity(_descriptor: int):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")

    monkeypatch.setattr(
        planning_diagnostic_observability,
        "_descriptor_file_identity",
        fail_descriptor_identity,
    )

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_export_failed",
    ):
        session.export_fixture()

    assert len(opened_descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(opened_descriptors[0])
    assert not (tmp_path / ".planning-diag-session-001.tmp").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle ownership is platform-specific")
def test_relative_create_deletes_leaf_when_postcreate_identity_check_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    expected_directory_identity = planning_diagnostic_observability._directory_identity(
        tmp_path
    )
    directory_handle = (
        planning_diagnostic_observability._windows_open_verified_directory_handle(
            tmp_path,
            expected_directory_identity=expected_directory_identity,
        )
    )
    original_information = planning_diagnostic_observability._windows_handle_information

    def fail_created_file_identity(handle: int):
        if handle != directory_handle:
            raise OSError("PRIVATE_POST_CREATE_IDENTITY_FAILURE")
        return original_information(handle)

    monkeypatch.setattr(
        planning_diagnostic_observability,
        "_windows_handle_information",
        fail_created_file_identity,
    )
    try:
        with pytest.raises(OSError, match="PRIVATE_POST_CREATE_IDENTITY_FAILURE"):
            planning_diagnostic_observability._windows_open_relative_file_handle(
                directory_handle,
                ".planning-diag-session-001.tmp",
                create=True,
                delete_access=True,
            )
    finally:
        assert planning_diagnostic_observability._windows_close_handle(
            directory_handle
        )

    assert not (tmp_path / ".planning-diag-session-001.tmp").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle ownership is platform-specific")
def test_fixture_export_deletes_leaf_when_crt_descriptor_transfer_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    session = _session(tmp_path)

    def fail_descriptor_transfer(*_args, **_kwargs):
        raise OSError("PRIVATE_DESCRIPTOR_TRANSFER_FAILURE")

    monkeypatch.setattr(
        planning_diagnostic_observability.msvcrt,
        "open_osfhandle",
        fail_descriptor_transfer,
    )

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_export_failed",
    ) as exc_info:
        session.export_fixture()

    assert "PRIVATE_DESCRIPTOR_TRANSFER_FAILURE" not in str(exc_info.value)
    assert session._temporary_paths == {}
    assert not (tmp_path / ".planning-diag-session-001.tmp").exists()
    assert not (tmp_path / "planning-diag-session-001.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_fixture_export_creates_relative_to_pinned_directory_and_cleans_on_swap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    output_directory = tmp_path / "audit"
    output_directory.mkdir()
    displaced_directory = tmp_path / "audit-displaced"
    session = _session(output_directory)
    original_revalidate = session._revalidate_output_directory_locked
    revalidation_count = 0
    swapped = False

    def swap_after_precreate_validation():
        nonlocal revalidation_count, swapped
        original_revalidate()
        revalidation_count += 1
        if revalidation_count == 2:
            os.rename(output_directory, displaced_directory)
            output_directory.mkdir()
            swapped = True

    monkeypatch.setattr(
        session,
        "_revalidate_output_directory_locked",
        swap_after_precreate_validation,
    )

    try:
        with pytest.raises(
            PlanningDiagnosticError,
            match="planning_diagnostic_export_failed",
        ):
            session.export_fixture()

        assert swapped is True
        assert list(output_directory.iterdir()) == []
        assert list(displaced_directory.iterdir()) == []
    finally:
        for candidate in tuple(output_directory.iterdir()):
            candidate.unlink()
        if displaced_directory.exists():
            for candidate in tuple(displaced_directory.iterdir()):
                candidate.unlink()
            output_directory.rmdir()
            os.rename(displaced_directory, output_directory)


def test_fixture_cleanup_refuses_real_directory_replacement_and_preserves_external_file(
    tmp_path: Path,
):
    output_directory = tmp_path / "audit"
    output_directory.mkdir()
    session = _session(output_directory)
    output_path = session.export_fixture()
    displaced_directory = tmp_path / "audit-displaced"
    os.rename(output_directory, displaced_directory)
    output_directory.mkdir()
    external_path = output_directory / output_path.name
    external_path.write_text("EXTERNAL_FILE_MUST_SURVIVE", encoding="utf-8")

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        session.cleanup()

    assert external_path.read_text(encoding="utf-8") == "EXTERNAL_FILE_MUST_SURVIVE"
    external_path.unlink()
    output_directory.rmdir()
    os.rename(displaced_directory, output_directory)
    session.cleanup()
    assert not output_path.exists()


def test_fixture_cleanup_refuses_empty_replacement_and_retains_tracking(
    tmp_path: Path,
):
    output_directory = tmp_path / "audit"
    output_directory.mkdir()
    session = _session(output_directory)
    output_path = session.export_fixture()
    fixture_bytes = output_path.read_bytes()
    output_identity = session._output_path_identity
    displaced_directory = tmp_path / "audit-displaced"
    os.rename(output_directory, displaced_directory)
    output_directory.mkdir()

    try:
        with pytest.raises(
            PlanningDiagnosticError,
            match="planning_diagnostic_output_path_forbidden",
        ):
            session.cleanup()

        assert session._output_path == output_path
        assert session._output_path_identity == output_identity
        assert (displaced_directory / output_path.name).read_bytes() == fixture_bytes
        assert list(output_directory.iterdir()) == []
    finally:
        output_directory.rmdir()
        os.rename(displaced_directory, output_directory)

    session.cleanup()
    assert not output_path.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows handle pinning is platform-specific")
def test_fixture_cleanup_pins_directory_and_file_before_handle_bound_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    output_directory = tmp_path / "audit"
    output_directory.mkdir()
    session = _session(output_directory)
    output_path = session.export_fixture()
    original_relative_open = (
        planning_diagnostic_observability._windows_open_relative_file_handle
    )
    displaced_directory = tmp_path / "audit-swapped"
    external_path = output_directory / output_path.name
    swapped = False
    rename_blocked = False

    def swap_after_directory_pin(directory_handle, leaf, **kwargs):
        nonlocal rename_blocked, swapped
        if not kwargs.get("create") and not swapped:
            try:
                os.rename(output_directory, displaced_directory)
            except OSError:
                rename_blocked = True
            else:
                output_directory.mkdir()
                external_path.write_text(
                    "EXTERNAL_FILE_MUST_SURVIVE",
                    encoding="utf-8",
                )
                swapped = True
        return original_relative_open(directory_handle, leaf, **kwargs)

    monkeypatch.setattr(
        planning_diagnostic_observability,
        "_windows_open_relative_file_handle",
        swap_after_directory_pin,
    )

    session.cleanup()

    assert swapped is True or rename_blocked is True
    if swapped:
        assert external_path.read_text(encoding="utf-8") == "EXTERNAL_FILE_MUST_SURVIVE"
        assert not (displaced_directory / output_path.name).exists()
        external_path.unlink()
        output_directory.rmdir()
        displaced_directory.rmdir()
    else:
        assert not output_path.exists()


def test_session_hard_cap_rejects_fifth_dispatch_before_budget_or_transport(
    tmp_path: Path,
):
    session = _session(tmp_path)
    diagnosis = session.bind(task_id=17, generation_unit_id="profile_diagnosis")
    planning = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    budget_calls = 0
    transport_calls = 0

    def budget_before_dispatch() -> None:
        nonlocal budget_calls
        budget_calls += 1

    def dispatch(context, invocation_kind: str) -> None:
        nonlocal transport_calls
        handle = context.reserve_provider_dispatch(
            payload={
                "model": "diagnostic-model",
                "messages": [{"role": "user", "content": "private prompt"}],
                "stream": False,
            },
            invocation_kind=invocation_kind,
            budget_before_dispatch=budget_before_dispatch,
        )
        context.mark_transport_dispatched(handle)
        transport_calls += 1
        context.record_provider_response(
            handle,
            content='{"ok": true}',
            finish_reason="stop",
            usage={"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        )

    dispatch(diagnosis, "initial")
    dispatch(planning, "initial")
    dispatch(planning, "repair")
    dispatch(planning, "initial")

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_physical_dispatch_cap_exceeded",
    ):
        dispatch(planning, "repair")

    assert session.physical_dispatch_count == 4
    assert budget_calls == 4
    assert transport_calls == 4


def test_diagnosis_can_consume_at_most_one_dispatch(tmp_path: Path):
    session = _session(tmp_path)
    diagnosis = session.bind(task_id=17, generation_unit_id="profile_diagnosis")
    budget_calls = 0

    def before_budget() -> None:
        nonlocal budget_calls
        budget_calls += 1

    first = diagnosis.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
        budget_before_dispatch=before_budget,
    )
    diagnosis.mark_transport_dispatched(first)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_diagnosis_dispatch_cap_exceeded",
    ):
        diagnosis.reserve_provider_dispatch(
            payload={"model": "diagnostic-model", "messages": []},
            invocation_kind="initial",
            budget_before_dispatch=before_budget,
        )

    assert budget_calls == 1
    assert session.transport_dispatch_count == 1


def test_hashes_structure_and_validation_errors_are_stable_and_sanitized(
    tmp_path: Path,
):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    payload = {
        "messages": [
            {"role": "system", "content": "PROMPT_SECRET_MARKER"},
            {"role": "user", "content": "USER_PRIVATE_MARKER"},
        ],
        "model": "diagnostic-model",
        "stream": False,
        "thinking": {
            "type": "enabled",
            "private_marker": "THINKING_PRIVATE_MARKER",
        },
    }
    raw = "prefix ```json\n{\"modules\": [], \"unknown_secret_key\": true}\n``` suffix"
    extracted = '{"modules": [], "unknown_secret_key": true}'
    parsed = {"modules": [], "unknown_secret_key": True}
    normalized = {
        **parsed,
        "source": "llm",
        "fallback_used": False,
    }
    try:
        _StrictPlanningProbe.model_validate(parsed)
    except ValidationError as exc:
        validation_error = exc
    else:  # pragma: no cover - strict probe invariant
        raise AssertionError("strict probe must fail")

    handle = context.reserve_provider_dispatch(
        payload=payload,
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content=raw,
        finish_reason="length",
        usage={
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
            "provider_private": "PROVIDER_METADATA_MARKER",
        },
    )
    context.record_structured_result(
        invocation_kind="initial",
        raw_text=raw,
        extracted_text=extracted,
        parsed_value=parsed,
        normalized_value=normalized,
        validation_error=validation_error,
        parser_unclosed_json=False,
    )

    fixture = session.fixture_dict()
    call = fixture["calls"][0]

    assert call["request_sha256"] == canonical_sha256(payload)
    assert len(call["raw_response_sha256"]) == 64
    assert len(call["extracted_sha256"]) == 64
    assert call["normalized_sha256"] == canonical_sha256(normalized)
    assert len(call["structure_sha256"]) == 64
    assert call["fence_detected"] is True
    assert call["prose_detected"] is True
    assert call["suspected_truncation"] is True
    assert call["json_status"] == "valid_json"
    assert call["schema_status"] == "invalid"
    assert call["validation_error_count"] >= 2
    assert {item["error_type"] for item in call["validation_errors"]} >= {
        "too_short",
        "missing",
        "extra_forbidden",
    }
    assert all("input" not in item and "message" not in item for item in call["validation_errors"])
    assert call["usage"] == {
        "prompt_tokens": 10,
        "completion_tokens": 20,
        "total_tokens": 30,
    }
    assert call["provider"] == "unspecified"
    assert call["model"] == "diagnostic-model"
    assert call["message_roles"] == ["system", "user"]
    assert call["message_content_lengths"] == [20, 19]
    assert call["request_parameters"] == {"stream": False}

    serialized = json.dumps(fixture, ensure_ascii=False, sort_keys=True)
    _assert_no_private_markers(
        serialized,
        (
            "PROMPT_SECRET_MARKER",
            "USER_PRIVATE_MARKER",
            "unknown_secret_key",
            "PROVIDER_METADATA_MARKER",
            "THINKING_PRIVATE_MARKER",
            raw,
            extracted,
        ),
    )


def test_raw_contract_failure_is_recorded_as_sanitized_schema_error(tmp_path: Path):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    raw = "{}"
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content=raw,
        finish_reason="stop",
        usage={"total_tokens": 1},
    )

    result = parse_and_validate_structured_output(
        raw,
        schema=_DefaultedPlanningProbe,
        raw_contract_validator=lambda value: (
            llm_service.StructuredOutputIssue(
                field_path=("course_goal",),
                error_type="missing",
            ),
        ),
        diagnostic_context=context,
    )

    assert result.value is None
    call = session.fixture_dict()["calls"][0]
    assert call["schema_status"] == "invalid"
    assert call["validation_error_count"] == 1
    assert call["validation_errors"] == [
        {"field_path": ["course_goal"], "error_type": "missing"}
    ]
    serialized = json.dumps(call, ensure_ascii=False, sort_keys=True)
    _assert_no_private_markers(
        serialized,
        ("must-not-be-synthesized",),
    )


def test_contract_error_count_is_not_truncated_with_fixture_details(tmp_path: Path):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content="{}",
        finish_reason="stop",
        usage={"total_tokens": 1},
    )
    context.record_structured_result(
        invocation_kind="initial",
        raw_text="{}",
        extracted_text="{}",
        parsed_value={},
        normalized_value={},
        validation_error=None,
        validation_issues=tuple(
            (("modules", index, "course_goal"), "missing")
            for index in range(70)
        ),
        parser_unclosed_json=False,
        schema_valid=False,
    )

    call = session.fixture_dict()["calls"][0]
    assert call["validation_error_count"] == 70
    assert len(call["validation_errors"]) == 64


def test_pydantic_error_count_is_not_truncated_with_fixture_details(tmp_path: Path):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content="{}",
        finish_reason="stop",
        usage={"total_tokens": 1},
    )
    validation_error = ValidationError.from_exception_data(
        "PlanningProbe",
        [
            {
                "type": "missing",
                "loc": (f"field_{index}",),
                "input": None,
            }
            for index in range(70)
        ],
    )
    context.record_structured_result(
        invocation_kind="initial",
        raw_text="{}",
        extracted_text="{}",
        parsed_value={},
        normalized_value={},
        validation_error=validation_error,
        parser_unclosed_json=False,
        schema_valid=False,
    )

    call = session.fixture_dict()["calls"][0]
    assert call["validation_error_count"] == 70
    assert len(call["validation_errors"]) == 64


def test_schema_failure_does_not_imply_truncation(tmp_path: Path):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    raw = '{"modules": []}'
    parsed = {"modules": []}
    try:
        _StrictPlanningProbe.model_validate(parsed)
    except ValidationError as exc:
        validation_error = exc
    else:  # pragma: no cover - strict probe invariant
        raise AssertionError("strict probe must fail")

    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content=raw,
        finish_reason="stop",
        usage={},
    )
    context.record_structured_result(
        invocation_kind="initial",
        raw_text=raw,
        extracted_text=raw,
        parsed_value=parsed,
        normalized_value=parsed,
        validation_error=validation_error,
        parser_unclosed_json=False,
    )

    call = session.fixture_dict()["calls"][0]
    assert call["schema_status"] == "invalid"
    assert call["suspected_truncation"] is False


def test_repair_records_whether_sanitized_structure_changed(tmp_path: Path):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    for invocation_kind, value in (
        ("initial", {"modules": []}),
        ("repair", {"modules": [{"chapters": []}]}),
    ):
        raw = json.dumps(value)
        handle = context.reserve_provider_dispatch(
            payload={"model": "diagnostic-model", "messages": []},
            invocation_kind=invocation_kind,
        )
        context.mark_transport_dispatched(handle)
        context.record_provider_response(
            handle,
            content=raw,
            finish_reason="stop",
            usage={},
        )
        context.record_structured_result(
            invocation_kind=invocation_kind,
            raw_text=raw,
            extracted_text=raw,
            parsed_value=value,
            normalized_value=value,
            validation_error=None,
            parser_unclosed_json=False,
            schema_valid=False,
        )

    calls = session.fixture_dict()["calls"]
    assert calls[0]["structure_changed_from_previous"] is None
    assert calls[1]["structure_changed_from_previous"] is True


def test_fixture_is_size_checked_in_memory_then_atomically_exported_and_cleaned(
    tmp_path: Path,
):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    context.record_provider_response(
        handle,
        content='{"course_title": "safe"}',
        finish_reason="stop",
        usage={"total_tokens": 3},
    )
    session.reconcile(
        budget_provider_request_count=1,
        agent_log_attempt_count=1,
        transport_dispatch_count=1,
    )

    output_path = session.export_fixture()
    assert output_path.parent == tmp_path.resolve(strict=True)
    assert output_path.is_file()
    assert output_path.stat().st_size <= PLANNING_DIAGNOSTIC_FIXTURE_MAX_BYTES
    assert not list(tmp_path.glob("*.tmp"))

    session.cleanup()

    assert not output_path.exists()
    assert not list(tmp_path.iterdir())


def test_reconciliation_mismatch_fails_closed_with_fixed_safe_code(tmp_path: Path):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_reconciliation_failed",
    ) as exc_info:
        session.reconcile(
            budget_provider_request_count=1,
            agent_log_attempt_count=0,
            transport_dispatch_count=1,
        )

    assert str(exc_info.value) == "planning_diagnostic_reconciliation_failed"
    assert session.status == "failed"
    assert not list(tmp_path.iterdir())


def test_size_limit_is_checked_before_any_file_is_created(tmp_path: Path, monkeypatch):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    session.reconcile(
        budget_provider_request_count=1,
        agent_log_attempt_count=1,
        transport_dispatch_count=1,
    )
    monkeypatch.setattr(
        "app.services.planning_diagnostic_observability.PLANNING_DIAGNOSTIC_FIXTURE_MAX_BYTES",
        1,
    )

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_fixture_too_large",
    ):
        session.export_fixture()

    assert not list(tmp_path.iterdir())


def test_atomic_rename_failure_removes_intermediate_files(tmp_path: Path, monkeypatch):
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    handle = context.reserve_provider_dispatch(
        payload={"model": "diagnostic-model", "messages": []},
        invocation_kind="initial",
    )
    context.mark_transport_dispatched(handle)
    session.reconcile(
        budget_provider_request_count=1,
        agent_log_attempt_count=1,
        transport_dispatch_count=1,
    )

    def fail_replace(*_args, **_kwargs):
        raise OSError("PRIVATE_RENAME_FAILURE_MARKER")

    if os.name == "nt":
        monkeypatch.setattr(
            planning_diagnostic_observability,
            "_windows_rename_open_file_handle",
            fail_replace,
        )
    else:
        monkeypatch.setattr(session, "_rename_tracked_output_file_locked", fail_replace)
    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_export_failed",
    ) as exc_info:
        session.export_fixture()

    assert str(exc_info.value) == "planning_diagnostic_export_failed"
    assert "PRIVATE_RENAME_FAILURE_MARKER" not in str(exc_info.value)
    assert not list(tmp_path.iterdir())


def test_llm_transport_hook_records_actual_body_and_does_not_persist_private_text(
    tmp_path: Path,
    monkeypatch,
    caplog,
):
    captured_payloads: list[dict[str, object]] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    "prefix ```json\n"
                                    '{"modules": [], "RESPONSE_PRIVATE_MARKER": true}'
                                    "\n``` suffix"
                                ),
                                "reasoning_content": "REASONING_PRIVATE_MARKER",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 7,
                        "completion_tokens": 9,
                        "total_tokens": 16,
                        "PROVIDER_METADATA_MARKER": "private",
                    },
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_api_key="API_KEY_PRIVATE_MARKER",
        openai_compatible_model="deepseek-v4-flash",
        llm_max_attempts=3,
    )
    messages = [
        {"role": "system", "content": "PROMPT_PRIVATE_MARKER"},
        {
            "role": "user",
            "content": json.dumps(
                {
                    "user_text": "USER_PRIVATE_MARKER",
                    "evidence_generation": {
                        "canonical_chunks": [
                            {"content": "GROUNDING_PRIVATE_MARKER"}
                        ]
                    },
                }
            ),
        },
    ]

    with caplog.at_level(logging.DEBUG):
        raw = asyncio.run(
            llm_service.chat(
                messages=messages,
                settings=settings,
                response_format="json_object",
                raise_on_error=True,
                diagnostic_context=context,
                thinking_mode="disabled_if_supported",
            )
        )
        result = parse_and_validate_structured_output(
            raw,
            schema=_StrictPlanningProbe,
            diagnostic_context=context,
        )

    assert result.value is None
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["messages"] == messages
    assert captured_payloads[0]["thinking"] == {"type": "disabled"}
    session.reconcile(
        budget_provider_request_count=1,
        agent_log_attempt_count=1,
        transport_dispatch_count=len(captured_payloads),
    )
    output_path = session.export_fixture()
    fixture_text = output_path.read_text(encoding="utf-8")
    combined = (
        fixture_text
        + caplog.text
        + "".join(str(record.__dict__) for record in caplog.records)
    )
    _assert_no_private_markers(
        combined,
        (
            "PROMPT_PRIVATE_MARKER",
            "USER_PRIVATE_MARKER",
            "GROUNDING_PRIVATE_MARKER",
            "API_KEY_PRIVATE_MARKER",
            "RESPONSE_PRIVATE_MARKER",
            "PROVIDER_METADATA_MARKER",
            "REASONING_PRIVATE_MARKER",
        ),
    )
    fixture = json.loads(fixture_text)
    fixture_hash = fixture.pop("fixture_sha256")
    assert fixture_hash == canonical_sha256(fixture)
    assert fixture["reconciliation_status"] == "balanced"
    assert fixture["calls"][0]["request_sha256"] == canonical_sha256(
        captured_payloads[0]
    )
    assert fixture["calls"][0]["provider"] == "openai_compatible"
    assert fixture["calls"][0]["request_parameters"] == {
        "max_tokens": 1024,
        "response_format": "json_object",
        "stream": False,
        "temperature": 0.2,
        "thinking": "disabled",
    }


def test_empty_truncation_fixture_records_only_safe_transport_evidence(
    tmp_path: Path,
    monkeypatch,
    caplog,
):
    captured_payloads: list[dict[str, object]] = []

    class EmptyTruncatedClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "reasoning_content": "REASONING_PRIVATE_MARKER",
                            },
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 7,
                        "completion_tokens": 2200,
                        "total_tokens": 2207,
                        "PROVIDER_METADATA_MARKER": "private",
                    },
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", EmptyTruncatedClient)
    session = _session(tmp_path)
    context = session.bind(
        task_id=17,
        generation_unit_id="phase4.planning.structure.v1",
    )
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="API_KEY_PRIVATE_MARKER",
        openai_compatible_model="diagnostic-model",
        llm_max_attempts=3,
    )
    messages = [
        {"role": "system", "content": "PROMPT_PRIVATE_MARKER"},
        {"role": "user", "content": "GROUNDING_PRIVATE_MARKER"},
    ]

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(llm_service.LLMEmptyResponseError) as exc_info:
            asyncio.run(
                llm_service.chat(
                    messages=messages,
                    settings=settings,
                    response_format="json_object",
                    raise_on_error=True,
                    diagnostic_context=context,
                )
            )

    assert exc_info.value.finish_reason == "length"
    assert exc_info.value.partial_output is True
    session.reconcile(
        budget_provider_request_count=1,
        agent_log_attempt_count=1,
        transport_dispatch_count=len(captured_payloads),
    )
    output_path = session.export_fixture()
    fixture_text = output_path.read_text(encoding="utf-8")
    combined = (
        fixture_text
        + str(exc_info.value)
        + repr(vars(exc_info.value))
        + caplog.text
        + "".join(str(record.__dict__) for record in caplog.records)
    )
    _assert_no_private_markers(
        combined,
        (
            "PROMPT_PRIVATE_MARKER",
            "GROUNDING_PRIVATE_MARKER",
            "API_KEY_PRIVATE_MARKER",
            "REASONING_PRIVATE_MARKER",
            "PROVIDER_METADATA_MARKER",
        ),
    )
    fixture = json.loads(fixture_text)
    call = fixture["calls"][0]
    assert call["response_length_bytes"] == 0
    assert call["raw_response_sha256"] == hashlib.sha256(b"").hexdigest()
    assert call["finish_reason"] == "length"
    assert call["suspected_truncation"] is True
    assert call["json_status"] == "not_observed"
    assert call["schema_status"] == "not_observed"
    assert call["extracted_sha256"] is None
    assert call["normalized_sha256"] is None
    assert call["structure_sha256"] is None


def test_transport_hook_rejects_fifth_call_before_http_dispatch(tmp_path: Path, monkeypatch):
    transport_calls = 0

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            nonlocal transport_calls
            transport_calls += 1
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}
                    ]
                },
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    session = _session(tmp_path)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="diagnostic-model",
        llm_max_attempts=3,
    )

    for index in range(4):
        context = session.bind(
            task_id=17,
            generation_unit_id=f"phase4.planning.node.{index + 1:02d}.v1",
        )
        assert asyncio.run(
            llm_service.chat(
                messages=[{"role": "user", "content": "private"}],
                settings=settings,
                diagnostic_context=context,
                raise_on_error=True,
            )
        ) == '{"ok": true}'

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_physical_dispatch_cap_exceeded",
    ):
        asyncio.run(
            llm_service.chat(
                messages=[{"role": "user", "content": "private"}],
                settings=settings,
                diagnostic_context=session.bind(
                    task_id=17,
                    generation_unit_id="phase4.planning.node.05.v1",
                ),
                raise_on_error=True,
            )
        )

    assert transport_calls == 4


def test_existing_diagnostic_directory_does_not_enable_observer(tmp_path: Path, monkeypatch):
    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={"choices": [{"message": {"content": "ok"}}]},
            )

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeClient)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example/v1",
        openai_compatible_api_key="test-key",
        openai_compatible_model="diagnostic-model",
        planning_diagnostic_observability_allowed=True,
    )

    assert asyncio.run(
        llm_service.chat(
            messages=[{"role": "user", "content": "ordinary"}],
            settings=settings,
        )
    ) == "ok"
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "unsafe_path",
    [
        Path("relative/escape"),
        Path("C:drive-relative"),
        Path(r"\\server\share\diagnostics"),
    ],
)
def test_output_path_rejects_relative_drive_relative_and_unc(
    unsafe_path: Path,
):
    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        PlanningDiagnosticSession.create(
            feature_allowed=True,
            diagnostic_session_id="planning-diag-unsafe-path",
            task_id=17,
            output_directory=unsafe_path,
        )


def test_output_path_rejects_repo_and_forbidden_audit_roots(tmp_path: Path):
    repository_root = Path(__file__).resolve().parents[2]
    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        PlanningDiagnosticSession.create(
            feature_allowed=True,
            diagnostic_session_id="planning-diag-repo-path",
            task_id=17,
            output_directory=repository_root,
        )

    backups = tmp_path / "backups"
    backups.mkdir()
    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        PlanningDiagnosticSession.create(
            feature_allowed=True,
            diagnostic_session_id="planning-diag-backup-path",
            task_id=17,
            output_directory=backups,
        )


def test_output_path_rejects_configured_database_directory(tmp_path: Path, monkeypatch):
    database_directory = tmp_path / "runtime-db"
    database_directory.mkdir()
    monkeypatch.setattr(
        "app.services.planning_diagnostic_observability._configured_sqlite_directory",
        lambda: database_directory,
    )

    with pytest.raises(
        PlanningDiagnosticError,
        match="planning_diagnostic_output_path_forbidden",
    ):
        PlanningDiagnosticSession.create(
            feature_allowed=True,
            diagnostic_session_id="planning-diag-db-path",
            task_id=17,
            output_directory=database_directory,
        )


def test_configured_sqlite_directory_anchors_relative_database_to_backend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    unrelated_working_directory = tmp_path / "unrelated-working-directory"
    unrelated_working_directory.mkdir()
    monkeypatch.chdir(unrelated_working_directory)
    monkeypatch.setattr(
        planning_diagnostic_observability,
        "get_settings",
        lambda: SimpleNamespace(database_url="sqlite:///./handoff_local.db"),
    )

    backend_directory = Path(planning_diagnostic_observability.__file__).resolve().parents[2]

    assert planning_diagnostic_observability._configured_sqlite_directory() == backend_directory


def test_configured_sqlite_directory_preserves_absolute_sqlite_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    database_path = tmp_path / "runtime-db" / "handoff.db"
    monkeypatch.setattr(
        planning_diagnostic_observability,
        "get_settings",
        lambda: SimpleNamespace(
            database_url=f"sqlite:///{database_path.as_posix()}"
        ),
    )

    assert (
        planning_diagnostic_observability._configured_sqlite_directory()
        == database_path.parent.resolve(strict=False)
    )


@pytest.mark.parametrize(
    "database_url",
    [
        "sqlite:///:memory:",
        "sqlite+pysqlite:///:memory:",
        "postgresql+psycopg://database.example/eduagent",
    ],
)
def test_configured_sqlite_directory_ignores_memory_and_non_sqlite_urls(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        planning_diagnostic_observability,
        "get_settings",
        lambda: SimpleNamespace(database_url=database_url),
    )

    assert planning_diagnostic_observability._configured_sqlite_directory() is None


def test_output_path_rejects_symlink_or_junction_reparse(tmp_path: Path):
    target = tmp_path / "safe-target"
    target.mkdir()
    link = tmp_path / "reparse-output"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("creating a directory reparse point is not permitted")
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            check=False,
            capture_output=True,
        )
        if completed.returncode != 0:
            pytest.skip("creating a directory reparse point is not permitted")

    try:
        with pytest.raises(
            PlanningDiagnosticError,
            match="planning_diagnostic_output_path_forbidden",
        ):
            PlanningDiagnosticSession.create(
                feature_allowed=True,
                diagnostic_session_id="planning-diag-reparse-path",
                task_id=17,
                output_directory=link,
            )
    finally:
        if link.exists() or link.is_symlink():
            link.rmdir()
