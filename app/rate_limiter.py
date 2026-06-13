"""
Sliding-window rate limiter.

Each client IP (or API key if available) is tracked with a deque of timestamps.
On each request the deque is trimmed to the current window, then the count is
checked against the limit.

Thread-safe via a per-key lock.
"""

import threading
import time
from collections import defaultdict, deque
from functools import wraps
from typing import Callable

from flask import jsonify, request

from app.logger import get_logger
from app.metrics import rate_limit_hits_total

log = get_logger(__name__)

# ── State ────────────────────────────────────────────────────────────────────
_store: dict[str, deque] = defaultdict(deque)   # key → deque of timestamps
_store_lock = threading.Lock()


def _get_client_key() -> str:
    """Prefer the authenticated API-key header, fall back to remote IP."""
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return f"apikey:{api_key[:8]}"        # don't log the full key
    return f"ip:{request.remote_addr}"


# ── Core check ───────────────────────────────────────────────────────────────

def is_rate_limited(key: str, limit: int, window_seconds: int) -> tuple[bool, dict]:
    """
    Return (limited: bool, info: dict).
    info contains the standard RateLimit-* header values.
    """
    now = time.time()
    cutoff = now - window_seconds

    with _store_lock:
        dq = _store[key]
        # Trim expired entries
        while dq and dq[0] < cutoff:
            dq.popleft()
        count = len(dq)
        remaining = max(0, limit - count - 1)

        if count >= limit:
            reset_in = int(dq[0] + window_seconds - now) + 1 if dq else window_seconds
            return True, {"limit": limit, "remaining": 0, "reset": reset_in}

        dq.append(now)

    return False, {"limit": limit, "remaining": remaining, "reset": window_seconds}


# ── Decorator ────────────────────────────────────────────────────────────────

def rate_limit(requests_per_minute: int = 60, window_seconds: int = 60) -> Callable:
    """Decorator: limits the endpoint to *requests_per_minute* per sliding window."""

    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapper(*args, **kwargs):
            key = _get_client_key()
            endpoint = request.endpoint or "unknown"
            limited, info = is_rate_limited(key, requests_per_minute, window_seconds)

            headers = {
                "X-RateLimit-Limit": str(info["limit"]),
                "X-RateLimit-Remaining": str(info["remaining"]),
                "X-RateLimit-Reset": str(info["reset"]),
            }

            if limited:
                rate_limit_hits_total.inc(endpoint=endpoint)
                log.warning(
                    "Rate limit exceeded",
                    extra={"client": key, "endpoint": endpoint, "limit": requests_per_minute},
                )
                resp = jsonify({"error": "Too many requests", "retry_after": info["reset"]})
                resp.status_code = 429
                for h, v in headers.items():
                    resp.headers[h] = v
                return resp

            response = f(*args, **kwargs)

            # Attach headers to successful responses too
            if hasattr(response, "headers"):
                for h, v in headers.items():
                    response.headers[h] = v

            return response

        return wrapper
    return decorator
