"""跑一遍真实 HTTP 联调演示并写 evidence/outbox-http-demo.txt（UTF-8）。

用法：DATABASE_URL=... python scripts/make_demo_evidence.py
演示会清空所连库中本工单 6 张表，请勿指向生产库。
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def main() -> int:
    EVIDENCE.mkdir(exist_ok=True)
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    started = datetime.now(timezone.utc)
    proc = subprocess.run(
        [sys.executable, "scripts/demo_outbox_http.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=180,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    header = [
        "# outbox 真实 HTTP 投递演示（S2-SPACE-009）",
        f"生成时间: {started.isoformat().replace('+00:00', 'Z')}",
        f"数据库: {env.get('DATABASE_URL', '未设置')}",
        "说明: 本地起 SOP 接口桩（127.0.0.1:18080），生成待办 → 投递 → 重放验证幂等",
        f"退出码: {proc.returncode}",
        "",
        "```json",
        output.rstrip(),
        "```",
        "",
    ]
    (EVIDENCE / "outbox-http-demo.txt").write_text(
        "\n".join(header), encoding="utf-8", newline="\n"
    )
    print(f"证据已写入 {EVIDENCE / 'outbox-http-demo.txt'}（退出码 {proc.returncode}）")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
