"""Tests for the checksummed PostgreSQL backup envelope."""
import json
import unittest

from migrations.postgres_backup import (
    TABLE_ORDER,
    build_backup_document,
    validate_backup_document,
)
from migrations.validate_sqlite_backup import EXPECTED_COLUMNS


def empty_rows():
    return {table: [] for table in TABLE_ORDER}


class PostgresBackupDocumentTests(unittest.TestCase):
    def test_round_trip_empty_all_tables(self):
        encoded = build_backup_document(empty_rows(), created_at="2026-12-17T00:00:00+00:00")
        decoded = validate_backup_document(encoded)
        self.assertEqual(set(decoded["tables"]), set(TABLE_ORDER))
        self.assertTrue(all(item["row_count"] == 0 for item in decoded["tables"].values()))

    def test_round_trip_preserves_values_and_columns(self):
        rows = empty_rows()
        rows["products"] = [{
            "id": 4, "name": "Moulin 180", "category": "Moulin",
            "description": "Moulin agricole", "price": 14000, "stock": 2,
            "image": "photo.jpg", "visible": 1, "price_visible": 1,
            "price_currency": "GDS", "approval_status": "approved",
        }]
        encoded = build_backup_document(rows)
        decoded = validate_backup_document(encoded)
        product = decoded["tables"]["products"]["rows"][0]
        self.assertEqual(product["id"], 4)
        self.assertEqual(product["name"], "Moulin 180")
        self.assertEqual(decoded["tables"]["products"]["columns"], list(EXPECTED_COLUMNS["products"]))

    def test_accepts_json_object_key_order_independent_of_schema_order(self):
        rows = empty_rows()
        rows["settings"] = [{"value": "JAMES BUSINESS", "key": "business_name"}]
        encoded = build_backup_document(rows)
        decoded = validate_backup_document(encoded)
        self.assertEqual(
            decoded["tables"]["settings"]["rows"][0],
            {"key": "business_name", "value": "JAMES BUSINESS"},
        )

    def test_rejects_missing_table(self):
        rows = empty_rows()
        rows.pop("orders")
        with self.assertRaisesRegex(ValueError, "exactly the ten"):
            build_backup_document(rows)

    def test_builder_rejects_creation_timestamp_without_timezone(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            build_backup_document(
                empty_rows(), created_at="2026-12-17T12:00:00"
            )

    def test_builder_rejects_empty_creation_timestamp(self):
        with self.assertRaisesRegex(ValueError, "timestamp"):
            build_backup_document(empty_rows(), created_at="")

    def test_builder_rejects_invalid_creation_timestamp(self):
        with self.assertRaisesRegex(ValueError, "timestamp"):
            build_backup_document(empty_rows(), created_at="not-a-date")

    def test_rejects_wrong_row_columns(self):
        rows = empty_rows()
        rows["settings"] = [{"key": "business_name", "wrong": "JAMES BUSINESS"}]
        with self.assertRaisesRegex(ValueError, "columns"):
            build_backup_document(rows)

    def test_rejects_tampered_row_checksum(self):
        encoded = build_backup_document(empty_rows())
        document = json.loads(encoded)
        document["tables"]["products"]["rows"].append({
            "id": 1, "name": "Tampered", "category": "", "description": "",
            "price": 1, "stock": 1, "image": "", "visible": 1,
            "price_visible": 1, "price_currency": "GDS",
            "approval_status": "approved",
        })
        document["tables"]["products"]["row_count"] = 1
        with self.assertRaisesRegex(ValueError, "checksum"):
            validate_backup_document(json.dumps(document).encode("utf-8"))

    def test_rejects_unsupported_version(self):
        document = json.loads(build_backup_document(empty_rows()))
        document["format_version"] = 99
        with self.assertRaisesRegex(ValueError, "version"):
            validate_backup_document(json.dumps(document).encode("utf-8"))

    def test_rejects_boolean_format_version(self):
        document = json.loads(build_backup_document(empty_rows()))
        document["format_version"] = True
        with self.assertRaisesRegex(ValueError, "version"):
            validate_backup_document(json.dumps(document).encode("utf-8"))

    def test_rejects_boolean_row_count(self):
        document = json.loads(build_backup_document(empty_rows()))
        document["tables"]["products"]["row_count"] = False
        with self.assertRaisesRegex(ValueError, "row count"):
            validate_backup_document(json.dumps(document).encode("utf-8"))

    def test_rejects_missing_creation_timestamp(self):
        document = json.loads(build_backup_document(empty_rows()))
        document["created_at"] = ""
        with self.assertRaisesRegex(ValueError, "timestamp"):
            validate_backup_document(json.dumps(document).encode("utf-8"))

    def test_rejects_invalid_creation_timestamp(self):
        document = json.loads(build_backup_document(empty_rows()))
        document["created_at"] = "not-a-date"
        with self.assertRaisesRegex(ValueError, "timestamp"):
            validate_backup_document(json.dumps(document).encode("utf-8"))

    def test_rejects_creation_timestamp_without_timezone(self):
        document = json.loads(build_backup_document(empty_rows()))
        document["created_at"] = "2026-12-17T12:00:00"
        with self.assertRaisesRegex(ValueError, "timezone"):
            validate_backup_document(json.dumps(document).encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
