"""
Database layer using SQLite with a thread-local connection pool.

Swap the _get_connection() implementation for psycopg2 / pymysql / etc.
to point at a real database — the rest of the code is identical.
"""

import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Generator

from app.logger import get_logger
from app.metrics import Timer, db_query_duration_seconds

log = get_logger(__name__)

# ── Thread-local connection pool ─────────────────────────────────────────────
_local = threading.local()
_DB_PATH = ":memory:"       # Use a file path (e.g. "data.db") for persistence


def _get_connection() -> sqlite3.Connection:
    if not getattr(_local, "conn", None):
        _local.conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
        _local.conn.row_factory = sqlite3.Row          # rows behave like dicts
        _local.conn.execute("PRAGMA journal_mode=WAL")  # better concurrency
        _local.conn.execute("PRAGMA foreign_keys=ON")
    return _local.conn


@contextmanager
def get_db() -> Generator[sqlite3.Connection, None, None]:
    conn = _get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# ── Schema bootstrap ─────────────────────────────────────────────────────────

def init_db() -> None:
    """Create tables if they don't exist and seed demo data."""
    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id          TEXT PRIMARY KEY,
                username    TEXT UNIQUE NOT NULL,
                email       TEXT UNIQUE NOT NULL,
                role        TEXT NOT NULL DEFAULT 'user',
                created_at  INTEGER NOT NULL,
                updated_at  INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS items (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                description TEXT,
                price       REAL NOT NULL,
                stock       INTEGER NOT NULL DEFAULT 0,
                owner_id    TEXT NOT NULL REFERENCES users(id),
                created_at  INTEGER NOT NULL,
                updated_at  INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     TEXT,
                action      TEXT NOT NULL,
                resource    TEXT,
                resource_id TEXT,
                detail      TEXT,
                ip          TEXT,
                ts          INTEGER NOT NULL
            );
        """)
        # Seed a demo admin user
        now = int(time.time())
        conn.execute("""
            INSERT OR IGNORE INTO users (id, username, email, role, created_at, updated_at)
            VALUES ('u-admin-001', 'admin', 'admin@example.com', 'admin', ?, ?)
        """, (now, now))
        conn.execute("""
            INSERT OR IGNORE INTO users (id, username, email, role, created_at, updated_at)
            VALUES ('u-user-001', 'alice', 'alice@example.com', 'user', ?, ?)
        """, (now, now))
    log.info("Database initialised")


# ── Query helpers ─────────────────────────────────────────────────────────────

def fetch_one(sql: str, params: tuple = ()) -> dict | None:
    with Timer(db_query_duration_seconds, operation="select"):
        with get_db() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None


def fetch_all(sql: str, params: tuple = ()) -> list[dict]:
    with Timer(db_query_duration_seconds, operation="select"):
        with get_db() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]


def execute(sql: str, params: tuple = ()) -> int:
    """Run INSERT/UPDATE/DELETE; returns lastrowid."""
    with Timer(db_query_duration_seconds, operation="write"):
        with get_db() as conn:
            cur = conn.execute(sql, params)
            return cur.lastrowid


# ── Audit logging ─────────────────────────────────────────────────────────────

def audit(user_id: str | None, action: str, resource: str = "",
          resource_id: str = "", detail: str = "", ip: str = "") -> None:
    execute(
        "INSERT INTO audit_log (user_id,action,resource,resource_id,detail,ip,ts) "
        "VALUES (?,?,?,?,?,?,?)",
        (user_id, action, resource, resource_id, detail, ip, int(time.time())),
    )
