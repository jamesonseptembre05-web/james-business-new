"""Unit tests for narrow PostgreSQL compatibility helpers."""
import unittest
from unittest.mock import patch

from migrations.postgres_compat import (
    HybridRow,
    PostgresConnection,
    hybrid_row_factory,
    qmark_to_format,
    connect_postgres,
    normalize_database_url,
)


class PlaceholderTranslationTests(unittest.TestCase):
    def test_translates_parameters_in_sql_code(self):
        self.assertEqual(
            qmark_to_format("SELECT * FROM products WHERE id=? AND name=?"),
            "SELECT * FROM products WHERE id=%s AND name=%s",
        )

    def test_preserves_question_marks_in_single_quoted_literals(self):
        sql = "SELECT '?' AS mark, name FROM products WHERE id=?"
        self.assertEqual(
            qmark_to_format(sql),
            "SELECT '?' AS mark, name FROM products WHERE id=%s",
        )

    def test_preserves_question_marks_in_double_quoted_identifiers(self):
        sql = 'SELECT "column?name" FROM products WHERE id=?'
        self.assertEqual(
            qmark_to_format(sql),
            'SELECT "column?name" FROM products WHERE id=%s',
        )

    def test_preserves_question_marks_in_line_and_block_comments(self):
        sql = "SELECT ? -- keep ? here\nFROM products /* and ? here */ WHERE id=?"
        self.assertEqual(
            qmark_to_format(sql),
            "SELECT %s -- keep ? here\nFROM products /* and ? here */ WHERE id=%s",
        )

    def test_handles_doubled_quote_escapes(self):
        sql = "SELECT 'it''s ?' AS note WHERE id=?"
        self.assertEqual(
            qmark_to_format(sql),
            "SELECT 'it''s ?' AS note WHERE id=%s",
        )

    def test_preserves_question_marks_in_dollar_quoted_bodies(self):
        sql = "SELECT $body$ ? and 'quoted' $body$ AS body WHERE id=?"
        self.assertEqual(
            qmark_to_format(sql),
            "SELECT $body$ ? and 'quoted' $body$ AS body WHERE id=%s",
        )

    def test_preserves_question_marks_in_empty_dollar_quotes(self):
        sql = "SELECT $$$$ AS body WHERE id=?"
        self.assertEqual(
            qmark_to_format(sql),
            "SELECT $$$$ AS body WHERE id=%s",
        )

    def test_handles_nested_block_comments(self):
        sql = "SELECT ? /* outer ? /* inner ? */ still ? */ WHERE id=?"
        self.assertEqual(
            qmark_to_format(sql),
            "SELECT %s /* outer ? /* inner ? */ still ? */ WHERE id=%s",
        )


class HybridRowTests(unittest.TestCase):
    def test_supports_numeric_and_named_access(self):
        row = HybridRow(["id", "name"], [12, "Moulin"])
        self.assertEqual(row[0], 12)
        self.assertEqual(row["id"], 12)
        self.assertEqual(row["name"], "Moulin")
        self.assertEqual(tuple(row), (12, "Moulin"))

    def test_keys_and_duplicate_names_follow_sqlite_first_match(self):
        row = HybridRow(["id", "id"], [3, 4])
        self.assertEqual(row.keys(), ["id", "id"])
        self.assertEqual(row["id"], 3)

    def test_psycopg_factory_handles_commands_without_result_columns(self):
        class Cursor:
            description = None

        factory = hybrid_row_factory(Cursor())
        row = factory((1, "updated"))
        self.assertEqual(tuple(row), (1, "updated"))
        self.assertEqual(row.keys(), [])

    def test_psycopg_factory_uses_cursor_column_names(self):
        class Column:
            def __init__(self, name):
                self.name = name

        class Cursor:
            description = [Column("id"), Column("name")]

        factory = hybrid_row_factory(Cursor())
        row = factory((7, "Moulin 180"))
        self.assertEqual(row["name"], "Moulin 180")
        self.assertEqual(row[0], 7)


class ConnectionAdapterTests(unittest.TestCase):
    def test_execute_translates_parameters(self):
        class FakeConnection:
            def execute(self, statement, parameters):
                return statement, parameters

        db = PostgresConnection(FakeConnection())
        self.assertEqual(
            db.execute("SELECT * FROM products WHERE id=?", (5,)),
            ("SELECT * FROM products WHERE id=%s", (5,)),
        )

    def test_executemany_uses_cursor_and_translates_parameters(self):
        class FakeCursor:
            def executemany(self, statement, rows):
                self.statement = statement
                self.rows = list(rows)

        class FakeConnection:
            def cursor(self):
                self.created_cursor = FakeCursor()
                return self.created_cursor

        raw = FakeConnection()
        db = PostgresConnection(raw)
        cursor = db.executemany("INSERT INTO products(name) VALUES (?)", [("A",), ("B",)])
        self.assertIs(cursor, raw.created_cursor)
        self.assertEqual(cursor.statement, "INSERT INTO products(name) VALUES (%s)")
        self.assertEqual(cursor.rows, [("A",), ("B",)])


    def test_context_manager_delegates_commit_and_close_behavior(self):
        class FakeConnection:
            def __init__(self):
                self.entered = False
                self.exit_args = None

            def __enter__(self):
                self.entered = True
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                self.exit_args = (exc_type, exc_value, traceback)
                return False

        raw = FakeConnection()
        db = PostgresConnection(raw)
        self.assertIs(db.__enter__(), db)
        self.assertTrue(raw.entered)

        marker = RuntimeError("rollback")
        self.assertFalse(db.__exit__(RuntimeError, marker, None))
        self.assertEqual(raw.exit_args, (RuntimeError, marker, None))

    def test_context_manager_propagates_successful_exit(self):
        class FakeConnection:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return "closed"

        db = PostgresConnection(FakeConnection())
        db.__enter__()
        self.assertEqual(db.__exit__(None, None, None), "closed")



    def test_connect_postgres_disables_prepared_statements_for_supabase_poolers(self):
        import psycopg
        fake_connection = object()
        with patch("psycopg.connect", return_value=fake_connection) as connect:
            wrapped = connect_postgres("postgresql://example.invalid/db")
        connect.assert_called_once_with(
            "postgresql://example.invalid/db",
            row_factory=hybrid_row_factory,
            prepare_threshold=None,
        )
        self.assertIs(wrapped._connection, fake_connection)


class DatabaseUrlNormalizationTests(unittest.TestCase):
    def test_encodes_raw_at_sign_in_password(self):
        source = "postgresql://postgres:pa@ssword@db.example.com:5432/postgres?sslmode=require"
        normalized = normalize_database_url(source)
        self.assertEqual(
            normalized,
            "postgresql://postgres:pa%40ssword@db.example.com:5432/postgres?sslmode=require",
        )

    def test_preserves_already_encoded_credentials(self):
        source = "postgresql://postgres:pa%40ssword@db.example.com/postgres"
        self.assertEqual(normalize_database_url(source), source)

    def test_preserves_ipv6_database_host(self):
        source = "postgresql://postgres:secret@[2001:db8::1]:5432/postgres"
        self.assertEqual(normalize_database_url(source), source)

    def test_leaves_libpq_keyword_conninfo_unchanged(self):
        source = "host=db.example.com dbname=postgres user=postgres"
        self.assertEqual(normalize_database_url(source), source)


class DatabaseErrorCompatibilityTests(unittest.TestCase):
    def test_integrity_errors_include_both_database_drivers(self):
        class SQLiteIntegrityError(Exception):
            pass

        class PostgresIntegrityError(Exception):
            pass

        from migrations.postgres_compat import integrity_error_types

        supported = integrity_error_types(
            SQLiteIntegrityError, PostgresIntegrityError
        )
        self.assertEqual(
            supported, (SQLiteIntegrityError, PostgresIntegrityError)
        )
        self.assertTrue(issubclass(SQLiteIntegrityError, supported))
        self.assertTrue(issubclass(PostgresIntegrityError, supported))

    def test_integrity_errors_keep_sqlite_when_postgres_driver_is_absent(self):
        class SQLiteIntegrityError(Exception):
            pass

        from migrations.postgres_compat import integrity_error_types

        # Simulate an environment without psycopg even when CI installs it.
        with patch.dict("sys.modules", {"psycopg": None}):
            self.assertEqual(
                integrity_error_types(SQLiteIntegrityError),
                (SQLiteIntegrityError,),
            )



class DatabaseBackendGuardTests(unittest.TestCase):
    def test_sqlite_remains_the_default_backend(self):
        from migrations.postgres_compat import validate_database_backend

        self.assertEqual(validate_database_backend("sqlite"), "sqlite")
        self.assertEqual(validate_database_backend(""), "sqlite")

    def test_postgres_backend_is_accepted_after_application_adapter(self):
        from migrations.postgres_compat import validate_database_backend

        self.assertEqual(validate_database_backend("postgres"), "postgres")

    def test_unknown_backend_is_rejected(self):
        from migrations.postgres_compat import validate_database_backend

        with self.assertRaisesRegex(ValueError, "Unsupported DB_BACKEND"):
            validate_database_backend("mysql")


if __name__ == "__main__":
    unittest.main()
