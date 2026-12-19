"""Public navigation hides Admin while direct authenticated access remains protected."""
import unittest
from unittest.mock import patch

import app as application


class AdministratorNavigationTests(unittest.TestCase):
    def setUp(self):
        self.previous_testing = application.app.config.get("TESTING", False)
        self.previous_csrf = application.app.config.get("WTF_CSRF_ENABLED", True)
        application.app.config["TESTING"] = True
        application.app.config["WTF_CSRF_ENABLED"] = False
        self.client = application.app.test_client()

    def tearDown(self):
        application.app.config["TESTING"] = self.previous_testing
        application.app.config["WTF_CSRF_ENABLED"] = self.previous_csrf

    def test_guest_public_menu_does_not_expose_admin_or_login(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'href="/login"', response.data)
        self.assertNotIn(b'href="/admin"', response.data)

    def test_owner_cannot_log_in_when_admin_password_is_unset(self):
        with patch.object(application, "ADMIN_PASSWORD", ""):
            response = self.client.post(
                "/login",
                data={"username": "directeur", "password": "any-value"},
            )
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as session:
            self.assertNotIn("admin", session)

    def test_owner_can_log_in_with_configured_admin_password(self):
        with patch.object(application, "ADMIN_PASSWORD", "test-only-secret"):
            response = self.client.post(
                "/login",
                data={"username": "directeur", "password": "test-only-secret"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin")
        with self.client.session_transaction() as session:
            self.assertTrue(session["admin"])
            self.assertEqual(session["role"], "owner")

    def test_direct_admin_url_rejects_guest(self):
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_existing_valid_owner_session_can_open_admin_directly(self):
        with self.client.session_transaction() as session:
            now = application.datetime.now(application.timezone.utc).timestamp()
            session.update({
                "admin": True,
                "role": "owner",
                "authenticated_at": now,
                "last_activity_at": now,
            })
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
