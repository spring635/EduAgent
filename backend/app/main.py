from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
import logging
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.api.router import api_router
from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import configure_logging
from app.core.response import error_response
from app.db.session import SessionLocal
from app.services.generation_runtime import (
    start_generation_worker,
    stop_generation_worker,
)

settings = get_settings()
configure_logging(settings.app_env)
logger = logging.getLogger(__name__)


def embedded_generation_worker_enabled(runtime_settings: object) -> bool:
    """Keep API and dedicated worker mutually exclusive in local deployments."""

    return bool(
        getattr(runtime_settings, "generation_worker_enabled", False)
        and not getattr(runtime_settings, "generation_worker_external", False)
    )


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.generation_worker_lifespan_initialized = True
    try:
        await start_generation_worker(
            session_factory=SessionLocal,
            enabled=embedded_generation_worker_enabled(settings),
            lease_seconds=settings.generation_worker_lease_seconds,
            heartbeat_seconds=settings.generation_worker_heartbeat_seconds,
            poll_seconds=settings.generation_worker_poll_seconds,
            max_recoveries=settings.generation_worker_max_recoveries,
        )
        yield
    finally:
        await stop_generation_worker()
        application.state.generation_worker_lifespan_initialized = False


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)


@app.middleware("http")
async def trace_id_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
):
    request.state.trace_id = request.headers.get("X-Request-ID") or str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.trace_id
    return response


@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException):
    headers = None
    if exc.code == 429 and isinstance(exc.error, dict):
        retry_after = exc.error.get("retry_after")
        if isinstance(retry_after, int) and retry_after > 0:
            headers = {"Retry-After": str(retry_after)}
    return JSONResponse(
        status_code=exc.code if 400 <= exc.code < 600 else 400,
        content=error_response(
            code=exc.code,
            message=exc.message,
            error=exc.error,
            trace_id=request.state.trace_id,
        ),
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content=error_response(
            code=422,
            message="数据校验失败",
            # Pydantic's default detail can include the rejected body under
            # ``input``.  Tutor questions are user content and must never be
            # echoed into a shared error response or trace payload.
            error={
                "error_code": "request_validation_error",
                "details": _safe_validation_details(exc),
            },
            trace_id=request.state.trace_id,
        ),
    )


@app.exception_handler(SQLAlchemyTimeoutError)
async def sqlalchemy_timeout_exception_handler(
    request: Request,
    exc: SQLAlchemyTimeoutError,
):
    logger.exception(
        "Database request timed out",
        extra=_exception_log_extra(request, exc),
    )
    return JSONResponse(
        status_code=504,
        content=error_response(
            code=504,
            message="数据库请求超时，请稍后重试",
            error={},
            trace_id=request.state.trace_id,
        ),
    )


@app.exception_handler(OperationalError)
async def sqlalchemy_operational_exception_handler(
    request: Request,
    exc: OperationalError,
):
    logger.exception(
        "Database service unavailable",
        extra=_exception_log_extra(request, exc),
    )
    return JSONResponse(
        status_code=503,
        content=error_response(
            code=503,
            message="数据库服务暂时不可用，请稍后重试",
            error={},
            trace_id=request.state.trace_id,
        ),
    )


@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(request: Request, exc: SQLAlchemyError):
    logger.exception(
        "Database request failed",
        extra=_exception_log_extra(request, exc),
    )
    return JSONResponse(
        status_code=503,
        content=error_response(
            code=503,
            message="数据库请求处理失败，请稍后重试",
            error={},
            trace_id=request.state.trace_id,
        ),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception(
        "Unhandled exception occurred",
        extra=_exception_log_extra(request, exc),
    )
    return JSONResponse(
        status_code=500,
        content=error_response(
            code=500,
            message="服务器内部错误",
            error={},
            trace_id=request.state.trace_id,
        ),
    )


def _exception_log_extra(request: Request, exc: Exception) -> dict[str, str]:
    return {
        "trace_id": request.state.trace_id,
        "method": request.method,
        "path": request.url.path,
        "error_type": exc.__class__.__name__,
    }


def _safe_validation_details(exc: RequestValidationError) -> list[dict[str, object]]:
    """Expose only schema locations and error kinds, never invalid input."""

    return [
        {
            "loc": [str(part) for part in detail.get("loc", ())],
            "type": str(detail.get("type", "validation_error")),
        }
        for detail in exc.errors()[:20]
    ]
