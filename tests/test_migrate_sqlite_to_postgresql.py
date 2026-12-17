import unittest

from scripts.migrate_sqlite_to_postgresql import (
    COPY_ORDER,
    build_plan,
    quote_identifier,
    verify_empty_target,
)


class FakeCursor:
    def __init__(self, table_columns, counts=None):
        self.table_columns = table_columns
        self.counts = counts or {}
        self.current = None

    def execute(self, query, params=None):
        if "information_schema.columns" in query:
            self.current = self.table_columns.get(params[0], [])
        elif query.startswith("SELECT COUNT(*) FROM"):
            table = query.split('"')[1]
            self.current = (self.counts.get(table, 0),)

    def fetchall(self):
        return self.current

    def fetchone(self):
        return self.current


class MigrationRunnerSafetyTests(unittest.TestCase):
    def test_dependency_order_places_parent_tables_first(self):
        self.assertLess(COPY_ORDER.index("products"), COPY_ORDER.index("product_media"))
        self.assertLess(COPY_ORDER.index("staff_accounts"), COPY_ORDER.index("staff_tasks"))
        self.assertLess(COPY_ORDER.index("staff_accounts"), COPY_ORDER.index("staff_notifications"))

    def test_build_plan_reports_counts_without_records(self):
        counts = {table: index for index, table in enumerate(COPY_ORDER)}
        columns = {table: ["id", "name"] for table in COPY_ORDER}
        plan = build_plan(counts, columns)
        self.assertEqual([item["table"] for item in plan], list(COPY_ORDER))
        self.assertEqual(plan[0]["rows"], 0)
        self.assertNotIn("records", plan[0])

    def test_identifier_quoting_rejects_sql_injection(self):
        self.assertEqual(quote_identifier("staff_accounts"), '"staff_accounts"')
        with self.assertRaises(ValueError):
            quote_identifier('orders; DROP TABLE products')

    def test_empty_target_is_accepted(self):
        columns = {table: ["id", "name"] for table in COPY_ORDER}
        cursor = FakeCursor({table: [(name, "YES" if name == "id" else "NO") for name in names] for table, names in columns.items()})
        verify_empty_target(cursor, columns)

    def test_nonempty_target_is_rejected(self):
        columns = {table: ["id", "name"] for table in COPY_ORDER}
        cursor = FakeCursor(
            {table: [(name, "YES" if name == "id" else "NO") for name in names] for table, names in columns.items()},
            {"orders": 1},
        )
        with self.assertRaisesRegex(ValueError, "not empty"):
            verify_empty_target(cursor, columns)

    def test_target_identity_column_is_required(self):
        columns = {table: ["id", "name"] for table in COPY_ORDER}
        target_columns = {
            table: [(name, "YES" if name == "id" else "NO") for name in names]
            for table, names in columns.items()
        }
        target_columns["staff_accounts"] = [("id", "NO"), ("name", "NO")]
        cursor = FakeCursor(target_columns)
        with self.assertRaisesRegex(ValueError, "not a PostgreSQL identity column"):
            verify_empty_target(cursor, columns)

    def test_target_column_mismatch_is_rejected(self):
        columns = {table: ["id", "name"] for table in COPY_ORDER}
        target_columns = {table: [(name, "NO") for name in names] for table, names in columns.items()}
        target_columns["products"] = [("id", "YES"), ("wrong", "NO")]
        cursor = FakeCursor(target_columns)
        with self.assertRaisesRegex(ValueError, "Target columns differ"):
            verify_empty_target(cursor, columns)


if __name__ == "__main__":
    unittest.main()
