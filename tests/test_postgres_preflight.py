"""Tests for the read-only live PostgreSQL schema preflight."""
import unittest

from migrations.validate_sqlite_backup import EXPECTED_COLUMNS
from migrations.validate_postgres_schema import validate_postgres_schema


def valid_catalog_rows():
    return [
        (table, column)
        for table, columns in EXPECTED_COLUMNS.items()
        for column in columns
    ]


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.statement = None
        self.parameters = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, statement, parameters):
        self.statement = statement
        self.parameters = parameters

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, rows):
        self.cursor_instance = FakeCursor(rows)

    def cursor(self):
        return self.cursor_instance


class PostgresSchemaPreflightTests(unittest.TestCase):
    def test_accepts_exact_nine_table_column_contract(self):
        connection = FakeConnection(valid_catalog_rows())
        result = validate_postgres_schema(connection)
        self.assertEqual(result, {
            table: len(columns) for table, columns in EXPECTED_COLUMNS.items()
        })
        self.assertIn("information_schema.columns", connection.cursor_instance.statement)
        self.assertEqual(
            connection.cursor_instance.parameters,
            (list(EXPECTED_COLUMNS),),
        )

    def test_rejects_missing_application_table(self):
        rows = [
            item for item in valid_catalog_rows()
            if item[0] != "orders"
        ]
        with self.assertRaisesRegex(ValueError, "missing application tables: orders"):
            validate_postgres_schema(FakeConnection(rows))

    def test_rejects_missing_column(self):
        rows = [
            item for item in valid_catalog_rows()
            if item != ("products", "stock")
        ]
        with self.assertRaisesRegex(ValueError, "products.*missing: stock"):
            validate_postgres_schema(FakeConnection(rows))

    def test_rejects_unexpected_column(self):
        rows = valid_catalog_rows() + [("products", "unexpected_column")]
        with self.assertRaisesRegex(ValueError, "products.*unexpected: unexpected_column"):
            validate_postgres_schema(FakeConnection(rows))

    def test_rejects_column_order_mismatch(self):
        rows = valid_catalog_rows()
        product_columns = [row for row in rows if row[0] == "products"]
        rows = [row for row in rows if row[0] != "products"]
        rows.extend([product_columns[1], product_columns[0], *product_columns[2:]])
        with self.assertRaisesRegex(ValueError, "products.*column order differs"):
            validate_postgres_schema(FakeConnection(rows))

    def test_preflight_query_is_read_only_catalog_inspection(self):
        connection = FakeConnection(valid_catalog_rows())
        validate_postgres_schema(connection)
        query = connection.cursor_instance.statement.lower()
        self.assertIn("select table_name, column_name", query)
        self.assertIn("current_schema()", query)
        self.assertNotRegex(query, r"\b(insert|update|delete|alter|drop|create)\b")


if __name__ == "__main__":
    unittest.main()
