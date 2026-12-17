# Local upload cleanup and special gallery audit

Static review of `app.py` on `staging/postgresql-adapter`.
No application route, upload, database, Supabase object, or production setting was changed.

## Cleanup helper

`remove_local_upload(value)` currently:
- Does nothing for empty values.
- Skips strings beginning exactly with `http://` or `https://`.
- For other values, takes only `Path(str(value)).name` and unlinks that basename under `UPLOAD_DIR`.
- Swallows `OSError` and does not report whether a file was removed.

### Safety observations

- Using only the basename prevents a stored value such as `../../outside.txt` from directly selecting a parent-directory path; deletion is resolved under `UPLOAD_DIR`.
- HTTP(S) URLs are intentionally retained, so Supabase Storage objects are not removed by this helper.
- The helper does not check that the target is a regular file. On POSIX filesystems, `Path.unlink()` removes the directory entry itself rather than following a final-component symlink to delete its target; a symlink entry with the selected basename could therefore itself be removed. This is different from following the symlink and deleting its target. The behavior should still be covered by a platform-specific test, and the configured `UPLOAD_DIR` must remain trusted.
- URL detection is prefix-based and case-sensitive. Non-HTTP values are treated as local filenames; callers should not pass arbitrary untrusted strings.
- Cleanup errors are silently ignored, so database deletion/replacement can succeed while a local file remains.

These are observations about current behavior, not proof that a production exploit exists.

## Call-site inventory

The helper is used by the following lifecycle operations:

1. Special-gallery edit: after the database update, removes the previous image only when the image value changed.
2. Special-gallery delete: deletes the row, then attempts local image cleanup.
3. Product-media delete: deletes the media row, then attempts local media cleanup.
4. Product delete: deletes media and product rows, then attempts cleanup of the main image and every extra media value.

The product-delete loop can call the helper multiple times. HTTP(S) media values are skipped; local values are reduced to basenames.

## Special-gallery behavior

- Create validates the image, saves it first, then inserts the database row. A later SQL failure can leave an unreferenced upload.
- Edit loads the previous image, saves a replacement when supplied, updates the row, then attempts cleanup of the previous image.
- Delete removes the database row first, then attempts local cleanup.
- Supabase-backed images are URL values and are not deleted remotely by the helper.
- The edit path checks the replacement upload and calls `save_image`; when no new file is supplied, the existing image value is retained.

## Risks and follow-up tests

Before changing cleanup behavior, add isolated tests for:
1. Empty values and ordinary generated local filenames.
2. HTTP and HTTPS URLs, confirming no local deletion and no remote request.
3. Traversal-like values, confirming only a basename under the upload directory can be targeted.
4. Symlink entries inside the upload directory, confirming that cleanup removes only the selected directory entry and never the symlink target on supported POSIX deployments.
5. Missing files and permission errors, confirming cleanup remains non-fatal where required.
6. Special-gallery edit with unchanged image, replacement local image, replacement Supabase URL, and database failure.
7. Special-gallery delete with local and Supabase-backed images.
8. Product-media and whole-product deletion with mixed local and remote media.

Do not implement remote Storage deletion as part of a relational database migration. A future cleanup feature needs explicit ownership checks, safe path handling, idempotency, logging/retry policy, and tests.

## Migration boundary

This audit does not change SQLite runtime behavior, does not connect to PostgreSQL, does not inspect customer data, and does not access or modify Supabase Storage or Render.
