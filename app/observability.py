"""Privacy-safe structured logging and dependency-free Prometheus metrics."""
import json
import logging
import threading
import time
from collections import defaultdict
from contextvars import ContextVar

request_id: ContextVar[str] = ContextVar("request_id", default="-")
logger = logging.getLogger("privazip")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)


def log_event(event: str, **fields: object) -> None:
    # Never pass message text, model content, tokens, or telemetry payloads here.
    logger.info(json.dumps({"event": event, "request_id": request_id.get(), **fields}, default=str))


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)

    def inc(self, name: str, **labels: str) -> None:
        with self._lock:
            self._counters[(name, tuple(sorted(labels.items())))] += 1

    def render(self) -> str:
        lines = []
        with self._lock:
            values = list(self._counters.items())
        for (name, labels), value in values:
            suffix = "{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}" if labels else ""
            lines.append(f"{name}{suffix} {value:g}")
        return "\n".join(lines) + "\n"


metrics = Metrics()
