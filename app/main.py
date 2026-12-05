"""FastAPI 应用工厂。配置只在创建应用时读取，测试可整体替换。"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine

from app import SERVICE_NAME, __version__
from app.api.deps import AppContext
from app.api.routes import router
from app.core.clock import Clock, SystemClock
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger
from app.core.metrics import Metrics
from app.db.session import build_session_factory, create_engine_from_settings

logger = get_logger("app.main")


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    session_factory=None,
    clock: Clock | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    own_engine = engine is None
    if engine is None:
        engine = create_engine_from_settings(settings)
    factory = session_factory or build_session_factory(engine)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        session_factory=factory,
        clock=clock or SystemClock(),
        metrics=Metrics(),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("api.startup", extra={"service": SERVICE_NAME, "version": __version__})
        logger.info("api.config", extra=settings.summary())
        try:
            yield
        finally:
            if own_engine:
                engine.dispose()
            logger.info("api.shutdown")

    application = FastAPI(
        title="会员空间平台 · 续约任务生成服务",
        version=__version__,
        description="工单 S2-SPACE-009：到期前 60/30 天续约待办生成、幂等与 outbox 投递。",
        lifespan=lifespan,
    )
    application.state.ctx = ctx
    application.include_router(router)

    @application.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        if exc.http_status >= 500:
            logger.error("api.error", extra={"code": exc.code, "detail": exc.message})
        else:
            logger.warning("api.rejected", extra={"code": exc.code, "detail": exc.message})
        return JSONResponse(status_code=exc.http_status, content={"error": exc.as_dict()})

    @application.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "请求参数校验失败",
                    "details": jsonable_encoder(exc.errors()),
                }
            },
        )

    return application


def main() -> None:  # pragma: no cover - 仅供 uvicorn --factory 之外的直接调用
    import uvicorn

    logging.getLogger(__name__).info("starting %s", SERVICE_NAME)
    uvicorn.run(create_app(), host="0.0.0.0", port=8080)
