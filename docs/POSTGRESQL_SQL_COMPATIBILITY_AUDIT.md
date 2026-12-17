# PostgreSQL application SQL compatibility audit

Checked against `app.py` on `staging/postgresql-adapter`. This is a
preparation checklist only. No Flask runtime code was changed by this audit.

## SQLite-specific application startup and schema behavior

| Current construct | Approx. location | Required migration work |
|---|---:|---|
| `sqlite3.connect(DB_PATH)` and `sqlite3.Row` | `connect()`, ~681 | Introduce a tested backend factory and row compatibility contract; keep SQLite path working. |
| `PRAGMA table_info(...)` | `add_column()`, ~687 | Replace runtime schema mutation with versioned PostgreSQL migrations; do not run SQLite PRAGMA on PostgreSQL. |
| `executescript(...)` and `AUTOINCREMENT` | `init_db()`, ~695 onward | Separate schema creation from app startup; PostgreSQL DDL is already staged in migrations. |
| `sqlite_master` inspection and table rebuild | `init_db()`, ~800 | Replace with migration versioning; do not attempt the SQLite table-copy/rename sequence on PostgreSQL. |
| `INSERT OR IGNORE` | settings defaults, ~849 | Use PostgreSQL `INSERT ... ON CONFLICT DO NOTHING`. |
| `COLLATE NOCASE` | product category ordering, ~1628 | Define explicit case-insensitive ordering, such as `ORDER BY lower(category)`, and verify expected locale behavior. |

## SQLite-specific SQL and exception handling in routes

| Current construct | Approx. location | Required migration work |
|---|---:|---|
| `last_insert_rowid()` | orders ~1868, ~1987; tasks ~2137, ~2492 | Use explicit `INSERT ... RETURNING id`; see generated-ID inventory. |
| cursor `.lastrowid` | product creation ~2869 | Use `RETURNING id` and preserve product-media behavior. |
| `strftime('%Y-%m-%d %H:%M:%f','now')` | staff password timestamps ~2087, ~2186, ~2601 | Replace with a consistent PostgreSQL timestamp expression and preserve the application's stored timestamp format. |
| `sqlite3.IntegrityError` | staff create/edit routes ~2070, ~2547, ~2579 | Catch backend-neutral uniqueness errors or map psycopg exceptions; only translate uniqueness conflicts, not all database failures. |
| `INSERT OR REPLACE` | settings update, ~3065 | Replace with `INSERT ... ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value`; SQLite REPLACE delete-and-insert semantics must not be copied blindly. |

## Backup and restore are a separate migration concern

The current backup/restore flow explicitly opens SQLite files, runs
`PRAGMA integrity_check`, queries `sqlite_master`, and replaces the live
SQLite database file. Those operations are not portable to PostgreSQL.

Before enabling a PostgreSQL runtime, the product backup/restore feature needs
a backend-aware design. A PostgreSQL backup must not be implemented by copying
or replacing a SQLite file. The upload-folder and Supabase Storage media
workflow must also remain intact.

## Compatibility and acceptance requirements

- Keep SQLite as the current production backend until all PostgreSQL paths have
  route-level and integration coverage.
- Preserve existing settings, products, orders, employee accounts, tasks,
  notifications, gallery entries, product media and customer-facing messages.
- Verify uniqueness conflict behavior and transaction rollback for each route.
- Verify timestamps, case-insensitive category ordering and upsert behavior.
- Give backup/restore a separate PostgreSQL-safe workflow before switching.
- Do not change Render environment variables, production database files,
  Supabase settings or Storage objects during this preparation.

## Status

The staged `db_compat.py` helper and migration scripts are building blocks,
not a complete runtime adapter. The staged PostgreSQL integration workflow
tests schema creation and guarded copying against an isolated disposable
PostgreSQL service. It does not connect to production and does not prove that
the Flask routes run on PostgreSQL.
