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


    def test_operational_indexes_are_present(self):
        expected_indexes = (
            "idx_product_media_product_sort",
            "idx_staff_tasks_assigned_status",
            "idx_staff_notifications_staff",
            "idx_orders_receipt_token",
        )
        for index_name in expected_indexes:
            with self.subTest(index=index_name):
                self.assertRegex(
                    SCHEMA,
                    rf"create\\s+index\\s+if\\s+not\\s+exists\\s+{index_name}\\b",
                )

    def test_staff_usernames_are_unique(self):
        self.assertRegex(
            SCHEMA,
            r"username\\s+text\\s+not\\s+null\\s+unique",
        )

    def test_media_types_are_restricted_to_supported_values(self):
        self.assertRegex(
            SCHEMA,
            r"media_type\s+text\s+not\s+null\s+check\s*\(media_type\s+in\s*\('image',\s*'video',\s*'video_link'\)\)",
        )


if __name__ == "__main__":
    unittest.main()
