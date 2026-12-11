from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import ceil
from secrets import token_urlsafe

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppException
from app.models.task7 import TutorProviderDispatch, TutorRequest, TutorSession
from app.services.tutor_tokenizer import TutorTokenizer, require_tutor_tokenizer


def reserve_provider_dispatch(
    db: Session,
    *,
    request: TutorRequest,
    session: TutorSession,
    settings: Settings,
    request_sha256: str,
    grounding_context_sha256: str,
    dispatch_kind: str = "initial",
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None = None,
) -> TutorProviderDispatch:
    """Atomically reserve a privacy-safe ledger row before any Provider I/O.

    Callers must hold the request transaction and may only send a Provider request
    after this returns. This module deliberately performs no network operation.
    """

    _require_provider_budget(settings, tokenizer_registry=tokenizer_registry)
    now = _now()
    expire_stale_dispatches(db, now=now)
    _check_request_rate_limits(db, request=request, settings=settings, now=now)
    _check_session_caps(db, session=session, settings=settings)
    input_tokens = settings.tutor_context_max_tokens
    output_tokens = settings.tutor_answer_max_tokens
    cost = _cost_micros(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        settings=settings,
    )
    active_key = f"user:{request.user_id}"
    attempt_no = (
        int(
            db.query(func.coalesce(func.max(TutorProviderDispatch.attempt_no), 0))
            .filter(TutorProviderDispatch.request_id == request.id)
            .scalar()
            or 0
        )
        + 1
    )
    if dispatch_kind not in {"initial", "transport_retry", "model_repair"}:
        raise _error(409, "tutor_generation_failed")
    dispatch = TutorProviderDispatch(
        request_id=request.id,
        session_id=session.id,
        user_id=request.user_id,
        course_id=request.course_id,
        attempt_no=attempt_no,
        dispatch_kind=dispatch_kind,
        reservation_status="reserved",
        active_slot_key=active_key,
        provider=settings.tutor_provider,
        model=settings.tutor_model,
        pricing_version=settings.tutor_pricing_version,
        currency="CNY",
        input_cny_per_million_tokens=settings.tutor_input_cny_per_million_tokens,
        output_cny_per_million_tokens=settings.tutor_output_cny_per_million_tokens,
        reserved_input_tokens=input_tokens,
        reserved_output_tokens=output_tokens,
        reserved_cost_micros=cost,
        effective_input_tokens=input_tokens,
        effective_output_tokens=output_tokens,
        effective_cost_micros=cost,
        usage_complete=False,
        timeout_seconds=settings.tutor_timeout_seconds,
        request_sha256=request_sha256,
        grounding_context_sha256=grounding_context_sha256,
        lease_token=token_urlsafe(32),
        lease_expires_at=now + timedelta(seconds=settings.tutor_dispatch_lease_seconds),
    )
    try:
        # An active-slot collision must not roll back the caller's request/session
        # records.  A savepoint preserves the outer reservation transaction.
        with db.begin_nested():
            db.add(dispatch)
            db.flush()
    except IntegrityError as exc:
        raise _error(429, "tutor_rate_limited", retry_after=5) from exc
    return dispatch


def mark_dispatch_dispatched(dispatch: TutorProviderDispatch) -> str:
    if dispatch.reservation_status != "reserved":
        raise _error(409, "tutor_generation_failed")
    dispatch.reservation_status = "dispatched"
    dispatch.started_at = _now()
    return dispatch.lease_token


def finalize_dispatch(
    db: Session,
    *,
    dispatch_id: int,
    lease_token: str,
    settings: Settings,
    actual_input_tokens: int | None,
    actual_output_tokens: int | None,
    finish_reason: str,
    response_sha256: str | None,
    latency_ms: int | None,
    reservation_status: str = "completed",
    error_code: str | None = None,
) -> bool:
    """Returns false for a late/expired result and never revives its request."""

    if reservation_status not in {"completed", "failed", "released"}:
        raise _error(409, "tutor_generation_failed")
    dispatch = (
        db.query(TutorProviderDispatch)
        .filter(TutorProviderDispatch.id == dispatch_id)
        .one_or_none()
    )
    if dispatch is None:
        return False

    usage_complete = actual_input_tokens is not None and actual_output_tokens is not None
    values: dict[str, object] = {
        "usage_complete": usage_complete,
        "finish_reason": finish_reason[:64],
        "response_sha256": response_sha256,
        "latency_ms": latency_ms,
        "reservation_status": reservation_status,
        "error_code": error_code,
        "active_slot_key": None,
        "completed_at": _now(),
    }
    if usage_complete:
        actual_cost = _cost_micros(
            input_tokens=actual_input_tokens,
            output_tokens=actual_output_tokens,
            input_rate=dispatch.input_cny_per_million_tokens,
            output_rate=dispatch.output_cny_per_million_tokens,
            settings=settings,
        )
        values.update(
            {
                "actual_input_tokens": actual_input_tokens,
                "actual_output_tokens": actual_output_tokens,
                "actual_cost_micros": actual_cost,
                "effective_input_tokens": actual_input_tokens,
                "effective_output_tokens": actual_output_tokens,
                "effective_cost_micros": actual_cost,
            }
        )

    # This condition is the late-result fence: a Provider response may mutate a
    # dispatch only while the original lease is still active.  Do not replace it
    # with an ORM read-then-write, which would allow a stale response to win a
    # race with lease expiry.
    result = db.execute(
        update(TutorProviderDispatch)
        .where(
            TutorProviderDispatch.id == dispatch_id,
            TutorProviderDispatch.lease_token == lease_token,
            TutorProviderDispatch.reservation_status.in_(("reserved", "dispatched")),
            TutorProviderDispatch.lease_expires_at > _now(),
        )
        .values(**values)
        .execution_options(synchronize_session="fetch")
    )
    if result.rowcount != 1:
        return False
    db.flush()
    return True


def expire_stale_dispatches(db: Session, *, now: datetime | None = None) -> int:
    now = now or _now()
    rows = db.query(TutorProviderDispatch).filter(
        TutorProviderDispatch.reservation_status.in_(("reserved", "dispatched")),
        TutorProviderDispatch.lease_expires_at <= now,
    ).all()
    for dispatch in rows:
        dispatch.reservation_status = "expired"
        dispatch.active_slot_key = None
        dispatch.error_code = "tutor_dispatch_lease_expired"
        dispatch.completed_at = now
        request = db.get(TutorRequest, dispatch.request_id)
        if request is not None and request.status in {"reserved", "running"}:
            request.status = "timeout"
            request.http_status = 504
            request.error_code = "tutor_dispatch_lease_expired"
            request.completed_at = now
            request.lease_expires_at = None
    if rows:
        db.flush()
    return len(rows)


def _check_session_caps(db: Session, *, session: TutorSession, settings: Settings) -> None:
    dispatches = db.query(TutorProviderDispatch).filter(TutorProviderDispatch.session_id == session.id)
    if dispatches.count() >= settings.tutor_session_max_dispatches:
        raise _error(429, "tutor_session_budget_exceeded")
    input_total = int(db.query(func.coalesce(func.sum(TutorProviderDispatch.effective_input_tokens), 0)).filter(TutorProviderDispatch.session_id == session.id).scalar() or 0)
    output_total = int(db.query(func.coalesce(func.sum(TutorProviderDispatch.effective_output_tokens), 0)).filter(TutorProviderDispatch.session_id == session.id).scalar() or 0)
    if input_total + output_total + settings.tutor_context_max_tokens + settings.tutor_answer_max_tokens > settings.tutor_session_max_effective_tokens:
        raise _error(429, "tutor_session_budget_exceeded")
    cost_total = db.query(func.coalesce(func.sum(TutorProviderDispatch.effective_cost_micros), 0)).filter(TutorProviderDispatch.session_id == session.id).scalar() or 0
    next_cost = _cost_micros(input_tokens=settings.tutor_context_max_tokens, output_tokens=settings.tutor_answer_max_tokens, settings=settings)
    if int(cost_total) + next_cost > settings.tutor_session_max_cost_micros:
        raise _error(429, "tutor_session_budget_exceeded")


def _check_request_rate_limits(
    db: Session,
    *,
    request: TutorRequest,
    settings: Settings,
    now: datetime,
) -> None:
    """Recheck persisted limits in the same reservation transaction.

    ``request`` is already flushed, so the current request counts once. A retry
    creates no second TutorRequest row and therefore does not consume extra
    request-rate capacity.
    """

    minute_start = now - timedelta(seconds=60)
    minute_rows = (
        db.query(TutorRequest.created_at)
        .filter(
            TutorRequest.user_id == request.user_id,
            TutorRequest.created_at >= minute_start,
        )
        .order_by(TutorRequest.created_at.asc())
        .all()
    )
    if len(minute_rows) > settings.tutor_user_requests_per_minute:
        earliest = _as_utc(minute_rows[0][0])
        retry_after = max(1, ceil(60 - max(0, (now - earliest).total_seconds())))
        raise _error(429, "tutor_rate_limited", retry_after=retry_after)

    day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    day_count = (
        db.query(TutorRequest)
        .filter(
            TutorRequest.user_id == request.user_id,
            TutorRequest.created_at >= day_start,
        )
        .count()
    )
    if day_count > settings.tutor_user_requests_per_day:
        retry_after = max(1, ceil((day_start + timedelta(days=1) - now).total_seconds()))
        raise _error(429, "tutor_rate_limited", retry_after=retry_after)


def _require_provider_budget(
    settings: Settings,
    *,
    tokenizer_registry: Mapping[tuple[str, str], TutorTokenizer] | None = None,
) -> None:
    if settings.tutor_provider == "none":
        raise _error(503, "tutor_provider_budget_unconfigured")
    if not settings.tutor_model or not settings.tutor_tokenizer_id:
        raise _error(503, "tutor_tokenizer_unconfigured")
    require_tutor_tokenizer(settings, registry=tokenizer_registry)
    if not settings.tutor_pricing_version or settings.tutor_input_cny_per_million_tokens is None or settings.tutor_output_cny_per_million_tokens is None:
        raise _error(503, "tutor_provider_budget_unconfigured")


def _cost_micros(
    *,
    input_tokens: int,
    output_tokens: int,
    settings: Settings,
    input_rate: int | None = None,
    output_rate: int | None = None,
) -> int:
    # Completed usage must use the price snapshot captured at reservation, not a
    # possibly changed process configuration. The settings fallback only serves
    # historical rows created before the M2 snapshot columns existed.
    resolved_input_rate = (
        int(settings.tutor_input_cny_per_million_tokens or 0)
        if input_rate is None
        else int(input_rate)
    )
    resolved_output_rate = (
        int(settings.tutor_output_cny_per_million_tokens or 0)
        if output_rate is None
        else int(output_rate)
    )
    return ceil(input_tokens * resolved_input_rate / 1_000_000) + ceil(
        output_tokens * resolved_output_rate / 1_000_000
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_expired(value: datetime) -> bool:
    return _as_utc(value) <= _now()


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _error(status: int, error_code: str, **detail: object) -> AppException:
    return AppException(code=status, message=error_code, error={"error_code": error_code, **detail})
