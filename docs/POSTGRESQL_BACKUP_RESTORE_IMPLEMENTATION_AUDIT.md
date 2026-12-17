# Backup and restore implementation audit

Reviewed against `app.py` on `staging/postgresql-adapter`.
This is a source-level audit only. It does not execute backup/restore, read live
customer data, call Supabase, or change application behavior.

## Existing safeguards confirmed

- The automatic backup endpoint requires a configured bearer token of at least
  32 characters and compares it with `hmac.compare_digest`.
- Supabase export limits the number of downloaded objects to 2,500 and total
  downloaded object bytes to 500 MiB.
- Restore checks ZIP integrity, duplicate names, absolute/traversal paths,
  drive-like path prefixes, symbolic-link entries, entry count (3,000) and
  declared uncompressed size (600 MiB).
- Restore stages the SQLite database and local uploads, checks SQLite
  integrity and required tables, and attempts to restore the previous
  database/uploads if filesystem replacement fails.
- Supabase objects in a restore ZIP are counted but are not written back to
  Supabase. Existing remote objects are not overwritten or deleted.

## Findings requiring attention before relying on backups

### 1. Backup creation limits do not match restore limits

The Supabase export helper has its own 2,500-file / 500 MiB limits, but local
uploads are added by recursively walking `UPLOAD_DIR` without an aggregate
file-count or byte limit. The SQLite database and README are additional ZIP
entries. Therefore a backup can be successfully generated that the restore
route rejects because it exceeds 3,000 entries or 600 MiB.

Required follow-up: define shared limits and enforce them while creating the
archive, including the database, local files, and Supabase files. Fail the
backup clearly before returning a partial archive. Add boundary tests proving
every successfully generated archive is eligible for restore.

### 2. Local upload backup follows symbolic links

The backup loop uses `Path.is_file()` and then `archive.write()`. On common
platforms, `is_file()` follows symbolic links. A symlink inside the uploads
folder can therefore cause the target file's contents to be copied into the
backup under the symlink's archive name.

Required follow-up: use `lstat()` / explicit symlink rejection and ensure
resolved files remain inside the configured upload directory. Test a symlink
to an outside file and a normal nested upload. Do not change the current route
until regression tests cover the expected behavior.

### 3. ZIP declared-size checks should be backed by streamed byte limits

Restore checks the sum of ZIP metadata `file_size` before reading entries.
The current copy loops use `shutil.copyfileobj()` without an independent
per-entry or aggregate decompressed-byte counter. The metadata check is useful,
but a robust implementation should also enforce actual bytes written while
streaming and stop immediately if the limit is exceeded.

Required follow-up: add bounded streaming extraction for the database and
local uploads, with an aggregate actual-byte budget and tests for oversized
and truncated entries.

### 4. Supabase export list responses are not explicitly bounded

Object downloads have a total byte budget, but each Storage list response is
read fully before JSON parsing. Add a reasonable response-size limit and
validate each list item is a dictionary with a string name before using it.
Keep the existing folder traversal and object-count safeguards.

## Regression tests required

- Backup with nested local files and Supabase objects; verify archive paths and
  counts.
- Backup rejects a local upload tree that would exceed the restore entry/byte
  limits.
- Backup rejects symlinks and does not include outside-file contents.
- Restore rejects traversal, duplicate names, symlinks, corrupt ZIPs and
  actual streamed bytes over the configured limit.
- Restore failure leaves the prior SQLite database and uploads usable.
- Supabase entries in a restore archive remain untouched remotely.
- Automatic backup rejects missing/invalid tokens and accepts a valid token
  only in an isolated test app.

## Current boundary

No routes or application code were modified by this audit. The live app remains
SQLite. No production backup/restore was run; no customer data, credentials,
Render settings, Supabase objects, or production database were accessed or
changed.

## Source locations and isolated-test preparation

The reviewed implementation is currently concentrated in `app.py`:

- `restore_backup()`: ZIP metadata checks and extraction, approximately
  lines 2234–2295 on the audited revision.
- `download_backup()`: owner-triggered ZIP creation and local upload walk,
  approximately lines 2324–2356.
- `automatic_backup()`: token validation and a second ZIP creation path,
  approximately lines 2365–2416.

A dedicated `tests/test_backup_restore.py` file was not present on the
staging branch when checked (GitHub returned 404). The next implementation
step should establish an isolated test harness before changing either route.
Tests must use temporary directories, temporary SQLite databases, synthetic
ZIP files, and mocked HTTP/Supabase responses only. They must never point at
`DB_PATH`, the live `UPLOAD_DIR`, a real Supabase project, or Render.

To avoid duplicating security-sensitive behavior across two routes, the
implementation should first factor shared archive creation and bounded
extraction into small helpers with explicit limits. Only after unit tests pass
should the two routes be switched to those helpers, followed by Flask route
regression tests for authorization, response behavior, and rollback. Until
then, the findings above remain open; this audit does not claim the routes are
protected against these cases.

## Isolated primitives added on staging

The branch now contains `backup/zip_safety.py` and
`tests/test_backup_zip_safety.py`. The helper tests cover normalized ZIP path
validation (including traversal, absolute, drive-like, NUL and ambiguous
components), regular-file walking, rejection of file/directory symlinks, and
actual streamed-byte limits.

These are preparatory primitives only: neither Flask backup route nor the
restore route calls them yet. They do not close the implementation findings
above. The next step is to add isolated route-level regression coverage and
then integrate the helpers with shared archive limits, preserving existing
route authorization and rollback behavior.


## Additional isolation constraints found during Flask harness inspection

The module calls `init_db()` during import. That function opens the path in
`DATABASE_PATH` and may create/alter tables and seed defaults. Therefore any
route-test process must set `DATABASE_PATH` to a fresh temporary SQLite file
*before importing* `app`. The module also creates `UPLOAD_FOLDER` at import
time, so that environment variable must point to a temporary directory too.

The restore route additionally derives its temporary staging and safety
directories from the module-level `ROOT`, rather than from `DB_PATH`. A safe
test must redirect `app.ROOT` to a temporary root before making a restore
request, and must assert that all temporary restore artifacts are removed.
Tests should disable Flask-WTF CSRF only in the isolated app config and use a
synthetic owner session with a temporary database. Supabase export should be
replaced with a deterministic fake; no network calls should be permitted.

These constraints explain why simply importing the production module in the
normal test process is not an acceptable test strategy. The harness should
run in an isolated process (or otherwise guarantee environment setup before
import), then exercise the Flask test client against temporary paths only.
No route-level tests have been added yet, and no application route was
modified as part of this inspection.
