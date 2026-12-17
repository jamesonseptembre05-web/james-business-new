# PostgreSQL backup and restore design

Reviewed against the current `app.py` backup routes on the staging branch.
This document defines the work required before a PostgreSQL runtime can be
enabled. It does not change backup behavior or touch production data.

## Existing behavior that must be preserved

The owner-only `GET /admin/backup` route currently:
- Creates a consistent SQLite snapshot with SQLite's backup API.
- Adds local `UPLOAD_DIR` files to a ZIP archive.
- Adds Supabase Storage files through the existing storage export helper.
- Includes a README and downloads a timestamped ZIP.

The private `GET /api/automatic-backup` route uses the same SQLite snapshot,
local-upload and Supabase Storage packaging pattern after checking its bearer
token.

The owner-only `POST /admin/restore` route currently:
- Requires a ZIP file and explicit restore confirmation.
- Checks archive size, ZIP integrity, duplicate paths, traversal paths and
  symbolic-link entries.
- Validates the SQLite database with `PRAGMA integrity_check` and required
  table names.
- Saves a pre-restore SQLite copy and moves local uploads aside.
- Replaces the SQLite file and local uploads, with rollback attempts if the
  filesystem replacement fails.
- Does not overwrite Supabase Storage objects; it reports the number of
  Supabase entries found in the ZIP.

These are user-visible workflows and must not silently disappear during a
database migration.

## PostgreSQL-compatible backup format

A PostgreSQL backup cannot be made by copying `DB_PATH` or by using
`sqlite3.Connection.backup()`. The PostgreSQL implementation should:
1. Use a PostgreSQL-native consistent export (for example, a custom-format
   `pg_dump` produced by a controlled backup worker or managed backup job).
2. Capture metadata: format version, creation time, schema version, database
   engine, and a checksum for each archive component.
3. Package the database dump, local uploads, and the existing Supabase Storage
   export with clear component names.
4. Keep the archive private; it can contain customer orders and staff account
   data. Do not write database credentials or bearer tokens into the archive.
5. Avoid putting a production database password in a command line, logs, source
   code, or user-visible chat.

The automatic backup endpoint must continue to authenticate using its existing
secret comparison and must export the same logical components after the
database backend changes.

## PostgreSQL restore safeguards

A PostgreSQL restore is not a file replacement. It must be a separate,
explicitly authorized database operation with these protections:
- Verify archive size, checksum, format version and all paths before use.
- Validate the dump against an isolated disposable PostgreSQL database first.
- Require a clear target identity and a second explicit confirmation before
  any production restore.
- Take and verify a fresh pre-restore PostgreSQL backup before changing data.
- Restore transactionally where supported; where a full database restore
  cannot be transactional, use a documented maintenance window and tested
  rollback procedure.
- Never silently merge a backup into a non-empty database.
- Verify schema version, table row counts, key relationships and identity
  sequences after restore.
- Restore local uploads separately with the same path traversal protections.
- Preserve the existing Supabase Storage policy: do not overwrite or delete
  remote objects as an incidental side effect of a relational DB restore.

## Required test coverage before enabling the PostgreSQL runtime

- Download backup from an isolated test deployment and verify all components.
- Restore into a disposable PostgreSQL database and compare table counts,
  primary keys, foreign keys and sequence values.
- Test corrupt ZIP, corrupt dump, missing database component, oversized
  archive, duplicate names, path traversal and symbolic-link rejection.
- Test failed restore rollback and prove the previous data remains usable.
- Test local upload restore without modifying Supabase objects.
- Test automatic backup authentication: missing token, invalid token and valid
  token.
- Verify no customer records, passwords, tokens or DSNs appear in logs.

## Current boundary

The live application remains SQLite. Its existing ZIP backup and restore
routes are unchanged. No PostgreSQL backup has been taken, no production
restore has been attempted, and no Render or Supabase settings have been
modified. A PostgreSQL-native backup/restore implementation must be built and
tested independently before any production database switch.
