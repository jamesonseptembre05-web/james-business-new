# PostgreSQL migration plan (staging only)

### Generated IDs during application migration

PostgreSQL callers must use an explicit `INSERT ... RETURNING id` path wherever
the current SQLite application reads `last_insert_rowid()`. The staging-only
`HybridConnection.insert_returning_id()` helper now appends a validated
`RETURNING` clause to one `INSERT INTO` statement and returns the generated
identifier. It rejects non-INSERT statements, multi-statement SQL, existing
`RETURNING` clauses, and unsafe identifier names. This helper is not wired
into `app.py`; the existing order/task routes still use SQLite semantics and
must remain unchanged until route-level PostgreSQL tests cover their complete
transactions and side effects.

## Safety boundary

- This document applies to `staging/postgresql-adapter` only.
- Do not change `main`, Render environment variables, or the live service until the migration has passed the acceptance checks below.
- Keep the current SQLite implementation available as a fallback until a verified data migration and rollback procedure exist.
- Never place database credentials in source control, logs, test fixtures, or this document.

## Current implementation findings

The current application in `app.py` is SQLite-specific throughout, not just at connection setup:

- `connect()` opens `sqlite3.connect(DB_PATH)` and returns `sqlite3.Row` rows.
- `init_db()` uses `executescript`, SQLite `AUTOINCREMENT`, `PRAGMA table_info`, and `sqlite_master`.
- Schema setup performs incremental additions to the `products`, `orders`, and `staff_accounts` tables, and rebuilds an older `staff_accounts` table to update its role constraint.
- Order and staff-task creation use `SELECT last_insert_rowid()`; product creation relies on cursor `.lastrowid`.
- Settings use `INSERT OR IGNORE` and `INSERT OR REPLACE`.
- Other SQLite-specific expressions include `strftime(...)`, `COLLATE NOCASE`, and `sqlite3.IntegrityError`.
- Backup and restore operate on SQLite database files: they use SQLite's backup API, `PRAGMA integrity_check`, `sqlite_master`, and replace the local database file.
- The application also backs up local uploads and Supabase Storage objects. Those media workflows must remain intact.

## Data and feature scope

The PostgreSQL schema and migration must preserve all existing records and behavior for:

1. `products` and `product_media` (including visibility, pricing, stock, images, and videos).
2. `special_gallery`.
3. `orders` (customer details, item descriptions, payment method/reference, payment proof, statuses, pricing, receipt token, delivery, rating, and testimonial fields).
4. `settings`.
5. `team_members`.
6. `staff_accounts` (unique usernames, role constraints, active state, password hashes, and password-change timestamps).
7. `staff_tasks` and `staff_notifications`.

The existing Supabase Storage bucket remains the photo/media store; moving relational records to PostgreSQL must not rewrite or delete Supabase objects or their public URLs.

## Required implementation approach

1. Add a PostgreSQL driver as a pinned dependency, but do not activate it by changing production settings.
2. Introduce an explicit database backend selector. PostgreSQL should only be selected when a dedicated PostgreSQL connection setting is present and its connection check succeeds. Otherwise retain the current SQLite behavior.
3. Use a connection/cursor compatibility layer only if it preserves the row access patterns used by the application (both numeric and named indexing), parameter binding, transactions, row counts, and generated IDs. Prefer explicit `RETURNING id` for PostgreSQL inserts over relying on SQLite's `lastrowid` behavior.
4. Create PostgreSQL-native schema initialization and versioned migrations. Use `information_schema` for schema inspection and PostgreSQL constraints/identity columns. Do not run SQLite schema-rebuild logic on PostgreSQL.
5. Translate each SQLite-only SQL construct deliberately: conflict handling, case-insensitive matching, timestamps, generated IDs, and integrity exceptions. Do not perform unsafe global string replacements on SQL.
6. Implement a database-neutral backup/export and validated restore/import path before enabling PostgreSQL. Keep media backup/restore, ZIP path validation, and Supabase Storage behavior.
7. Add an explicit, repeatable SQLite-to-PostgreSQL data migration with row counts, foreign-key validation, identity-sequence repair, and a rollback plan. It must not seed duplicate sample products or overwrite live settings.
8. Keep database credentials in Render's secret environment settings only. Use a dedicated variable such as `SUPABASE_DATABASE_URL` during staged rollout; do not repurpose an unknown existing `DATABASE_URL` value.

## Acceptance checks before any production cutover

- Python syntax/compile checks and application startup using SQLite.
- PostgreSQL startup against a disposable test database, including a second startup to prove migrations are idempotent.
- CRUD tests for every table listed above, including generated IDs, uniqueness, foreign keys, and transaction rollback.
- Customer order tests for cash-on-delivery and MonCash/NatCash flows, including proof-image handling and receipt links.
- Admin/staff tests: login, role permissions, create/edit/revoke/restore accounts, task assignment, notifications, and password changes.
- Product/media/gallery/team/settings tests, including Supabase URLs.
- Backup creation and restore tests in both directions where supported; reject corrupt/incomplete archives without changing live data.
- SQLite-to-PostgreSQL migration test using a copy of a real backup, with before/after row counts and representative record comparisons.
- Verify no production change until all checks pass and a tested rollback is ready.

## Current status

- Added `migrations/postgresql/001_initial_schema.sql` on the staging branch. It defines the nine relational tables and useful indexes, with identity columns and the currently observed fields.
- The schema file was fetched back from GitHub and checked to contain all nine tables.
- Added `scripts/validate_postgresql_schema.py`, a standard-library-only static validator for the required tables/columns, PostgreSQL identity keys, transaction wrapper, and accidental SQLite-only syntax. It does not connect to or modify any database.
- This SQL has **not** been executed against PostgreSQL yet. No PostgreSQL server credentials are available in this workflow, so syntax/runtime, constraint behavior, and idempotent second-run checks remain pending.
- The application still uses SQLite; this migration file is not wired into startup and does not change the live site.
- No SQLite data has been copied. No database credentials, Render environment settings, Supabase objects, or production data were changed.

## Latest static verification
- The schema definition was checked against all nine expected tables and their required columns; the identity-primary-key and SQLite-syntax checks reported no issues in the reviewed schema text.
- A GitHub Actions workflow was added to repeat the validator checks on pushes and pull requests to this staging branch.
- This is static verification only. It does not prove that PostgreSQL accepts the SQL, that the application works with PostgreSQL, or that existing data can be migrated safely.

## Detailed application compatibility inventory (2026-12-17)

A fresh read of the complete staging-branch `app.py` (3,092 lines) confirmed that database compatibility work must cover more than the initial connection function:

- The application has approximately 120 SQL execution call sites. A mechanical review found SQLite-specific constructs in schema setup, settings writes, category sorting, timestamps, generated-ID retrieval, and backup/restore.
- Startup/schema code uses `PRAGMA table_info`, `executescript`, `sqlite_master`, `AUTOINCREMENT`, and an in-place `staff_accounts` table rebuild. This needs a separate PostgreSQL migration path, not a simple query-placeholder adapter.
- Generated IDs are retrieved with `last_insert_rowid()` for orders and staff tasks and with cursor `.lastrowid` for product creation. These call sites need explicit PostgreSQL `RETURNING id` handling.
- Settings writes use both `INSERT OR IGNORE` and `INSERT OR REPLACE`; these require intentional PostgreSQL `ON CONFLICT` semantics.
- SQL uses `strftime(...)` for password-change timestamps and `COLLATE NOCASE` for category ordering. These need deliberate PostgreSQL equivalents.
- Exception handling explicitly catches `sqlite3.IntegrityError` in multiple staff/order flows. The PostgreSQL backend must map integrity exceptions without masking unrelated errors.
- Backup/restore directly opens SQLite files, runs `PRAGMA integrity_check`, reads `sqlite_master`, and swaps database files. These endpoints cannot be considered PostgreSQL-compatible until a separate validated export/import implementation exists.
- Row access in the application includes both named keys (for example, `row["role"]`) and numeric indexing (for example, `fetchone()[0]`). Any compatibility row type must preserve both forms.

This inventory is a source review, not a runtime test. It does not modify application code or connect to either database. The migration remains staging-only and PostgreSQL activation remains blocked until the acceptance checks above pass.


## Additional schema compatibility review (2026-12-17)

- Reviewed the live-branch SQLite table declarations and incremental `add_column` definitions against the staged PostgreSQL DDL.
- Found several staged `NOT NULL` constraints that were stricter than the corresponding SQLite declarations, including optional descriptive/media fields, timestamps, and notification task IDs. Existing SQLite rows may legally contain NULL in those columns, so a direct copy could fail.
- Relaxed the corresponding PostgreSQL column constraints while retaining the application's explicit NOT NULL requirements, defaults, identity keys, unique username constraint, role/media checks, and foreign keys.
- This is a schema-compatibility adjustment only. It does not migrate or normalize records and does not prove runtime PostgreSQL behavior.
- The regression test fixture for the schema validator was corrected after its first CI run failed because its test replacement string did not match the actual SQL line. The corrected commit's GitHub Actions run completed successfully: [run 50126707598](https://github.com/jamesonseptembre05-web/james-business-new/actions/runs/50126707598).
- The adjusted DDL is still awaiting a PostgreSQL parser/runtime test against a disposable database. Production remains on SQLite; no Render settings, live data, or Supabase objects were changed.


## Nullability regression coverage (2026-12-17)

- Added a regression test for the SQLite columns that are nullable in the current live schema, including optional product descriptions/images, order metadata, timestamps, staff-task descriptions, and notification task IDs.
- The test checks that the PostgreSQL DDL does not accidentally add `NOT NULL` to those columns, preventing a schema-only migration from rejecting existing NULL values.
- GitHub Actions completed successfully for commit `1a1ddbd5ed7ecf974de15cb4229a21e7e823b8b6`: [run 50127208748](https://github.com/jamesonseptembre05-web/james-business-new/actions/runs/50127208748).
- This remains static regression coverage. A live PostgreSQL parser/runtime test and a copy-based data migration test are still required; neither is available in this environment. No production deployment or database changes were made.

### Timestamp representation compatibility review

- The current SQLite schema stores all `created_at` values as TEXT (with `CURRENT_TIMESTAMP` defaults), not as a native timestamp type.
- The PostgreSQL staging DDL therefore uses TEXT for those six `created_at` columns. This preserves the existing string representation returned to the Flask application and avoids introducing Python datetime objects during an initial copy.
- This is a compatibility decision for the first migration stage; timestamp parsing, sorting, and timezone semantics still require application-level integration tests before production use.
- No application code, production database, Render environment, or Supabase resources were changed.

### Identity sequence alignment requirement

- SQLite primary-key IDs must be copied unchanged so existing order, product-media, staff-task, and notification relationships remain intact.
- Because the PostgreSQL identity columns use `GENERATED BY DEFAULT`, explicit IDs can be imported, but PostgreSQL sequences must then be advanced to at least each table's maximum imported ID before new inserts are allowed.
- The eventual importer must perform sequence alignment for every identity-backed table in the same controlled migration procedure and verify the next generated ID does not collide.
- This has not been implemented or run yet; no rows have been copied.

### Read-only SQLite migration preflight (2026-12-17)

- Added `scripts/preflight_sqlite_migration.py`. It opens only a user-supplied SQLite backup copy in read-only mode and reports row counts for the nine expected tables.
- It checks for missing tables, orphan product-media references, orphan staff-task assignments, orphan notification staff references, invalid staff roles, invalid media types, and SQLite foreign-key violations.
- The script does not connect to PostgreSQL, edit the SQLite source, repair records, or print customer/order contents. It exits non-zero when a blocker is found.
- Added unit tests using temporary in-memory SQLite databases, including valid, orphan-reference, and invalid-enum cases.
- This is a preflight tool only; it does not perform a data transfer. Run it against a verified copy of the production backup, never the only live database file.
### Preflight schema and integrity coverage (2026-12-17)

- Extended the read-only preflight to run SQLite `PRAGMA integrity_check` and report a blocker when the database is not healthy.
- Added explicit required-column checks for all nine tables against the staged PostgreSQL schema, so incomplete/older table layouts are reported before row-level queries run.
- Expanded the fixture to model the complete expected table columns and added a regression test for a missing required column.
- Kept the checks read-only. The preflight still reports counts and compatibility blockers only; it does not repair, normalize, or transfer any records.
- GitHub Actions passed for commit `417297ee8d039a9b777990db92f7ae10f6e1f6d2`: [run 50132602700](https://github.com/jamesonseptembre05-web/james-business-new/actions/runs/50132602700).
- The earlier intermediate commits in this test iteration had failing CI runs while the fixture was being brought into alignment; the latest commit above is the verified passing state.
- This remains static/unit-test verification. No production SQLite backup has been inspected, no PostgreSQL server has been connected, and no Render/Supabase settings or production data have been changed.
### Privacy-preserving SQLite snapshot manifest (2026-12-17)

- Added `scripts/sqlite_snapshot_manifest.py` to produce a before/after comparison manifest from a verified SQLite backup copy.
- The script opens the source database in read-only mode, checks SQLite integrity and foreign-key consistency, and requires all nine application tables.
- For each table it records column names, row count, and a deterministic SHA-256 digest over rows ordered by primary key. It does not include row values, customer names, phone numbers, order contents, or password hashes in the manifest.
- Example: `python scripts/sqlite_snapshot_manifest.py /path/to/verified-copy.db --output before-migration-manifest.json`.
- The manifest is a verification aid, not a data exporter or importer. Matching counts and hashes can help prove a copy is exact; differing hashes identify a table requiring investigation without exposing its contents.
- Added unit tests for privacy, deterministic output, content-change detection, and missing-table rejection. CI now compiles the safety scripts and runs the full test suite.
- This does not connect to PostgreSQL or change production. A real backup copy and a disposable PostgreSQL test database are still required before implementing or testing record transfer.
### Before/after manifest comparison

- Added `scripts/compare_sqlite_manifests.py` to compare two privacy-preserving table manifests.
- The comparison reports only table/column presence, row-count differences, and digest differences; it never prints individual records.
- A successful comparison requires every table's column list, row count, and SHA-256 digest to match exactly.
- Example: `python scripts/compare_sqlite_manifests.py before.json after.json`.
- Added unit tests for exact matches, row-count differences, digest differences, column differences, and missing tables. CI compiles the comparison tool and runs the full test suite.
- Important: this comparator is designed for like-for-like snapshots using the same canonical value representation. It is not yet a PostgreSQL manifest reader; a future PostgreSQL-side verifier must normalize PostgreSQL values identically before using these hashes.
### SQLite/PostgreSQL schema-parity guard

- Added scripts/validate_schema_parity.py. It reads the existing app.py SQLite CREATE TABLE definitions and also collects the incremental add_column(...) migrations, then compares all nine tables with the staged PostgreSQL DDL.
- The check fails if PostgreSQL is missing a SQLite column, adds an unexpected column, or lacks a table definition.
- Added tests for current parity, incremental columns, missing/extra columns, and missing table definitions.
- GitHub Actions now compiles and runs this parity check on staging changes.
- This is a structural column check only: it does not yet prove matching data types, defaults, nullability, indexes, constraints, SQL behavior, or runtime compatibility. Those still require separate tests before cutover.
### Guarded SQLite-to-PostgreSQL copy runner

- Added scripts/migrate_sqlite_to_postgresql.py. It defaults to dry-run: it opens only a user-supplied SQLite backup copy in read-only mode, runs the preflight checks, and reports per-table row counts without opening a PostgreSQL connection.
- The optional apply path requires both --apply and --confirm-target-is-disposable, plus the local JAMES_BUSINESS_POSTGRES_DSN environment variable. No DSN or password is stored in source control.
- Before writing, it checks that all nine PostgreSQL tables exist, their columns exactly match the SQLite source order, each ID column is a PostgreSQL identity column, and every target table is empty. It refuses to merge into a non-empty database.
- It copies rows in foreign-key dependency order, preserves existing IDs, advances identity sequences, and verifies target row counts inside one PostgreSQL transaction. Any exception rolls back the target transaction. It never drops/truncates tables or modifies the SQLite source or Supabase media.
- Added a pinned psycopg driver dependency on the staging branch and unit tests for dependency order, identifier safety, target emptiness, schema matching, and identity-column requirements.
- This runner has NOT been executed against PostgreSQL. Unit tests use a fake target cursor; a real disposable PostgreSQL integration test, exact before/after content verification, and full application compatibility tests remain required. Do not use it with production credentials or a production database.
### Disposable PostgreSQL integration test

- Added tests/test_postgresql_copy_integration.py. When a disposable PostgreSQL DSN is provided, it creates the staged schema, builds a temporary SQLite fixture with representative rows in all nine tables, runs the real copy function, and checks copied values, foreign-key relationships, row counts, and identity sequence advancement.
- GitHub Actions now starts an isolated PostgreSQL 16 service container for this test, installs the pinned dependencies, and runs the integration test independently from the static/unit-test job.
- The integration fixture contains synthetic test records only. It does not connect to Supabase, Render, the production database, or customer data.
- This is a CI integration test against a fresh disposable PostgreSQL service, not a test against the user's Supabase project. A separate staging database supplied by the user is not required for this CI check.
### Application row-access compatibility primitive

- A fresh scan of app.py confirms that database result rows are accessed both by numeric index (fetchone()[0]) and by column name (row["role"], row["id"], and similar patterns).
- Added a standalone HybridRow helper in db_compat.py. It supports both access styles, plus keys(), values(), items(), get(), and as_dict().
- Added unit tests for integer/named indexing, missing columns, invalid key types, metadata length mismatch, and mapping helpers.
- The helper is not connected to the live Flask app yet. Cursor metadata conversion, fetch methods, transaction/context-manager behavior, generated IDs, and application startup still need to be implemented and tested together before any backend selector is introduced.
