import unittest

from db_compat import HybridRow, qmark_to_format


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


if __name__ == "__main__":
    unittest.main()
