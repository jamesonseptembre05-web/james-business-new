"""Supabase Storage backup archive tests; all HTTP calls are mocked."""
import io
import json
import unittest
import zipfile
from unittest.mock import patch

import app as application


class SupabaseStorageBackupTests(unittest.TestCase):
    def test_nested_objects_are_included_in_private_backup_archive(self):
        objects = {
            "": [{"name": "products", "id": None, "metadata": None}],
            "products": [{
                "name": "mill.jpg",
                "id": "object-id",
                "metadata": {"size": 7, "mimetype": "image/jpeg"},
            }],
        }

        def fake_urlopen(request, timeout=30):
            if "/object/list/" in request.full_url:
                payload = json.loads(request.data.decode("utf-8"))
                entries = objects[payload["prefix"]]
                return io.BytesIO(json.dumps(entries).encode("utf-8"))
            if request.full_url.endswith("/products/mill.jpg"):
                return io.BytesIO(b"jpegdata")
            raise AssertionError(f"Unexpected Storage URL: {request.full_url}")

        archive_buffer = io.BytesIO()
        with patch.dict("os.environ", {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-only-secret",
            "SUPABASE_BUCKET": "james-business-photos",
        }), patch.object(application, "urlopen", side_effect=fake_urlopen):
            with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                count = application.add_supabase_storage_to_zip(archive)

        self.assertEqual(count, 1)
        archive_buffer.seek(0)
        with zipfile.ZipFile(archive_buffer, "r") as archive:
            self.assertEqual(archive.namelist(), ["supabase/products/mill.jpg"])
            self.assertEqual(
                archive.read("supabase/products/mill.jpg"),
                b"jpegdata",
            )

    def test_missing_storage_configuration_is_reported_as_zero_files(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(
                application.add_supabase_storage_to_zip(io.BytesIO()),
                0,
            )


if __name__ == "__main__":
    unittest.main()
