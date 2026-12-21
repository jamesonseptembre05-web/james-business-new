"""Read-only preflight for a SQLite backup before Supabase migration.

This utility never modifies the SQLite file or connects to PostgreSQL.
It checks the exact nine application tables/columns, integrity, foreign keys,
and reports row counts only (never customer or staff data).

Usage:
  SQLITE_PATH=/path/to/verified/james_business.db \
    python migrations/validate_sqlite_backup.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path


EXPECTED_COLUMNS = {
    "products": (
        "id", "name", "category", "description", "price", "stock",
        "image", "visible", "price_visible", "price_currency", "approval_status",
    ),
    "special_gallery": (
        "id", "category", "title", "description", "event_date", "image",
        "visible", "is_featured", "sort_order", "created_at",
    ),
    "product_media": (
        "id", "product_id", "media_type", "media_url", "sort_order", "created_at",
    ),
    "orders": (
        "id", "customer", "phone", "address", "method", "reference", "items",
        "total", "status", "created_at", "payment_status", "proof_image",
        "color", "proposed_price", "final_price", "customer_message",
        "payer_name", "payer_phone", "receipt_token", "whatsapp",
        "discovery_source", "customer_rating", "testimonial",
        "testimonial_consent", "would_recommend", "delivered_by", "delivered_at",
    ),
    "settings": ("key", "value"),
    "team_members": ("id", "name", "role", "bio", "image", "visible"),
    "staff_accounts": (
        "id", "username", "full_name", "role", "department", "password_hash",
        "active", "created_at", "password_changed_at", "whatsapp", "contact_available",
    ),
    "staff_tasks": (
        "id", "title", "description", "assigned_to", "status", "due_date", "created_at",
    ),
    "staff_notifications": (
        "id", "staff_id", "message", "task_id", "created_at",
    ),
    "staff_task_reports": (
        "id", "task_id", "staff_id", "report", "created_at",
        "review_status", "review_note", "reviewed_at",
    ),
}


def validate(path: Path) -> dict[str, int]:
    if not path.is_file():
        raise RuntimeError(f"SQLite backup not found: {path}")

    db = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    try:
        integrity = db.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity[0] if integrity else 'no result'}")

        actual_tables = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        missing_tables = set(EXPECTED_COLUMNS) - actual_tables
        if missing_tables:
            raise RuntimeError("Missing tables: " + ", ".join(sorted(missing_tables)))

        for table, expected in EXPECTED_COLUMNS.items():
            actual = tuple(
                row[1] for row in db.execute(f'PRAGMA table_info("{table}")')
            )
            missing = set(expected) - set(actual)
            # Older encrypted backups predate the optional agent contact fields;
            # the application startup migration adds them after a restore.
            if table == "staff_accounts":
                missing -= {"whatsapp", "contact_available"}
            if table == "products":
                missing -= {"approval_status"}
            unexpected = set(actual) - set(expected)
            if missing or unexpected:
                details = []
                if missing:
                    details.append("missing columns: " + ", ".join(sorted(missing)))
                if unexpected:
                    details.append("unexpected columns: " + ", ".join(sorted(unexpected)))
                raise RuntimeError(f"Schema mismatch in {table}: " + "; ".join(details))

        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"Foreign-key check failed ({len(violations)} violation(s)).")

        return {
            table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in EXPECTED_COLUMNS
        }
    finally:
        db.close()


def main() -> int:
    raw_path = os.environ.get("SQLITE_PATH", "").strip()
    if not raw_path:
        print("ERROR: Set SQLITE_PATH to the verified SQLite backup.", file=sys.stderr)
        return 2

    counts = validate(Path(raw_path).expanduser())
    print("SQLite backup preflight passed. Row counts:")
    for table, count in counts.items():
        print(f"  {table}: {count}")
    print("Read-only check complete; no records were changed or displayed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: backup preflight failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
