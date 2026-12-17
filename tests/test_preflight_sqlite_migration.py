import sqlite3
import unittest

from scripts.preflight_sqlite_migration import inspect_database, TABLES


def make_db():
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE products(id INTEGER PRIMARY KEY);
    CREATE TABLE special_gallery(id INTEGER PRIMARY KEY);
    CREATE TABLE product_media(id INTEGER PRIMARY KEY, product_id INTEGER, media_type TEXT);
    CREATE TABLE orders(id INTEGER PRIMARY KEY);
    CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE team_members(id INTEGER PRIMARY KEY);
    CREATE TABLE staff_accounts(id INTEGER PRIMARY KEY, role TEXT);
    CREATE TABLE staff_tasks(id INTEGER PRIMARY KEY, assigned_to INTEGER);
    CREATE TABLE staff_notifications(id INTEGER PRIMARY KEY, staff_id INTEGER);
    """)
    return db


class SQLiteMigrationPreflightTests(unittest.TestCase):
    def test_empty_valid_database_passes(self):
        db = make_db()
        report = inspect_database(db)
        self.assertEqual(report["problems"], [])
        self.assertEqual(set(report["counts"]), set(TABLES))
        db.close()

    def test_detects_orphan_product_media(self):
        db = make_db()
        db.execute("INSERT INTO product_media VALUES (1, 404, 'image')")
        report = inspect_database(db)
        self.assertTrue(any("product_media.product_id: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_orphan_staff_task(self):
        db = make_db()
        db.execute("INSERT INTO staff_tasks VALUES (1, 404)")
        report = inspect_database(db)
        self.assertTrue(any("staff_tasks.assigned_to: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_orphan_notification_staff(self):
        db = make_db()
        db.execute("INSERT INTO staff_notifications VALUES (1, 404)")
        report = inspect_database(db)
        self.assertTrue(any("staff_notifications.staff_id: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_invalid_staff_role(self):
        db = make_db()
        db.execute("INSERT INTO staff_accounts VALUES (1, 'unknown')")
        report = inspect_database(db)
        self.assertTrue(any("staff_accounts.role: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_invalid_media_type(self):
        db = make_db()
        db.execute("INSERT INTO products VALUES (1)")
        db.execute("INSERT INTO product_media VALUES (1, 1, 'other')")
        report = inspect_database(db)
        self.assertTrue(any("product_media.media_type: 1" in p for p in report["problems"]))
        db.close()


    def test_detects_missing_required_table(self):
        db = make_db()
        db.execute("DROP TABLE special_gallery")
        report = inspect_database(db)
        self.assertTrue(any("Missing required table: special_gallery" in p for p in report["problems"]))
        db.close()

    def test_detects_declared_foreign_key_violation(self):
        db = make_db()
        db.execute("DROP TABLE product_media")
        db.execute("""
            CREATE TABLE product_media(
                id INTEGER PRIMARY KEY,
                product_id INTEGER REFERENCES products(id),
                media_type TEXT
            )
        """)
        db.execute("INSERT INTO product_media VALUES (1, 404, 'image')")
        report = inspect_database(db)
        self.assertTrue(any("SQLite foreign_key_check: 1 violation(s)" in p for p in report["problems"]))
        db.close()


if __name__ == "__main__":
    unittest.main()
