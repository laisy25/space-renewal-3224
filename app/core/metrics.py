"""极简 Prometheus 指标：不引第三方 SDK，文本格式直接输出。"""
from __future__ import annotations

import threading
from collections import defaultdict


def _labels(pairs: dict[str, str] | None) -> str:
    if not pairs:
        return ""
    inner = ",".join(f'{k}="{v}"' for k, v in sorted(pairs.items()))
    return "{" + inner + "}"


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, str], float] = defaultdict(float)

    def inc(self, name: str, labels: dict[str, str] | None = None, value: float = 1.0) -> None:
        with self._lock:
            self._counters[(name, _labels(labels))] += value

    def get(self, name: str, labels: dict[str, str] | None = None) -> float:
        with self._lock:
            return self._counters.get((name, _labels(labels)), 0.0)

    def render(self) -> str:
        lines: list[str] = []
        with self._lock:
            for (name, label_text), value in sorted(self._counters.items()):
                number = int(value) if float(value).is_integer() else value
                lines.append(f"{name}{label_text} {number}")
        return "\n".join(lines) + ("\n" if lines else "")
