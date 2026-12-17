# PostgreSQL generated-ID call-site inventory

This inventory was checked against `app.py` on the staging branch. It is a
migration checklist, not a claim that the Flask application is PostgreSQL-ready.

## Call sites that consume generated IDs

| Current SQLite behavior | Table | Application location | Required PostgreSQL adaptation |
|---|---|---:|---|
| `SELECT last_insert_rowid()` | `orders` | cart checkout, around line 1855 | Use explicit `INSERT ... RETURNING id`; preserve receipt-token and confirmation behavior. |
| `SELECT last_insert_rowid()` | `orders` | single-product order, around line 1972 | Use explicit `INSERT ... RETURNING id`; preserve all customer/payment fields. |
| `SELECT last_insert_rowid()` | `staff_tasks` | manager task creation, around line 2133 | Return task ID before inserting linked notification. |
| `SELECT last_insert_rowid()` | `staff_tasks` | admin task creation, around line 2488 | Return task ID before inserting linked notification. |
| cursor `.lastrowid` | `products` | product creation, around line 2858 | Replace with explicit `RETURNING id`; pass ID to `save_product_media`. |

## Inserts that currently do not consume the generated ID

- `staff_accounts`: manager and admin account creation.
- `team_members`: team member creation.
- `special_gallery`: gallery item creation.
- `product_media`: product images, videos and video links.
- Startup defaults and schema migration inserts.

These still need SQL dialect review, but they do not currently read the inserted
row's generated ID at the call site.

## Transaction and behavior requirements

1. Order insert and any dependent actions must remain atomic; preserve receipt
   token generation, payment state, cart clearing, flash messages and redirects.
2. Task insert and linked staff notification must remain in the same transaction;
   notification.task_id must use the ID returned by PostgreSQL.
3. Product insert and media saving must share a valid transaction boundary;
   the returned product ID must be passed to every media insert.
4. Duplicate username handling must translate PostgreSQL uniqueness violations
   into the existing user-facing message without swallowing unrelated errors.
5. No application route should call SQLite-only `last_insert_rowid()` or rely
   on sqlite cursor `.lastrowid` after PostgreSQL runtime integration.

## Staging helper

`HybridConnection.insert_returning_id()` is available as an explicit helper.
It accepts a single `INSERT INTO` statement, appends a validated `RETURNING`
column (default `id`), and returns the generated value. It is not wired into
`app.py`. The production Flask runtime remains SQLite until route-level tests
cover all behavior above.

## Safety boundary

Do not change `main`, Render environment variables, the live SQLite database,
Supabase settings, storage objects or customer records as part of this
preparation. Migration must first be exercised against disposable test data.
