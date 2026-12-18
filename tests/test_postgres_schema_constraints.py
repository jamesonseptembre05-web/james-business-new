"""Verify critical PostgreSQL relationships and constraints in the migration DDL."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = (ROOT / "migrations" / "001_initial_postgres.sql").read_text(encoding="utf-8").lower()


class PostgresSchemaConstraintTests(unittest.TestCase):
    def test_product_media_references_products(self):
        self.assertRegex(
            SCHEMA,
            r"product_id\s+bigint\s+not\s+null\s+references\s+products\s*\(id\)",
        )

    def test_staff_tasks_reference_staff_accounts(self):
        self.assertRegex(
            SCHEMA,
            r"assigned_to\s+bigint\s+not\s+null\s+references\s+staff_accounts\s*\(id\)",
        )

    def test_staff_notifications_reference_staff_accounts(self):
        self.assertRegex(
            SCHEMA,
            r"staff_id\s+bigint\s+not\s+null\s+references\s+staff_accounts\s*\(id\)",
        )

    def test_staff_roles_are_restricted_to_supported_values(self):
        self.assertRegex(
            SCHEMA,
            r"role\s+text\s+not\s+null\s+check\s*\(role\s+in\s*\('codirector',\s*'manager',\s*'employee'\)\)",
        )

    def test_media_types_are_restricted_to_supported_values(self):
        self.assertRegex(
            SCHEMA,
            r"media_type\s+text\s+not\s+null\s+check\s*\(media_type\s+in\s*\('image',\s*'video',\s*'video_link'\)\)",
        )


if __name__ == "__main__":
    unittest.main()
