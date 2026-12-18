# PostgreSQL cutover checklist — JAMES BUSINESS

Status: preparation only. This checklist does not mean PostgreSQL has been provisioned, populated, or connected to the live Flask app.

## Current safety boundary

- Work on `prepare/supabase-postgres-migration` until all gates below are complete.
- Do not merge to `main`, change Render environment variables, or deploy as part of preparation.
- Do not run a migration against a database containing data. The copy utility intentionally refuses non-empty target tables.
- Never paste database URLs, service-role keys, passwords, customer records, or backup files into GitHub issues or chat.

## Gate 1 — Preserve the current production state

- [ ] Confirm the current production URL and Render service are healthy.
- [ ] Obtain a fresh, private backup of the existing SQLite database.
- [ ] Verify the backup opens and passes SQLite integrity and schema checks.
- [ ] Preserve the existing uploads and separately inventory Supabase Storage objects.
- [ ] Keep the original SQLite backup unchanged and available for rollback.

## Gate 2 — Prepare and verify the PostgreSQL target

- [ ] Create/confirm the Supabase PostgreSQL database and obtain its connection string privately.
- [ ] Apply `migrations/001_initial_postgres.sql` only to the intended empty target.
- [ ] Verify all nine tables, exact columns, constraints, indexes, and identity sequences.
- [ ] Install the pinned PostgreSQL driver in the application build dependencies.
- [ ] Run `migrations/validate_sqlite_backup.py` against the actual SQLite backup.
- [ ] Run `migrations/validate_postgres_schema.py` with `SUPABASE_DB_URL` set privately in the environment. This is read-only: it inspects PostgreSQL catalog metadata and prints column counts only.
- [ ] Run `migrations/copy_sqlite_to_postgres.py` only after the target is confirmed empty and the backup is verified.
- [ ] Compare source and destination row counts for every table; check foreign keys and representative records without exposing customer data.

## Gate 3 — Make the application PostgreSQL-compatible

- [ ] Replace SQLite-only connection/startup logic without changing existing business behavior.
- [ ] Replace SQLite-only schema inspection (`PRAGMA`, `sqlite_master`, `executescript`) with PostgreSQL-safe checks.
- [ ] Review every query for SQLite-only syntax and parameter behavior.
- [ ] Map database integrity exceptions to the correct driver exceptions.
- [ ] Rewrite the health check to validate PostgreSQL connectivity and required tables.
- [ ] Redesign admin backup, restore, and automatic-backup routes for PostgreSQL.
- [ ] Ensure database backups and Supabase Storage object backups are both covered.
- [ ] Add route/workflow tests for orders, products, media, staff, settings, backup, and restore.

## Gate 4 — Test before any production cutover

- [ ] Run unit tests and static checks in GitHub Actions.
- [x] Test PostgreSQL schema creation, preflight, backup export/restore, identity sequence handling, and refusal to restore over populated tables against a disposable PostgreSQL database in CI. This does not test the live Supabase project.
- [ ] Test a full SQLite-to-PostgreSQL copy using a verified backup.
- [ ] Test read, create, update, and delete flows for every major application area.
- [x] Test backup document creation/validation, restore into an empty disposable database, and refusal to overwrite populated tables in CI. A production backup/restore drill is still pending.
- [ ] Confirm product photos and other media URLs still resolve from Supabase Storage.
- [ ] Confirm authentication, CSRF, sessions, and admin permissions.
- [ ] Confirm Render build and health checks in a separate staging service if available.

## Gate 5 — Explicit production cutover

This gate requires the owner's explicit approval. Do not perform it automatically.

- [ ] Schedule a maintenance window and stop writes to the old database.
- [ ] Take and verify a final SQLite backup.
- [ ] Copy final data to the empty PostgreSQL target and compare row counts.
- [ ] Set the PostgreSQL connection variable privately in Render; never commit secrets.
- [ ] Deploy only after the reviewed change is approved.
- [ ] Verify health, storefront, order submission, admin actions, and media on the live site.
- [ ] Keep the old SQLite backup and rollback plan until the new service is confirmed stable.

## Rollback conditions

Rollback if the new service cannot read required data, create or update orders reliably, authenticate administrators, serve media, or pass health checks. Revert the application configuration/deployment to the prior known-good SQLite version and restore only from a verified backup if necessary. Do not delete or overwrite either database during investigation.

## Backup and restore compatibility warning

- The current `/admin/backup` and `/api/automatic-backup` endpoints create ZIP archives around a SQLite database snapshot. They are not PostgreSQL backups and must not be treated as one after a database cutover.
- The current admin restore path validates and replaces a local SQLite file and local upload directory. It cannot restore a PostgreSQL database.
- The current ZIP may include Supabase Storage objects, but the separate PostgreSQL JSON backup utility contains database rows only. A future production backup design must coordinate both database and media backups and document how each is restored.
- Do not change only `DATABASE_PATH` or set a PostgreSQL URL and assume the app has migrated. The startup, connection, health-check, backup, restore, and error-handling paths must all be converted and tested together.

## Known blockers at the time this checklist was written

- The Flask application still uses SQLite in its connection, startup, backup/restore, and health-check paths.
- The PostgreSQL compatibility helpers and schema/copy/backup utilities are isolated groundwork; they are not wired into the live app.
- The JSON database backup contains customer/order information and staff password hashes. Any retained copy must be encrypted at rest, access-restricted, and kept out of Git, chat, and public storage.
- The PostgreSQL JSON backup covers database rows only; it does not back up Supabase Storage objects or uploaded media files.
- No real PostgreSQL database migration or restore has been run.
- Disposable PostgreSQL integration tests are passing in GitHub Actions; this is not a production Supabase migration or restore drill.
- Supabase Storage is separate from PostgreSQL and requires its own backup/verification.
- Render's current service configuration has not been changed.
