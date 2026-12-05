"""配置只从环境变量读取；缺项/非法值在启动时一次性报全，避免半可用状态。"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.errors import ConfigError

_ALLOWED_DB_PREFIXES = (
    "postgresql+psycopg://",
    "postgresql+psycopg2://",
    "postgresql://",
)
_SQLITE_PREFIXES = ("sqlite+pysqlite://", "sqlite://")
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_WEAK_TOKENS = {"", "change-me", "changeme", "secret", "token", "dev-only-sop-token"}
_SECRET_FIELD_NAMES = {
    "internal_api_token",
    "sop_api_token",
    "database_url",
}


class _Problems(list):
    def add(self, text: str) -> None:
        self.append(text)


def _text(env: Mapping[str, str], name: str, default: str | None) -> str:
    raw = env.get(name)
    if raw is None or not raw.strip():
        if default is None:
            raise ConfigError(f"缺少必填环境变量 {name}")
        return default
    return raw.strip()


def _int(
    env: Mapping[str, str],
    name: str,
    default: int,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    problems: _Problems | None = None,
) -> int:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        if problems is not None:
            problems.add(f"{name} 必须是整数，收到 {raw!r}")
            return default
        raise ConfigError(f"{name} 必须是整数，收到 {raw!r}") from None
    if minimum is not None and value < minimum:
        if problems is not None:
            problems.add(f"{name}={value} 小于下限 {minimum}")
            return default
        raise ConfigError(f"{name}={value} 小于下限 {minimum}")
    if maximum is not None and value > maximum:
        if problems is not None:
            problems.add(f"{name}={value} 大于上限 {maximum}")
            return default
        raise ConfigError(f"{name}={value} 大于上限 {maximum}")
    return value


def _float(
    env: Mapping[str, str],
    name: str,
    default: float,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    problems: _Problems | None = None,
) -> float:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except ValueError:
        if problems is not None:
            problems.add(f"{name} 必须是数字，收到 {raw!r}")
            return default
        raise ConfigError(f"{name} 必须是数字，收到 {raw!r}") from None
    if minimum is not None and value < minimum:
        if problems is not None:
            problems.add(f"{name}={value} 小于下限 {minimum}")
            return default
        raise ConfigError(f"{name}={value} 小于下限 {minimum}")
    if maximum is not None and value > maximum:
        if problems is not None:
            problems.add(f"{name}={value} 大于上限 {maximum}")
            return default
        raise ConfigError(f"{name}={value} 大于上限 {maximum}")
    return value


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """运行时配置。密钥字段不参与 repr，避免日志泄漏。"""

    app_env: str = "dev"
    database_url: str = field(repr=False, default="")
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_echo: bool = False
    internal_api_token: str = field(repr=False, default="")
    timezone: str = "Asia/Shanghai"
    run_at_local: str = "02:10"
    catch_up_days: int = 3
    lease_batch_size: int = 500
    lock_key: int = 7310045001
    backfill_window_days: int = 7
    outbox_max_attempts: int = 6
    outbox_backoff_base_seconds: int = 30
    outbox_backoff_max_seconds: int = 3600
    outbox_batch_size: int = 100
    sop_base_url: str = "http://127.0.0.1:8080"
    sop_todo_path: str = "/internal/todos"
    sop_api_token: str = field(repr=False, default="")
    sop_timeout_seconds: float = 5.0
    sop_source_system: str = "space-platform"
    log_level: str = "INFO"
    log_format: str = "json"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def is_production(self) -> bool:
        return self.app_env in {"prod", "production"}

    def summary(self) -> dict:
        """可安全写日志的配置快照。"""
        return {
            "app_env": self.app_env,
            "timezone": self.timezone,
            "run_at_local": self.run_at_local,
            "catch_up_days": self.catch_up_days,
            "lease_batch_size": self.lease_batch_size,
            "backfill_window_days": self.backfill_window_days,
            "outbox_max_attempts": self.outbox_max_attempts,
            "outbox_batch_size": self.outbox_batch_size,
            "sop_base_url": self.sop_base_url,
            "sop_todo_path": self.sop_todo_path,
            "sop_source_system": self.sop_source_system,
            "log_level": self.log_level,
            "database_dialect": self.database_url.split(":", 1)[0],
        }


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """从环境变量构造配置；所有问题一次性抛出。"""
    env = dict(os.environ if env is None else env)
    problems = _Problems()

    app_env = _text(env, "APP_ENV", "dev").lower()
    if app_env not in {"dev", "test", "staging", "prod", "production"}:
        problems.add(f"APP_ENV 非法: {app_env!r}")

    database_url = (env.get("DATABASE_URL") or "").strip()
    if not database_url:
        problems.add("缺少必填环境变量 DATABASE_URL")
    if not database_url.startswith(_ALLOWED_DB_PREFIXES + _SQLITE_PREFIXES):
        problems.add(
            "DATABASE_URL 必须以 postgresql+psycopg:// 开头"
            "（仅 test 环境允许 sqlite+pysqlite://）"
        )
    elif app_env not in {"dev", "test"} and database_url.startswith(_SQLITE_PREFIXES):
        problems.add("非 dev/test 环境禁止使用 SQLite")

    internal_api_token = (env.get("INTERNAL_API_TOKEN") or "").strip()
    if internal_api_token in _WEAK_TOKENS:
        problems.add("INTERNAL_API_TOKEN 不能为空或使用示例值")
    elif app_env in {"prod", "production"} and len(internal_api_token) < 32:
        problems.add("生产环境 INTERNAL_API_TOKEN 至少 32 字符")

    timezone_name = _text(env, "RENEWAL_TIMEZONE", "Asia/Shanghai")
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        problems.add(f"RENEWAL_TIMEZONE 不是合法 IANA 时区: {timezone_name!r}")

    run_at_local = _text(env, "RENEWAL_RUN_AT_LOCAL", "02:10")
    if not _HHMM.match(run_at_local):
        problems.add(f"RENEWAL_RUN_AT_LOCAL 必须是 HH:MM（24 小时制），收到 {run_at_local!r}")

    sop_base_url = _text(env, "SOP_BASE_URL", "http://127.0.0.1:8080")
    if not sop_base_url.startswith(("http://", "https://")):
        problems.add("SOP_BASE_URL 必须以 http:// 或 https:// 开头")
    elif "@" in sop_base_url.split("://", 1)[1].split("/", 1)[0]:
        problems.add("SOP_BASE_URL 不允许内嵌账号密码")

    sop_todo_path = _text(env, "SOP_TODO_PATH", "/internal/todos")
    if not sop_todo_path.startswith("/"):
        problems.add("SOP_TODO_PATH 必须以 / 开头")

    catch_up_days = _int(env, "RENEWAL_CATCH_UP_DAYS", 3, minimum=0, maximum=14, problems=problems)
    lease_batch_size = _int(env, "RENEWAL_LEASE_BATCH_SIZE", 500, minimum=1, maximum=5000, problems=problems)
    backfill_window_days = _int(env, "RENEWAL_BACKFILL_WINDOW_DAYS", 7, minimum=0, maximum=90, problems=problems)
    outbox_max_attempts = _int(env, "OUTBOX_MAX_ATTEMPTS", 6, minimum=1, maximum=20, problems=problems)
    backoff_base = _int(env, "OUTBOX_BACKOFF_BASE_SECONDS", 30, minimum=1, maximum=3600, problems=problems)
    backoff_max = _int(env, "OUTBOX_BACKOFF_MAX_SECONDS", 3600, minimum=1, maximum=86400, problems=problems)
    if backoff_max < backoff_base:
        problems.add("OUTBOX_BACKOFF_MAX_SECONDS 不能小于 OUTBOX_BACKOFF_BASE_SECONDS")
    outbox_batch_size = _int(env, "OUTBOX_BATCH_SIZE", 100, minimum=1, maximum=1000, problems=problems)
    db_pool_size = _int(env, "DB_POOL_SIZE", 5, minimum=1, maximum=50, problems=problems)
    db_max_overflow = _int(env, "DB_MAX_OVERFLOW", 10, minimum=0, maximum=100, problems=problems)
    lock_key = _int(env, "RENEWAL_LOCK_KEY", 7310045001, minimum=1, maximum=2**62, problems=problems)
    sop_timeout = _float(env, "SOP_TIMEOUT_SECONDS", 5.0, minimum=0.5, maximum=60.0, problems=problems)
    log_level = _text(env, "LOG_LEVEL", "INFO").upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        problems.add(f"LOG_LEVEL 非法: {log_level!r}")
    log_format = _text(env, "LOG_FORMAT", "json").lower()
    if log_format not in {"json", "text"}:
        problems.add(f"LOG_FORMAT 非法: {log_format!r}")

    if problems:
        raise ConfigError("配置校验失败：" + "；".join(problems))

    return Settings(
        app_env=app_env,
        database_url=database_url,
        db_pool_size=db_pool_size,
        db_max_overflow=db_max_overflow,
        db_echo=_bool(env, "DB_ECHO", False),
        internal_api_token=internal_api_token,
        timezone=timezone_name,
        run_at_local=run_at_local,
        catch_up_days=catch_up_days,
        lease_batch_size=lease_batch_size,
        lock_key=lock_key,
        backfill_window_days=backfill_window_days,
        outbox_max_attempts=outbox_max_attempts,
        outbox_backoff_base_seconds=backoff_base,
        outbox_backoff_max_seconds=backoff_max,
        outbox_batch_size=outbox_batch_size,
        sop_base_url=sop_base_url,
        sop_todo_path=sop_todo_path,
        sop_api_token=_text(env, "SOP_API_TOKEN", "unset"),
        sop_timeout_seconds=sop_timeout,
        sop_source_system=_text(env, "SOP_SOURCE_SYSTEM", "space-platform"),
        log_level=log_level,
        log_format=log_format,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
