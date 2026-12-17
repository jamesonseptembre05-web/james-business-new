import sqlite3
import unittest

from scripts.preflight_sqlite_migration import inspect_database, TABLES


def make_db():
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, category TEXT, description TEXT, price INTEGER, stock INTEGER, image TEXT, visible INTEGER, price_visible INTEGER);
    CREATE TABLE special_gallery(id INTEGER PRIMARY KEY, category TEXT, title TEXT, description TEXT, event_date TEXT, image TEXT, visible INTEGER, is_featured INTEGER, sort_order INTEGER, created_at TEXT);
    CREATE TABLE product_media(id INTEGER PRIMARY KEY, product_id INTEGER, media_type TEXT, media_url TEXT, sort_order INTEGER, created_at TEXT);
    CREATE TABLE orders(id INTEGER PRIMARY KEY, customer TEXT, phone TEXT, address TEXT, method TEXT, reference TEXT, items TEXT, total INTEGER, status TEXT, created_at TEXT, payment_status TEXT, proof_image TEXT, color TEXT, proposed_price INTEGER, final_price INTEGER, customer_message TEXT, payer_name TEXT, payer_phone TEXT, receipt_token TEXT, whatsapp TEXT, discovery_source TEXT, customer_rating INTEGER, testimonial TEXT, testimonial_consent INTEGER, would_recommend TEXT, delivered_by TEXT, delivered_at TEXT);
    CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE team_members(id INTEGER PRIMARY KEY, name TEXT, role TEXT, bio TEXT, image TEXT, visible INTEGER);
    CREATE TABLE staff_accounts(id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, role TEXT, department TEXT, password_hash TEXT, active INTEGER, created_at TEXT, password_changed_at TEXT);
    CREATE TABLE staff_tasks(id INTEGER PRIMARY KEY, title TEXT, description TEXT, assigned_to INTEGER, status TEXT, due_date TEXT, created_at TEXT);
    CREATE TABLE staff_notifications(id INTEGER PRIMARY KEY, staff_id INTEGER, message TEXT, task_id INTEGER, created_at TEXT);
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
        db.execute("INSERT INTO product_media (id, product_id, media_type, media_url, sort_order, created_at) VALUES (1, 404, 'image', '', 0, '')")
        report = inspect_database(db)
        self.assertTrue(any("product_media.product_id: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_orphan_staff_task(self):
        db = make_db()
        db.execute("INSERT INTO staff_tasks (id, title, description, assigned_to, status, due_date, created_at) VALUES (1, 't', '', 404, 'An atant', '', '')")
        report = inspect_database(db)
        self.assertTrue(any("staff_tasks.assigned_to: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_orphan_notification_staff(self):
        db = make_db()
        db.execute("INSERT INTO staff_notifications (id, staff_id, message, task_id, created_at) VALUES (1, 404, 'm', 0, '')")
        report = inspect_database(db)
        self.assertTrue(any("staff_notifications.staff_id: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_invalid_staff_role(self):
        db = make_db()
        db.execute("INSERT INTO staff_accounts (id, username, full_name, role, department, password_hash, active, created_at, password_changed_at) VALUES (1, 'u', 'U', 'unknown', 'Jeneral', 'x', 1, '', '')")
        report = inspect_database(db)
        self.assertTrue(any("staff_accounts.role: 1" in p for p in report["problems"]))
        db.close()

    def test_detects_invalid_media_type(self):
        db = make_db()
        db.execute("INSERT INTO products (id, name) VALUES (1, 'p')")
        db.execute("INSERT INTO product_media (id, product_id, media_type, media_url, sort_order, created_at) VALUES (1, 1, 'other', '', 0, '')")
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
                product_id INTEGER NOT NULL REFERENCES products(id),
                media_type TEXT NOT NULL,
                media_url TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT
            )
        """)
        db.execute("INSERT INTO product_media (id, product_id, media_type, media_url, sort_order, created_at) VALUES (1, 404, 'image', '', 0, '')")
        report = inspect_database(db)
        self.assertTrue(any("SQLite foreign_key_check: 1 violation(s)" in p for p in report["problems"]))
        db.close()


    def test_detects_missing_required_column(self):
        db = make_db()
        db.execute("ALTER TABLE products DROP COLUMN price_visible")
        report = inspect_database(db)
        self.assertTrue(any("Missing required columns in products: price_visible" in p for p in report["problems"]))
        db.close()


if __name__ == "__main__":
    unittest.main()
