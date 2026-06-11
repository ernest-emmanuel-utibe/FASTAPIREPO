"""
Test suite for the mini backend.

Run with:  python -m pytest tests/ -v
"""

import hashlib
import json
import time
import unittest

from app import create_app


class BackendTestCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
        cls.client = cls.app.test_client()

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _login(self, username="admin", password="admin123") -> str:
        r = self.client.post("/auth/login",
                             json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.data)
        return json.loads(r.data)["token"]

    def _auth_headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    # ── Auth ─────────────────────────────────────────────────────────────────

    def test_login_success(self):
        token = self._login()
        self.assertIsInstance(token, str)
        self.assertEqual(token.count("."), 2)

    def test_login_bad_password(self):
        r = self.client.post("/auth/login", json={"username": "admin", "password": "wrong"})
        self.assertEqual(r.status_code, 401)

    def test_login_missing_fields(self):
        r = self.client.post("/auth/login", json={"username": "admin"})
        self.assertEqual(r.status_code, 400)

    def test_protected_without_token(self):
        r = self.client.get("/users/")
        self.assertEqual(r.status_code, 401)

    def test_protected_with_bad_token(self):
        r = self.client.get("/users/", headers={"Authorization": "Bearer bad.token.here"})
        self.assertEqual(r.status_code, 401)

    def test_api_key_auth(self):
        r = self.client.get("/users/", headers={"X-API-Key": "dev-key-1234"})
        self.assertEqual(r.status_code, 200)

    def test_api_key_invalid(self):
        r = self.client.get("/users/", headers={"X-API-Key": "not-a-real-key"})
        self.assertEqual(r.status_code, 401)

    # ── Health ───────────────────────────────────────────────────────────────

    def test_health(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        body = json.loads(r.data)
        self.assertEqual(body["status"], "ok")

    def test_readiness(self):
        r = self.client.get("/ready")
        self.assertEqual(r.status_code, 200)

    # ── Users ────────────────────────────────────────────────────────────────

    def test_list_users(self):
        token = self._login()
        r = self.client.get("/users/", headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 200)
        body = json.loads(r.data)
        self.assertIn("users", body)
        self.assertGreaterEqual(body["count"], 2)

    def test_create_user_as_admin(self):
        token = self._login("admin", "admin123")
        r = self.client.post("/users/",
                             json={"username": "bob", "email": "bob@example.com", "role": "user"},
                             headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 201)
        body = json.loads(r.data)
        self.assertEqual(body["username"], "bob")

    def test_create_user_duplicate(self):
        token = self._login("admin", "admin123")
        payload = {"username": "dupuser", "email": "dup@example.com", "role": "user"}
        self.client.post("/users/", json=payload, headers=self._auth_headers(token))
        r = self.client.post("/users/", json=payload, headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 409)

    def test_create_user_as_non_admin_forbidden(self):
        token = self._login("alice", "alice123")
        r = self.client.post("/users/",
                             json={"username": "hacker", "email": "h@x.com"},
                             headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 403)

    def test_get_nonexistent_user(self):
        token = self._login()
        r = self.client.get("/users/does-not-exist", headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 404)

    def test_delete_user(self):
        token = self._login("admin", "admin123")
        # Create then delete
        r = self.client.post("/users/",
                             json={"username": "todelete", "email": "td@example.com"},
                             headers=self._auth_headers(token))
        uid = json.loads(r.data)["id"]
        r2 = self.client.delete(f"/users/{uid}", headers=self._auth_headers(token))
        self.assertEqual(r2.status_code, 204)

    # ── Items ────────────────────────────────────────────────────────────────

    def test_create_and_list_items(self):
        token = self._login()
        # Create
        r = self.client.post("/items/",
                             json={"name": "Widget", "price": 9.99, "stock": 100},
                             headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 201)
        item_id = json.loads(r.data)["id"]
        # List
        r2 = self.client.get("/items/", headers=self._auth_headers(token))
        ids = [i["id"] for i in json.loads(r2.data)["items"]]
        self.assertIn(item_id, ids)

    def test_create_item_invalid_price(self):
        token = self._login()
        r = self.client.post("/items/",
                             json={"name": "Bad", "price": -1},
                             headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 422)

    def test_update_item(self):
        token = self._login()
        r = self.client.post("/items/",
                             json={"name": "OldName", "price": 1.0},
                             headers=self._auth_headers(token))
        item_id = json.loads(r.data)["id"]
        r2 = self.client.put(f"/items/{item_id}",
                              json={"name": "NewName"},
                              headers=self._auth_headers(token))
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(json.loads(r2.data)["name"], "NewName")

    def test_delete_item(self):
        token = self._login()
        r = self.client.post("/items/",
                             json={"name": "Disposable", "price": 0.5},
                             headers=self._auth_headers(token))
        item_id = json.loads(r.data)["id"]
        r2 = self.client.delete(f"/items/{item_id}", headers=self._auth_headers(token))
        self.assertEqual(r2.status_code, 204)

    def test_get_nonexistent_item(self):
        token = self._login()
        r = self.client.get("/items/fake-id", headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 404)

    # ── Metrics ──────────────────────────────────────────────────────────────

    def test_metrics_endpoint(self):
        r = self.client.get("/metrics")
        self.assertEqual(r.status_code, 200)
        text = r.data.decode()
        self.assertIn("http_requests_total", text)
        self.assertIn("http_request_duration_seconds", text)

    def test_trace_id_in_response(self):
        r = self.client.get("/health")
        self.assertIn("X-Trace-Id", r.headers)

    def test_trace_id_propagation(self):
        """Client-supplied trace-id must be echoed back."""
        custom = "my-trace-abc-123"
        r = self.client.get("/health", headers={"X-Trace-Id": custom})
        self.assertEqual(r.headers.get("X-Trace-Id"), custom)

    # ── Audit log ────────────────────────────────────────────────────────────

    def test_audit_log_accessible_by_admin(self):
        token = self._login("admin", "admin123")
        r = self.client.get("/audit/", headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 200)

    def test_audit_log_forbidden_for_user(self):
        token = self._login("alice", "alice123")
        r = self.client.get("/audit/", headers=self._auth_headers(token))
        self.assertEqual(r.status_code, 403)

    # ── 404 / 405 ────────────────────────────────────────────────────────────

    def test_404(self):
        r = self.client.get("/does/not/exist")
        self.assertEqual(r.status_code, 404)

    def test_405(self):
        r = self.client.delete("/health")
        self.assertEqual(r.status_code, 405)


if __name__ == "__main__":
    unittest.main(verbosity=2)
