"""Public navigation and owner authentication remain safe for guests."""
import unittest
from unittest.mock import patch

import app as application


class AdministratorNavigationTests(unittest.TestCase):
    def setUp(self):
        self.previous_testing = application.app.config.get("TESTING", False)
        self.previous_csrf = application.app.config.get("WTF_CSRF_ENABLED", True)
        application.app.config["TESTING"] = True
        # These route tests focus on authentication behavior; CSRF is covered
        # by Flask-WTF and must not block the test POST before the route runs.
        application.app.config["WTF_CSRF_ENABLED"] = False
        self.client = application.app.test_client()

    def tearDown(self):
        application.app.config["TESTING"] = self.previous_testing
        application.app.config["WTF_CSRF_ENABLED"] = self.previous_csrf

    def test_guest_menu_contains_administrator_login_link(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/login"', response.data)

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


if __name__ == "__main__":
    unittest.main()
