import sqlite3
import unittest

from scripts.sqlite_snapshot_manifest import TABLES, build_manifest


def make_db():
    db = sqlite3.connect(":memory:")
    for table in TABLES:
        if table == "settings":
            db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
        else:
            db.execute(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY, value TEXT)')
    return db


class SQLiteSnapshotManifestTests(unittest.TestCase):
    def test_manifest_has_counts_and_hashes_without_row_values(self):
        db = make_db()
        db.execute("INSERT INTO products(id, value) VALUES (1, 'private customer detail')")
        manifest = build_manifest(db)
        product = manifest["tables"]["products"]
        self.assertEqual(product["row_count"], 1)
        self.assertEqual(len(product["sha256"]), 64)
        self.assertNotIn("private customer detail", str(manifest))
        db.close()

    def test_manifest_is_deterministic(self):
        db = make_db()
        db.executemany(
            "INSERT INTO products(id, value) VALUES (?, ?)",
            [(2, "second"), (1, "first")],
        )
        first = build_manifest(db)
        second = build_manifest(db)
        self.assertEqual(first, second)
        db.close()

    def test_table_content_change_changes_digest(self):
        db = make_db()
        db.execute("INSERT INTO products(id, value) VALUES (1, 'before')")
        before = build_manifest(db)["tables"]["products"]["sha256"]
        db.execute("UPDATE products SET value='after' WHERE id=1")
        after = build_manifest(db)["tables"]["products"]["sha256"]
        self.assertNotEqual(before, after)
        db.close()

    def test_missing_table_is_rejected(self):
        db = make_db()
        db.execute("DROP TABLE orders")
        with self.assertRaisesRegex(ValueError, "Missing required tables: orders"):
            build_manifest(db)
        db.close()


if __name__ == "__main__":
    unittest.main()
