"""
Flask middleware hooks (before_request / after_request / teardown_request).

Responsibilities:
  • Generate a unique trace-id per request and propagate it in the response header.
  • Record latency and status in both the structured log and the metrics store.
  • Clear the per-request log context after each request.
"""

import time
import uuid

from flask import Flask, g, request

from app.logger import clear_request_context, get_logger, set_request_context
from app.metrics import (
    active_requests,
    http_errors_total,
    http_request_duration_seconds,
    http_requests_total,
)

log = get_logger(__name__)

# Paths we don't need to clutter the access log with
_SILENT_PATHS = {"/health", "/metrics", "/favicon.ico"}


def register_middleware(app: Flask) -> None:

    @app.before_request
    def _before():
        g.start_time = time.perf_counter()
        g.trace_id = request.headers.get("X-Trace-Id") or str(uuid.uuid4())
        set_request_context(
            trace_id=g.trace_id,
            method=request.method,
            path=request.path,
            ip=request.remote_addr,
        )
        active_requests.inc()

    @app.after_request
    def _after(response):
        elapsed = time.perf_counter() - getattr(g, "start_time", time.perf_counter())
        status = response.status_code
        method = request.method
        endpoint = request.endpoint or request.path

        # Always attach trace id so clients can correlate
        response.headers["X-Trace-Id"] = getattr(g, "trace_id", "")

        # Metrics
        active_requests.dec()
        http_requests_total.inc(method=method, endpoint=endpoint, status_code=str(status))
        http_request_duration_seconds.observe(elapsed, method=method, endpoint=endpoint)
        if status >= 400:
            http_errors_total.inc(method=method, endpoint=endpoint, status_code=str(status))

        # Structured access log (skip noisy health/metrics probes)
        if request.path not in _SILENT_PATHS:
            log.info(
                "request completed",
                extra={
                    "status": status,
                    "duration_ms": round(elapsed * 1000, 2),
                    "bytes": response.content_length,
                },
            )
        return response

    @app.teardown_request
    def _teardown(_exc):
        active_requests.dec(amount=0)   # ensure gauge never goes negative
        clear_request_context()
