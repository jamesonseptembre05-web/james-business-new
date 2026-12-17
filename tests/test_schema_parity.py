import unittest
from pathlib import Path

from scripts.validate_schema_parity import (
    APP,
    POSTGRES_SCHEMA,
    compare_schema_columns,
    extract_sqlite_schema,
    validate,
)


class SchemaParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_source = APP.read_text(encoding="utf-8")
        cls.pg_sql = POSTGRES_SCHEMA.read_text(encoding="utf-8")

    def test_current_sqlite_and_postgresql_columns_match(self):
        self.assertEqual(validate(self.app_source, self.pg_sql), [])

    def test_incremental_sqlite_columns_are_included(self):
        schema = extract_sqlite_schema(self.app_source)
        self.assertIn("price_visible", schema["products"])
        self.assertIn("payment_status", schema["orders"])
        self.assertIn("password_changed_at", schema["staff_accounts"])

    def test_detects_missing_postgresql_column(self):
        sqlite = {"products": {"id", "name"}}
        postgres = {"products": {"id"}}
        errors = compare_schema_columns(sqlite, postgres)
        self.assertTrue(any("PostgreSQL missing SQLite columns: name" in item for item in errors))

    def test_detects_extra_postgresql_column(self):
        sqlite = {"products": {"id"}}
        postgres = {"products": {"id", "unexpected"}}
        errors = compare_schema_columns(sqlite, postgres)
        self.assertTrue(any("PostgreSQL has columns absent from SQLite: unexpected" in item for item in errors))

    def test_detects_missing_table_definition(self):
        broken = self.pg_sql.replace("CREATE TABLE IF NOT EXISTS orders (", "CREATE TABLE orders (")
        errors = validate(self.app_source, broken)
        self.assertTrue(any("PostgreSQL CREATE TABLE missing for orders" in item for item in errors))


if __name__ == "__main__":
    unittest.main()
