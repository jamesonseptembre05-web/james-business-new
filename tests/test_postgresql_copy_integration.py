"""Real PostgreSQL integration test for the guarded SQLite copy runner.

Runs only when JAMES_BUSINESS_TEST_POSTGRES_DSN points to a disposable test DB.
"""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

DSN = os.environ.get("JAMES_BUSINESS_TEST_POSTGRES_DSN")
if DSN:
    import psycopg
else:
    psycopg = None

from scripts.migrate_sqlite_to_postgresql import COPY_ORDER, copy_rows, inspect_source
from scripts.preflight_sqlite_migration import TABLES

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = ROOT / "migrations" / "postgresql" / "001_initial_schema.sql"


@unittest.skipUnless(DSN, "requires disposable PostgreSQL service")
class PostgreSQLCopyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pg = psycopg.connect(DSN)
        cls.pg.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        cls.pg.commit()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "pg"):
            cls.pg.rollback()
            cls.pg.close()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.sqlite_path = Path(self.temp.name) / "source.sqlite"
        self.source = sqlite3.connect(self.sqlite_path)
        with self.pg.cursor() as cursor:
            for table in reversed(COPY_ORDER):
                cursor.execute(f'DELETE FROM "{table}"')
        self.pg.commit()

        target_columns = {}
        with self.pg.cursor() as cursor:
            for table in TABLES:
                cursor.execute(
                    """
                    SELECT column_name, data_type
                    FROM information_schema.columns
                    WHERE table_schema = current_schema() AND table_name = %s
                    ORDER BY ordinal_position
                    """,
                    (table,),
                )
                target_columns[table] = cursor.fetchall()

        for table, info in target_columns.items():
            definitions = []
            for name, data_type in info:
                if name == "id":
                    definitions.append('"id" INTEGER PRIMARY KEY')
                elif table == "settings" and name == "key":
                    definitions.append('"key" TEXT PRIMARY KEY')
                else:
                    sql_type = "INTEGER" if data_type in ("bigint", "integer", "smallint") else "TEXT"
                    definitions.append(f'"{name}" {sql_type}')
            self.source.execute(
                f'CREATE TABLE "{table}" ({", ".join(definitions)})'
            )

        fixtures = {
            "products": {"id": 1, "name": "Fixture Mill", "price": 14000, "stock": 2},
            "special_gallery": {"id": 1, "category": "fixture", "title": "Fixture", "image": "fixture.jpg"},
            "orders": {
                "id": 1, "customer": "Fixture Customer", "phone": "0000000000",
                "address": "Fixture address", "method": "Cash", "reference": "REF-1",
                "items": "Fixture item", "total": 14000,
            },
            "settings": {"key": "fixture_setting", "value": "fixture_value"},
            "team_members": {"id": 1, "name": "Fixture Member"},
            "staff_accounts": {
                "id": 1, "username": "fixture-user", "full_name": "Fixture User",
                "role": "employee", "password_hash": "fixture-hash",
            },
            "product_media": {
                "id": 1, "product_id": 1, "media_type": "image", "media_url": "fixture.jpg",
            },
            "staff_tasks": {"id": 1, "title": "Fixture task", "assigned_to": 1},
            "staff_notifications": {"id": 1, "staff_id": 1, "message": "Fixture notification"},
        }
        for table, values in fixtures.items():
            names = [row[1] for row in self.source.execute(f'PRAGMA table_info("{table}")')]
            row_values = []
            for name in names:
                if name in values:
                    row_values.append(values[name])
                elif name in ("visible", "price_visible", "active", "is_featured", "testimonial_consent"):
                    row_values.append(1)
                elif name in ("price", "stock", "total", "proposed_price", "final_price",
                              "customer_rating", "sort_order", "task_id"):
                    row_values.append(0)
                else:
                    row_values.append("")
            placeholders = ", ".join("?" for _ in names)
            self.source.execute(
                f'INSERT INTO "{table}" ({", ".join(chr(34)+n+chr(34) for n in names)}) '
                f"VALUES ({placeholders})",
                row_values,
            )
        self.source.commit()

    def tearDown(self):
        self.source.close()
        self.temp.cleanup()
        self.pg.rollback()

    def test_copy_preserves_records_relationships_and_identity_sequences(self):
        counts, columns = inspect_source(self.source)
        copied = copy_rows(self.source, self.pg, columns)
        self.assertEqual(copied, counts)

        with self.pg.cursor() as cursor:
            cursor.execute("SELECT name, price FROM products WHERE id = 1")
            self.assertEqual(cursor.fetchone(), ("Fixture Mill", 14000))
            cursor.execute("SELECT product_id FROM product_media WHERE id = 1")
            self.assertEqual(cursor.fetchone(), (1,))
            cursor.execute("SELECT assigned_to FROM staff_tasks WHERE id = 1")
            self.assertEqual(cursor.fetchone(), (1,))
            cursor.execute("SELECT staff_id FROM staff_notifications WHERE id = 1")
            self.assertEqual(cursor.fetchone(), (1,))
            cursor.execute("SELECT nextval(pg_get_serial_sequence('products', 'id'))")
            self.assertGreater(cursor.fetchone()[0], 1)
            cursor.execute("SELECT nextval(pg_get_serial_sequence('staff_accounts', 'id'))")
            self.assertGreater(cursor.fetchone()[0], 1)



    def test_task_and_notification_rollback_together_on_notification_failure(self):
        from psycopg import errors

        with self.pg.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO staff_accounts(username, full_name, role, password_hash)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                ("atomicity-fixture", "Atomicity Fixture", "employee", "not-a-real-password"),
            )
            staff_id = cursor.fetchone()[0]
        self.pg.commit()

        with self.assertRaises(errors.ForeignKeyViolation):
            with psycopg.connect(DSN) as transaction:
                task_id = transaction.execute(
                    """
                    INSERT INTO staff_tasks(title, description, assigned_to, due_date)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id
                    """,
                    ("Atomicity test task", "Must roll back", staff_id, ""),
                ).fetchone()[0]
                transaction.execute(
                    """
                    INSERT INTO staff_notifications(staff_id, message, task_id)
                    VALUES (%s, %s, %s)
                    """,
                    (999999999, "Force FK failure", task_id),
                )

        with self.pg.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM staff_tasks WHERE title = %s",
                ("Atomicity test task",),
            )
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute(
                "SELECT COUNT(*) FROM staff_notifications WHERE message = %s",
                ("Force FK failure",),
            )
            self.assertEqual(cursor.fetchone()[0], 0)
        self.pg.commit()

    def test_hybrid_connection_adapter_against_real_postgresql(self):
        from db_compat import HybridConnection

        conn = HybridConnection(self.pg)
        conn.execute("DROP TABLE IF EXISTS pg_temp.adapter_compat_test")
        conn.execute(
            "CREATE TEMP TABLE adapter_compat_test ("
            "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "
            "name TEXT NOT NULL)"
        )
        generated_id = conn.insert_returning_id(
            "INSERT INTO adapter_compat_test(name) VALUES (?)",
            ("Adapter fixture",),
        )
        self.assertEqual(generated_id, 1)
        conn.executemany(
            "INSERT INTO adapter_compat_test(name) VALUES (?)",
            [("Second fixture",), ("Third fixture",)],
        )
        rows = conn.execute(
            "SELECT id, name FROM adapter_compat_test ORDER BY id"
        ).fetchall()
        self.assertEqual([row["name"] for row in rows],
                         ["Adapter fixture", "Second fixture", "Third fixture"])
        self.assertEqual(rows[0][0], 1)
        conn.commit()

        conn.execute(
            "INSERT INTO adapter_compat_test(name) VALUES (?)",
            ("Must roll back",),
        )
        conn.rollback()
        count = conn.execute(
            "SELECT COUNT(*) FROM adapter_compat_test"
        ).fetchone()[0]
        self.assertEqual(count, 3)


if __name__ == "__main__":
    unittest.main()
