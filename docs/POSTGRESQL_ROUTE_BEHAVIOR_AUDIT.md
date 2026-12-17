# PostgreSQL Generated-ID Route Behavior Audit

Source reviewed: `app.py` on `staging/postgresql-adapter`. This is a read-only behavior audit. No application route or database behavior was changed.

## Customer orders

Two order routes insert into `orders` and then query `last_insert_rowid()`:
- Cart checkout (around line 1856).
- Single-product checkout (around line 1973).

The generated ID is included in the success message. Cart checkout also clears the session cart after the database context exits and redirects to the receipt URL using the separately generated receipt token. A PostgreSQL adaptation must return the inserted order ID directly with `RETURNING id`, while preserving the receipt token, cart-clearing order, localized confirmation, and existing error behavior.

## Staff task assignment

Two routes create a row in `staff_tasks`, read `last_insert_rowid()`, then create a related `staff_notifications` row:
- Manager task assignment (around line 2134).
- Admin task assignment (around line 2489).

Both statements currently run inside one `with connect() as c` block. Keep task insertion and notification insertion in the same transaction. If notification insertion fails, the task must not be left committed without its notification.

## Product creation and media

The product-creation route (around line 2869) uses the insert cursor's `.lastrowid` and passes it to `save_product_media(c, product_id)`. The PostgreSQL implementation must use `INSERT ... RETURNING id` and pass that exact ID to media metadata insertion.

Important existing behavior to preserve and explicitly test: `save_product_media` may raise `ValueError`; the route catches it inside the database context and returns an error redirect. Because the exception is handled inside the context, the SQLite context manager may exit normally and commit the product row. Do not silently change this behavior during a backend migration. First characterize it with a route test, then make any intentional behavior change separately with a clear product/media rollback policy. Also verify cleanup or retention behavior for uploaded files when metadata insertion fails.

## Required regression tests before runtime integration

1. Cart order: returned order ID, receipt token redirect, and cart session clearing.
2. Single-product order: returned order ID and confirmation.
3. Manager task assignment: task and notification share the exact task ID.
4. Admin task assignment: same task/notification relationship.
5. Notification insert failure: task and notification transaction rollback together.
6. Product creation: returned product ID is used for associated media rows.
7. Product media validation failure: characterize current product-row and uploaded-file behavior before deciding whether to preserve or intentionally revise it.

## Safety boundary

No customer data was read from a live database. No live PostgreSQL connection, Render configuration, Supabase setting, credential, production route, or deployment was changed. This audit does not mean the PostgreSQL backend is ready for application traffic.
