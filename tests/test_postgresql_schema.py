import re
import unittest
from pathlib import Path

from scripts.validate_postgresql_schema import validate


SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "postgresql"
    / "001_initial_schema.sql"
)


class PostgreSQLSchemaValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = SCHEMA_PATH.read_text(encoding="utf-8")

    def test_repository_schema_passes_static_validation(self):
        self.assertEqual(validate(self.schema), [])

    def test_detects_missing_required_column(self):
        broken = self.schema.replace(
            "    price_visible INTEGER NOT NULL DEFAULT 1\n", ""
        )
        errors = validate(broken)
        self.assertTrue(any("products missing columns: price_visible" in e for e in errors))

    def test_detects_missing_table(self):
        broken = self.schema.replace("CREATE TABLE IF NOT EXISTS team_members (", "CREATE TABLE team_members (")
        errors = validate(broken)
        self.assertTrue(any("Missing CREATE TABLE for team_members" in e for e in errors))

    def test_rejects_sqlite_only_syntax(self):
        broken = self.schema.replace("COMMIT;", "PRAGMA foreign_keys=ON;\nCOMMIT;")
        errors = validate(broken)
        self.assertTrue(any("SQLite-only syntax found: pragma " in e for e in errors))

    def test_requires_transaction_wrapper(self):
        broken = self.schema.replace("BEGIN;", "-- transaction removed")
        errors = validate(broken)
        self.assertTrue(any("explicit transaction" in e for e in errors))

    def test_preserves_nullable_columns_from_sqlite_schema(self):
        nullable_columns = {
            "products": {"category", "description", "image", "visible"},
            "special_gallery": {"description", "event_date", "created_at"},
            "orders": {"status", "created_at", "proof_image", "color", "customer_message",
                       "payer_name", "payer_phone", "receipt_token", "whatsapp",
                       "discovery_source", "testimonial", "would_recommend",
                       "delivered_by", "delivered_at"},
            "team_members": {"bio", "image"},
            "staff_accounts": {"created_at", "password_changed_at"},
            "staff_tasks": {"description", "due_date", "created_at"},
            "staff_notifications": {"task_id", "created_at"},
        }
        for table, columns in nullable_columns.items():
            with self.subTest(table=table):
                match = re.search(
                    rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\);",
                    self.schema,
                    re.S | re.I,
                )
                self.assertIsNotNone(match)
                declarations = {
                    line.strip().split()[0].lower(): line.strip().upper()
                    for line in match.group(1).splitlines()
                    if line.strip() and not line.strip().startswith(("FOREIGN KEY", "CHECK"))
                }
                for column in columns:
                    with self.subTest(column=column):
                        self.assertIn(column, declarations)
                        self.assertNotIn("NOT NULL", declarations[column])

    def test_preserves_sqlite_text_timestamp_representation(self):
        timestamp_tables = (
            "special_gallery", "product_media", "orders",
            "staff_accounts", "staff_tasks", "staff_notifications",
        )
        for table in timestamp_tables:
            with self.subTest(table=table):
                match = re.search(
                    rf"CREATE TABLE IF NOT EXISTS {table} \\((.*?)\\n\\);",
                    self.schema,
                    re.S | re.I,
                )
                self.assertIsNotNone(match)
                self.assertRegex(
                    match.group(1),
                    r"(?im)^\\s*created_at\\s+TEXT\\s+DEFAULT\\s+CURRENT_TIMESTAMP\\s*,?\\s*$",
                )


if __name__ == "__main__":
    unittest.main()
