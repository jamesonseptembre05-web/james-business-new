"""Tests for the read-only SQLite source-backup preflight."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from migrations.validate_sqlite_backup import EXPECTED_COLUMNS, validate


FOREIGN_KEYS = {
    "product_media": ("product_id", "products", "id"),
    "staff_tasks": ("assigned_to", "staff_accounts", "id"),
    "staff_notifications": ("staff_id", "staff_accounts", "id"),
}


def create_database(path, omit_column=None, extra_column=None):
    db = sqlite3.connect(path)
    try:
        for table, columns in EXPECTED_COLUMNS.items():
            definitions = []
            for column in columns:
                if (table, column) == omit_column:
                    continue
                if column == "id" or (table == "settings" and column == "key"):
                    definitions.append(f'"{column}" TEXT PRIMARY KEY')
                else:
                    definitions.append(f'"{column}" TEXT')
            if extra_column and extra_column[0] == table:
                definitions.append(f'"{extra_column[1]}" TEXT')
            fk = FOREIGN_KEYS.get(table)
            if fk:
                definitions.append(
                    f'FOREIGN KEY ("{fk[0]}") REFERENCES "{fk[1]}"("{fk[2]}")'
                )
            db.execute(f'CREATE TABLE "{table}" ({", ".join(definitions)})')
        db.commit()
    finally:
        db.close()


class SQLiteBackupPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "backup.db"

    def tearDown(self):
        self.temp.cleanup()

    def test_accepts_exact_nine_table_backup(self):
        create_database(self.path)
        counts = validate(self.path)
        self.assertEqual(counts, {table: 0 for table in EXPECTED_COLUMNS})

    def test_rejects_missing_column(self):
        create_database(self.path, omit_column=("products", "stock"))
        with self.assertRaisesRegex(RuntimeError, "products.*stock"):
            validate(self.path)

    def test_rejects_unexpected_column(self):
        create_database(self.path, extra_column=("products", "unexpected"))
        with self.assertRaisesRegex(RuntimeError, "products.*unexpected"):
            validate(self.path)

    def test_rejects_foreign_key_violations(self):
        create_database(self.path)
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA foreign_keys=OFF")
            columns = EXPECTED_COLUMNS["product_media"]
            values = [None] * len(columns)
            values[columns.index("product_id")] = "999"
            db.execute(
                f'INSERT INTO product_media ({", ".join(columns)}) '
                f'VALUES ({", ".join("?" for _ in columns)})',
                values,
            )
            db.commit()
        finally:
            db.close()
        with self.assertRaisesRegex(RuntimeError, "Foreign-key check failed"):
            validate(self.path)

    def test_missing_file_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "not found"):
            validate(self.path)


if __name__ == "__main__":
    unittest.main()
