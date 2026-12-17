# PostgreSQL cutover checklist: product and gallery media

This checklist consolidates the media-specific requirements found during static review of `app.py` and the existing media lifecycle audits. It is a planning artifact only.

## Current storage behavior

- Product main images and special-gallery images are saved through `save_image`.
- Product extra images and videos are saved through `save_product_media`, using `save_image` or `save_video`.
- When all required Supabase settings are present, uploads are stored in Supabase Storage and the database stores a public HTTP(S) URL.
- When Supabase is not fully configured, uploads are stored under `UPLOAD_DIR` and the database stores a generated local filename.
- Product video links are stored as `video_link` records and are not uploaded files.
- `remove_local_upload` skips HTTP(S) values. It does not delete Supabase objects.
- The current backup code has a separate Supabase Storage archive path; this is distinct from PostgreSQL row migration.

## Non-negotiable migration invariants

1. Copy image and video URL/filename values exactly; do not rewrite public URLs or generated local filenames during the relational data copy.
2. Do not move, rename, delete, or re-upload media as a side effect of copying relational rows.
3. Do not assume all media is remote or all media is local. Both modes are supported by the current application.
4. Preserve `product_media.media_type`, `media_url`, `sort_order`, and `product_id` exactly.
5. Preserve `products.image` and `special_gallery.image` exactly, including empty values if present.
6. Keep video links distinct from uploaded video objects.
7. Treat Supabase Storage backup/restore and PostgreSQL row backup/restore as separate coordinated operations.
8. Never expose Supabase credentials in logs, manifests, test fixtures, or migration reports.

## Required pre-cutover checks

- Inventory counts for local media references, HTTP(S) media references, empty references, and video-link records, without printing customer or secret data.
- Confirm every referenced local file exists in the selected backup snapshot.
- Confirm remote media backup coverage and object counts independently of PostgreSQL row counts.
- Compare media-reference values before and after a rehearsal copy using a deterministic, privacy-safe digest.
- Test the application against an isolated copy of the media tree and isolated database before any production cutover.
- Verify image rendering, video playback, special-gallery display, product edit, media deletion, and product deletion on both supported storage modes.
- Verify restore order and rollback: preserve a pre-cutover relational snapshot and media backup, and do not remove the old media source until acceptance checks pass.

## Failure cases that need explicit regression coverage

- A media upload succeeds but its database insert fails: detect and account for the orphaned object/file.
- A database transaction rolls back after one or more uploads: ensure the rehearsal detects media that was not rolled back.
- A local file is missing: the page and deletion routes should fail safely and log/record the cleanup failure without deleting an unrelated file.
- A Supabase URL is deleted from a relational table: the remote object should remain unless a separately designed, ownership-checked cleanup process is explicitly invoked.
- A replacement image is uploaded but the row update fails: preserve enough evidence to identify the orphaned replacement.
- A product has mixed local and remote media: deletion and restore checks must treat each storage class correctly.
- A video-link row is deleted: no local or remote object deletion should be attempted.

## Scope and status

- This checklist does not modify application code or runtime behavior.
- It does not connect to PostgreSQL, read production database contents, access Supabase Storage, or change Render configuration.
- PostgreSQL runtime cutover remains blocked until the broader SQLite SQL compatibility, generated-ID, route regression, backup/restore, and rollback requirements are implemented and tested.
