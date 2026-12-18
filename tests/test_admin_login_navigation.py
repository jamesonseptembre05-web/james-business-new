"""Public navigation keeps a discoverable path to administrator sign-in."""
import unittest

import app as application


class AdministratorNavigationTests(unittest.TestCase):
    def test_guest_menu_contains_administrator_login_link(self):
        response = application.app.test_client().get("/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/login"', response.data)


if __name__ == "__main__":
    unittest.main()
