import unittest

from db_compat import HybridConnection, HybridCursor, HybridRow, qmark_to_format


class QmarkConversionTests(unittest.TestCase):
    def test_converts_placeholders(self):
        self.assertEqual(qmark_to_format("SELECT * FROM orders WHERE id=? AND phone=?"),
                         "SELECT * FROM orders WHERE id=%s AND phone=%s")

    def test_preserves_question_mark_in_single_quoted_text(self):
        self.assertEqual(qmark_to_format("SELECT '?' AS mark WHERE id=?"),
                         "SELECT '?' AS mark WHERE id=%s")

    def test_preserves_escaped_quotes(self):
        self.assertEqual(qmark_to_format("SELECT 'it''s ?' WHERE id=?"),
                         "SELECT 'it''s ?' WHERE id=%s")

    def test_preserves_double_quoted_identifiers(self):
        self.assertEqual(qmark_to_format('SELECT "what?" FROM t WHERE id=?'),
                         'SELECT "what?" FROM t WHERE id=%s')

    def test_preserves_comments(self):
        sql = "SELECT ? -- ignore ?\nFROM t /* and ? */ WHERE id=?"
        self.assertEqual(qmark_to_format(sql),
                         "SELECT %s -- ignore ?\nFROM t /* and ? */ WHERE id=%s")

    def test_rejects_unterminated_quotes_and_comments(self):
        for sql in ("SELECT 'oops", 'SELECT "oops', "SELECT 1 /* oops"):
            with self.subTest(sql=sql):
                with self.assertRaises(ValueError):
                    qmark_to_format(sql)

    def test_rejects_non_string(self):
        with self.assertRaises(TypeError):
            qmark_to_format(None)


class HybridRowTests(unittest.TestCase):
    def setUp(self):
        self.row = HybridRow(
            ("id", "name", "active"),
            (27, "James Business", 1),
        )

    def test_supports_integer_and_named_indexing(self):
        self.assertEqual(self.row[0], 27)
        self.assertEqual(self.row["id"], 27)
        self.assertEqual(self.row["name"], "James Business")

    def test_supports_mapping_helpers(self):
        self.assertEqual(self.row.keys(), ("id", "name", "active"))
        self.assertEqual(self.row.get("missing"), None)
        self.assertEqual(self.row.get("missing", "fallback"), "fallback")
        self.assertEqual(self.row.as_dict(), {
            "id": 27, "name": "James Business", "active": 1
        })

    def test_rejects_unknown_or_invalid_index(self):
        with self.assertRaises(IndexError):
            _ = self.row["missing"]
        with self.assertRaises(TypeError):
            _ = self.row[1.5]

    def test_rejects_metadata_length_mismatch(self):
        with self.assertRaises(ValueError):
            HybridRow(("id", "name"), (1,))


class FakeDescription:
    def __init__(self, name):
        self.name = name


class FakeCursor:
    description = (FakeDescription("id"), FakeDescription("name"))
    rowcount = 2

    def __init__(self):
        self.rows = [(1, "First"), (2, "Second")]

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchmany(self, size=1):
        result = self.rows[:size]
        self.rows = self.rows[size:]
        return result

    def fetchall(self):
        result = self.rows[:]
        self.rows.clear()
        return result

    def __iter__(self):
        return iter(self.rows)

    def execute(self, sql, params=None):
        self.last_execute = (sql, params)
        return self

    def executemany(self, sql, parameter_sets):
        self.last_executemany = (sql, list(parameter_sets))
        return self

    def close(self):
        return None


class HybridCursorTests(unittest.TestCase):
    def test_fetchone_returns_hybrid_row_and_preserves_rowcount(self):
        cursor = HybridCursor(FakeCursor())
        row = cursor.fetchone()
        self.assertEqual(row[0], 1)
        self.assertEqual(row["name"], "First")
        self.assertEqual(cursor.rowcount, 2)

    def test_fetchmany_and_fetchall_return_hybrid_rows(self):
        cursor = HybridCursor(FakeCursor())
        rows = cursor.fetchmany(1)
        self.assertEqual(rows[0]["id"], 1)
        remaining = cursor.fetchall()
        self.assertEqual([row["name"] for row in remaining], ["Second"])

    def test_fetchone_returns_none_when_exhausted(self):
        cursor = HybridCursor(FakeCursor())
        cursor.fetchall()
        self.assertIsNone(cursor.fetchone())



    def test_fetchmany_uses_driver_default_when_size_is_omitted(self):
        class DefaultFetchmanyCursor(FakeCursor):
            def fetchmany(self, size=1):
                self.requested_size = size
                return super().fetchmany(size)

        raw = DefaultFetchmanyCursor()
        rows = HybridCursor(raw).fetchmany()
        self.assertEqual(raw.requested_size, 1)
        self.assertEqual([row["id"] for row in rows], [1])

    def test_iteration_wraps_each_row(self):
        cursor = HybridCursor(FakeCursor())
        rows = list(cursor)
        self.assertEqual([row["name"] for row in rows], ["First", "Second"])
        self.assertTrue(all(isinstance(row, HybridRow) for row in rows))


class FakeConnection:
    def __init__(self):
        self.cursor_instance = FakeCursor()
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self, *args, **kwargs):
        return self.cursor_instance

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.context_exit = (exc_type, exc_value, traceback)
        return False


class HybridConnectionTests(unittest.TestCase):
    def test_execute_translates_placeholders_and_wraps_result(self):
        raw = FakeConnection()
        conn = HybridConnection(raw)
        row = conn.execute("SELECT * FROM t WHERE id=?", (7,)).fetchone()
        self.assertEqual(raw.cursor_instance.last_execute,
                         ("SELECT * FROM t WHERE id=%s", (7,)))
        self.assertEqual(row["name"], "First")

    def test_executemany_translates_placeholders(self):
        raw = FakeConnection()
        conn = HybridConnection(raw)
        conn.executemany("INSERT INTO t VALUES (?)", [(1,), (2,)])
        self.assertEqual(raw.cursor_instance.last_executemany,
                         ("INSERT INTO t VALUES (%s)", [(1,), (2,)]))

    def test_insert_returning_id_appends_returning_and_returns_id(self):
        raw = FakeConnection()
        conn = HybridConnection(raw)
        result = conn.insert_returning_id(
            "INSERT INTO products(name) VALUES (?)", ("Mill",)
        )
        self.assertEqual(result, 1)
        self.assertEqual(
            raw.cursor_instance.last_execute,
            ('INSERT INTO products(name) VALUES (%s) RETURNING "id"', ("Mill",)),
        )

    def test_insert_returning_id_allows_trailing_semicolon(self):
        raw = FakeConnection()
        result = HybridConnection(raw).insert_returning_id(
            "INSERT INTO staff_tasks(title) VALUES (?);", ("Task",)
        )
        self.assertEqual(result, 1)

    def test_insert_returning_id_rejects_non_insert_and_unsafe_input(self):
        conn = HybridConnection(FakeConnection())
        for sql in ("SELECT 1", "UPDATE products SET name='x'", "INSERT INTO a VALUES (1); DELETE FROM a"):
            with self.subTest(sql=sql):
                with self.assertRaises(ValueError):
                    conn.insert_returning_id(sql)
        with self.assertRaises(ValueError):
            conn.insert_returning_id("INSERT INTO a VALUES (1)", id_column="id; DROP TABLE a")
        with self.assertRaises(ValueError):
            conn.insert_returning_id("INSERT INTO a VALUES (1) RETURNING id")

    def test_transaction_and_close_methods_delegate(self):
        raw = FakeConnection()
        conn = HybridConnection(raw)
        conn.commit()
        conn.rollback()
        conn.close()
        self.assertTrue(raw.committed)
        self.assertTrue(raw.rolled_back)
        self.assertTrue(raw.closed)


    def test_context_manager_returns_facade_and_delegates_success(self):
        raw = FakeConnection()
        with HybridConnection(raw) as conn:
            self.assertIsInstance(conn, HybridConnection)
        self.assertEqual(raw.context_exit, (None, None, None))

    def test_context_manager_delegates_exception_without_suppressing(self):
        raw = FakeConnection()
        error = RuntimeError("expected test error")
        with self.assertRaisesRegex(RuntimeError, "expected test error"):
            with HybridConnection(raw):
                raise error
        self.assertIs(raw.context_exit[1], error)
        self.assertIs(raw.context_exit[0], RuntimeError)

    def test_cursor_method_preserves_cursor_arguments(self):
        raw = FakeConnection()
        conn = HybridConnection(raw)
        cursor = conn.cursor()
        self.assertIsInstance(cursor, HybridCursor)
        self.assertIs(cursor._cursor, raw.cursor_instance)


if __name__ == "__main__":
    unittest.main()
