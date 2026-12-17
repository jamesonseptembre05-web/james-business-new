import unittest
from pathlib import Path

from scripts.audit_postgresql_runtime_readiness import ROOT, audit_source


class RuntimeReadinessAuditTests(unittest.TestCase):
    def test_reports_known_sqlite_runtime_dependencies(self):
        source = """
conn = sqlite3.connect(DB_PATH)
conn.executescript(schema)
cursor.execute("PRAGMA table_info(products)")
cursor.execute("SELECT last_insert_rowid()")
new_id = cursor.lastrowid
cursor.execute("INSERT OR IGNORE INTO settings(key) VALUES (?)")
cursor.execute("INSERT OR REPLACE INTO settings(key) VALUES (?)")
cursor.execute("SELECT * FROM products COLLATE NOCASE")
cursor.execute("SELECT strftime('%Y', created_at)")
raise sqlite3.IntegrityError()
"""
        labels = [label for _, label in audit_source(source)]
        self.assertIn("sqlite3 connection", labels)
        self.assertIn("SQLite executescript", labels)
        self.assertIn("SQLite PRAGMA", labels)
        self.assertIn("SQLite generated-ID query", labels)
        self.assertIn("SQLite lastrowid property", labels)
        self.assertIn("SQLite INSERT OR IGNORE", labels)
        self.assertIn("SQLite INSERT OR REPLACE", labels)
        self.assertIn("SQLite NOCASE collation", labels)
        self.assertIn("SQLite strftime SQL function", labels)
        self.assertIn("SQLite exception type", labels)

    def test_does_not_misclassify_python_datetime_strftime(self):
        source = """
stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_UTC")
delivered_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
cursor.execute("UPDATE staff_accounts SET changed_at=strftime('%Y-%m-%d','now')")
"""
        findings = audit_source(source)
        self.assertEqual(
            findings,
            [(4, "SQLite strftime SQL function")],
        )

    def test_returns_line_numbers(self):
        findings = audit_source("first = 1\nsqlite3.connect(path)")
        self.assertEqual(findings, [(2, "sqlite3 connection")])

    def test_clean_source_has_no_findings(self):
        self.assertEqual(audit_source("value = 42\nprint(value)"), [])

    def test_staging_does_not_activate_postgresql_factory_in_app(self):
        app_source = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotRegex(app_source, r"(?m)^\\s*(?:from\\s+db_factory\\s+import|import\\s+db_factory)")
        self.assertNotIn("create_connection(", app_source)
        self.assertIn("sqlite3.connect(DB_PATH)", app_source)


if __name__ == "__main__":
    unittest.main()
