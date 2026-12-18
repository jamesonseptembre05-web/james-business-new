"""Read-only PostgreSQL schema preflight for the JAMES BUSINESS migration.

This module checks the nine application tables against the same column contract
used by the SQLite backup validator. It never creates, alters, or writes data.
"""
from __future__ import annotations

import os
import sys

try:
    from .validate_sqlite_backup import EXPECTED_COLUMNS
except ImportError:  # pragma: no cover - standalone CLI use
    from validate_sqlite_backup import EXPECTED_COLUMNS


def validate_postgres_schema(connection) -> dict[str, int]:
    """Return column counts after verifying exact application-table columns."""
    table_names = tuple(EXPECTED_COLUMNS)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = ANY(%s)
            ORDER BY table_name, ordinal_position
            """,
            (list(table_names),),
        )
        actual = {}
        for table_name, column_name in cursor.fetchall():
            actual.setdefault(table_name, []).append(column_name)

    missing_tables = sorted(set(table_names) - set(actual))
    if missing_tables:
        raise ValueError(
            "PostgreSQL schema is missing application tables: "
            + ", ".join(missing_tables)
        )

    mismatches = []
    for table_name, expected_columns in EXPECTED_COLUMNS.items():
        actual_columns = actual[table_name]
        if actual_columns != list(expected_columns):
            missing = [name for name in expected_columns if name not in actual_columns]
            extra = [name for name in actual_columns if name not in expected_columns]
            details = []
            if missing:
                details.append("missing: " + ", ".join(missing))
            if extra:
                details.append("unexpected: " + ", ".join(extra))
            if not details:
                details.append("column order differs")
            mismatches.append(f"{table_name} ({'; '.join(details)})")

    if mismatches:
        raise ValueError(
            "PostgreSQL schema does not match the application contract: "
            + "; ".join(mismatches)
        )

    return {table: len(columns) for table, columns in actual.items()}


def main() -> int:
    database_url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not database_url:
        print("ERROR: Set SUPABASE_DB_URL privately in the environment.", file=sys.stderr)
        return 2

    # Import the optional driver only for an actual, explicitly invoked preflight.
    import psycopg

    with psycopg.connect(database_url) as connection:
        counts = validate_postgres_schema(connection)

    print("PostgreSQL schema preflight passed (read-only).")
    for table, count in counts.items():
        print(f"  {table}: {count} columns")
    print("No rows were read or changed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: PostgreSQL schema preflight failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
