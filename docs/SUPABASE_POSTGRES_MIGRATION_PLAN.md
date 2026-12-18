# Safe Supabase PostgreSQL migration plan

Status: planning only. This document does not change the production application or database.

## Current implementation findings

- The application opens SQLite directly in `connect()` and uses `sqlite3.Row`.
- Startup schema setup is performed by `init_db()` using SQLite `executescript`, `PRAGMA table_info`, `sqlite_master`, and SQLite-only migrations.
- The application uses SQLite-specific statements including `INSERT OR IGNORE`, `last_insert_rowid()`, and `sqlite3.IntegrityError`.
- Current application tables: `products`, `special_gallery`, `product_media`, `orders`, `settings`, `team_members`, `staff_accounts`, `staff_tasks`, `staff_notifications`.
- Existing backup and restore endpoints create/restore a ZIP containing a SQLite database and local uploads; they are not PostgreSQL-aware.
- Supabase Storage is already used for media only when the storage environment variables are configured. It does not replace the SQLite application database.

## Migration safety requirements

1. Keep production `main` and the current Render service unchanged until a tested migration is approved.
2. Obtain a fresh private backup of the current SQLite database and all local/Supabase media. Verify the ZIP and run SQLite `PRAGMA integrity_check` on a copy.
3. Record row counts and key identifiers for all nine tables before migration.
4. Create PostgreSQL DDL that preserves all columns, defaults, nullability, unique/check constraints, foreign keys, and indexes. Preserve existing IDs and set PostgreSQL identity sequences above the maximum imported IDs.
5. Implement a PostgreSQL connection/repository layer and port every SQLite-specific SQL statement and error handler. Do not perform a global string replacement.
6. Add an explicit migration utility that imports from a read-only SQLite snapshot into an empty PostgreSQL schema inside a transaction, with deterministic type conversions and row-count validation.
7. Add tests for all routes and business workflows: product CRUD, cart/checkout, payment proof, order tracking/status, settings, staff accounts/tasks/notifications, backup/restore, and health checks.
8. Test on a separate Supabase project or isolated schema. Never point test code at production credentials.
9. Keep a documented rollback path: production remains on SQLite until PostgreSQL validation passes; do not delete or overwrite the original SQLite backup.
10. Update backup/restore to export PostgreSQL data and Supabase Storage objects. The existing SQLite-only backup cannot be considered sufficient after cutover.

## Free-tier operational caveats

Supabase Free currently provides a 500 MB database and 1 GB Storage, but free projects can pause after about seven days of low activity. The Free plan does not provide automatic database backups. A production cutover therefore requires a tested off-site backup routine (for example, scheduled `pg_dump` to private storage) and an operational plan for restoring a paused project. Free tier is suitable for a low-risk pilot, not a guarantee of uninterrupted commerce service.

## Cutover gate

Do not change Render's database configuration or deploy a PostgreSQL build until:
- a verified fresh SQLite backup exists;
- the PostgreSQL migration has passed tests and row-count checks;
- the PostgreSQL backup/restore process has been tested;
- all required secrets are configured directly in Render by the account owner (never pasted into chat);
- a rollback has been rehearsed.
