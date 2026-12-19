"""Manager routes reject unauthenticated users and non-manager roles."""
import unittest
from unittest.mock import patch

import app as application


class ManagerAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.previous_testing = application.app.config.get("TESTING", False)
        self.previous_csrf = application.app.config.get("WTF_CSRF_ENABLED", True)
        application.app.config["TESTING"] = True
        application.app.config["WTF_CSRF_ENABLED"] = False
        self.client = application.app.test_client()
        # /responsab uses the staff cookie, unlike the default Flask test session path.
        self.cookie_patch = patch.object(application.RoleScopedSessionInterface, "get_cookie_name", return_value="james_business_staff_session")
        self.cookie_patch.start()
        self.active_patch = patch.object(application, "account_is_active", return_value=True)
        self.active_patch.start()

    def tearDown(self):
        self.active_patch.stop()
        self.cookie_patch.stop()
        application.app.config["TESTING"] = self.previous_testing
        application.app.config["WTF_CSRF_ENABLED"] = self.previous_csrf

    def set_session(self, **values):
        with self.client.session_transaction() as session:
            session.clear()
            session.update(values)

    def test_guest_cannot_access_manager_dashboard(self):
        response = self.client.get("/responsab")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/responsab/login", response.headers["Location"])

    def test_employee_cannot_access_manager_dashboard_or_actions(self):
        self.set_session(admin=True, role="employee", user_id=41,
                         department="Sales", authenticated_at=1)
        response = self.client.get("/responsab")
        self.assertEqual(response.status_code, 403)

        response = self.client.post("/responsab/staff", data={})
        self.assertEqual(response.status_code, 403)

    def test_owner_and_codirector_cannot_use_manager_actions(self):
        for role in ("owner", "codirector"):
            with self.subTest(role=role):
                self.set_session(admin=True, role=role, authenticated_at=1)
                response = self.client.post("/responsab/tasks", data={})
                self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
