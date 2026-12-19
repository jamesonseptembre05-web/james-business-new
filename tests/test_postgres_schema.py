"""Static safety checks for the draft Supabase PostgreSQL schema.

Run with: python -m unittest discover -s tests -v
These checks do not connect to Supabase or apply the migration.
"""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "migrations" / "001_initial_postgres.sql"
EXPECTED_TABLES = {
    "products",
    "special_gallery",
    "product_media",
    "orders",
    "settings",
    "team_members",
    "staff_accounts",
    "staff_tasks",
    "staff_notifications",
    "staff_task_reports",
}


class PostgresSchemaSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = SCHEMA_PATH.read_text(encoding="utf-8")
        cls.normalized = re.sub(r"--[^\n]*", "", cls.sql).lower()

    def test_all_current_application_tables_are_declared(self):
        declared = set(re.findall(
            r"create\s+table\s+if\s+not\s+exists\s+([a-z_][a-z0-9_]*)",
            self.normalized,
        ))
        self.assertEqual(declared, EXPECTED_TABLES)

    def test_generated_ids_use_postgres_identity_columns(self):
        declarations = re.findall(
            r"id\s+bigint\s+generated\s+by\s+default\s+as\s+identity\s+primary\s+key",
            self.normalized,
        )
        self.assertEqual(len(declarations), 9)

    def test_relationships_are_enforced_with_foreign_keys(self):
        self.assertIn("product_id bigint not null references products(id)", self.normalized)
        self.assertIn("assigned_to bigint not null references staff_accounts(id)", self.normalized)
        self.assertIn("staff_id bigint not null references staff_accounts(id)", self.normalized)

    def test_staff_roles_and_media_types_are_constrained(self):
        self.assertIn("check (role in ('codirector', 'manager', 'employee'))", self.normalized)
        self.assertIn("check (media_type in ('image', 'video', 'video_link'))", self.normalized)

    def test_all_application_tables_enable_rls_and_revoke_public_data_api_access(self):
        # The migration uses one dynamic SQL loop; verify its exact allowlist so
        # this proves every expected table is covered.
        allowlist_match = re.search(
            r"tablename\s+in\s*\((.*?)\)",
            self.normalized,
            re.S,
        )
        self.assertIsNotNone(allowlist_match, "RLS table allowlist is missing")
        rls_tables = set(re.findall(r"'([a-z_][a-z0-9_]*)'", allowlist_match.group(1)))
        self.assertEqual(rls_tables, EXPECTED_TABLES)

        self.assertRegex(
            self.normalized,
            r"execute\s+format\(\s*'alter table %i enable row level security'\s*,\s*app_table\.tablename\s*\)",
        )
        for role in ("public", "anon", "authenticated"):
            with self.subTest(role=role):
                self.assertIn(
                    f"revoke all privileges on table %i from {role}",
                    self.normalized,
                )
        self.assertIn("revoke all privileges on all sequences in schema %i from public", self.normalized)
        self.assertIn("grant all privileges on all tables in schema %i to service_role", self.normalized)
        self.assertNotRegex(self.normalized, r"create\s+policy")
        self.assertNotRegex(self.normalized, r"grant\s+.*\s+to\s+(anon|authenticated)")

    def test_schema_does_not_seed_or_overwrite_business_data(self):
        self.assertNotRegex(self.normalized, r"\binsert\s+into\b")
        self.assertNotRegex(self.normalized, r"\btruncate\b")
        self.assertNotRegex(self.normalized, r"\bdrop\s+table\b")

    def test_app_uses_returning_for_all_generated_ids(self):
        app_source = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("last_insert_rowid()", app_source)
        self.assertNotIn(".lastrowid", app_source)
        self.assertEqual(len(re.findall(r"\bRETURNING\s+id\b", app_source, re.I)), 6)
        self.assertEqual(len(re.findall(r"order_id\s*=\s*order_result\.fetchone\(\)\[0\]", app_source)), 2)
        self.assertEqual(len(re.findall(r"task_id\s*=\s*task_result\.fetchone\(\)\[0\]", app_source)), 2)

    def test_shared_app_queries_avoid_sqlite_only_timestamp_and_collation(self):
        app_source = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("password_changed_at=strftime(", app_source.lower())
        self.assertNotIn("collate nocase", app_source.lower())
        self.assertIn("ORDER BY category", app_source)

    def test_settings_upserts_use_portable_conflict_syntax(self):
        app_source = (ROOT / "app.py").read_text(encoding="utf-8").lower()
        self.assertNotIn("insert or ignore", app_source)
        self.assertNotIn("insert or replace", app_source)
        self.assertIn("on conflict(key) do nothing", app_source)
        self.assertIn("on conflict(key) do update set value=excluded.value", app_source)

    def test_expected_lookup_indexes_exist(self):
        for index_name in (
            "idx_product_media_product_sort",
            "idx_staff_tasks_assigned_status",
            "idx_staff_notifications_staff",
            "idx_orders_receipt_token",
            "idx_staff_task_reports_task",
            "idx_staff_task_reports_staff",
        ):
            self.assertIn("create index if not exists " + index_name, self.normalized)

    def test_postgres_schema_columns_match_read_only_backup_preflight(self):
        from migrations.validate_sqlite_backup import EXPECTED_COLUMNS

        blocks = re.findall(
            r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z_][a-z0-9_]*)\s*\((.*?)\n\);",
            self.sql,
            re.I | re.S,
        )
        actual = {}
        for table, body in blocks:
            columns = re.findall(
                r"^\s*([a-z_][a-z0-9_]*)\s+(?:BIGINT|TEXT|INTEGER)\b",
                body,
                re.I | re.M,
            )
            actual[table.lower()] = tuple(column.lower() for column in columns)

        self.assertEqual(set(actual), set(EXPECTED_COLUMNS))
        for table, expected_columns in EXPECTED_COLUMNS.items():
            with self.subTest(table=table):
                self.assertEqual(set(actual[table]), set(expected_columns))
                self.assertEqual(len(actual[table]), len(expected_columns))

    def test_copy_utility_table_order_matches_schema_and_preflight(self):
        from migrations.copy_sqlite_to_postgres import IDENTITY_TABLES, TABLES
        from migrations.validate_sqlite_backup import EXPECTED_COLUMNS

        self.assertEqual(set(TABLES), set(EXPECTED_COLUMNS))
        self.assertEqual(len(TABLES), len(set(TABLES)))
        self.assertEqual(set(IDENTITY_TABLES), set(TABLES) - {"settings"})


if __name__ == "__main__":
    unittest.main()
