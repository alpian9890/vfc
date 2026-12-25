"""Per-command HTTP counters. No request headers, bodies, or credentials stored."""

from dataclasses import dataclass, field, replace
import threading
import time
from typing import Callable


@dataclass
class RequestMetric:
    path: str
    attempt: int
    started: float
    method: str = "GET"
    phase: str = "prepare"
    status: int | None = None
    error: str | None = None
    bytes_sent: int = 0
    bytes_received: int = 0
    encoded_body_bytes: int = 0
    decoded_body_bytes: int = 0
    ip_family: str = "unknown"
    reused: bool = False
    proxy: bool = False
    complete: bool = False
    elapsed_s: float = 0.0
    timings: dict[str, float] = field(default_factory=dict)

    def public(self) -> dict:
        return {"method": self.method, "path": self.path, "attempt": self.attempt, "phase": self.phase,
                "status": self.status, "error": self.error, "bytes_sent": self.bytes_sent,
                "bytes_received": self.bytes_received, "encoded_body_bytes": self.encoded_body_bytes,
                "decoded_body_bytes": self.decoded_body_bytes, "ip_family": self.ip_family,
                "connection_reused": self.reused, "proxy": self.proxy, "complete": self.complete,
                "elapsed_s": round(self.elapsed_s, 4),
                "timings_s": {key: round(value, 4) for key, value in self.timings.copy().items()}}


class NetworkUsage:
    def __init__(self, observer: Callable | None = None, *, clock=time.monotonic):
        self.clock, self.observer = clock, observer
        self.records: list[RequestMetric] = []
        self.logical_requests = 0
        self.backoff_s = 0.0
        self.current: RequestMetric | None = None
        self._lock = threading.RLock()

    def _notify(self, event, metric=None):
        if self.observer is not None:
            try:
                self.observer(event, metric)
            except Exception:
                pass  # presentation failure never cancels an HTTP request

    def logical(self):
        with self._lock:
            self.logical_requests += 1

    def begin(self, path, attempt):
        metric = RequestMetric(path, attempt, self.clock())
        with self._lock:
            self.records.append(metric)
            self.current = metric
        self._notify("start", metric)
        return metric

    def phase(self, metric, phase):
        with self._lock:
            metric.phase = phase

    def add(self, metric, *, sent=0, received=0, encoded=0):
        with self._lock:
            metric.bytes_sent += sent
            metric.bytes_received += received
            metric.encoded_body_bytes += encoded

    def finish(self, metric, error=None):
        with self._lock:
            metric.elapsed_s = max(0.0, self.clock() - metric.started)
            metric.error = error
            self.current = None
        self._notify("finish", metric)

    def retry(self, metric, delay, sleep):
        with self._lock:
            self.current = replace(metric, phase="retry_wait")
        self._notify("retry", metric)
        started = self.clock()
        try:
            sleep(delay)
        finally:
            with self._lock:
                self.backoff_s += max(0.0, self.clock() - started)
                self.current = None

    def live(self):
        with self._lock:
            if self.current is None:
                return None
            metric = self.current
            return {**metric.public(), "elapsed_s": max(0.0, self.clock() - metric.started)}

    def snapshot(self):
        with self._lock:
            records = [metric.public() for metric in self.records]
            return {"logical_requests": self.logical_requests, "attempts": len(records),
                    "bytes_sent": sum(row["bytes_sent"] for row in records),
                    "bytes_received": sum(row["bytes_received"] for row in records),
                    "encoded_body_bytes": sum(row["encoded_body_bytes"] for row in records),
                    "decoded_body_bytes": sum(row["decoded_body_bytes"] for row in records),
                    "elapsed_s": round(sum(row["elapsed_s"] for row in records) + self.backoff_s, 4),
                    "retry_wait_s": round(self.backoff_s, 4), "estimated": True,
                    "scope": "HTTP headers and encoded body; excludes DNS, TLS, TCP/IP and retransmissions",
                    "requests": records}
