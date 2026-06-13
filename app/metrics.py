"""
Lightweight in-process metrics engine.

Provides Counter, Gauge, and Histogram — the same primitives as Prometheus —
without any external dependency. The /metrics endpoint serialises them in the
standard Prometheus text format so they can be scraped by Prometheus, Grafana
Agent, or any compatible collector.
"""

import threading
import time
from collections import defaultdict
from typing import Any


class Counter:
    """Monotonically increasing counter."""

    def __init__(self, name: str, help_text: str, labels: list[str] | None = None):
        self.name = name
        self.help_text = help_text
        self.label_names: list[str] = labels or []
        self._values: dict[tuple, float] = defaultdict(float)
        self._lock = threading.Lock()

    def inc(self, amount: float = 1.0, **label_values: str) -> None:
        key = self._make_key(label_values)
        with self._lock:
            self._values[key] += amount

    def _make_key(self, label_values: dict) -> tuple:
        return tuple(label_values.get(n, "") for n in self.label_names)

    def collect(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"labels": dict(zip(self.label_names, k)), "value": v}
                    for k, v in self._values.items()]


class Gauge:
    """Value that can go up and down."""

    def __init__(self, name: str, help_text: str, labels: list[str] | None = None):
        self.name = name
        self.help_text = help_text
        self.label_names: list[str] = labels or []
        self._values: dict[tuple, float] = defaultdict(float)
        self._lock = threading.Lock()

    def set(self, value: float, **label_values: str) -> None:
        key = tuple(label_values.get(n, "") for n in self.label_names)
        with self._lock:
            self._values[key] = value

    def inc(self, amount: float = 1.0, **label_values: str) -> None:
        key = tuple(label_values.get(n, "") for n in self.label_names)
        with self._lock:
            self._values[key] += amount

    def dec(self, amount: float = 1.0, **label_values: str) -> None:
        self.inc(-amount, **label_values)

    def collect(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"labels": dict(zip(self.label_names, k)), "value": v}
                    for k, v in self._values.items()]


class Histogram:
    """Samples observations into configurable buckets."""

    DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

    def __init__(self, name: str, help_text: str,
                 labels: list[str] | None = None,
                 buckets: tuple[float, ...] | None = None):
        self.name = name
        self.help_text = help_text
        self.label_names: list[str] = labels or []
        self.buckets = sorted(buckets or self.DEFAULT_BUCKETS)
        self._data: dict[tuple, dict] = {}
        self._lock = threading.Lock()

    def _get_or_create(self, key: tuple) -> dict:
        if key not in self._data:
            self._data[key] = {
                "buckets": {b: 0 for b in self.buckets},
                "count": 0,
                "sum": 0.0,
            }
        return self._data[key]

    def observe(self, value: float, **label_values: str) -> None:
        key = tuple(label_values.get(n, "") for n in self.label_names)
        with self._lock:
            d = self._get_or_create(key)
            d["count"] += 1
            d["sum"] += value
            for b in self.buckets:
                if value <= b:
                    d["buckets"][b] += 1

    def collect(self) -> list[dict[str, Any]]:
        with self._lock:
            result = []
            for key, d in self._data.items():
                result.append({
                    "labels": dict(zip(self.label_names, key)),
                    "buckets": dict(d["buckets"]),
                    "count": d["count"],
                    "sum": d["sum"],
                })
            return result


class MetricsRegistry:
    """Central registry; serialises all registered metrics to Prometheus text."""

    def __init__(self):
        self._metrics: list[Counter | Gauge | Histogram] = []
        self._lock = threading.Lock()

    def register(self, metric):
        with self._lock:
            self._metrics.append(metric)
        return metric

    def _label_str(self, labels: dict) -> str:
        if not labels:
            return ""
        parts = [f'{k}="{v}"' for k, v in sorted(labels.items())]
        return "{" + ",".join(parts) + "}"

    def render_text(self) -> str:
        lines: list[str] = []
        with self._lock:
            metrics = list(self._metrics)

        for m in metrics:
            lines.append(f"# HELP {m.name} {m.help_text}")
            if isinstance(m, Counter):
                lines.append(f"# TYPE {m.name} counter")
                for s in m.collect():
                    lines.append(f"{m.name}{self._label_str(s['labels'])} {s['value']}")

            elif isinstance(m, Gauge):
                lines.append(f"# TYPE {m.name} gauge")
                for s in m.collect():
                    lines.append(f"{m.name}{self._label_str(s['labels'])} {s['value']}")

            elif isinstance(m, Histogram):
                lines.append(f"# TYPE {m.name} histogram")
                for s in m.collect():
                    lbl = s["labels"]
                    for upper, count in sorted(s["buckets"].items()):
                        bucket_lbl = {**lbl, "le": str(upper)}
                        lines.append(f"{m.name}_bucket{self._label_str(bucket_lbl)} {count}")
                    inf_lbl = {**lbl, "le": "+Inf"}
                    lines.append(f"{m.name}_bucket{self._label_str(inf_lbl)} {s['count']}")
                    lines.append(f"{m.name}_count{self._label_str(lbl)} {s['count']}")
                    lines.append(f"{m.name}_sum{self._label_str(lbl)} {s['sum']}")

        return "\n".join(lines) + "\n"


# ── Singleton registry ──────────────────────────────────────────────────────
registry = MetricsRegistry()

# ── Application-wide metrics ────────────────────────────────────────────────
http_requests_total = registry.register(Counter(
    "http_requests_total",
    "Total HTTP requests received",
    labels=["method", "endpoint", "status_code"],
))

http_request_duration_seconds = registry.register(Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    labels=["method", "endpoint"],
))

http_errors_total = registry.register(Counter(
    "http_errors_total",
    "Total HTTP errors (4xx/5xx)",
    labels=["method", "endpoint", "status_code"],
))

active_requests = registry.register(Gauge(
    "http_active_requests",
    "Number of requests currently being processed",
))

rate_limit_hits_total = registry.register(Counter(
    "rate_limit_hits_total",
    "Number of requests rejected by the rate limiter",
    labels=["endpoint"],
))

db_query_duration_seconds = registry.register(Histogram(
    "db_query_duration_seconds",
    "Database query latency in seconds",
    labels=["operation"],
    buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0),
))


class Timer:
    """Context-manager / decorator for timing code blocks and recording to a Histogram."""

    def __init__(self, histogram: Histogram, **label_values: str):
        self._histogram = histogram
        self._labels = label_values
        self._start: float = 0.0

    def __enter__(self):
        self._start = time.perf_counter()
        return self

    def __exit__(self, *_):
        elapsed = time.perf_counter() - self._start
        self._histogram.observe(elapsed, **self._labels)
