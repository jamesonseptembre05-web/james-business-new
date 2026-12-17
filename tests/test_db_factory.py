import sqlite3
import unittest

from db_factory import create_connection, connect_postgresql


class FakePostgresConnection:
    def __init__(self):
        self.closed = False

    def cursor(self):
        raise AssertionError("No SQL should be issued by connection factory tests")

    def close(self):
        self.closed = True


class DatabaseFactoryTests(unittest.TestCase):
    def test_sqlite_connection_preserves_named_row_access(self):
        conn = create_connection(backend="sqlite", database_path=":memory:")
        try:
            self.assertIsInstance(conn, sqlite3.Connection)
            row = conn.execute("SELECT 17 AS answer").fetchone()
            self.assertEqual(row["answer"], 17)
        finally:
            conn.close()

    def test_postgresql_requires_explicit_dsn(self):
        for dsn in (None, "", "   "):
            with self.subTest(dsn=dsn):
                with self.assertRaises(ValueError):
                    connect_postgresql(dsn, connect_factory=lambda value: None)

    def test_postgresql_factory_is_injected_and_wrapped(self):
        raw = FakePostgresConnection()
        received = []
        def fake_connect(dsn):
            received.append(dsn)
            return raw

        conn = create_connection(
            backend="postgresql",
            postgres_dsn="postgresql://test-only.invalid/db",
            postgres_connect_factory=fake_connect,
        )
        from db_compat import HybridConnection
        self.assertIsInstance(conn, HybridConnection)
        self.assertEqual(received, ["postgresql://test-only.invalid/db"])
        conn.close()
        self.assertTrue(raw.closed)

    def test_backend_selection_is_mandatory_and_validated(self):
        with self.assertRaises(ValueError):
            create_connection(backend="auto", database_path=":memory:")
        with self.assertRaises(ValueError):
            create_connection(backend="sqlite")
        with self.assertRaises(ValueError):
            create_connection(backend="sqlite", database_path=":memory:",
                              postgres_dsn="not-allowed")
        with self.assertRaises(ValueError):
            create_connection(backend="postgresql", database_path="db.sqlite",
                              postgres_dsn="postgresql://test-only.invalid/db")


if __name__ == "__main__":
    unittest.main()
