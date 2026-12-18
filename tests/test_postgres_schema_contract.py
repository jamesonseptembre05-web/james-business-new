"""Keep the PostgreSQL DDL aligned with the application's nine-table contract."""
from pathlib import Path
import re
import unittest

from migrations.validate_sqlite_backup import EXPECTED_COLUMNS


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "migrations" / "001_initial_postgres.sql"


class PostgresSchemaContractTests(unittest.TestCase):
    def test_schema_defines_exact_application_tables_and_column_order(self):
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        definitions = re.findall(
            r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\n\);",
            schema,
            flags=re.IGNORECASE | re.DOTALL,
        )
        actual = {}
        for table_name, body in definitions:
            columns = []
            for line in body.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("--"):
                    continue
                columns.append(stripped.split()[0].rstrip(","))
            actual[table_name] = tuple(columns)

        self.assertEqual(set(actual), set(EXPECTED_COLUMNS))
        for table_name, expected_columns in EXPECTED_COLUMNS.items():
            with self.subTest(table=table_name):
                self.assertEqual(actual[table_name], expected_columns)

    def test_schema_does_not_seed_or_overwrite_business_data(self):
        schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()
        self.assertNotRegex(schema, r"\b(insert\s+into|update\s+\w+\s+set|delete\s+from)\b")


if __name__ == "__main__":
    unittest.main()
