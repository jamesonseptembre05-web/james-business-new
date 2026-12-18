"""Tests for safe Supabase Storage restore; HTTP is fully mocked."""
import io
import json
import unittest
import zipfile
from urllib.error import HTTPError
from unittest.mock import patch

from migrations.supabase_storage_restore import restore_supabase_storage_from_zip


def make_archive(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    buffer.seek(0)
    return zipfile.ZipFile(buffer)


class SupabaseStorageRestoreTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-only-secret",
            "SUPABASE_BUCKET": "james-business-photos",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_restores_nested_object_without_upsert(self):
        requests = []
        def fake(request, timeout=60):
            requests.append(request)
            return io.BytesIO(b'{"Key":"products/a.jpg"}')
        with make_archive([("supabase/products/a.jpg", b"image")]) as archive:
            self.assertEqual(
                restore_supabase_storage_from_zip(archive, urlopen_fn=fake), 1
            )
        self.assertEqual(requests[0].method, "POST")
        self.assertEqual(requests[0].get_header("X-upsert"), "false")
        self.assertTrue(requests[0].full_url.endswith("/products/a.jpg"))

    def test_rejects_path_traversal_before_network(self):
        with make_archive([("supabase/../secret.txt", b"x")]) as archive:
            with self.assertRaises(ValueError):
                restore_supabase_storage_from_zip(
                    archive, urlopen_fn=lambda *a, **k: self.fail("network called")
                )

    def test_refuses_existing_object_and_does_not_overwrite(self):
        def conflict(request, timeout=60):
            raise HTTPError(request.full_url, 409, "exists", {}, None)
        with make_archive([("supabase/products/a.jpg", b"image")]) as archive:
            with self.assertRaisesRegex(ValueError, "deja egziste"):
                restore_supabase_storage_from_zip(archive, urlopen_fn=conflict)

    def test_rolls_back_objects_uploaded_before_later_failure(self):
        requests = []
        def fake(request, timeout=60):
            requests.append(request)
            if request.method == "POST" and request.full_url.endswith("b.jpg"):
                raise HTTPError(request.full_url, 500, "failure", {}, None)
            return io.BytesIO(b"ok")
        with make_archive([
            ("supabase/a.jpg", b"a"), ("supabase/b.jpg", b"b")
        ]) as archive:
            with self.assertRaises(ValueError):
                restore_supabase_storage_from_zip(archive, urlopen_fn=fake)
        self.assertEqual(requests[-1].method, "DELETE")
        self.assertEqual(json.loads(requests[-1].data), {"prefixes": ["a.jpg"]})


if __name__ == "__main__":
    unittest.main()
