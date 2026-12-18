# JAMES BUSINESS — Customer Data Security Review

**Review date:** 2026-12-18  
**Scope:** Production Render service, current Flask database path, Supabase project and Storage, customer order/payment information.  
**Change policy:** This review and all related code changes are on `prepare/supabase-postgres-migration`. Nothing in this review authorizes merging, changing production data, or deploying.

## Findings from read-only inspection

### 1. Production database durability is the highest-priority risk

- The production Render service is on the Free plan and has no persistent disk configured.
- The production application still opens SQLite with `sqlite3.connect(DB_PATH)`. Its `DB_BACKEND` validation currently defaults to SQLite; the Render environment variable list has `DATABASE_URL` but no `DB_BACKEND`, so the presence of `DATABASE_URL` does not mean the app uses PostgreSQL.
- The Supabase PostgreSQL project is healthy (PostgreSQL 17.12), but its `public` schema currently has no application tables. No customer database has been migrated there.
- Consequence: customer orders stored in the Render filesystem may be lost after filesystem replacement, redeploy, or service lifecycle events. This is a durability risk, not proof that data has already been lost.

**Required before commercial launch:** finish and test the full PostgreSQL adapter; create a schema migration; take and verify an offline backup; rehearse import on an isolated database; compare row counts and key relationships; only then plan a controlled cutover. Do not set `DB_BACKEND=postgres` yet.

### 2. Payment-proof privacy

- The current production Storage bucket `james-business-photos` is public. Its current inventory contains 8 product images (about 1.93 MB) and no objects under `payments/`.
- The production code historically routed `payments/` paths through that public bucket and generated public object URLs. A future payment-proof upload through that code could therefore expose the proof to anyone who obtains its URL.
- The preparation branch changes payment-proof uploads to fail closed unless a separate `SUPABASE_PRIVATE_BUCKET` is configured. It stores an opaque private reference, serves proof images only through an owner-authenticated Flask route, and adds `Cache-Control: private, no-store` and `X-Robots-Tag: noindex`.
- The preparation branch also includes the private bucket in manual and automatic ZIP backups and in the opt-in Storage restore workflow.

**Required before deploying this code:** create a separate Storage bucket named (or configured as) `james-business-private` with **Public bucket disabled**, a 5 MB file limit, and image MIME types only; then add `SUPABASE_PRIVATE_BUCKET` to Render. Do not make the existing product-media bucket private because the storefront currently serves product photos publicly.

### 3. Supabase Data API / RLS status

- The Supabase application `public` schema currently has no tables, so there are no customer-table policies to inspect yet.
- Supabase's security checks currently report no findings, but that result does not certify a future application schema; there are no app tables to assess.
- When application tables are created, keep customer/order tables inaccessible to `anon` and `authenticated` unless a real customer login model is introduced. If any table is exposed through the Data API, enable RLS and grant only least-privilege access. Never place service-role keys in browser code.

### 4. Existing safeguards and remaining gaps

- Existing code has global CSRF protection, password hashing for staff accounts, login rate limiting, order rate limiting, parameterized SQL, and an owner-only backup endpoint plus a bearer-token automatic-backup endpoint.
- The preparation branch makes secure session cookies the default, protects customer receipt responses from caching/indexing, and restricts payment-proof viewing to the owner.
- Render currently has `SECRET_KEY`, `ADMIN_PASSWORD`, and `BACKUP_API_TOKEN` set (names only were checked; values were not read).
- Production does not currently list `COOKIE_SECURE` or `SUPABASE_PRIVATE_BUCKET` among its direct environment variable names. The production code currently defaults `SESSION_COOKIE_SECURE` to false unless `COOKIE_SECURE=1`; the preparation branch changes that default to true.
- Backup ZIPs contain customer details and are not encrypted by the application. Encrypting backup archives with authenticated encryption and a separately managed key remains a required security task. Keep any Drive destination private and tightly permissioned until that is implemented.

## Safe release gates

1. Finish the private payment-proof changes and pass all CI tests.
2. Create and verify the private Storage bucket and its access behavior in a non-production rehearsal.
3. Add authenticated, encrypted backup archives and test both restore paths.
4. Complete PostgreSQL compatibility for every application query and initialization path.
5. Build the PostgreSQL schema with least-privilege grants; enable RLS for every exposed table and test cross-customer access denial.
6. Rehearse a full SQLite-to-PostgreSQL migration on a disposable database; verify row counts, order IDs, relationships, and file references.
7. Review Render environment variable names and confirm TLS/SSL settings without exposing secret values.
8. Only after explicit release approval, schedule the production cutover and verify health, orders, uploads, receipts, and rollback.

**Never** put the service-role key, database password, backup token, or Flask secret key in source control, logs, public templates, or client-side JavaScript.

## Encrypted backup rollout (preparation only)

- Added a versioned authenticated-encryption helper for ZIP backups using Fernet (AES-128-CBC + HMAC-SHA256).
- The encryption key is supplied only through `BACKUP_ENCRYPTION_KEY`; it must be generated independently and stored in a secret manager, separately from the backup destination.
- Encryption fails closed if the key is missing or malformed. Wrong keys, modified ciphertext, unknown formats, and non-ZIP payloads are rejected.
- Added unit tests for round-trip decryption, missing/wrong keys, tampering, legacy ZIP format distinction, and invalid input.
- Wired into both owner-only manual backup downloads and bearer-token automatic Drive backups. Both routes now return authenticated encrypted payloads and fail closed with HTTP 503 if the encryption key is missing or invalid.
- Both database/upload restore and Supabase Storage restore detect the versioned encrypted format and authenticate/decrypt it before opening the ZIP. Wrong keys, tampering, unknown formats, and invalid payloads are rejected.
- Legacy unencrypted ZIPs remain accepted only for backward-compatible restore of older archives. They are not encrypted retroactively; retain them privately and handle them under a separately approved migration/retention plan. Never delete them automatically.
- Added route-level tests for manual and automatic encrypted downloads, missing-key fail-closed behavior, encrypted restore preparation, and legacy ZIP compatibility. CI must pass on the current branch before treating this implementation as verified.
- The production environment has not been changed and does not yet have BACKUP_ENCRYPTION_KEY; do not deploy this branch until a key is generated, securely stored, and a recovery copy is held separately from the backup destination.
- Key-generation runbook (execute once in a trusted offline/admin environment): `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Store the result as the Render secret BACKUP_ENCRYPTION_KEY only during an approved release, and keep a separate encrypted/offline recovery copy with restricted access. Never commit the key or send it in chat.


## PostgreSQL application adapter update (preparation branch)

- The Flask connection factory now selects the configured SQLite or PostgreSQL backend. PostgreSQL uses psycopg 3 with SQLite-compatible named/index row access and qmark parameter translation.
- PostgreSQL startup performs a read-only exact nine-table schema preflight and does not run SQLite DDL or insert default/demo rows. The schema must be applied explicitly before the app can start in PostgreSQL mode.
- Ordinary Flask SQL calls use the shared connection adapter; PostgreSQL backup exports a repeatable-read snapshot into the versioned, checksummed JSON backup format, wrapped in the same authenticated encrypted ZIP envelope.
- The owner restore route recognizes PostgreSQL backup archives and delegates to a restore routine that locks all nine tables, refuses any non-empty target, verifies checksums/schema, and restores identity sequences. Storage object restore remains a separate explicit action.
- Added route-level tests for PostgreSQL archive/restore dispatch and a disposable-PostgreSQL test that exercises the actual Flask adapter, startup schema check, qmark translation, and named row access. These checks must pass on the latest branch commit before treating the adapter as validated.
- Production still has no application tables in Supabase and has not been switched to PostgreSQL. No customer data has been copied. The real SQLite backup must be acquired, preflighted, and rehearsed before any production cutover.

## Render durability and rate-limit configuration

- The current Render Free service has no persistent disk. Its Blueprint requests a disk while declaring the Free plan; this cannot be treated as a valid persistent-storage configuration. Changing to a disk-capable paid plan may incur charges and requires explicit owner approval.
- Product and payment uploads are intended to use Supabase Storage when configured; local filesystem fallback remains in code for compatibility. A production PostgreSQL cutover still requires confirming all upload paths use durable remote storage and that no required file remains only on the ephemeral Render filesystem.
- Flask-Limiter now accepts the RATELIMIT_STORAGE_URI environment variable. The default remains memory:// for local/test compatibility. Before commercial production, configure a shared durable backend (for example, an approved Redis/Valkey service) and verify it. The current Render logs showed in-memory rate-limit storage; this remains a release blocker until resolved.
- No Render plan, disk, environment variable, Supabase bucket, schema, or production data was changed by this work.
