"""One-time, transactional SQLite -> Supabase PostgreSQL data copy.

Usage:
  pip install "psycopg[binary]==3.2.9"
  SQLITE_PATH=/path/to/verified/james_business.db \
  SUPABASE_DB_URL='postgresql://...' \
  python migrations/copy_sqlite_to_postgres.py

The target schema in 001_initial_postgres.sql must already exist.
This script never deletes target rows. It refuses to copy into non-empty tables.
Keep the SQLite backup unchanged until the application has been validated.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

try:  # Support both package imports in tests and direct script execution.
    from .validate_sqlite_backup import validate as validate_sqlite_backup
    from .validate_postgres_schema import validate_postgres_schema
except ImportError:  # pragma: no cover - exercised by the standalone CLI path.
    from validate_sqlite_backup import validate as validate_sqlite_backup
    from validate_postgres_schema import validate_postgres_schema


TABLES = (
    "products",
    "special_gallery",
    "product_media",
    "orders",
    "settings",
    "team_members",
    "staff_accounts",
    "staff_tasks",
    "staff_notifications",
    "staff_task_reports",
)
IDENTITY_TABLES = tuple(t for t in TABLES if t != "settings")


def main() -> int:
    sqlite_path = os.environ.get("SQLITE_PATH", "").strip()
    postgres_url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not sqlite_path or not postgres_url:
        print("ERROR: Set SQLITE_PATH and SUPABASE_DB_URL.", file=sys.stderr)
        return 2

    source_path = Path(sqlite_path).expanduser()
    if not source_path.is_file():
        print(f"ERROR: SQLite backup not found: {source_path}", file=sys.stderr)
        return 2

    # Run the same strict, read-only schema/integrity/FK preflight first.
    # No PostgreSQL connection is opened if the source backup does not pass.
    validate_sqlite_backup(source_path)

    # Import the optional PostgreSQL driver only after source preflight succeeds.
    # This keeps read-only inspection and unit tests usable without psycopg installed.
    import psycopg
    from psycopg import sql

    source = sqlite3.connect(f"file:{source_path.resolve()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    try:

        with psycopg.connect(postgres_url) as target:
            with target.cursor() as cur:
                # Confirm exact target contract before any data operation.
                validate_postgres_schema(target)

                # Prevent concurrent writes between the empty check and the copy.
                # All locks are held until the surrounding transaction commits.
                cur.execute(
                    sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(
                        sql.SQL(", ").join(sql.Identifier(table) for table in TABLES)
                    )
                )

                # Refuse partial/duplicate imports; all target tables must be empty.
                for table in TABLES:
                    cur.execute(
                        sql.SQL("SELECT EXISTS (SELECT 1 FROM {} LIMIT 1)").format(
                            sql.Identifier(table)
                        )
                    )
                    if cur.fetchone()[0]:
                        raise RuntimeError(
                            f"Target table {table} is not empty; no data was copied."
                        )

                counts = {}
                for table in TABLES:
                    rows = source.execute(
                        f'SELECT * FROM "{table}"'
                    ).fetchall()
                    if not rows:
                        counts[table] = 0
                        continue

                    columns = list(rows[0].keys())
                    insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),
                        sql.SQL(", ").join(map(sql.Identifier, columns)),
                        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                    )
                    cur.executemany(
                        insert,
                        [tuple(row[column] for column in columns) for row in rows],
                    )
                    counts[table] = len(rows)

                # Preserve future auto-generated IDs after importing explicit IDs.
                for table in IDENTITY_TABLES:
                    cur.execute(
                        sql.SQL(
                            "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                            "GREATEST(COALESCE((SELECT MAX(id) FROM {}), 1), 1), "
                            "EXISTS (SELECT 1 FROM {}))"
                        ).format(sql.Identifier(table), sql.Identifier(table)),
                        (table,),
                    )

            # psycopg commits on successful context exit; exceptions roll back all tables.

        print("Migration copy completed. Rows copied:")
        for table, count in counts.items():
            print(f"  {table}: {count}")
        print("Keep the source SQLite backup. Validate the application before cutover.")
        return 0
    finally:
        source.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: migration aborted: {exc}", file=sys.stderr)
        raise SystemExit(1)
