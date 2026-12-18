"""Safety tests for repeatable SQLite application initialization."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

import app


class InitDatabaseSafetyTests(unittest.TestCase):
    def test_restart_preserves_existing_prices_settings_and_custom_products(self):
        original_db_path = app.DB_PATH
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                app.DB_PATH = str(Path(temp_dir) / "init-safety.db")

                # First startup creates the schema and the initial catalogue.
                app.init_db()

                with sqlite3.connect(app.DB_PATH) as db:
                    db.execute(
                        "UPDATE products SET price=? WHERE name=?",
                        (14000, "Moulin Modèl 180"),
                    )
                    db.execute(
                        "UPDATE settings SET value=? WHERE key=?",
                        ("Custom business address", "address"),
                    )
                    db.execute(
                        """INSERT INTO products
                           (name, category, description, price, stock, image)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        ("Customer Custom Product", "Custom", "Keep this item", 12345, 7, "custom.jpg"),
                    )
                    db.commit()

                # A second startup must not overwrite business-managed data.
                app.init_db()
                app.init_db()

                with sqlite3.connect(app.DB_PATH) as db:
                    model_180 = db.execute(
                        "SELECT price FROM products WHERE name=? ORDER BY id LIMIT 1",
                        ("Moulin Modèl 180",),
                    ).fetchone()
                    address = db.execute(
                        "SELECT value FROM settings WHERE key='address'"
                    ).fetchone()
                    custom_product = db.execute(
                        """SELECT category, description, price, stock, image
                           FROM products WHERE name=?""",
                        ("Customer Custom Product",),
                    ).fetchone()
                    media_count = db.execute(
                        """SELECT COUNT(*) FROM product_media
                           WHERE product_id=(SELECT id FROM products
                                             WHERE name='Moulin Modèl 180'
                                             ORDER BY id LIMIT 1)"""
                    ).fetchone()[0]
                    product_count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]

                self.assertEqual(model_180, (14000,))
                self.assertEqual(address, ("Custom business address",))
                self.assertEqual(
                    custom_product,
                    ("Custom", "Keep this item", 12345, 7, "custom.jpg"),
                )
                self.assertEqual(media_count, 2)
                self.assertEqual(product_count, 3)
        finally:
            app.DB_PATH = original_db_path


    def test_fresh_database_uses_confirmed_model_180_price_and_no_model_150_photo(self):
        original_db_path = app.DB_PATH
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                app.DB_PATH = str(Path(temp_dir) / "fresh-catalogue.db")
                app.init_db()
                with sqlite3.connect(app.DB_PATH) as db:
                    model_180 = db.execute(
                        "SELECT price, description FROM products WHERE name=?",
                        ("Moulin Modèl 180",),
                    ).fetchone()
                    model_150 = db.execute(
                        "SELECT price, image FROM products WHERE name=?",
                        ("Moulin Modèl 150",),
                    ).fetchone()
                self.assertEqual(model_180[0], 14000)
                self.assertIn("7.5 HP", model_180[1])
                self.assertIn("gazolin", model_180[1].lower())
                self.assertEqual(model_150, (0, ""))
        finally:
            app.DB_PATH = original_db_path



if __name__ == "__main__":
    unittest.main()
