"""Health endpoint checks use SQL shared by SQLite and PostgreSQL."""
import sqlite3
import unittest
from unittest.mock import patch

import app as application


REQUIRED_TABLES = (
    "products", "special_gallery", "product_media", "orders",
    "settings", "team_members", "staff_accounts", "staff_tasks",
    "staff_notifications", "staff_task_reports",
)


class HealthEndpointPortabilityTests(unittest.TestCase):
    def _database(self, omit=None):
        connection = sqlite3.connect(":memory:")
        for table in REQUIRED_TABLES:
            if table != omit:
                connection.execute(f"CREATE TABLE {table} (id INTEGER)")
        return connection

    def test_health_returns_ok_when_all_required_tables_are_queryable(self):
        connection = self._database()
        try:
            with patch.object(application, "connect", return_value=connection):
                response = application.app.test_client().get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {"status": "ok"})
        finally:
            connection.close()

    def test_health_returns_not_ready_when_a_required_table_is_missing(self):
        connection = self._database(omit="staff_notifications")
        try:
            with patch.object(application, "connect", return_value=connection):
                response = application.app.test_client().get("/health")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.get_json()["database"], "not_ready")
        finally:
            connection.close()

    def test_health_returns_unavailable_when_database_connection_fails(self):
        with patch.object(
            application, "connect", side_effect=sqlite3.OperationalError("offline")
        ):
            response = application.app.test_client().get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {
            "status": "error", "database": "unavailable"
        })


if __name__ == "__main__":
    unittest.main()
