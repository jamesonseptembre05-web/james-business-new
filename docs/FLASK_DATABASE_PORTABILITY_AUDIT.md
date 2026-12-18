# Flask database portability audit

Audit target: `app.py` on `prepare/supabase-postgres-migration`.
This is a source inspection only. It did not connect to Supabase, alter production data,
change Render settings, deploy, or merge the pull request.

## Confirmed SQLite coupling in the application

The current application is not PostgreSQL-ready. The following SQLite-specific
operations remain in `app.py`:

| Approx. lines | Code / behavior | Required work |
|---|---|---|
| 684-685 | `sqlite3.connect(DB_PATH)` and `sqlite3.Row` | Route application connections through a backend-aware connection factory and compatible row handling. |
| 695 | `PRAGMA table_info(...)` | Replace schema introspection with backend-specific safe metadata queries. |
| 702-785 | `executescript` and `INTEGER PRIMARY KEY AUTOINCREMENT` schema | Separate SQLite and PostgreSQL initialization/migrations; do not run SQLite DDL on PostgreSQL. |
| 808-813 | `sqlite_master` query and conditional SQLite DDL | Replace with portable migration/version logic or backend-specific metadata. |
| 2185, 2662, 2694 | SQLite integrity exception assumptions | Ensure each operation catches the correct backend's integrity exceptions. |
| 2406-2410 | SQLite backup validation using `PRAGMA integrity_check` and `sqlite_master` | Keep this validator scoped to SQLite backup files; add/use separate PostgreSQL validation. |
| 2439 | SQLite exception class in restore error handling | Separate SQLite restore errors from PostgreSQL restore errors. |
| 2460-2461, 2511-2512 | SQLite source/snapshot connections | Redesign backup endpoints to use the PostgreSQL backup path after cutover, with a separate media backup. |

The application also still has SQLite-specific startup initialization and local-file
restore behavior. The compatibility adapter and PostgreSQL backup utilities are
standalone helpers; merely importing them does not convert the application's database
layer.

## Safe order of work

1. Keep the production app on its current SQLite configuration.
2. Complete a private, verified SQLite backup and preserve it unchanged.
3. Build and test a backend-aware connection and initialization layer on an isolated
   PostgreSQL database, including all application routes.
4. Replace admin/automatic backup and restore as a coordinated database-plus-media
   workflow; protect backup contents containing customer and staff data with encryption
   at rest and restricted access.
5. Rehearse the full copy and restore on disposable databases; compare row counts and
   exercise products, orders, staff, settings, authentication, and media.
6. Only after a separate staging deployment and verified rollback should production
   cutover be considered, with explicit owner approval.

## Current conclusion

Do not set a PostgreSQL connection variable, run the copy utility against the live
project, merge, or deploy yet. The app connection, initialization, backup, and restore
paths are still SQLite-bound. This audit is documentation, not a claim that the
migration or deployment is complete.
