"""时钟抽象：生产用系统时钟，测试用冻结时钟，业务日期按配置时区折算。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Protocol
from zoneinfo import ZoneInfo


class Clock(Protocol):
    def now(self) -> datetime:
        """返回带时区的当前时刻（UTC）。"""


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass
class FrozenClock:
    """冻结时钟：测试里显式推进时间，不依赖真实等待。"""

    moment: datetime
    _advances: list[timedelta] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if self.moment.tzinfo is None:
            raise ValueError("FrozenClock 需要带时区的时刻")
        self.moment = self.moment.astimezone(timezone.utc)

    def now(self) -> datetime:
        return self.moment

    def advance(self, *, days: float = 0, hours: float = 0, minutes: float = 0, seconds: float = 0) -> datetime:
        delta = timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
        if delta < timedelta(0):
            raise ValueError("时钟只能向前推进")
        self._advances.append(delta)
        self.moment = self.moment + delta
        return self.moment

    def set(self, moment: datetime) -> datetime:
        if moment.tzinfo is None:
            raise ValueError("FrozenClock 需要带时区的时刻")
        self.moment = moment.astimezone(timezone.utc)
        return self.moment


def tzinfo_of(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def to_local(moment: datetime, tz_name: str) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(tzinfo_of(tz_name))


def local_date(moment: datetime, tz_name: str) -> date:
    """业务日期 = 配置时区（默认 Asia/Shanghai）的日历日。"""
    return to_local(moment, tz_name).date()


def add_days(day: date, days: int) -> date:
    return day + timedelta(days=days)


def days_between(earlier: date, later: date) -> int:
    return (later - earlier).days


def parse_business_date(value: str | date | datetime, tz_name: str) -> date:
    """接受 date / ISO 日期字符串 / 带时区 datetime，统一折算成业务日期。"""
    if isinstance(value, datetime):
        return local_date(value, tz_name)
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"business_date 必须是 YYYY-MM-DD，收到 {value!r}") from exc


def iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
