#!/usr/bin/env python3
"""Static safety checks for the staged PostgreSQL schema (no DB connection needed)."""
from pathlib import Path
import re
import sys

SCHEMA = Path(__file__).resolve().parents[1] / "migrations" / "postgresql" / "001_initial_schema.sql"

EXPECTED = {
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


def validate(sql: str) -> list[str]:
    errors = []
    normalized = re.sub(r"--[^\n]*", "", sql).lower()
    for table, columns in EXPECTED.items():
        match = re.search(
            rf"create\s+table\s+if\s+not\s+exists\s+{table}\s*\((.*?)\n\);",
            normalized,
            re.S,
        )
        if not match:
            errors.append(f"Missing CREATE TABLE for {table}")
            continue
        declared = set()
        for line in match.group(1).splitlines():
            line = line.strip().rstrip(",")
            if not line or line.startswith(("constraint ", "foreign key", "primary key", "unique ", "check ")):
                continue
            name = re.match(r"([a-z_][a-z0-9_]*)\s+", line)
            if name:
                declared.add(name.group(1))
        missing = columns - declared
        if missing:
            errors.append(f"{table} missing columns: {', '.join(sorted(missing))}")

    if "begin;" not in normalized or "commit;" not in normalized:
        errors.append("Schema must run inside an explicit transaction")
    for forbidden in ("autoincrement", "pragma ", "sqlite_master", "last_insert_rowid"):
        if forbidden in normalized:
            errors.append(f"SQLite-only syntax found: {forbidden}")
    for table in ("products", "special_gallery", "product_media", "orders", "team_members", "staff_accounts", "staff_tasks", "staff_notifications"):
        if not re.search(
            rf"id\s+bigint\s+generated\s+by\s+default\s+as\s+identity\s+primary\s+key",
            re.search(rf"create\s+table\s+if\s+not\s+exists\s+{table}\s*\((.*?)\n\);", normalized, re.S).group(1)
            if re.search(rf"create\s+table\s+if\s+not\s+exists\s+{table}\s*\((.*?)\n\);", normalized, re.S)
            else "",
        ):
            errors.append(f"{table}.id must use a PostgreSQL identity primary key")
    return errors


if __name__ == "__main__":
    problems = validate(SCHEMA.read_text(encoding="utf-8"))
    if problems:
        print("\n".join(f"ERROR: {problem}" for problem in problems))
        sys.exit(1)
    print(f"PostgreSQL schema static checks passed ({len(EXPECTED)} tables).")
