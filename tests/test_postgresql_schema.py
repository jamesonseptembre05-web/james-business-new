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
            "    price_visible INTEGER NOT NULL DEFAULT 1,\n", ""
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


if __name__ == "__main__":
    unittest.main()
