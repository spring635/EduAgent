from typing import Any


class AppException(Exception):
    def __init__(
        self,
        code: int = 400,
        message: str = "请求失败",
        error: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.error = error
        super().__init__(message)
