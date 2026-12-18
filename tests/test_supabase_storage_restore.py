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
            "SUPABASE_PRIVATE_BUCKET": "james-business-private",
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


    def test_owner_admin_route_invokes_storage_restore_only_after_confirmation(self):
        import app as application
        from unittest.mock import patch
        archive_bytes = io.BytesIO()
        with zipfile.ZipFile(archive_bytes, "w") as archive:
            archive.writestr("supabase/catalog/photo.jpg", b"image")
        archive_bytes.seek(0)
        application.app.config["WTF_CSRF_ENABLED"] = False
        client = application.app.test_client()
        with patch.object(application, "account_is_active", return_value=True), \
             patch.object(application, "restore_supabase_storage_from_zip", return_value=1) as restore:
            with client.session_transaction() as session:
                session["admin"] = True
                session["role"] = "owner"
            response = client.post(
                "/admin/restore-supabase-storage",
                data={
                    "confirm_storage_restore": "yes",
                    "storage_backup_file": (archive_bytes, "backup.zip"),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(response.status_code, 302)
            self.assertEqual(restore.call_count, 2)
            self.assertEqual(restore.call_args_list[1].kwargs["bucket_env"], "SUPABASE_PRIVATE_BUCKET")

    def test_storage_restore_admin_route_rejects_missing_confirmation(self):
        import app as application
        from unittest.mock import patch
        application.app.config["WTF_CSRF_ENABLED"] = False
        client = application.app.test_client()
        with patch.object(application, "account_is_active", return_value=True), \
             patch.object(application, "restore_supabase_storage_from_zip") as restore:
            with client.session_transaction() as session:
                session["admin"] = True
                session["role"] = "owner"
            response = client.post(
                "/admin/restore-supabase-storage",
                data={"storage_backup_file": (io.BytesIO(b"not-used"), "backup.zip")},
                content_type="multipart/form-data",
            )
            self.assertEqual(response.status_code, 302)
            restore.assert_not_called()


    def test_restores_private_payment_proofs_to_separate_bucket(self):
        requests = []
        def fake(request, timeout=60):
            requests.append(request)
            return io.BytesIO(b"ok")
        with make_archive([("supabase-private/payments/proof.jpg", b"image")]) as archive:
            self.assertEqual(
                restore_supabase_storage_from_zip(
                    archive, archive_prefix="supabase-private",
                    bucket_env="SUPABASE_PRIVATE_BUCKET", urlopen_fn=fake,
                ), 1
            )
        self.assertIn("/james-business-private/payments/proof.jpg", requests[0].full_url)


if __name__ == "__main__":
    unittest.main()
