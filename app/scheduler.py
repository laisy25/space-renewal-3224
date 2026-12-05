"""常驻调度器（不依赖外部调度框架）：每天到点生成，再按间隔清发件箱。

容器化部署优先用 Kubernetes CronJob（见 deploy/k8s）；这个进程用于单机/虚拟机常驻。
"""
from __future__ import annotations

import signal
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.clock import SystemClock, to_local
from app.core.config import Settings, load_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import build_session_factory, create_engine_from_settings
from app.domain.generator import RenewalTaskGenerator, summary_line
from app.domain.outbox import OutboxDispatcher

logger = get_logger("app.scheduler")


@dataclass
class SchedulePlan:
    next_generate_at: datetime
    next_dispatch_at: datetime


def parse_hhmm(text: str) -> tuple[int, int]:
    hour, minute = text.split(":")
    return int(hour), int(minute)


def next_daily_run(now_local: datetime, run_at_local: str) -> datetime:
    hour, minute = parse_hhmm(run_at_local)
    candidate = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now_local:
        candidate = candidate + timedelta(days=1)
    return candidate


class SchedulerLoop:
    def __init__(self, settings: Settings, *, clock=None, sleep=time.sleep) -> None:
        self._settings = settings
        self._clock = clock or SystemClock()
        self._sleep = sleep
        self._stop = threading.Event()

    def request_stop(self) -> None:
        self._stop.set()

    def _local_now(self) -> datetime:
        return to_local(self._clock.now(), self._settings.timezone)

    def run_forever(self, *, dispatch_interval_minutes: int = 15) -> None:
        engine = create_engine_from_settings(self._settings)
        factory = build_session_factory(engine)
        generator = RenewalTaskGenerator(
            session_factory=factory,
            settings=self._settings,
            clock=self._clock,
            engine=engine,
        )
        dispatcher = OutboxDispatcher(factory, self._settings, self._clock)
        next_generate = next_daily_run(self._local_now(), self._settings.run_at_local)
        next_dispatch = self._local_now()
        logger.info(
            "scheduler.started",
            extra={
                "next_generate_at": next_generate.isoformat(),
                "dispatch_interval_minutes": dispatch_interval_minutes,
            },
        )
        try:
            while not self._stop.is_set():
                local_now = self._local_now()
                if local_now >= next_generate:
                    logger.info("scheduler.generate.begin")
                    try:
                        summary = generator.run(dry_run=False)
                        logger.info("scheduler.generate.done", extra=summary.as_dict())
                    except Exception:
                        logger.exception("scheduler.generate.failed")
                    next_generate = next_daily_run(local_now, self._settings.run_at_local)
                if local_now >= next_dispatch:
                    try:
                        result = dispatcher.dispatch_batch()
                        if result.sent or result.retried or result.dead:
                            logger.info(
                                "scheduler.dispatch",
                                extra={"sent": result.sent, "retried": result.retried, "dead": result.dead},
                            )
                    except Exception:
                        logger.exception("scheduler.dispatch.failed")
                    next_dispatch = local_now + timedelta(minutes=dispatch_interval_minutes)
                wait_seconds = max(
                    1.0,
                    min(
                        (next_generate - local_now).total_seconds(),
                        (next_dispatch - local_now).total_seconds(),
                        60.0,
                    ),
                )
                self._stop.wait(timeout=wait_seconds)
        finally:
            engine.dispose()
            logger.info("scheduler.stopped")


def main(argv: list[str] | None = None) -> int:
    settings = load_settings()
    configure_logging(settings.log_level, settings.log_format)
    loop = SchedulerLoop(settings)

    def _handle(signum, frame):  # pragma: no cover - 信号路径
        logger.info("scheduler.stop_signal", extra={"signal": signum})
        loop.request_stop()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle)
            except (ValueError, OSError):
                pass
    logger.info("scheduler.config", extra=settings.summary())
    loop.run_forever()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
