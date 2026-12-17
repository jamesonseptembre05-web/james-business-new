#!/usr/bin/env python3
"""Read-only preflight checks for a SQLite database before PostgreSQL migration."""
import argparse
import sqlite3
import sys
from pathlib import Path

TABLES = (
    "products", "special_gallery", "product_media", "orders", "settings",
    "team_members", "staff_accounts", "staff_tasks", "staff_notifications",
)

REQUIRED_COLUMNS = {
    "products": {"id", "name", "category", "description", "price", "stock", "image", "visible", "price_visible"},
    "special_gallery": {"id", "category", "title", "description", "event_date", "image", "visible", "is_featured", "sort_order", "created_at"},
    "product_media": {"id", "product_id", "media_type", "media_url", "sort_order", "created_at"},
    "orders": {"id", "customer", "phone", "address", "method", "reference", "items", "total", "status", "created_at", "payment_status", "proof_image", "color", "proposed_price", "final_price", "customer_message", "payer_name", "payer_phone", "receipt_token", "whatsapp", "discovery_source", "customer_rating", "testimonial", "testimonial_consent", "would_recommend", "delivered_by", "delivered_at"},
    "settings": {"key", "value"},
    "team_members": {"id", "name", "role", "bio", "image", "visible"},
    "staff_accounts": {"id", "username", "full_name", "role", "department", "password_hash", "active", "created_at", "password_changed_at"},
    "staff_tasks": {"id", "title", "description", "assigned_to", "status", "due_date", "created_at"},
    "staff_notifications": {"id", "staff_id", "message", "task_id", "created_at"},
}

CHECKS = (
    ("product_media.product_id", "SELECT COUNT(*) FROM product_media m LEFT JOIN products p ON p.id=m.product_id WHERE p.id IS NULL"),
    ("staff_tasks.assigned_to", "SELECT COUNT(*) FROM staff_tasks t LEFT JOIN staff_accounts s ON s.id=t.assigned_to WHERE s.id IS NULL"),
    ("staff_notifications.staff_id", "SELECT COUNT(*) FROM staff_notifications n LEFT JOIN staff_accounts s ON s.id=n.staff_id WHERE s.id IS NULL"),
    ("staff_accounts.role", "SELECT COUNT(*) FROM staff_accounts WHERE role NOT IN ('codirector','manager','employee') OR role IS NULL"),
    ("product_media.media_type", "SELECT COUNT(*) FROM product_media WHERE media_type NOT IN ('image','video','video_link') OR media_type IS NULL"),
)


def inspect_database(connection):
    existing = {
        row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    report = {"counts": {}, "problems": []}
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        report["problems"].append(f"SQLite integrity_check: {integrity}")
    for table in TABLES:
        if table not in existing:
            report["problems"].append(f"Missing required table: {table}")
            continue
        columns = {
            row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')
        }
        missing_columns = sorted(REQUIRED_COLUMNS[table] - columns)
        if missing_columns:
            report["problems"].append(
                f"Missing required columns in {table}: {', '.join(missing_columns)}"
            )
        report["counts"][table] = connection.execute(
            f'SELECT COUNT(*) FROM "{table}"'
        ).fetchone()[0]

    if report["problems"]:
        return report

    for label, query in CHECKS:
        count = connection.execute(query).fetchone()[0]
        if count:
            report["problems"].append(f"{label}: {count} incompatible/orphan row(s)")

    fk_errors = list(connection.execute("PRAGMA foreign_key_check"))
    if fk_errors:
        report["problems"].append(
            f"SQLite foreign_key_check: {len(fk_errors)} violation(s)"
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Path to a COPY of the SQLite database")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Database file does not exist; use a verified backup copy.")

    uri = args.database.resolve().as_uri() + "?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True) as connection:
            report = inspect_database(connection)
    except sqlite3.Error as exc:
        print(f"ERROR: unable to inspect database: {exc}", file=sys.stderr)
        return 2

    print("SQLite migration preflight (read-only)")
    for table, count in report["counts"].items():
        print(f"{table}: {count} row(s)")
    for problem in report["problems"]:
        print(f"BLOCKER: {problem}")
    if report["problems"]:
        print("Preflight FAILED. No data was changed.")
        return 1
    print("Preflight PASSED. No data was changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
