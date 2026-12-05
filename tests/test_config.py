"""配置：只读环境变量、启动即校验、密钥不进日志。"""
from __future__ import annotations

import pytest

from app.core.config import load_settings
from app.core.errors import ConfigError
from tests.support import make_settings


def test_settings_read_from_env():
    settings = make_settings()
    assert settings.app_env == "test"
    assert settings.timezone == "Asia/Shanghai"
    assert settings.run_at_local == "02:10"
    assert settings.catch_up_days == 0
    assert settings.sop_todo_path == "/internal/todos"


def test_missing_database_url_raises():
    with pytest.raises(ConfigError) as error:
        load_settings({"APP_ENV": "test", "INTERNAL_API_TOKEN": "x" * 40})
    assert "DATABASE_URL" in str(error.value)


def test_short_prod_token_rejected():
    with pytest.raises(ConfigError) as error:
        load_settings(
            {
                "APP_ENV": "prod",
                "DATABASE_URL": "postgresql+psycopg://user@127.0.0.1:5432/db",
                "INTERNAL_API_TOKEN": "short-token",
            }
        )
    assert "INTERNAL_API_TOKEN" in str(error.value)


def test_example_token_rejected():
    with pytest.raises(ConfigError):
        load_settings(
            {
                "APP_ENV": "dev",
                "DATABASE_URL": "postgresql+psycopg://user@127.0.0.1:5432/db",
                "INTERNAL_API_TOKEN": "change-me",
            }
        )


def test_repr_masks_secrets():
    settings = make_settings()
    rendered = repr(settings)
    assert settings.internal_api_token not in rendered
    assert settings.sop_api_token not in rendered
    assert "postgresql+psycopg" not in rendered


def test_summary_has_no_secrets():
    settings = make_settings()
    summary = settings.summary()
    text = str(summary)
    assert settings.internal_api_token not in text
    assert settings.sop_api_token not in text
    assert settings.database_url not in text


def test_invalid_timezone_rejected():
    with pytest.raises(ConfigError) as error:
        make_settings(RENEWAL_TIMEZONE="Mars/Olympus")
    assert "RENEWAL_TIMEZONE" in str(error.value)


def test_invalid_run_at_rejected():
    with pytest.raises(ConfigError):
        make_settings(RENEWAL_RUN_AT_LOCAL="2:10 PM")


@pytest.mark.parametrize("value", ["-1", "15", "abc"])
def test_catch_up_bounds(value):
    with pytest.raises(ConfigError):
        make_settings(RENEWAL_CATCH_UP_DAYS=value)


def test_sop_base_url_with_credentials_rejected():
    with pytest.raises(ConfigError):
        make_settings(SOP_BASE_URL="http://user:pass@sop.internal:8080")


def test_backoff_max_must_not_be_less_than_base():
    with pytest.raises(ConfigError):
        make_settings(OUTBOX_BACKOFF_BASE_SECONDS=60, OUTBOX_BACKOFF_MAX_SECONDS=10)
