"""Co-director accounts land in their own protected task workspace."""
import unittest
from unittest.mock import MagicMock, patch

import app as application


class CoDirectorWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.previous_testing = application.app.config.get("TESTING", False)
        self.previous_csrf = application.app.config.get("WTF_CSRF_ENABLED", True)
        application.app.config["TESTING"] = True
        application.app.config["WTF_CSRF_ENABLED"] = False
        self.client = application.app.test_client()
        self.active_patch = patch.object(application, "account_is_active", return_value=True)
        self.active_patch.start()

    def tearDown(self):
        self.active_patch.stop()
        application.app.config["TESTING"] = self.previous_testing
        application.app.config["WTF_CSRF_ENABLED"] = self.previous_csrf

    def set_session(self, **values):
        # Create the same path-scoped cookie the real co-director login sets.
        with patch.object(application.RoleScopedSessionInterface, "get_cookie_name",
                          return_value="james_business_codirector_session"):
            with patch.object(application.RoleScopedSessionInterface, "get_cookie_path",
                              return_value="/ko-direktris"):
                with self.client.session_transaction() as session:
                    session.clear()
                    session.update(values)

    def test_codirector_cannot_open_owner_admin_dashboard(self):
        self.set_session(admin=True, role="codirector", user_id=27,
                         authenticated_at=1)
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])
        self.assertIn("/admin", response.headers["Location"])

    def test_codirector_session_cookie_is_scoped_to_private_workspace(self):
        self.set_session(admin=True, role="codirector", user_id=27,
                         authenticated_at=1)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'href="/admin"', response.data)

    def test_owner_session_does_not_block_codirector_workspace(self):
        with self.client.session_transaction() as owner_session:
            owner_session.update({"admin": True, "role": "owner", "authenticated_at": 1})
        response = self.client.get("/ko-direktris")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/ko-direktris/login", response.headers["Location"])
        self.assertEqual(self.client.get("/admin").status_code, 200)

    def test_codirector_workspace_shows_only_own_tasks(self):
        self.set_session(admin=True, role="codirector", user_id=27,
                         full_name="Ko-direktris", authenticated_at=1)
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.__exit__.return_value = False
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        connection.execute.return_value = cursor
        with patch.object(application, "connect", return_value=connection):
            response = self.client.get("/ko-direktris")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Travay yo ba ou".encode(), response.data)
        self.assertGreaterEqual(connection.execute.call_count, 5)
        self.assertIn("WHERE assigned_to=?", connection.execute.call_args_list[0].args[0])
        self.assertEqual(connection.execute.call_args_list[0].args[1], (27,))
        self.assertIn("WHERE staff_id=?", connection.execute.call_args_list[1].args[0])
        self.assertEqual(connection.execute.call_args_list[1].args[1], (27,))


if __name__ == "__main__":
    unittest.main()
