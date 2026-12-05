"""命令行入口：运维脚本可用、退出码可判定。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["APP_ENV"] = "test"
    env["INTERNAL_API_TOKEN"] = "test-internal-token-0123456789abcdef"
    return env


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "app.cli", *args],
        cwd=ROOT,
        env=_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def test_cli_check_reports_ok():
    result = _run(["check"])
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1])["status"] == "ok"


def test_cli_generate_dry_run():
    result = _run(["generate", "--business-date", "2026-03-02", "--dry-run"])
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["status"] == "dry_run"
    assert payload["business_date"] == "2026-03-02"
    assert "renewal_run status=dry_run" in result.stderr


def test_cli_generate_creates_task(seed, factory):
    from tests.support import list_tasks

    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    result = _run(["generate", "--business-date", "2026-03-02"])

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["tasks_created"] == 1
    assert len(list_tasks(factory)) == 1
