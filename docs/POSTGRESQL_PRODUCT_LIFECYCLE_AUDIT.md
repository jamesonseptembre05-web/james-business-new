# Product lifecycle and media cleanup audit

Static review of the current `app.py` on `staging/postgresql-adapter`.
No route, production data, upload, Supabase object, or Render setting was changed.

## Product creation

The `POST /admin/product` route validates and saves the main image before opening
the database context and inserting the product. It then calls
`save_product_media(c, result.lastrowid)`.

Implications:
- The generated product ID is used to attach every additional media row.
- If the product INSERT fails after the main image has been saved, the saved file
  or Supabase object may be left without a product row.
- If additional-media validation raises `ValueError`, the route catches it
  inside the database context and redirects. The product row and main image may
  remain; behavior must be captured in regression tests.

## Product editing

The `POST /admin/product/<pid>/edit` route reads the existing main-image value,
saves a replacement image when supplied, updates the product row, and appends
new media through `save_product_media`.

Implications:
- The old main-image file is not explicitly removed when a replacement is saved.
- If the database update fails after a replacement upload, the new upload may
  become orphaned.
- Existing extra media is not replaced by this route; newly submitted media is
  appended with sort order after the current maximum.
- If extra-media processing fails after the product UPDATE, current context
  manager behavior may preserve the UPDATE; characterize this before migration.

## Media deletion

The `POST /admin/product-media/<media_id>/delete` route deletes the
`product_media` row and then calls `remove_local_upload`.

The cleanup helper intentionally ignores values beginning with HTTP(S), so
Supabase Storage objects are not deleted by this route. Local uploads are
removed by filename from `UPLOAD_DIR`.

## Product deletion

The `POST /admin/product/<pid>/delete` route deletes all `product_media`
rows and the product row in one SQLite connection context, then attempts local
file cleanup for the main image and each media URL.

Implications:
- Local uploads are removed after database deletion.
- Supabase URLs are not removed from Storage by `remove_local_upload`.
- A cleanup failure is swallowed by the helper; a database row can be gone while
  a local file remains.
- A migration must preserve this existing behavior unless a separately reviewed
  storage-cleanup feature is approved.

## Product main-image replacement / cleanup observations

- Product creation and editing upload the main image before the SQL write.
- Replacing a product image does not currently call `remove_local_upload` on
  the previous image.
- Deleting a product does attempt to remove its local main image and local
  additional media, but does not delete remote Supabase objects.
- These are existing lifecycle semantics, not proposed changes.

## Regression coverage needed before runtime cutover

1. Create product with main image and multiple media types; verify generated ID
   links all media rows to the correct product.
2. Simulate product INSERT failure after main-image upload; characterize orphan.
3. Edit product with a replacement image; verify new main image and document
   existing old-file behavior.
4. Edit product with additional media; verify append and stable ordering.
5. Simulate upload and SQL failures at each boundary; record DB rows and
   local/remote side effects separately.
6. Delete one local media item; verify its row and local file are removed.
7. Delete one Supabase media item; verify current route removes the row but
   leaves the remote object unchanged.
8. Delete product with mixed local and Supabase media; verify relational cascade
   is performed explicitly and only local files are removed.
9. Preserve 404 behavior for missing product/media IDs and admin authorization.

## Migration requirements

- Keep product row and related `product_media` writes transactional.
- Keep external Storage operations outside assumptions about SQL rollback.
- Preserve media URL values exactly; do not rewrite public Supabase URLs.
- Do not automatically delete or relocate remote objects during relational migration.
- Before adding compensating cleanup, define safe ownership checks, idempotency,
  retry behavior, and a dry-run report.

## Safety boundary

This is a source-only audit. No live database, customer records, Supabase
credentials or objects, production files, or Render configuration were accessed
or modified.
