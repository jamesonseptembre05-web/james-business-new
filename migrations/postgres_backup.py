"""Portable, checksummed PostgreSQL backup format (isolated from Flask routes).

The archive contains application table rows only. Schema creation remains a
separate, versioned migration. Restores are allowed only into an EMPTY schema;
this module never overwrites existing business data.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone

try:
    from .validate_sqlite_backup import EXPECTED_COLUMNS
except ImportError:  # pragma: no cover - standalone script use
    from validate_sqlite_backup import EXPECTED_COLUMNS


FORMAT_VERSION = 1
TABLE_ORDER = (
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
IDENTITY_TABLES = tuple(table for table in TABLE_ORDER if table != "settings")


def _canonical_json(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def build_backup_document(rows_by_table, created_at=None) -> bytes:
    """Build a deterministic JSON document and per-table SHA-256 checksums."""
    if set(rows_by_table) != set(TABLE_ORDER):
        raise ValueError("Backup must contain exactly the ten application tables.")

    tables = {}
    for table in TABLE_ORDER:
        rows = rows_by_table[table]
        expected = tuple(EXPECTED_COLUMNS[table])
        normalized = []
        for row in rows:
            if set(row) != set(expected):
                raise ValueError(f"Backup row columns do not match table {table}.")
            normalized.append({column: row[column] for column in expected})
        row_bytes = _canonical_json(normalized)
        tables[table] = {
            "columns": list(expected),
            "row_count": len(normalized),
            "sha256": hashlib.sha256(row_bytes).hexdigest(),
            "rows": normalized,
        }

    timestamp = datetime.now(timezone.utc).isoformat() if created_at is None else created_at
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("Backup creation timestamp is missing or invalid.")
    try:
        parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Backup creation timestamp is missing or invalid.") from exc
    if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
        raise ValueError("Backup creation timestamp must include a timezone.")

    document = {
        "format": "james-business-postgres-backup",
        "format_version": FORMAT_VERSION,
        "created_at": timestamp,
        "tables": tables,
    }
    return _canonical_json(document)


def validate_backup_document(data: bytes) -> dict:
    """Validate format, exact schema, row counts, and checksums before restore."""
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Backup file is not valid UTF-8 JSON.") from exc

    if not isinstance(document, dict):
        raise ValueError("Backup document must be an object.")
    if document.get("format") != "james-business-postgres-backup":
        raise ValueError("Unrecognized JAMES BUSINESS backup format.")
    version = document.get("format_version")
    if type(version) is not int or version != FORMAT_VERSION:
        raise ValueError("Unsupported backup format version.")

    created_at = document.get("created_at")
    if not isinstance(created_at, str) or not created_at.strip():
        raise ValueError("Backup creation timestamp is missing or invalid.")
    try:
        parsed_created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Backup creation timestamp is missing or invalid.") from exc
    if parsed_created_at.tzinfo is None or parsed_created_at.utcoffset() is None:
        raise ValueError("Backup creation timestamp must include a timezone.")

    tables = document.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(TABLE_ORDER):
        raise ValueError("Backup must contain exactly the nine application tables.")

    for table in TABLE_ORDER:
        entry = tables[table]
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid backup section: {table}.")
        expected_columns = list(EXPECTED_COLUMNS[table])
        if entry.get("columns") != expected_columns:
            raise ValueError(f"Backup schema mismatch in table {table}.")
        rows = entry.get("rows")
        row_count = entry.get("row_count")
        if (
            not isinstance(rows, list)
            or type(row_count) is not int
            or row_count != len(rows)
        ):
            raise ValueError(f"Backup row count mismatch in table {table}.")
        for row in rows:
            if not isinstance(row, dict) or set(row) != set(expected_columns) or len(row) != len(expected_columns):
                raise ValueError(f"Backup row shape mismatch in table {table}.")
        actual_hash = hashlib.sha256(_canonical_json(rows)).hexdigest()
        if not isinstance(entry.get("sha256"), str) or not hmac.compare_digest(
            actual_hash, entry["sha256"]
        ):
            raise ValueError(f"Backup checksum mismatch in table {table}.")

    return document


def export_postgres_backup(connection, created_at=None) -> bytes:
    """Read all ten tables and return a checksummed JSON backup."""
    from psycopg import sql

    rows_by_table = {}
    with connection.cursor() as cursor:
        # One repeatable-read snapshot prevents cross-table inconsistencies if
        # orders/products/staff rows change while the backup is being exported.
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for table in TABLE_ORDER:
            cursor.execute(sql.SQL("SELECT * FROM {} ORDER BY 1").format(sql.Identifier(table)))
            columns = [item.name for item in cursor.description]
            rows_by_table[table] = [
                dict(zip(columns, row)) for row in cursor.fetchall()
            ]
    return build_backup_document(rows_by_table, created_at=created_at)


def restore_postgres_backup(connection, data: bytes) -> dict[str, int]:
    """Restore only into an entirely empty schema; caller supplies transaction."""
    from psycopg import sql

    document = validate_backup_document(data)
    with connection.cursor() as cursor:
        # Lock every application table before checking emptiness. This closes
        # the race where a live request inserts data after the empty check.
        cursor.execute(
            sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(
                sql.SQL(", ").join(sql.Identifier(table) for table in TABLE_ORDER)
            )
        )
        for table in TABLE_ORDER:
            cursor.execute(
                sql.SQL("SELECT EXISTS (SELECT 1 FROM {} LIMIT 1)").format(
                    sql.Identifier(table)
                )
            )
            if cursor.fetchone()[0]:
                raise RuntimeError(
                    f"Restore refused: target table {table} is not empty."
                )

        counts = {}
        for table in TABLE_ORDER:
            entry = document["tables"][table]
            columns = entry["columns"]
            rows = entry["rows"]
            if rows:
                statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(table),
                    sql.SQL(", ").join(map(sql.Identifier, columns)),
                    sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                )
                cursor.executemany(
                    statement,
                    [tuple(row[column] for column in columns) for row in rows],
                )
            counts[table] = len(rows)

        for table in IDENTITY_TABLES:
            cursor.execute(
                sql.SQL(
                    "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                    "GREATEST(COALESCE((SELECT MAX(id) FROM {}), 1), 1), "
                    "EXISTS (SELECT 1 FROM {}))"
                ).format(sql.Identifier(table), sql.Identifier(table)),
                (table,),
            )
    return counts
