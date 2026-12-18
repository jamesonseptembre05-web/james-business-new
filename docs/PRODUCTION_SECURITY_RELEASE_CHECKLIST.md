# JAMES BUSINESS — Production security release checklist

This checklist is a release gate. Do not merge the preparation pull request or change production resources until every required item is checked and the owner explicitly approves the release.

## Current production facts (read-only audit, 2026-12-18)
- Render service: `james-business-new`, branch `main`, Free plan, one instance, Oregon.
- Render auto-deploy is enabled for commits to `main`. Merging the preparation PR would therefore trigger a production deployment.
- Render health check path is currently unset.
- Production Supabase `public` schema currently has no application tables.
- Production Render environment currently has these variable names only: `ADMIN_PASSWORD`, `BACKUP_API_TOKEN`, `DATABASE_URL`, `RESEND_API_KEY`, `SECRET_KEY`, `SUPABASE_BUCKET`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_URL`.
- No values or secrets should be copied into this document, Git, issues, or chat.
- Production currently lacks configured shared rate-limit storage, private payment-proof bucket configuration, and `BACKUP_ENCRYPTION_KEY`.

## Gate A — durable application data
Choose and approve one architecture before release:
- A paid Render plan with a supported persistent disk for SQLite and all required local files; or
- Supabase PostgreSQL for application records plus durable object storage, with all application code and migrations validated against the production schema.

Do not run SQLite on an ephemeral Render filesystem for live orders. Do not switch the production database backend until a real backup and migration rehearsal are complete.

## Gate B — real backup and recovery rehearsal
- Obtain a recent owner-generated production backup through the authenticated backup process.
- Keep the backup outside Git and encrypt it with the separately managed backup key.
- Verify archive integrity, row counts, checksums, and object inventory.
- Restore into an isolated disposable environment.
- Verify all nine application tables, sequences, product images, payment-proof objects, and representative order workflows.
- Record recovery duration and confirm the restored system works before authorizing migration.
- Database restore and object-storage restore are separate operations; test the complete sequence and document rollback.

## Gate C — private payment evidence
- Create a dedicated private Supabase Storage bucket for payment proofs.
- Configure the application to use only that private bucket.
- Verify anonymous/public access is denied.
- Verify only authorized owner/admin routes can retrieve proofs, with no public URLs and no-store response headers.
- Test upload, view, deletion, and unauthorized access in a non-production environment first.

## Gate D — secrets and authentication
- Generate a unique high-entropy `BACKUP_ENCRYPTION_KEY` outside source control.
- Store it only in the approved secret manager/Render environment and keep a separately secured recovery copy.
- Confirm `SECRET_KEY` and `ADMIN_PASSWORD` are unique, strong, and not defaults; rotate them through a controlled owner-approved process if necessary.
- Enable secure session cookies in production.
- Never paste secret values into logs, tickets, Git, or chat.

## Gate E — shared abuse protection
- Provision an approved Redis/Valkey-compatible shared store.
- Configure the production rate-limit storage URI as a secret.
- Verify rate limits persist across worker restarts and are shared across instances.
- Confirm login, order submission, and order tracking limits behave correctly without blocking normal customers.

## Gate F — application and release verification
- Configure Render health check path `/health` only after the selected database architecture and required schema are ready.
- Run syntax, smoke, PostgreSQL integration, migration, backup, restore, upload, authorization, and rate-limit tests.
- Verify HTTPS, security headers, CSRF behavior, cookie flags, CSP, admin role boundaries, and payment-proof privacy.
- Test order creation, payment status, delivery status, notifications, and customer tracking end-to-end.
- Confirm a tested rollback plan and known-good backup.
- Because Render auto-deploys commits to `main`, coordinate merge and deployment as an explicitly approved release window.

## Explicit release authorization
The preparation branch and draft PR are not production. Do not merge, deploy, create production tables/buckets, change production secrets, provision paid services, or migrate customer data until the owner has reviewed the costs, backup/recovery evidence, and release plan and explicitly approved those actions.
