"""常驻调度器的时间计算：下一次执行时刻不依赖进程时区。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.scheduler import next_daily_run, parse_hhmm

TZ = ZoneInfo("Asia/Shanghai")


def test_parse_hhmm():
    assert parse_hhmm("02:10") == (2, 10)
    assert parse_hhmm("23:59") == (23, 59)
    assert parse_hhmm("00:00") == (0, 0)


def test_next_daily_run_today_when_before_time():
    now = datetime(2026, 3, 2, 1, 0, tzinfo=TZ)
    assert next_daily_run(now, "02:10") == datetime(2026, 3, 2, 2, 10, tzinfo=TZ)


def test_next_daily_run_tomorrow_when_after_time():
    now = datetime(2026, 3, 2, 3, 0, tzinfo=TZ)
    assert next_daily_run(now, "02:10") == datetime(2026, 3, 3, 2, 10, tzinfo=TZ)


def test_next_daily_run_across_month_boundary():
    now = datetime(2026, 1, 31, 23, 0, tzinfo=TZ)
    assert next_daily_run(now, "02:10") == datetime(2026, 2, 1, 2, 10, tzinfo=TZ)
