from typing import Any


def success_response(
    data: Any = None,
    message: str = "success",
    code: int = 200,
    trace_id: str | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "data": {} if data is None else data,
        "trace_id": trace_id,
    }


def error_response(
    code: int = 400,
    message: str = "参数错误",
    error: Any = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "error": {} if error is None else error,
        "trace_id": trace_id,
    }
