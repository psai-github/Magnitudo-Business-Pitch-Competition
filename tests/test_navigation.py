"""Role-aware homepage and account navigation tests (no live Firebase calls)."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import app as site


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.client = site.app.test_client()

    def sign_in(self, role):
        with self.client.session_transaction() as session:
            session["user"] = {
                "uid": "test-user", "name": "Test User",
                "email": "test@example.com", "role": role,
                "email_verified": True,
            }

    def test_guest_sees_public_homepage(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"submit-trigger", response.data)
        self.assertNotIn(b'id="portalLoading"', response.data)
        self.assertNotIn(b'id="adminStats"', response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_participant_sees_pitch_dashboard_at_root(self):
        self.sign_in("participant")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="portalLoading"', response.data)
        self.assertNotIn(b"submit-trigger", response.data)
        self.assertNotIn(b'id="adminStats"', response.data)
        self.assertIn(b'href="/" role="menuitem">My Account', response.data)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)

    def test_admin_account_and_legacy_links_stay_in_admin_dashboard(self):
        self.sign_in("admin")
        for path in ("/", "/portal", "/admin", "/login"):
            with self.subTest(path=path):
                response = self.client.get(path, follow_redirects=True)
                self.assertEqual(response.request.path, "/")
                self.assertIn(b'id="adminStats"', response.data)
                self.assertNotIn(b'id="portalLoading"', response.data)
                self.assertNotIn(b"submit-trigger", response.data)
                self.assertIn(b'href="/" role="menuitem">My Account', response.data)

    def test_legacy_participant_routes_return_to_own_dashboard(self):
        self.sign_in("participant")
        for path in ("/portal", "/admin", "/login"):
            response = self.client.get(path, follow_redirects=True)
            self.assertEqual(response.request.path, "/")
            self.assertIn(b'id="portalLoading"', response.data)
            self.assertNotIn(b'id="adminStats"', response.data)

    def test_signed_in_users_cannot_start_signup_again(self):
        self.sign_in("admin")
        for path in ("/api/auth/send-signup-code", "/api/auth/verify-signup-code"):
            self.assertEqual(self.client.post(path, json={}).status_code, 409)

    def test_logout_form_returns_to_guest_home(self):
        self.sign_in("admin")
        self.assertIn(b'action="/logout"', self.client.get("/").data)
        response = self.client.post("/logout", follow_redirects=True)
        self.assertEqual(response.request.path, "/")
        self.assertIn(b"submit-trigger", response.data)
        self.assertNotIn(b'id="adminStats"', response.data)
        with self.client.session_transaction() as session:
            self.assertNotIn("user", session)

    def test_login_redirects_to_root_for_both_roles(self):
        auth = MagicMock()
        for role in ("participant", "admin"):
            auth.verify_id_token.return_value = {
                "uid": "test-user", "email": "test@example.com", "name": "Test User",
                "email_verified": True, "admin": role == "admin",
            }
            db = MagicMock()
            db.collection.return_value.document.return_value.get.return_value = SimpleNamespace(exists=False)
            with patch.multiple(site, firebase_admin_ready=True, firebase_auth=auth, db=db):
                response = self.client.post("/api/auth/session", json={"idToken": "test-token"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["role"], role)
                self.assertEqual(response.json["redirect"], "/")


if __name__ == "__main__":
    unittest.main()
