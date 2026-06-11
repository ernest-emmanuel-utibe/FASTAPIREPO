"""
Application factory.
"""

import os

from flask import Flask, jsonify

from app.database import init_db
from app.logger import get_logger, setup_logging
from app.middleware import register_middleware
from app.routes import (
    audit_bp,
    auth_bp,
    health_bp,
    items_bp,
    metrics_bp,
    users_bp,
)

log = get_logger(__name__)


def create_app(config: dict | None = None) -> Flask:
    # ── Logging first so every subsequent call is captured ───────────────────
    setup_logging(
        level=os.getenv("LOG_LEVEL", "INFO"),
        log_file=os.getenv("LOG_FILE"),   # optional: set LOG_FILE=logs/app.log
    )

    app = Flask(__name__)

    # ── Config ────────────────────────────────────────────────────────────────
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-secret-change-in-production")
    app.config["ENV"] = os.getenv("FLASK_ENV", "production")
    if config:
        app.config.update(config)

    # ── Middleware ────────────────────────────────────────────────────────────
    register_middleware(app)

    # ── Blueprints ────────────────────────────────────────────────────────────
    for bp in (health_bp, metrics_bp, auth_bp, users_bp, items_bp, audit_bp):
        app.register_blueprint(bp)

    # ── Global error handlers ─────────────────────────────────────────────────
    @app.errorhandler(404)
    def not_found(_e):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_e):
        return jsonify({"error": "Method not allowed"}), 405

    @app.errorhandler(Exception)
    def unhandled(exc):
        log.exception("Unhandled exception", exc_info=exc)
        return jsonify({"error": "Internal server error"}), 500

    # ── Database ──────────────────────────────────────────────────────────────
    with app.app_context():
        init_db()

    log.info("Application started", extra={"env": app.config["ENV"]})
    return app
