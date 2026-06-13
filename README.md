# Mini Production-Ready Python Backend

A fully self-contained REST API built with **Flask** and Python's standard library.
Zero external monitoring dependencies — everything (logging, metrics, auth, rate-limiting)
is implemented from scratch so you can see exactly how it works and adapt it to any stack.

---

## Project Structure

```
backend/
├── app/
│   ├── __init__.py       # Application factory
│   ├── auth.py           # Bearer token + API-key authentication
│   ├── database.py       # SQLite layer (swap for PostgreSQL trivially)
│   ├── logger.py         # Structured JSON logger with request context
│   ├── metrics.py        # Prometheus-compatible Counter / Gauge / Histogram
│   ├── middleware.py     # Tracing, timing, access log, metrics hooks
│   ├── rate_limiter.py   # Sliding-window rate limiter
│   └── routes.py         # All API blueprints
├── tests/
│   └── test_backend.py   # 27 tests covering auth, CRUD, metrics, tracing
├── main.py               # Entrypoint
└── requirements.txt
```

---

## Quick Start

```bash
# Install dependencies
pip install flask gunicorn

# Run (dev)
python main.py

# Run (production – 4 workers)
gunicorn -w 4 -b 0.0.0.0:8000 main:app
```

---

## API Reference

### Auth
| Method | Path | Description |
|--------|------|-------------|
| POST | `/auth/login` | Returns a signed bearer token |

**Demo credentials**
| Username | Password | Role |
|----------|----------|------|
| admin | admin123 | admin |
| alice | alice123 | user |

**Demo API keys** (pass in `X-API-Key` header)
| Key | Role |
|-----|------|
| `dev-key-1234` | admin |
| `readonly-key` | reader |

### Users  `/users/`
| Method | Path | Auth | Role |
|--------|------|------|------|
| GET | `/users/` | ✅ | any |
| GET | `/users/<id>` | ✅ | any |
| POST | `/users/` | ✅ | admin |
| DELETE | `/users/<id>` | ✅ | admin |

### Items  `/items/`
| Method | Path | Auth | Rate limit |
|--------|------|------|-----------|
| GET | `/items/` | ✅ | 30/min |
| GET | `/items/<id>` | ✅ | 60/min |
| POST | `/items/` | ✅ | 10/min |
| PUT | `/items/<id>` | ✅ | 20/min |
| DELETE | `/items/<id>` | ✅ | — |

### Observability
| Method | Path | Description |
|--------|------|-------------|
| GET | `/health` | Liveness probe |
| GET | `/ready` | Readiness probe (checks DB) |
| GET | `/metrics` | Prometheus scrape endpoint |
| GET | `/audit/` | Audit log (admin only) |

---

## Monitoring & Logging

### Structured JSON Logs

Every log line is a single JSON object — ready for Datadog, ELK, Loki, or CloudWatch.

```json
{
  "timestamp": "2026-06-11T08:10:18.436631+00:00",
  "level": "info",
  "logger": "app.middleware",
  "message": "request completed",
  "trace_id": "8eb6ba88-1eb7-4b64-8fa5-5e6a5dad7f88",
  "method": "GET",
  "path": "/items/",
  "ip": "127.0.0.1",
  "user_id": "u-admin-001",
  "user_role": "admin",
  "status": 200,
  "duration_ms": 1.42
}
```

**Environment variables**
```bash
LOG_LEVEL=DEBUG          # default: INFO
LOG_FILE=logs/app.log    # optional file output (rotating, 10MB × 5)
```

### Prometheus Metrics (`/metrics`)

```
# HELP http_requests_total Total HTTP requests received
# TYPE http_requests_total counter
http_requests_total{endpoint="items",method="GET",status_code="200"} 42

# HELP http_request_duration_seconds HTTP request latency in seconds
# TYPE http_request_duration_seconds histogram
http_request_duration_seconds_bucket{endpoint="items",le="0.005",method="GET"} 38
...

# HELP http_active_requests Number of requests currently being processed
# TYPE http_active_requests gauge
http_active_requests 1
```

Metric types implemented: **Counter**, **Gauge**, **Histogram** — all with label support
and thread-safe accumulation.

### Distributed Tracing

Every request gets a `trace_id` (UUID). Pass `X-Trace-Id` to propagate your own ID
across services. The ID appears in every log line and is echoed in the response header.

---

## Security Features

| Feature | Implementation |
|---------|---------------|
| HMAC-SHA256 signed tokens | No JWT library needed |
| API-key auth | SHA-256 hashed key store |
| Role-based access control | `@require_role("admin")` decorator |
| Sliding-window rate limiter | Per-IP and per-API-key |
| Audit log | All write operations recorded |
| Global error handler | Unhandled exceptions → 500 + structured log |

---

## Running Tests

```bash
python -m unittest tests/test_backend.py -v
# Ran 27 tests in 0.050s — OK
```

---

## Extending to Production

| Concern | Swap |
|---------|------|
| Database | Replace `database.py` `_get_connection()` with psycopg2 / asyncpg |
| Password hashing | Replace SHA-256 in `routes.py` with `passlib[bcrypt]` |
| Metrics export | Point Prometheus at `/metrics`, or push to Datadog via `prometheus_client` |
| Log aggregation | Set `LOG_FILE` and ship with Filebeat / Fluentd |
| Secrets | Read `SECRET_KEY` from AWS Secrets Manager / Vault |
