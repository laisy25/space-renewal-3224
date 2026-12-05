"""依赖注入：应用上下文与内部调用鉴权。"""
from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Header, Request
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import AuthError
from app.core.metrics import Metrics


@dataclass
class AppContext:
    settings: Settings
    engine: object
    session_factory: sessionmaker[Session]
    clock: Clock
    metrics: Metrics


def get_context(request: Request) -> AppContext:
    return request.app.state.ctx


def require_internal_token(
    request: Request,
    x_internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
) -> None:
    expected = get_context(request).settings.internal_api_token
    if not x_internal_token or not expected:
        raise AuthError("缺少内部调用令牌")
    if not hmac.compare_digest(x_internal_token, expected):
        raise AuthError("内部调用令牌不正确")
