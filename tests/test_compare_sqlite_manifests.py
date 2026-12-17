import unittest

from scripts.compare_sqlite_manifests import compare_manifests, EXPECTED_FORMAT


def manifest(row_count=2, digest="a" * 64):
    return {
        "format": EXPECTED_FORMAT,
        "tables": {
            "products": {
                "columns": ["id", "name"],
                "row_count": row_count,
                "sha256": digest,
            },
            "orders": {
                "columns": ["id", "customer"],
                "row_count": 0,
                "sha256": "b" * 64,
            },
        },
    }


class CompareSQLiteManifestsTests(unittest.TestCase):
    def test_matching_manifests_pass(self):
        self.assertEqual(compare_manifests(manifest(), manifest()), [])

    def test_detects_row_count_difference(self):
        differences = compare_manifests(manifest(), manifest(row_count=3))
        self.assertTrue(any("products: row count differs" in item for item in differences))

    def test_detects_digest_difference(self):
        differences = compare_manifests(manifest(), manifest(digest="c" * 64))
        self.assertTrue(any("products: content digest differs" in item for item in differences))

    def test_detects_column_difference(self):
        changed = manifest()
        changed["tables"]["products"]["columns"] = ["id", "title"]
        differences = compare_manifests(manifest(), changed)
        self.assertTrue(any("products: column list differs" in item for item in differences))

    def test_detects_missing_table(self):
        changed = manifest()
        del changed["tables"]["orders"]
        differences = compare_manifests(manifest(), changed)
        self.assertTrue(any("orders: table missing from after manifest" in item for item in differences))


if __name__ == "__main__":
    unittest.main()
