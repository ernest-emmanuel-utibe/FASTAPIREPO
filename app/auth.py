"""
Lightweight auth layer.

Two modes:
  1. API-key   – X-API-Key header, validated against a hashed store.
  2. Bearer    – HMAC-SHA256 signed token (same idea as JWT, no external deps).

Token format  (base64url parts joined with '.'):
  header.payload.signature
  header  = {"alg":"HS256","typ":"TOKEN"}
  payload = {"sub": user_id, "role": role, "iat": epoch, "exp": epoch}
"""

import base64
import hashlib
import hmac
import json
import time
from functools import wraps
from typing import Callable

from flask import current_app, g, jsonify, request

from app.logger import get_logger, set_request_context

log = get_logger(__name__)

# ── Helpers ─────────────────────────────────────────────────────────────────

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(s: str) -> bytes:
    padding = 4 - len(s) % 4
    return base64.urlsafe_b64decode(s + "=" * (padding % 4))


# ── Token creation & validation ─────────────────────────────────────────────

def create_token(user_id: str, role: str = "user", ttl: int = 3600) -> str:
    """Return a signed token valid for *ttl* seconds."""
    secret: str = current_app.config["SECRET_KEY"]
    now = int(time.time())
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "TOKEN"}).encode())
    payload = _b64url_encode(json.dumps({
        "sub": user_id,
        "role": role,
        "iat": now,
        "exp": now + ttl,
    }).encode())
    sig_input = f"{header}.{payload}".encode()
    signature = _b64url_encode(
        hmac.new(secret.encode(), sig_input, hashlib.sha256).digest()
    )
    return f"{header}.{payload}.{signature}"


def _verify_token(token: str) -> dict | None:
    """Return payload dict on success, None on failure."""
    secret: str = current_app.config["SECRET_KEY"]
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
    except ValueError:
        return None

    expected_sig = _b64url_encode(
        hmac.new(
            secret.encode(),
            f"{header_b64}.{payload_b64}".encode(),
            hashlib.sha256,
        ).digest()
    )
    if not hmac.compare_digest(expected_sig, sig_b64):
        return None

    payload = json.loads(_b64url_decode(payload_b64))
    if payload.get("exp", 0) < time.time():
        return None          # expired
    return payload


# ── API-key store (in-memory; swap for DB in production) ────────────────────

def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# Pre-seeded demo keys  { hashed_key: {"name": ..., "role": ...} }
_API_KEY_STORE: dict[str, dict] = {
    _hash_key("dev-key-1234"): {"name": "dev-client",   "role": "admin"},
    _hash_key("readonly-key"): {"name": "read-client",  "role": "reader"},
}


def _authenticate_api_key(raw_key: str) -> dict | None:
    return _API_KEY_STORE.get(_hash_key(raw_key))


# ── Decorators ───────────────────────────────────────────────────────────────

def require_auth(f: Callable) -> Callable:
    """Accepts either a valid Bearer token OR a valid X-API-Key header."""

    @wraps(f)
    def wrapper(*args, **kwargs):
        auth_header: str = request.headers.get("Authorization", "")
        api_key: str = request.headers.get("X-API-Key", "")

        if auth_header.startswith("Bearer "):
            payload = _verify_token(auth_header[7:])
            if payload is None:
                log.warning("Invalid or expired token", extra={"ip": request.remote_addr})
                return jsonify({"error": "Invalid or expired token"}), 401
            g.current_user = {"id": payload["sub"], "role": payload["role"]}
            set_request_context(user_id=payload["sub"], user_role=payload["role"])

        elif api_key:
            info = _authenticate_api_key(api_key)
            if info is None:
                log.warning("Invalid API key", extra={"ip": request.remote_addr})
                return jsonify({"error": "Invalid API key"}), 401
            g.current_user = {"id": info["name"], "role": info["role"]}
            set_request_context(user_id=info["name"], user_role=info["role"])

        else:
            return jsonify({"error": "Authentication required"}), 401

        return f(*args, **kwargs)

    return wrapper


def require_role(*roles: str) -> Callable:
    """Must be stacked *inside* @require_auth."""

    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapper(*args, **kwargs):
            user = getattr(g, "current_user", {})
            if user.get("role") not in roles:
                log.warning(
                    "Forbidden – insufficient role",
                    extra={"required": roles, "actual": user.get("role")},
                )
                return jsonify({"error": "Forbidden"}), 403
            return f(*args, **kwargs)
        return wrapper
    return decorator
