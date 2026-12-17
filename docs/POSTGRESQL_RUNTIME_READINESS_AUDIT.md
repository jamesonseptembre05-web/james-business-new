# PostgreSQL Runtime Readiness Audit

## Current result

The read-only audit was run against the staged `app.py` in GitHub Actions on 2026-12-17. It reported **30 SQLite-specific source matches**. This is an expected finding at this stage: the live application still uses SQLite and the adapter has not been connected to Flask's runtime database path.

The audit is informational by default. It does not connect to a database, alter files, migrate records, or change Render/Supabase settings.

## Findings by compatibility area

The 30 matches cover these areas:

- SQLite connection and direct database access (`sqlite3.connect`).
- Startup schema handling (`PRAGMA`, `executescript`, `sqlite_master`).
- SQL behavior requiring PostgreSQL equivalents (`INSERT OR IGNORE`, `INSERT OR REPLACE`, `COLLATE NOCASE`, `strftime`).
- Generated identifiers (`last_insert_rowid()`, `.lastrowid`).
- SQLite-specific exception handling (`sqlite3.IntegrityError`).

The exact source line numbers are emitted by each CI run and can change as the application evolves. See the Actions run for the current detailed list.

## Required work before runtime cutover

1. Design a database connection factory that preserves the current SQLite path as the default and allows an explicitly configured PostgreSQL path only in a controlled test environment.
2. Adapt schema initialization and incremental migrations without running SQLite-only startup code against PostgreSQL.
3. Replace generated-ID retrieval with explicit `INSERT ... RETURNING id` at every audited call site, preserving transaction boundaries.
4. Translate conflict handling, case-insensitive comparisons, timestamp expressions, and exception handling one behavior at a time.
5. Add route-level regression tests for products, orders, staff tasks, notifications, settings, backup, and restore.
6. Run the complete Flask test suite against both SQLite and an isolated PostgreSQL service before considering any production migration.

## Safety boundary

No runtime database switch, production DSN, credential, Render environment variable, Supabase database, customer record, or production deployment was changed by this audit. The existing SQLite application remains the production behavior. Do not enable strict audit mode until the runtime compatibility work is intentionally complete.

## Explicit connection factory prototype

A standalone `db_factory.py` prototype now provides explicit constructors for SQLite and PostgreSQL. It requires the caller to choose the backend; it does not inspect environment variables or automatically switch the application. PostgreSQL requires an explicitly supplied DSN and returns the tested `HybridConnection` facade. The SQLite constructor preserves `sqlite3.Row` named-column access.

Unit tests use an in-memory SQLite database and an injected fake PostgreSQL connector. They do not connect to Supabase or any production database.

**Important:** `app.py` does not import this module. The prototype is not yet an application runtime switch. Startup schema migrations, backup/restore, generated-ID call sites, SQL dialect differences, and route-level regression tests remain outstanding.
