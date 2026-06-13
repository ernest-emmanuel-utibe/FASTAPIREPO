"""
All route blueprints.

Routes:
  /auth          login → token
  /users         CRUD (admin-gated writes)
  /items         CRUD with rate-limiting
  /health        liveness + readiness
  /metrics       Prometheus text format
  /audit         audit log (admin only)
"""

import time
import uuid

from flask import Blueprint, g, jsonify, request

from app.auth import create_token, require_auth, require_role
from app.database import audit, execute, fetch_all, fetch_one
from app.logger import get_logger
from app.metrics import registry
from app.rate_limiter import rate_limit

log = get_logger(__name__)

# ════════════════════════════════════════════════════════════════════════════
# Auth
# ════════════════════════════════════════════════════════════════════════════
auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

# Demo credential store  {username: (hashed_password, role)}
# In production, store bcrypt hashes in the DB.
import hashlib

_DEMO_CREDS = {
    "admin": (hashlib.sha256(b"admin123").hexdigest(), "admin"),
    "alice": (hashlib.sha256(b"alice123").hexdigest(), "user"),
}


@auth_bp.post("/login")
def login():
    """Exchange username+password for a signed bearer token."""
    body = request.get_json(silent=True) or {}
    username = body.get("username", "").strip()
    password = body.get("password", "")

    if not username or not password:
        return jsonify({"error": "username and password required"}), 400

    expected = _DEMO_CREDS.get(username)
    if not expected:
        return jsonify({"error": "Invalid credentials"}), 401

    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    if pw_hash != expected[0]:
        return jsonify({"error": "Invalid credentials"}), 401

    user = fetch_one("SELECT id FROM users WHERE username=?", (username,))
    if not user:
        return jsonify({"error": "User not found in DB"}), 404

    token = create_token(user_id=user["id"], role=expected[1])
    log.info("User logged in", extra={"username": username})
    return jsonify({"token": token, "token_type": "Bearer", "expires_in": 3600})


# ════════════════════════════════════════════════════════════════════════════
# Users
# ════════════════════════════════════════════════════════════════════════════
users_bp = Blueprint("users", __name__, url_prefix="/users")


@users_bp.get("/")
@require_auth
def list_users():
    rows = fetch_all("SELECT id,username,email,role,created_at FROM users ORDER BY created_at")
    return jsonify({"users": rows, "count": len(rows)})


@users_bp.get("/<user_id>")
@require_auth
def get_user(user_id: str):
    row = fetch_one("SELECT id,username,email,role,created_at FROM users WHERE id=?", (user_id,))
    if not row:
        return jsonify({"error": "User not found"}), 404
    return jsonify(row)


@users_bp.post("/")
@require_auth
@require_role("admin")
def create_user():
    body = request.get_json(silent=True) or {}
    username = body.get("username", "").strip()
    email = body.get("email", "").strip()
    role = body.get("role", "user")

    if not username or not email:
        return jsonify({"error": "username and email are required"}), 422

    if role not in ("admin", "user", "reader"):
        return jsonify({"error": "role must be admin|user|reader"}), 422

    new_id = f"u-{uuid.uuid4().hex[:8]}"
    now = int(time.time())
    try:
        execute(
            "INSERT INTO users (id,username,email,role,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            (new_id, username, email, role, now, now),
        )
    except Exception as exc:
        if "UNIQUE" in str(exc):
            return jsonify({"error": "username or email already exists"}), 409
        raise

    audit(g.current_user["id"], "create_user", "users", new_id, username, request.remote_addr)
    log.info("User created", extra={"new_user": new_id})
    return jsonify({"id": new_id, "username": username, "email": email, "role": role}), 201


@users_bp.delete("/<user_id>")
@require_auth
@require_role("admin")
def delete_user(user_id: str):
    row = fetch_one("SELECT id FROM users WHERE id=?", (user_id,))
    if not row:
        return jsonify({"error": "User not found"}), 404
    execute("DELETE FROM users WHERE id=?", (user_id,))
    audit(g.current_user["id"], "delete_user", "users", user_id, "", request.remote_addr)
    return "", 204


# ════════════════════════════════════════════════════════════════════════════
# Items  (rate-limited)
# ════════════════════════════════════════════════════════════════════════════
items_bp = Blueprint("items", __name__, url_prefix="/items")


@items_bp.get("/")
@require_auth
@rate_limit(requests_per_minute=30)
def list_items():
    rows = fetch_all(
        "SELECT i.id,i.name,i.description,i.price,i.stock,i.owner_id,i.created_at "
        "FROM items i ORDER BY i.created_at DESC"
    )
    return jsonify({"items": rows, "count": len(rows)})


@items_bp.get("/<item_id>")
@require_auth
@rate_limit(requests_per_minute=60)
def get_item(item_id: str):
    row = fetch_one("SELECT * FROM items WHERE id=?", (item_id,))
    if not row:
        return jsonify({"error": "Item not found"}), 404
    return jsonify(row)


@items_bp.post("/")
@require_auth
@rate_limit(requests_per_minute=10)
def create_item():
    body = request.get_json(silent=True) or {}
    name = body.get("name", "").strip()
    price = body.get("price")
    stock = body.get("stock", 0)
    description = body.get("description", "")

    if not name:
        return jsonify({"error": "name is required"}), 422
    if price is None or not isinstance(price, (int, float)) or price < 0:
        return jsonify({"error": "price must be a non-negative number"}), 422

    new_id = f"item-{uuid.uuid4().hex[:8]}"
    now = int(time.time())
    execute(
        "INSERT INTO items (id,name,description,price,stock,owner_id,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (new_id, name, description, float(price), int(stock), g.current_user["id"], now, now),
    )
    audit(g.current_user["id"], "create_item", "items", new_id, name, request.remote_addr)
    return jsonify({"id": new_id, "name": name, "price": price, "stock": stock}), 201


@items_bp.put("/<item_id>")
@require_auth
@rate_limit(requests_per_minute=20)
def update_item(item_id: str):
    row = fetch_one("SELECT * FROM items WHERE id=?", (item_id,))
    if not row:
        return jsonify({"error": "Item not found"}), 404

    # Only owner or admin may update
    if row["owner_id"] != g.current_user["id"] and g.current_user["role"] != "admin":
        return jsonify({"error": "Forbidden"}), 403

    body = request.get_json(silent=True) or {}
    name = body.get("name", row["name"])
    description = body.get("description", row["description"])
    price = body.get("price", row["price"])
    stock = body.get("stock", row["stock"])

    execute(
        "UPDATE items SET name=?,description=?,price=?,stock=?,updated_at=? WHERE id=?",
        (name, description, float(price), int(stock), int(time.time()), item_id),
    )
    return jsonify(fetch_one("SELECT * FROM items WHERE id=?", (item_id,)))


@items_bp.delete("/<item_id>")
@require_auth
def delete_item(item_id: str):
    row = fetch_one("SELECT * FROM items WHERE id=?", (item_id,))
    if not row:
        return jsonify({"error": "Item not found"}), 404
    if row["owner_id"] != g.current_user["id"] and g.current_user["role"] != "admin":
        return jsonify({"error": "Forbidden"}), 403
    execute("DELETE FROM items WHERE id=?", (item_id,))
    audit(g.current_user["id"], "delete_item", "items", item_id, "", request.remote_addr)
    return "", 204


# ════════════════════════════════════════════════════════════════════════════
# Health
# ════════════════════════════════════════════════════════════════════════════
health_bp = Blueprint("health", __name__)


@health_bp.get("/health")
def health():
    """Liveness probe – always 200 if the process is alive."""
    return jsonify({"status": "ok", "ts": int(time.time())})


@health_bp.get("/ready")
def ready():
    """Readiness probe – checks DB connectivity."""
    try:
        fetch_one("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False

    status = "ready" if db_ok else "degraded"
    code = 200 if db_ok else 503
    return jsonify({"status": status, "db": db_ok}), code


# ════════════════════════════════════════════════════════════════════════════
# Metrics endpoint
# ════════════════════════════════════════════════════════════════════════════
metrics_bp = Blueprint("metrics_endpoint", __name__)


@metrics_bp.get("/metrics")
def metrics():
    """Prometheus-compatible scrape endpoint."""
    from flask import Response
    return Response(registry.render_text(), content_type="text/plain; version=0.0.4")


# ════════════════════════════════════════════════════════════════════════════
# Audit log
# ════════════════════════════════════════════════════════════════════════════
audit_bp = Blueprint("audit", __name__, url_prefix="/audit")


@audit_bp.get("/")
@require_auth
@require_role("admin")
def get_audit_log():
    limit = min(int(request.args.get("limit", 50)), 500)
    rows = fetch_all(
        "SELECT * FROM audit_log ORDER BY ts DESC LIMIT ?", (limit,)
    )
    return jsonify({"entries": rows, "count": len(rows)})
