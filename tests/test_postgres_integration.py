"""Disposable PostgreSQL integration test for schema and backup round-trip.

Runs only when TEST_POSTGRES_URL points to a dedicated, disposable test database.
"""
import os
import unittest
from unittest.mock import patch
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from migrations.postgres_backup import export_postgres_backup, restore_postgres_backup
from migrations.validate_postgres_schema import validate_postgres_schema


TEST_URL = os.environ.get("TEST_POSTGRES_URL", "").strip()
ROOT = Path(__file__).resolve().parents[1]
SCHEMA_SQL = (ROOT / "migrations" / "001_initial_postgres.sql").read_text(encoding="utf-8")


@unittest.skipUnless(TEST_URL, "TEST_POSTGRES_URL is not configured")
class PostgresSchemaBackupIntegrationTests(unittest.TestCase):
    def test_schema_preflight_and_backup_restore_round_trip(self):
        source_schema = "jb_src_" + uuid4().hex[:12]
        target_schema = "jb_dst_" + uuid4().hex[:12]
        created = []

        def create_schema(name):
            with psycopg.connect(TEST_URL) as admin:
                admin.execute(
                    sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name))
                )
            created.append(name)

        def connect_schema(name):
            return psycopg.connect(TEST_URL, options=f"-c search_path={name}")

        try:
            create_schema(source_schema)
            create_schema(target_schema)

            with connect_schema(source_schema) as source:
                source.execute(SCHEMA_SQL, prepare=False)
                counts = validate_postgres_schema(source)
                self.assertEqual(len(counts), 9)

                source.execute(
                    "INSERT INTO products (name, price, stock) VALUES (%s, %s, %s)",
                    ("Integration Mill", 65000, 3),
                )
                source.execute(
                    """INSERT INTO staff_accounts
                       (username, full_name, role, password_hash)
                       VALUES (%s, %s, %s, %s)""",
                    ("integration-user", "Integration User", "manager", "test-hash"),
                )
                source.execute(
                    """INSERT INTO staff_tasks (title, assigned_to)
                       VALUES (%s, %s)""",
                    ("Integration task", 1),
                )
                source.commit()

                # Exercise the real Flask database adapter after the schema and
                # sample rows are committed and visible to a separate connection.
                import app as application
                from migrations.postgres_compat import PostgresConnection, hybrid_row_factory
                with patch.object(application, "DB_BACKEND", "postgres"), patch.dict(
                    os.environ, {"DATABASE_URL": TEST_URL}
                ), patch(
                    "migrations.postgres_compat.connect_postgres",
                    side_effect=lambda _url: PostgresConnection(
                        psycopg.connect(
                            TEST_URL,
                            options=f"-c search_path={source_schema}",
                            row_factory=hybrid_row_factory,
                        )
                    ),
                ):
                    application.init_db()
                    with application.connect() as app_connection:
                        app_row = app_connection.execute(
                            "SELECT name FROM products WHERE id=?", (1,)
                        ).fetchone()
                        self.assertEqual(app_row["name"], "Integration Mill")

            # Export begins on a fresh connection so REPEATABLE READ can be
            # selected before any other statement in its transaction.
            with connect_schema(source_schema) as export_connection:
                backup = export_postgres_backup(export_connection)

            with connect_schema(target_schema) as target:
                target.execute(SCHEMA_SQL, prepare=False)
                restored = restore_postgres_backup(target, backup)
                self.assertEqual(restored["products"], 1)
                self.assertEqual(restored["staff_accounts"], 1)
                self.assertEqual(restored["staff_tasks"], 1)
                product = target.execute(
                    "SELECT name, price, stock FROM products"
                ).fetchone()
                self.assertEqual(product, ("Integration Mill", 65000, 3))
                next_product = target.execute(
                    "INSERT INTO products (name) VALUES (%s) RETURNING id",
                    ("Sequence check",),
                ).fetchone()[0]
                self.assertGreater(next_product, 1)
                target.commit()

            # A second restore must refuse the populated target and preserve it.
            with connect_schema(target_schema) as target:
                with self.assertRaisesRegex(RuntimeError, "not empty"):
                    restore_postgres_backup(target, backup)
                preserved = target.execute(
                    "SELECT name, price, stock FROM products ORDER BY id"
                ).fetchall()
                self.assertEqual(preserved, [
                    ("Integration Mill", 65000, 3),
                    ("Sequence check", 0, 0),
                ])
                self.assertEqual(
                    target.execute("SELECT COUNT(*) FROM staff_tasks").fetchone()[0],
                    1,
                )
        finally:
            for name in reversed(created):
                with psycopg.connect(TEST_URL) as admin:
                    admin.execute(
                        sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                            sql.Identifier(name)
                        )
                    )


if __name__ == "__main__":
    unittest.main()
