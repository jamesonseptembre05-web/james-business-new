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
                self.assertEqual(len(counts), 10)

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
                source.execute(
                    """INSERT INTO staff_task_reports (task_id, staff_id, report)
                       VALUES (%s, %s, %s)""",
                    (1, 1, "Integration report"),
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
                self.assertEqual(restored["staff_task_reports"], 1)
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
                self.assertEqual(
                    target.execute("SELECT COUNT(*) FROM staff_task_reports").fetchone()[0],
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


    def test_flask_admin_product_and_order_payment_workflows_on_postgres(self):
        schema = "jb_routes_" + uuid4().hex[:12]
        with psycopg.connect(TEST_URL) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            with psycopg.connect(TEST_URL, options=f"-c search_path={schema}") as setup:
                setup.execute(SCHEMA_SQL, prepare=False)
                setup.execute(
                    """INSERT INTO products (name, category, price, stock)
                       VALUES (%s, %s, %s, %s)""",
                    ("Test Mill", "Moulin", 65000, 4),
                )
                setup.execute(
                    """INSERT INTO orders
                       (customer, phone, address, method, reference, items, total,
                        status, payment_status, final_price, receipt_token)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    ("Customer Test", "50900000000", "Delmas", "Lajan kach (nan men)",
                     "", "Test Mill x 1", 65000, "Resevwa", "À payer à la livraison",
                     65000, "integration-receipt-token"),
                )
                setup.commit()

            import app as application
            from migrations.postgres_compat import PostgresConnection, hybrid_row_factory

            def app_connection(_url):
                return PostgresConnection(
                    psycopg.connect(
                        TEST_URL,
                        options=f"-c search_path={schema}",
                        row_factory=hybrid_row_factory,
                    )
                )

            with patch.object(application, "DB_BACKEND", "postgres"), \
                 patch.dict(os.environ, {"DATABASE_URL": TEST_URL}), \
                 patch("migrations.postgres_compat.connect_postgres", side_effect=app_connection), \
                 patch.dict(application.app.config, {"WTF_CSRF_ENABLED": False, "TESTING": True}):
                client = application.app.test_client()
                with client.session_transaction(base_url="https://localhost") as session:
                    session["admin"] = True
                    session["role"] = "owner"
                    session["admin_entry_ticket"] = True
                    session["authenticated_at"] = __import__("datetime").datetime.now(
                        __import__("datetime").timezone.utc
                    ).timestamp()

                # Exercise the actual Flask product-create route, not just raw SQL.
                product_response = client.post(
                    "/admin/product",
                    data={"name": "Postgres Route Mill", "category": "Moulin",
                          "description": "Route integration test", "price": "72000",
                          "stock": "2", "price_visible": "on"},
                    base_url="https://localhost",
                )
                self.assertEqual(product_response.status_code, 302)

                # Exercise the real owner payment and delivery status routes.
                payment_response = client.post(
                    "/admin/order/1/payment",
                    data={"payment_status": "Verifye"},
                    base_url="https://localhost",
                )
                self.assertEqual(payment_response.status_code, 302)
                status_response = client.post(
                    "/admin/order/1/status",
                    data={"status": "Livre"},
                    base_url="https://localhost",
                )
                self.assertEqual(status_response.status_code, 302)

                # Confirm the admin dashboard can read the joined operational data.
                dashboard = client.get("/admin", base_url="https://localhost")
                self.assertEqual(dashboard.status_code, 200)

            with psycopg.connect(TEST_URL, options=f"-c search_path={schema}") as verify:
                product = verify.execute(
                    "SELECT name, price, stock FROM products WHERE name=%s",
                    ("Postgres Route Mill",),
                ).fetchone()
                self.assertEqual(product, ("Postgres Route Mill", 72000, 2))
                order = verify.execute(
                    "SELECT payment_status, status, delivered_by, delivered_at "
                    "FROM orders WHERE id=1"
                ).fetchone()
                self.assertEqual(order[0], "Verifye")
                self.assertEqual(order[1], "Livre")
                self.assertTrue(order[2])
                self.assertTrue(order[3])
        finally:
            with psycopg.connect(TEST_URL) as admin:
                admin.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
                )


    def test_sqlite_to_postgres_migration_rehearsal_on_disposable_schema(self):
        schema = "jb_migrate_" + uuid4().hex[:12]
        with psycopg.connect(TEST_URL) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            with psycopg.connect(TEST_URL, options=f"-c search_path={schema}") as target:
                target.execute(SCHEMA_SQL, prepare=False)
                target.commit()

            import tempfile
            import app as application
            from migrations.copy_sqlite_to_postgres import main as copy_main

            with tempfile.TemporaryDirectory() as directory:
                sqlite_path = Path(directory) / "source.db"
                with patch.object(application, "DB_BACKEND", "sqlite"), \
                     patch.object(application, "DB_PATH", str(sqlite_path)):
                    application.init_db()

                target_url = psycopg.conninfo.make_conninfo(
                    TEST_URL, options=f"-c search_path={schema}"
                )
                with patch.dict(os.environ, {
                    "SQLITE_PATH": str(sqlite_path),
                    "SUPABASE_DB_URL": target_url,
                }):
                    self.assertEqual(copy_main(), 0)

                # Compare every application table's row count after the copy.
                from migrations.validate_sqlite_backup import validate as validate_sqlite
                expected_counts = validate_sqlite(sqlite_path)
                with psycopg.connect(TEST_URL, options=f"-c search_path={schema}") as target:
                    actual_counts = {}
                    for table in expected_counts:
                        actual_counts[table] = target.execute(
                            sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))
                        ).fetchone()[0]
                    self.assertEqual(actual_counts, expected_counts)

                    # Ensure imported identity values do not collide with the next insert.
                    next_id = target.execute(
                        "INSERT INTO products (name) VALUES (%s) RETURNING id",
                        ("After migration",),
                    ).fetchone()[0]
                    self.assertGreater(next_id, max(
                        row[0] for row in target.execute("SELECT id FROM products").fetchall()
                        if row[0] != next_id
                    ))
                    target.commit()
        finally:
            with psycopg.connect(TEST_URL) as admin:
                admin.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
                )


if __name__ == "__main__":
    unittest.main()
