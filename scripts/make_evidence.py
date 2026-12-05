"""跑一遍测试并生成 evidence/tests.txt（UTF-8，无 BOM），供验收与 PR 附件使用。

用法：python scripts/make_evidence.py
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def _db_facts() -> tuple[str, str]:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return ("未设置 DATABASE_URL", "unknown")
    try:
        from sqlalchemy import create_engine, text

        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version()")).scalar_one()
            revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        engine.dispose()
        return (version, revision)
    except Exception as exc:  # 证据脚本本身不能因数据库挂了而失败
        return (f"数据库不可用: {type(exc).__name__}: {exc}", "unknown")


def main() -> int:
    EVIDENCE.mkdir(exist_ok=True)
    version, revision = _db_facts()
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    started = datetime.now(timezone.utc)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    output = (proc.stdout or "") + (proc.stderr or "")
    header = [
        "# 续约待办生成 · 测试证据（S2-SPACE-009）",
        f"生成时间: {started.isoformat().replace('+00:00', 'Z')}",
        f"平台: {platform.platform()}",
        f"Python: {sys.version.split()[0]}",
        f"数据库: {version}",
        f"Alembic revision: {revision}",
        "命令: python -m pytest",
        f"退出码: {proc.returncode} | 耗时: {elapsed:.1f}s",
        "",
        "```",
        output.rstrip(),
        "```",
        "",
    ]
    text_out = "\n".join(header)
    (EVIDENCE / "tests.txt").write_text(text_out, encoding="utf-8", newline="\n")
    summary = [line for line in output.splitlines() if " passed" in line or " failed" in line]
    print("\n".join(summary[-3:]) or "未找到 pytest 汇总行")
    print(f"证据已写入 {EVIDENCE / 'tests.txt'}（退出码 {proc.returncode}）")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
