"""统一错误类型：API 层与 CLI 共用，错误码稳定可检索。"""
from __future__ import annotations


class AppError(RuntimeError):
    """所有业务/配置错误的基类。"""

    code = "internal_error"
    http_status = 500

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}

    def as_dict(self) -> dict:
        body = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return body


class ConfigError(AppError):
    """环境变量缺失或不合法：启动即失败，不允许带病运行。"""

    code = "config_error"
    http_status = 500


class NotFoundError(AppError):
    code = "not_found"
    http_status = 404


class ValidationError(AppError):
    code = "validation_error"
    http_status = 422


class AuthError(AppError):
    code = "unauthorized"
    http_status = 401


class LockUnavailableError(AppError):
    """分布式锁未拿到：不重试、不生成，交给下一次调度。"""

    code = "run_locked"
    http_status = 409
