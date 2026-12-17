#!/usr/bin/env python3
"""Safely copy a verified SQLite backup into an EMPTY PostgreSQL test database.

Dry-run is the default. Applying requires --apply,
--confirm-target-is-disposable, and JAMES_BUSINESS_POSTGRES_DSN.
The script never drops tables, truncates data, changes SQLite, or touches media storage.
"""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

try:
    from scripts.preflight_sqlite_migration import TABLES, inspect_database
except ModuleNotFoundError:  # Support direct execution from the scripts directory.
    from preflight_sqlite_migration import TABLES, inspect_database

# Parent tables precede dependent tables to satisfy PostgreSQL foreign keys.
COPY_ORDER = (
    "products", "special_gallery", "orders", "settings", "team_members",
    "staff_accounts", "product_media", "staff_tasks", "staff_notifications",
)


def quote_identifier(value):
    if not value.replace("_", "").isalnum():
        raise ValueError(f"Unsafe SQL identifier: {value!r}")
    return '"' + value.replace('"', '""') + '"'


def inspect_source(connection):
    report = inspect_database(connection)
    if report["problems"]:
        raise ValueError("SQLite preflight failed: " + "; ".join(report["problems"]))
    columns = {}
    for table in TABLES:
        columns[table] = [
            row[1] for row in connection.execute(f"PRAGMA table_info({quote_identifier(table)})")
        ]
    return report["counts"], columns


def build_plan(counts, columns):
    return [
        {
            "table": table,
            "rows": counts[table],
            "columns": tuple(columns[table]),
        }
        for table in COPY_ORDER
    ]


def target_table_info(cursor, table):
    cursor.execute(
        """
        SELECT column_name, is_identity
        FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table,),
    )
    return cursor.fetchall()


def verify_empty_target(cursor, columns):
    for table in COPY_ORDER:
        info = target_table_info(cursor, table)
        if not info:
            raise ValueError(f"Target table is missing: {table}")
        target_columns = [row[0] for row in info]
        if target_columns != columns[table]:
            raise ValueError(
                f"Target columns differ for {table}: expected {columns[table]}, got {target_columns}"
            )
        if "id" in columns[table]:
            identity = next((row[1] for row in info if row[0] == "id"), "NO")
            if identity != "YES":
                raise ValueError(f"Target {table}.id is not a PostgreSQL identity column.")
        cursor.execute(f"SELECT COUNT(*) FROM {quote_identifier(table)}")
        count = cursor.fetchone()[0]
        if count:
            raise ValueError(f"Target table {table} is not empty ({count} row(s)); refusing to merge.")


def copy_rows(source, target, columns):
    copied = {}
    with target.cursor() as cursor:
        verify_empty_target(cursor, columns)
        for table in COPY_ORDER:
            names = columns[table]
            col_sql = ", ".join(quote_identifier(name) for name in names)
            placeholders = ", ".join(["%s"] * len(names))
            insert_sql = (
                f"INSERT INTO {quote_identifier(table)} ({col_sql}) "
                f"OVERRIDING SYSTEM VALUE VALUES ({placeholders})"
            )
            source_cursor = source.execute(
                f"SELECT * FROM {quote_identifier(table)} ORDER BY {quote_identifier(names[0])}"
            )
            copied[table] = 0
            while True:
                batch = source_cursor.fetchmany(500)
                if not batch:
                    break
                for row in batch:
                    cursor.execute(insert_sql, tuple(row))
                    copied[table] += 1

            if "id" in names and copied[table]:
                cursor.execute(
                    "SELECT setval(pg_get_serial_sequence(%s, 'id'), %s, true)",
                    (table, max(row[0] for row in source.execute(
                        f"SELECT id FROM {quote_identifier(table)}"
                    ))),
                )

        for table in COPY_ORDER:
            cursor.execute(f"SELECT COUNT(*) FROM {quote_identifier(table)}")
            actual = cursor.fetchone()[0]
            if actual != copied[table]:
                raise ValueError(
                    f"PostgreSQL row-count verification failed for {table}: "
                    f"copied {copied[table]}, found {actual}"
                )
    return copied


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Path to a verified SQLite backup COPY")
    parser.add_argument("--apply", action="store_true", help="Write into the PostgreSQL target")
    parser.add_argument(
        "--confirm-target-is-disposable",
        action="store_true",
        help="Required with --apply; confirms the PostgreSQL database is disposable and empty",
    )
    args = parser.parse_args()

    if not args.database.is_file():
        parser.error("SQLite backup copy does not exist.")
    if args.apply and not args.confirm_target_is_disposable:
        parser.error("--apply requires --confirm-target-is-disposable.")
    if not args.apply and args.confirm_target_is_disposable:
        parser.error("Confirmation flag is only valid together with --apply.")

    uri = args.database.resolve().as_uri() + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as source:
            counts, columns = inspect_source(source)
            plan = build_plan(counts, columns)
            print("SQLite source passed read-only preflight.")
            for item in plan:
                print(f"{item['table']}: {item['rows']} row(s)")
            if not args.apply:
                print("DRY RUN ONLY: no PostgreSQL connection opened and no data changed.")
                return 0

            dsn = os.environ.get("JAMES_BUSINESS_POSTGRES_DSN")
            if not dsn:
                raise ValueError("Set JAMES_BUSINESS_POSTGRES_DSN in the local environment; never put it in source code.")
            try:
                import psycopg
            except ImportError as exc:
                raise ValueError("Install the pinned psycopg dependency before applying.") from exc

            with psycopg.connect(dsn) as target:
                copied = copy_rows(source, target, columns)
            print("COPY COMPLETE; target row counts verified:")
            for table in COPY_ORDER:
                print(f"{table}: {copied[table]} row(s)")
            print("Transaction committed. SQLite source and media storage were not changed.")
            return 0
    except (sqlite3.Error, ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
