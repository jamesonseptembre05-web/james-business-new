#!/usr/bin/env python3
"""Create a read-only, privacy-preserving SQLite table manifest for migration checks.

The manifest contains table names, row counts, column names, and aggregate SHA-256
digests. It never writes row values or customer data to the report.
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

TABLES = (
    "products", "special_gallery", "product_media", "orders", "settings",
    "team_members", "staff_accounts", "staff_tasks", "staff_notifications",
)


def canonical_value(value):
    if isinstance(value, bytes):
        return {"__bytes_base64__": __import__("base64").b64encode(value).decode("ascii")}
    return value


def table_manifest(connection, table):
    columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    primary_key = [
        row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')
        if row[5]
    ]
    order = ", ".join(f'"{name}"' for name in primary_key) if primary_key else ", ".join(
        f'"{name}"' for name in columns
    )
    digest = hashlib.sha256()
    count = 0
    cursor = connection.execute(f'SELECT * FROM "{table}" ORDER BY {order}')
    for row in cursor:
        payload = json.dumps(
            [canonical_value(value) for value in row],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
        count += 1
    return {
        "row_count": count,
        "columns": columns,
        "sha256": digest.hexdigest(),
    }


def build_manifest(connection):
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise ValueError(f"SQLite integrity_check failed: {integrity}")

    existing = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing = [table for table in TABLES if table not in existing]
    if missing:
        raise ValueError("Missing required tables: " + ", ".join(missing))

    foreign_key_errors = list(connection.execute("PRAGMA foreign_key_check"))
    if foreign_key_errors:
        raise ValueError(
            f"SQLite foreign_key_check found {len(foreign_key_errors)} violation(s)"
        )

    return {
        "format": "james-business-sqlite-manifest-v1",
        "tables": {
            table: table_manifest(connection, table) for table in TABLES
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Path to a verified SQLite backup copy")
    parser.add_argument("--output", type=Path, help="Optional path for the JSON manifest")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Database file does not exist; use a verified backup copy.")

    uri = args.database.resolve().as_uri() + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as connection:
            manifest = build_manifest(connection)
    except (sqlite3.Error, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    rendered = json.dumps(manifest, indent=2, ensure_ascii=False) + "\\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Manifest written: {args.output}")
    else:
        print(rendered, end="")
    print("Only table counts, column names, and aggregate digests are included.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
