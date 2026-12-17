# Generated Identifier Runtime Migration Checklist

This checklist records the current generated-ID call sites in `app.py` on the staging branch. It is a source review only; no application routes have been changed.

## Audited call sites

| Feature | Current SQLite pattern | Required PostgreSQL behavior |
|---|---|---|
| Customer cart checkout | `SELECT last_insert_rowid()` after inserting an order (around line 1868) | Use `INSERT ... RETURNING id` and keep order creation in its existing transaction |
| Single-product order | `SELECT last_insert_rowid()` after inserting an order (around line 1987) | Use `INSERT ... RETURNING id` and keep order creation in its existing transaction |
| Staff task creation | `SELECT last_insert_rowid()` after inserting a task (around line 2137) | Return task ID, then insert notification in the same transaction |
| Alternate staff task creation | `SELECT last_insert_rowid()` after inserting a task (around line 2492) | Return task ID, then insert notification in the same transaction |
| Product creation | Reads `.lastrowid` from the product INSERT cursor (around line 2869) | Use `INSERT ... RETURNING id`; pass that ID to product media saving |

Line numbers are approximate and can move as the file changes. Re-run the audit against the target commit before editing.

## Atomicity requirements

- A task and its staff notification must either both commit or both roll back.
- Product creation and its associated media metadata must retain current error handling and transaction behavior.
- Customer order creation must preserve receipt-token/session behavior and the order ID shown in confirmation.
- Do not replace a generated ID with `MAX(id)`, which is unsafe under concurrent requests.
- Do not use a second query to infer the most recently inserted ID.

## Implementation sequence

1. Add focused tests for each route's generated-ID behavior using the existing SQLite test setup.
2. Introduce a narrowly scoped helper for explicit PostgreSQL `RETURNING id`, retaining SQLite's `.lastrowid` path.
3. Convert one route group at a time, starting with isolated task + notification transaction tests.
4. Run the full route regression suite against SQLite and the isolated PostgreSQL service.
5. Only then consider wiring the backend factory into application startup behind an explicit test-only configuration.

## Safety boundary

No route was edited by this checklist. No production data, Render setting, Supabase database, credential, or live deployment was accessed or changed.
