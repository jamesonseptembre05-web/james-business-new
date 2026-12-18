# JAMES BUSINESS — Supabase PostgreSQL migration runbook

## Current status

This repository branch contains migration preparation utilities only. The live Render application remains on SQLite. No production database has been migrated, no schema has been applied to Supabase, and no application cutover is authorized by this document.

## Safety rules

- Work on `prepare/supabase-postgres-migration`; do not merge to `main` or deploy as part of preparation.
- Never paste database URLs, passwords, service-role keys, backup archives, customer records, or staff records into chat, issues, logs, or commits.
- Use a private operator environment and environment variables for credentials.
- Keep an untouched, verified SQLite backup and a separate copy of the original before any migration attempt.
- Do not run the copy utility against a database containing data. It intentionally refuses non-empty target tables.
- Do not apply the schema to a project that already contains application tables. Confirm the target is a new/empty database first.
- Do not switch Render or the application to PostgreSQL until the app adapter, backup/restore, health checks, and full workflows have been implemented and tested.

## Phase A — prepare and validate the SQLite source

1. Schedule a maintenance window and stop order/admin writes while taking the final backup.
2. Download a fresh private backup using the application's owner-only backup route, or create a SQLite snapshot using the approved backup procedure.
3. Preserve the original backup unchanged in secure storage. Restrict access because it contains private business/customer data.
4. Set `SQLITE_PATH` to the local path of the verified backup in the operator's private environment.
5. Run:

   ```sh
   python migrations/validate_sqlite_backup.py
   ```

6. Confirm all nine expected tables pass schema, integrity, and foreign-key checks. Record row counts in a restricted migration log; do not publish customer or staff data.
7. If validation fails, stop. Do not create or modify the PostgreSQL target.

## Phase B — prepare an empty Supabase target

1. Confirm the correct Supabase project and database using the provider dashboard.
2. Confirm it is a new/empty target with no production application records. Do not truncate or drop existing tables to make it empty.
3. Back up any existing target data if the project is not genuinely empty, then stop and resolve the target choice before proceeding.
4. Apply `migrations/001_initial_postgres.sql` only to the confirmed empty target using the Supabase SQL editor or an approved migration runner.
5. Keep the database connection string private. Set `SUPABASE_DB_URL` only in the private operator environment.
6. Install the migration driver's pinned version in that environment:

   ```sh
   pip install "psycopg[binary]==3.2.9"
   ```

7. Run the read-only target schema check:

   ```sh
   python migrations/validate_postgres_schema.py
   ```

8. Stop if any table or column differs from the expected contract.

## Phase C — transactional data copy

1. Keep the application in maintenance/read-only mode so source data cannot change during the final copy.
2. Set both `SQLITE_PATH` and `SUPABASE_DB_URL` privately in the operator environment.
3. Run:

   ```sh
   python migrations/copy_sqlite_to_postgres.py
   ```

4. The utility revalidates the SQLite source, validates the PostgreSQL schema, locks the nine target tables, refuses non-empty target tables, and copies within one transaction.
5. If any error occurs, treat the migration as aborted. Investigate before any retry; do not manually clear target tables. For a failed transactional copy, verify target counts and repeat only under an approved recovery plan.
6. Compare the reported source and target row counts for all nine tables. Perform additional integrity and representative-record checks in a restricted environment.
7. Preserve the source backup. Do not delete or overwrite it after a successful copy.

## Phase D — application compatibility and cutover (not yet implemented)

Before any cutover, the application must have a tested PostgreSQL connection layer and compatible implementations for initialization/schema migrations, row handling, parameter binding, exception handling, health checks, and every query that currently depends on SQLite. The SQLite ZIP backup/restore routes and automatic backup endpoint must be replaced or explicitly adapted for PostgreSQL backups and restore procedures.

Required validation before cutover:

- Automated unit and integration tests against a disposable PostgreSQL database.
- Login, admin permissions, product listing/editing, gallery/media, order creation/status/payment updates, staff tasks/notifications, settings, and receipt flows.
- Upload and Supabase Storage workflows.
- PostgreSQL backup export and restore into a separate empty test database.
- Health check confirms the actual configured database is reachable and all required tables exist.
- A rollback procedure is rehearsed and the original SQLite backup is available.

Only after all checks pass should a separately approved change update Render environment variables and deploy the PostgreSQL-compatible application. Verify the deployment and key customer/admin workflows before ending maintenance mode.

## Rollback principles

- Keep the previous Render deployment and original SQLite backup available.
- If cutover validation fails, return the application configuration to the prior SQLite deployment only if its database file is known to be persistent and current. Render Free web services cannot attach persistent disks; their local SQLite database and uploaded files are ephemeral and can be lost on restart, spin-down, or deploy. Do not assume the old live SQLite file still exists.
- If the SQLite source cannot be recovered safely, keep the application in maintenance mode and restore from the verified backup using the approved process.
- Never attempt a blind reverse copy from PostgreSQL into SQLite.

## Completion criteria

Migration is not complete until the PostgreSQL-backed application is deployed, database backup and restore have been tested, core customer and admin workflows pass, and rollback readiness is verified. A passing CI workflow or successful data-copy script alone does not meet this standard.

## Latest read-only verification — 2026-12-18

The following checks were performed against the connected services while keeping the live application and database unchanged:

- GitHub Actions on the current preparation branch head passed both **Python syntax and smoke tests** and **Supabase migration safety checks**.
- Supabase project status is healthy. The `public` schema currently has no application tables and the migration history is empty; no application schema or business data has been applied.
- Supabase security advisor returned no current security findings. A direct privilege query confirmed that `anon`, `authenticated`, and `PUBLIC` cannot execute `public.rls_auto_enable()`. The function remains `SECURITY DEFINER`; keep it inaccessible to untrusted roles and review whether it is still needed before adding any grants.
- Render logs show successful HTTP 200 responses for the home page and the automatic-backup endpoint. This does not yet prove that the backup can be decrypted/restored or that all customer/admin workflows work.
- Render startup still emits Flask-Limiter's warning that it is using in-memory rate-limit storage. Configure a shared persistent limiter backend before treating rate limiting as production-ready.
- The live `/health` endpoint has not yet been independently verified.

These checks do not change the cutover decision: the current `app.py` still opens SQLite directly, and its initialization and backup/restore paths remain SQLite-specific. Keep PostgreSQL cutover, schema application, PR merge, and production deploy blocked until the required application work and isolated restore rehearsal are complete.

## Render live-service configuration check — 2026-12-18

The connected Render service `james-business-new` is currently live on the `main` branch, but its dashboard configuration reports an empty `healthCheckPath`. The repository's `render.yaml` declares `/health`, so the live service and repository configuration are not yet aligned. The service's current live deploy is still commit `5360f821f7aa9588eccea9b4cd6759296e353e64`.

Do not change the live service configuration as part of this migration-preparation step. Before a later approved deploy, verify that the health endpoint is safe for Render's health-check use, set the service health-check path to `/health`, deploy in a controlled window, and confirm the service becomes healthy. A deploy marked `live` alone does not prove the health route has been checked.


## Render Free storage limitation — 2026-12-18

The connected production Render service is on the **Free** compute plan. Render's current documentation explicitly states that Free web services cannot attach persistent disks and that local SQLite databases and uploaded files are lost when the service restarts, spins down, or redeploys. The repository's `render.yaml` declares both `plan: free` and a disk at `/var/data`, but that combination does not provide durable storage on the current Free service. The live service configuration also does not report an attached disk.

Sources:
- Render persistent disk eligibility: https://render.com/docs/disks
- Render Free service filesystem limitations: https://render.com/docs/free

This is a production data-persistence blocker, not a cosmetic deployment setting. Do not rely on the local SQLite database or local upload folder for customer orders, products, or media on the current Free instance. Do not upgrade the service or switch databases automatically: either change has cost/data implications and requires an approved, rehearsed migration plan. Until a durable database and object-storage arrangement is deployed and verified, do not accept this hosting configuration as launch-ready.

## Supabase Storage read-only audit — 2026-12-18

A read-only query against the connected Supabase project confirmed that the
`james-business-photos` bucket exists and is public. It currently contains eight
objects totaling approximately 1.93 MB. Render's environment-variable name listing
also confirms that `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and
`SUPABASE_BUCKET` are configured by name; their values were not read or exposed.

The application uploads to Supabase Storage when all three settings are present.
If any is missing, the current upload helper falls back to the local Render
filesystem. Keep this fallback in mind because the production Render service is
Free and its filesystem is ephemeral. Before launch, verify a real upload through
the live admin workflow and confirm the returned object path is in the configured
bucket. Do not expose the service-role key in the browser or logs.

Important restore limitation: the current SQLite restore route deliberately skips
ZIP entries under `supabase/`; it does not re-upload those objects. A backup ZIP
can include Supabase media, but restoring the ZIP alone does not restore media
into a new or emptied bucket. A complete recovery procedure must separately
reconcile and restore Storage objects, without overwriting existing files
unexpectedly. No Storage objects were modified during this audit.

The object inventory and bucket metadata were verified through read-only database
queries. Public image retrieval through an external browser check was not
independently confirmed, and a full live upload/download/restore rehearsal remains
outstanding.
