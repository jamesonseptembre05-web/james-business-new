# Product media side-effect audit

Staging-only source review of `app.py`. This document records current behavior;
it does not change routes, uploads, Supabase Storage, the database, or Render.

## Current upload behavior

- Product images accept JPG, PNG, and WEBP and are limited to 5 MB each.
- Product videos accept the configured video extensions and are limited to 45 MB each.
- A product media submission accepts at most 10 extra images, 3 video files, and 5 HTTPS video links.
- Image and video validation for the submitted batch is performed before the media loops begin.
- When all three Supabase settings are configured, image/video bytes are uploaded to Supabase Storage first; the returned public URL is then inserted into `product_media`.
- When Supabase is not configured, the file is written to `UPLOAD_DIR`; the local filename is inserted into `product_media`.
- Video links are validated as HTTPS YouTube/Facebook links and stored as `video_link` rows.
- Media ordering starts at the current maximum `sort_order` for that product and increments for each successful media item.

## Transaction boundary and failure cases

The database transaction and external file storage are separate systems. A SQL rollback cannot automatically remove an object already uploaded to Supabase or a file already written to local disk.

The product creation route catches `ValueError` from `save_product_media` inside its database context and returns a redirect. The SQLite context manager may therefore commit earlier SQL work, depending on the point of failure. This existing behavior must be preserved or deliberately changed only after characterization tests and an explicit product decision.

Potential partial states to cover in regression tests:

1. Invalid media rejected during the initial validation pass: no media upload or media row should occur; characterize whether the product row remains.
2. First image uploads successfully but a later video upload fails: earlier external upload may remain without a corresponding media row.
3. Local file save succeeds but subsequent media-row insertion fails: local orphan file may remain.
4. Supabase upload succeeds but subsequent media-row insertion fails: Supabase orphan object may remain.
5. Some media rows are inserted before a later failure: determine whether the route commits earlier rows and the product row.
6. Invalid video link: initial validation should reject the batch before media upload loops begin.

## Migration implications

- PostgreSQL migration must preserve `media_type`, `media_url`, `sort_order`, and `product_id` relationships exactly.
- Supabase objects are external assets; migrating relational rows does not copy or relocate those objects.
- Do not delete orphaned objects automatically as part of a database migration.
- A future cleanup/reconciliation tool must first produce a dry-run report and require a separate, reviewed deletion operation.
- PostgreSQL route conversion must keep task/product/order database transactions distinct from external Storage operations and must explicitly handle compensating cleanup where safe.

## Regression tests required before runtime cutover

- Valid images, videos, and links each create correctly ordered media rows.
- Every validation limit and unsupported file/link format is rejected.
- Supabase configured and local-fallback paths both retain their current URL/path formats.
- Upload failure after an earlier successful upload is characterized, including any orphaned external object.
- Database insertion failure after a successful local/Supabase upload is characterized.
- Product-row behavior after media validation/upload failure is characterized.
- Existing product editing, media display, ordering, and deletion behavior remains unchanged.

## Safety boundary

This is a static source audit only. No production files, customer records, Supabase objects,
credentials, environment variables, Render settings, or live database connections were accessed
or modified.
