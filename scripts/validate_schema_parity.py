#!/usr/bin/env python3
"""Compare the current SQLite app schema with the staged PostgreSQL schema."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
POSTGRES_SCHEMA = ROOT / "migrations" / "postgresql" / "001_initial_schema.sql"
TABLES = (
    "products", "special_gallery", "product_media", "orders", "settings",
    "team_members", "staff_accounts", "staff_tasks", "staff_notifications",
)


def _table_columns(sql, table, dialect):
    if dialect == "sqlite":
        pattern = rf"CREATE\\s+TABLE\\s+IF\\s+NOT\\s+EXISTS\\s+{re.escape(table)}\\s*\\((.*?)\\n\\s*\\);"
    else:
        pattern = rf"CREATE\\s+TABLE\\s+IF\\s+NOT\\s+EXISTS\\s+{re.escape(table)}\\s*\\((.*?)\\n\\);"
    match = re.search(pattern, sql, re.I | re.S)
    if not match:
        return None
    columns = set()
    for line in match.group(1).splitlines():
        line = line.strip().rstrip(",")
        if not line:
            continue
        first = re.match(r"([a-z_][a-z0-9_]*)\\s+", line, re.I)
        if first and first.group(1).lower() not in {
            "constraint", "foreign", "primary", "unique", "check", "exclude"
        }:
            columns.add(first.group(1).lower())
    return columns


def extract_sqlite_schema(app_source):
    result = {}
    for table in TABLES:
        columns = _table_columns(app_source, table, "sqlite")
        if columns is None:
            raise ValueError(f"SQLite CREATE TABLE missing for {table}")
        result[table] = columns

    # app.py evolves older SQLite databases through explicit add_column calls.
    for table, column in re.findall(
        r'add_column\\(c,\\s*["\\']([a-z_]+)["\\'],\\s*["\\']([a-z_]+)["\\']',
        app_source,
        re.I,
    ):
        if table in result:
            result[table].add(column.lower())
    return result


def extract_postgresql_schema(sql):
    result = {}
    for table in TABLES:
        columns = _table_columns(sql, table, "postgresql")
        if columns is None:
            raise ValueError(f"PostgreSQL CREATE TABLE missing for {table}")
        result[table] = columns
    return result


def compare_schema_columns(sqlite_schema, postgresql_schema):
    errors = []
    for table in TABLES:
        source = sqlite_schema.get(table, set())
        target = postgresql_schema.get(table, set())
        missing = sorted(source - target)
        extra = sorted(target - source)
        if missing:
            errors.append(f"{table}: PostgreSQL missing SQLite columns: {', '.join(missing)}")
        if extra:
            errors.append(f"{table}: PostgreSQL has columns absent from SQLite: {', '.join(extra)}")
    return errors


def validate(app_source, postgres_sql):
    try:
        sqlite_schema = extract_sqlite_schema(app_source)
        postgres_schema = extract_postgresql_schema(postgres_sql)
    except ValueError as exc:
        return [str(exc)]
    return compare_schema_columns(sqlite_schema, postgres_schema)


if __name__ == "__main__":
    problems = validate(
        APP.read_text(encoding="utf-8"),
        POSTGRES_SCHEMA.read_text(encoding="utf-8"),
    )
    if problems:
        print("\\n".join(f"ERROR: {problem}" for problem in problems))
        sys.exit(1)
    print(f"SQLite/PostgreSQL column parity passed ({len(TABLES)} tables).")
