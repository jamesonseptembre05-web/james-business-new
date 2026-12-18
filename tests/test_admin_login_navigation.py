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
            self.assertTrue(session["admin_entry_ticket"])

    def test_opening_admin_requires_a_fresh_login_each_time(self):
        with patch.object(application, "ADMIN_PASSWORD", "test-only-secret"):
            login_response = self.client.post(
                "/login",
                data={"username": "directeur", "password": "test-only-secret"},
            )
        self.assertEqual(login_response.status_code, 302)

        # The successful login grants one dashboard entry.
        first_dashboard = self.client.get("/admin")
        self.assertEqual(first_dashboard.status_code, 200)

        # A remembered session cannot reopen the admin dashboard.
        second_dashboard = self.client.get("/admin")
        self.assertEqual(second_dashboard.status_code, 302)
        self.assertIn("/login", second_dashboard.headers["Location"])

    def test_existing_session_without_fresh_login_ticket_is_rejected(self):
        with self.client.session_transaction() as session:
            session.update({
                "admin": True,
                "role": "owner",
                "authenticated_at": application.datetime.now(
                    application.timezone.utc
                ).timestamp(),
            })
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])


if __name__ == "__main__":
    unittest.main()
