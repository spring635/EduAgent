from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppException
from app.db.base import Base
from app.models import Course, TutorProviderDispatch, TutorRequest, TutorSession, UserAccount
from app.services.tutor_ledger import (
    expire_stale_dispatches,
    finalize_dispatch,
    mark_dispatch_dispatched,
    reserve_provider_dispatch,
)
from app.services.tutor_tokenizer import TutorTokenizer


def _db() -> Session:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def _records(db: Session):
    user = UserAccount(username="ledger", password_hash="x", role="user", status="active")
    db.add(user)
    db.flush()
    course = Course(user_id=user.id, title="RAG", domain="RAG", status="published")
    db.add(course)
    db.flush()
    session = TutorSession(user_id=user.id, course_id=course.id, title="ledger")
    db.add(session)
    db.flush()
    request = TutorRequest(
        user_id=user.id,
        course_id=course.id,
        client_request_id="ledger-request",
        session_id=session.id,
        status="running",
    )
    db.add(request)
    db.flush()
    return request, session


def _settings(**overrides):
    values = {
        "tutor_provider": "openai_compatible",
        "tutor_model": "test-model",
        "tutor_tokenizer_id": "test-tokenizer",
        "tutor_pricing_version": "test-v1",
        "tutor_input_cny_per_million_tokens": 1000,
        "tutor_output_cny_per_million_tokens": 2000,
    }
    values.update(overrides)
    return Settings(**values)


def _test_tokenizers(settings: Settings):
    return {
        (settings.tutor_provider, settings.tutor_model): TutorTokenizer(
            provider=settings.tutor_provider,
            model=settings.tutor_model,
            tokenizer_id=settings.tutor_tokenizer_id,
            count_text=lambda text: len(text.split()),
        )
    }


def test_reservation_uses_active_slot_and_finalizes_usage_without_network():
    db = _db()
    request, session = _records(db)
    settings = _settings()
    dispatch = reserve_provider_dispatch(
        db,
        request=request,
        session=session,
        settings=settings,
        request_sha256="a" * 64,
        grounding_context_sha256="b" * 64,
        tokenizer_registry=_test_tokenizers(settings),
    )
    token = mark_dispatch_dispatched(dispatch)
    assert dispatch.active_slot_key == f"user:{request.user_id}"
    assert dispatch.reserved_cost_micros is not None

    assert finalize_dispatch(
        db,
        dispatch_id=dispatch.id,
        lease_token=token,
        settings=settings,
        actual_input_tokens=10,
        actual_output_tokens=20,
        finish_reason="stop",
        response_sha256="c" * 64,
        latency_ms=11,
    )
    assert dispatch.reservation_status == "completed"
    assert dispatch.active_slot_key is None
    assert dispatch.usage_complete is True
    assert dispatch.effective_input_tokens == 10
    assert dispatch.effective_output_tokens == 20


def test_expired_dispatch_times_out_request_and_late_response_is_discarded():
    db = _db()
    request, session = _records(db)
    settings = _settings()
    dispatch = reserve_provider_dispatch(
        db,
        request=request,
        session=session,
        settings=settings,
        request_sha256="a" * 64,
        grounding_context_sha256="b" * 64,
        tokenizer_registry=_test_tokenizers(settings),
    )
    token = mark_dispatch_dispatched(dispatch)
    dispatch.lease_expires_at = dispatch.lease_expires_at - timedelta(days=1)

    assert expire_stale_dispatches(db) == 1
    assert request.status == "timeout"
    assert request.http_status == 504
    assert dispatch.reservation_status == "expired"
    assert dispatch.active_slot_key is None
    assert not finalize_dispatch(
        db,
        dispatch_id=dispatch.id,
        lease_token=token,
        settings=settings,
        actual_input_tokens=1,
        actual_output_tokens=1,
        finish_reason="late",
        response_sha256="c" * 64,
        latency_ms=1,
    )


def test_finalize_requires_the_original_active_lease_token():
    db = _db()
    request, session = _records(db)
    settings = _settings()
    dispatch = reserve_provider_dispatch(
        db,
        request=request,
        session=session,
        settings=settings,
        request_sha256="a" * 64,
        grounding_context_sha256="b" * 64,
        tokenizer_registry=_test_tokenizers(settings),
    )
    mark_dispatch_dispatched(dispatch)

    assert not finalize_dispatch(
        db,
        dispatch_id=dispatch.id,
        lease_token="wrong-lease-token",
        settings=settings,
        actual_input_tokens=1,
        actual_output_tokens=1,
        finish_reason="late",
        response_sha256="c" * 64,
        latency_ms=1,
    )
    db.refresh(dispatch)
    assert dispatch.reservation_status == "dispatched"
    assert dispatch.active_slot_key == f"user:{request.user_id}"


def test_finalized_cost_uses_the_reserved_price_snapshot_not_new_settings():
    db = _db()
    request, session = _records(db)
    reserved_settings = _settings(
        tutor_input_cny_per_million_tokens=1000,
        tutor_output_cny_per_million_tokens=2000,
    )
    dispatch = reserve_provider_dispatch(
        db,
        request=request,
        session=session,
        settings=reserved_settings,
        request_sha256="a" * 64,
        grounding_context_sha256="b" * 64,
        tokenizer_registry=_test_tokenizers(reserved_settings),
    )
    token = mark_dispatch_dispatched(dispatch)
    changed_settings = _settings(
        tutor_input_cny_per_million_tokens=1_000_000,
        tutor_output_cny_per_million_tokens=1_000_000,
    )

    assert finalize_dispatch(
        db,
        dispatch_id=dispatch.id,
        lease_token=token,
        settings=changed_settings,
        actual_input_tokens=1_000,
        actual_output_tokens=0,
        finish_reason="stop",
        response_sha256="c" * 64,
        latency_ms=1,
    )
    db.refresh(dispatch)
    assert dispatch.input_cny_per_million_tokens == 1000
    assert dispatch.actual_cost_micros == 1


def test_reservation_fails_closed_without_provider_budget():
    db = _db()
    request, session = _records(db)
    with pytest.raises(AppException) as exc_info:
        reserve_provider_dispatch(
            db,
            request=request,
            session=session,
            settings=Settings(tutor_provider="none"),
            request_sha256="a" * 64,
            grounding_context_sha256="b" * 64,
        )
    assert exc_info.value.code == 503
    assert exc_info.value.error["error_code"] == "tutor_provider_budget_unconfigured"


def test_reservation_fails_closed_without_an_exact_registered_tokenizer():
    db = _db()
    request, session = _records(db)
    with pytest.raises(AppException) as exc_info:
        reserve_provider_dispatch(
            db,
            request=request,
            session=session,
            settings=_settings(),
            request_sha256="a" * 64,
            grounding_context_sha256="b" * 64,
        )
    assert exc_info.value.code == 503
    assert exc_info.value.error["error_code"] == "tutor_tokenizer_unconfigured"
