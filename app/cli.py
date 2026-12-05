"""运维命令行：定时任务与手工补跑都走同一入口。

退出码：0 成功；1 失败；3 已有运行在跑（本次跳过）。
"""
from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import func, select

from app.core.clock import SystemClock, parse_business_date
from app.core.config import load_settings
from app.core.logging import configure_logging
from app.db.models import OutboxEvent, RenewalTask
from app.db.session import build_session_factory, create_engine_from_settings
from app.domain.generator import RenewalTaskGenerator, summary_line
from app.domain.outbox import OutboxDispatcher


def _services(settings):
    engine = create_engine_from_settings(settings)
    factory = build_session_factory(engine)
    clock = SystemClock()
    generator = RenewalTaskGenerator(
        session_factory=factory, settings=settings, clock=clock, engine=engine
    )
    dispatcher = OutboxDispatcher(factory, settings, clock)
    return engine, factory, generator, dispatcher


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def cmd_generate(args, settings) -> int:
    business_date = (
        parse_business_date(args.business_date, settings.timezone) if args.business_date else None
    )
    engine, _, generator, _ = _services(settings)
    try:
        summary = generator.run(
            business_date, trigger=args.trigger, dry_run=args.dry_run
        )
    finally:
        engine.dispose()
    print(summary_line(summary), file=sys.stderr)
    _print(summary.as_dict())
    if summary.status == "skipped_locked":
        return 3
    return 0


def cmd_dispatch(args, settings) -> int:
    engine, _, _, dispatcher = _services(settings)
    try:
        result = dispatcher.dispatch_batch(limit=args.limit)
    finally:
        engine.dispose()
    _print(result.as_dict())
    return 0


def cmd_stats(args, settings) -> int:
    engine, factory, _, _ = _services(settings)
    try:
        with factory() as session:
            by_node = {
                f"{row.node_code}:{row.status}": row.total
                for row in session.execute(
                    select(RenewalTask.node_code, RenewalTask.status, func.count().label("total"))
                    .where(RenewalTask.deleted_at.is_(None))
                    .group_by(RenewalTask.node_code, RenewalTask.status)
                )
            }
            outbox = {
                row.status: row.total
                for row in session.execute(
                    select(OutboxEvent.status, func.count().label("total")).group_by(
                        OutboxEvent.status
                    )
                )
            }
    finally:
        engine.dispose()
    _print({"tasks": by_node, "outbox": outbox})
    return 0


def cmd_check(args, settings) -> int:
    engine, _, _, _ = _services(settings)
    try:
        with engine.connect() as conn:
            conn.execute(select(1))
    except Exception as exc:
        _print({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    finally:
        engine.dispose()
    _print({"status": "ok", "database": "ok"})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="space-renewal", description="续约待办生成 / outbox 投递")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成续约待办")
    p_gen.add_argument("--business-date", default=None, help="业务日期 YYYY-MM-DD，默认配置时区的今天")
    p_gen.add_argument("--trigger", default="scheduled", choices=["scheduled", "manual", "catch_up"])
    p_gen.add_argument("--dry-run", action="store_true", help="只统计不落库")
    p_gen.set_defaults(func=cmd_generate)

    p_disp = sub.add_parser("dispatch-outbox", help="投递 outbox 事件")
    p_disp.add_argument("--limit", type=int, default=None)
    p_disp.set_defaults(func=cmd_dispatch)

    p_stats = sub.add_parser("stats", help="打印待办与发件箱计数")
    p_stats.set_defaults(func=cmd_stats)

    p_check = sub.add_parser("check", help="数据库连通性检查")
    p_check.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings()
    except Exception as exc:
        print(json.dumps({"status": "config_error", "error": str(exc)}, ensure_ascii=False))
        return 1
    configure_logging(settings.log_level, settings.log_format)
    try:
        return args.func(args, settings)
    except Exception as exc:
        print(
            json.dumps(
                {"status": "error", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
            )
        )
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
