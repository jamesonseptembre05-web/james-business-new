"""Isolated Flask regression tests for backup and restore routes.

The application module calls init_db() during import. These tests therefore
redirect DATABASE_PATH and UPLOAD_FOLDER to a private temporary root before
importing app. No production database, uploads, Supabase, or Render resources
are used.
"""
import io
import os
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="james-business-backup-tests-"))
os.environ["DATABASE_PATH"] = str(_TEST_ROOT / "test.db")
os.environ["UPLOAD_FOLDER"] = str(_TEST_ROOT / "uploads")
os.environ["SECRET_KEY"] = "isolated-test-secret"
os.environ["BACKUP_API_TOKEN"] = "isolated-test-token-" + ("x" * 40)

import app as application  # noqa: E402
REAL_ADD_SUPABASE_STORAGE_TO_ZIP = application.add_supabase_storage_to_zip


class BackupRestoreRouteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="case-", dir=str(_TEST_ROOT)))
        self.db_path = self.root / "database.db"
        self.upload_dir = self.root / "uploads"
        self.upload_dir.mkdir()
        self.previous_db = application.DB_PATH
        self.previous_uploads = application.UPLOAD_DIR
        self.previous_root = application.ROOT
        application.DB_PATH = str(self.db_path)
        application.UPLOAD_DIR = self.upload_dir
        application.ROOT = self.root
        application.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = application.app.test_client()
        with self.client.session_transaction() as sess:
            sess["admin"] = True
            sess["role"] = "owner"
            sess["authenticated_at"] = __import__("time").time()
        self._create_database(self.db_path)
        application.add_supabase_storage_to_zip = lambda archive, **kwargs: 0

    def tearDown(self):
        application.DB_PATH = self.previous_db
        application.UPLOAD_DIR = self.previous_uploads
        application.ROOT = self.previous_root

    @staticmethod
    def _create_database(path):
        with sqlite3.connect(path) as connection:
            connection.executescript(
                """
                CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE orders (id INTEGER PRIMARY KEY, customer TEXT);
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
                """
            )

    def _backup_zip(self, database_bytes=None, upload_name=None, upload_bytes=b""):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            if database_bytes is None:
                database_bytes = self.db_path.read_bytes()
            archive.writestr("james_business.db", database_bytes)
            if upload_name:
                archive.writestr("uploads/" + upload_name, upload_bytes)
        buffer.seek(0)
        return buffer

    def test_admin_backup_requires_owner(self):
        with self.client.session_transaction() as sess:
            sess["role"] = "codirector"
        response = self.client.get("/admin/backup")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers.get("Location", ""))

    def test_admin_backup_contains_database_and_local_upload(self):
        (self.upload_dir / "nested").mkdir()
        (self.upload_dir / "nested" / "photo.webp").write_bytes(b"photo-data")
        response = self.client.get("/admin/backup")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/zip")
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertIn("james_business.db", archive.namelist())
            self.assertIn("uploads/nested/photo.webp", archive.namelist())
            self.assertEqual(archive.read("uploads/nested/photo.webp"), b"photo-data")



    def test_request_limit_covers_maximum_advertised_product_media_batch(self):
        advertised_maximum = (5 + 10 * 5 + 3 * 45) * 1024 * 1024
        self.assertGreaterEqual(
            application.app.config["MAX_CONTENT_LENGTH"],
            advertised_maximum,
        )

    def test_image_upload_size_limit_reads_only_limit_plus_one(self):
        upload = type("Upload", (), {})()
        upload.filename = "large.jpg"
        upload.mimetype = "image/jpeg"
        upload.stream = io.BytesIO(b"x" * 100)
        with patch.object(application, "MAX_IMAGE_UPLOAD_BYTES", 8):
            with self.assertRaisesRegex(ValueError, "5 MB"):
                application.save_image(upload)
        self.assertEqual(upload.stream.tell(), 9)

    def test_video_upload_size_limit_reads_only_limit_plus_one(self):
        upload = type("Upload", (), {})()
        upload.filename = "large.mp4"
        upload.mimetype = "video/mp4"
        upload.stream = io.BytesIO(b"x" * 100)
        with patch.object(application, "MAX_VIDEO_UPLOAD_BYTES", 8):
            with self.assertRaisesRegex(ValueError, "45 MB"):
                application.save_video(upload)
        self.assertEqual(upload.stream.tell(), 9)


    def test_backup_fails_closed_when_local_upload_cannot_be_read(self):
        photo = self.upload_dir / "unreadable.webp"
        photo.write_bytes(b"photo-data")
        real_open = Path.open

        def fail_selected_upload(path, *args, **kwargs):
            if path == photo:
                raise OSError("simulated upload read failure")
            return real_open(path, *args, **kwargs)

        with patch.object(Path, "open", fail_selected_upload):
            with self.assertRaisesRegex(OSError, "simulated upload read failure"):
                self.client.get("/admin/backup")


    def test_backup_rejects_local_symbolic_link(self):
        outside = self.root / "outside-secret.txt"
        outside.write_bytes(b"private")
        link = self.upload_dir / "linked.txt"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links are unavailable on this platform")
        with self.assertRaises(ValueError):
            self.client.get("/admin/backup")

    def test_backup_enforces_combined_uncompressed_size_limit(self):
        (self.upload_dir / "large.bin").write_bytes(b"x" * 32)
        with patch.object(application, "BACKUP_MAX_UNCOMPRESSED_BYTES", 16):
            with self.assertRaises(ValueError):
                self.client.get("/admin/backup")

    def test_supabase_backup_rejects_unsafe_object_names(self):
        response = io.BytesIO(b'[{"name":"../escape","id":"file-id","metadata":{}}]')
        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://storage.example.test",
            "SUPABASE_SERVICE_ROLE_KEY": "test-key",
            "SUPABASE_BUCKET": "products",
        }), patch.object(application, "urlopen", return_value=response):
            with zipfile.ZipFile(io.BytesIO(), "w") as archive:
                with self.assertRaises(ValueError):
                    REAL_ADD_SUPABASE_STORAGE_TO_ZIP(archive)

    def test_supabase_backup_bounds_listing_response(self):
        response = io.BytesIO(b" " * (application.BACKUP_SUPABASE_LIST_RESPONSE_BYTES + 1))
        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://storage.example.test",
            "SUPABASE_SERVICE_ROLE_KEY": "test-key",
            "SUPABASE_BUCKET": "products",
        }), patch.object(application, "urlopen", return_value=response):
            with zipfile.ZipFile(io.BytesIO(), "w") as archive:
                with self.assertRaises(ValueError):
                    REAL_ADD_SUPABASE_STORAGE_TO_ZIP(archive)

    def test_automatic_backup_rejects_missing_or_wrong_token(self):
        with patch.dict(os.environ, {"BACKUP_API_TOKEN": "isolated-test-token-" + ("x" * 40)}):
            self.assertEqual(self.client.get("/api/automatic-backup").status_code, 401)
            self.assertEqual(
                self.client.get(
                    "/api/automatic-backup",
                    headers={"Authorization": "Bearer wrong-token"},
                ).status_code,
                401,
            )

    def test_automatic_backup_accepts_valid_token(self):
        token = os.environ["BACKUP_API_TOKEN"]
        response = self.client.get(
            "/api/automatic-backup",
            headers={"Authorization": "Bearer " + token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/zip")
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertIn("james_business.db", archive.namelist())
            self.assertIn("BACKUP_README.txt", archive.namelist())

    def test_backup_enforces_total_entry_limit(self):
        (self.upload_dir / "one.webp").write_bytes(b"one")
        with patch.object(application, "BACKUP_MAX_ENTRIES", 2):
            with self.assertRaises(ValueError):
                self.client.get("/admin/backup")

    def test_restore_accepts_valid_isolated_database_and_upload(self):
        replacement_db = self.root / "replacement.db"
        self._create_database(replacement_db)
        payload = self._backup_zip(
            database_bytes=replacement_db.read_bytes(),
            upload_name="restored/photo.webp",
            upload_bytes=b"restored-photo",
        )
        response = self.client.post(
            "/admin/restore",
            data={
                "confirm_restore": "yes",
                "backup_file": (payload, "backup.zip"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.db_path.exists())
        self.assertEqual(
            (self.upload_dir / "restored" / "photo.webp").read_bytes(),
            b"restored-photo",
        )
        self.assertEqual(list(self.root.glob("restore_*")), [])
        self.assertTrue((self.root / ".restore_safety").exists())

    def test_restore_rejects_archive_without_database(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("uploads/photo.webp", b"photo")
        payload.seek(0)
        response = self.client.post(
            "/admin/restore",
            data={
                "confirm_restore": "yes",
                "backup_file": (payload, "invalid.zip"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='products'"
                ).fetchone()
            )



    def test_restore_rolls_back_database_and_uploads_when_new_upload_move_fails(self):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO products (id, name) VALUES (1, 'original-product')"
            )
        (self.upload_dir / "original.webp").write_bytes(b"original-photo")

        replacement_db = self.root / "replacement.db"
        self._create_database(replacement_db)
        with sqlite3.connect(replacement_db) as connection:
            connection.execute(
                "INSERT INTO products (id, name) VALUES (1, 'replacement-product')"
            )
        payload = self._backup_zip(
            database_bytes=replacement_db.read_bytes(),
            upload_name="replacement.webp",
            upload_bytes=b"replacement-photo",
        )

        real_move = application.shutil.move

        def fail_only_staged_upload_move(source, destination, *args, **kwargs):
            if Path(source) != self.upload_dir and Path(source).name == "uploads":
                raise OSError("simulated staged uploads move failure")
            return real_move(source, destination, *args, **kwargs)

        with patch.object(
            application.shutil, "move",
            side_effect=fail_only_staged_upload_move,
        ):
            response = self._post_restore_payload(payload)

        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as connection:
            product_name = connection.execute(
                "SELECT name FROM products WHERE id = 1"
            ).fetchone()[0]
        self.assertEqual(product_name, "original-product")
        self.assertEqual(
            (self.upload_dir / "original.webp").read_bytes(),
            b"original-photo",
        )
        self.assertFalse((self.upload_dir / "replacement.webp").exists())


    def test_restore_preserves_original_uploads_when_database_replace_fails(self):
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "INSERT INTO products (id, name) VALUES (1, 'original-product')"
            )
        (self.upload_dir / "original.webp").write_bytes(b"original-photo")

        replacement_db = self.root / "replacement.db"
        self._create_database(replacement_db)
        with sqlite3.connect(replacement_db) as connection:
            connection.execute(
                "INSERT INTO products (id, name) VALUES (1, 'replacement-product')"
            )
        payload = self._backup_zip(
            database_bytes=replacement_db.read_bytes(),
            upload_name="replacement.webp",
            upload_bytes=b"replacement-photo",
        )

        real_replace = application.os.replace

        def fail_staged_database_replace(source, destination):
            if Path(source).name == "james_business.db" and Path(destination) == self.db_path:
                raise OSError("simulated staged database replace failure")
            return real_replace(source, destination)

        with patch.object(application.os, "replace", side_effect=fail_staged_database_replace):
            response = self._post_restore_payload(payload)

        self.assertEqual(response.status_code, 302)
        with sqlite3.connect(self.db_path) as connection:
            product_name = connection.execute(
                "SELECT name FROM products WHERE id = 1"
            ).fetchone()[0]
        self.assertEqual(product_name, "original-product")
        self.assertEqual(
            (self.upload_dir / "original.webp").read_bytes(),
            b"original-photo",
        )
        self.assertFalse((self.upload_dir / "replacement.webp").exists())


    def _post_restore_payload(self, payload):
        return self.client.post(
            "/admin/restore",
            data={"confirm_restore": "yes", "backup_file": (payload, "unsafe.zip")},
            content_type="multipart/form-data",
        )

    def test_restore_rejects_path_traversal_without_changing_database(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("james_business.db", self.db_path.read_bytes())
            archive.writestr("uploads/../../outside.txt", b"must-not-escape")
        payload.seek(0)
        response = self._post_restore_payload(payload)
        self.assertEqual(response.status_code, 302)
        self.assertFalse((self.root / "outside.txt").exists())
        with sqlite3.connect(self.db_path) as connection:
            self.assertIsNotNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='products'"
            ).fetchone())

    def test_restore_rejects_duplicate_normalized_names(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("james_business.db", self.db_path.read_bytes())
            archive.writestr("uploads/photo.webp", b"one")
            archive.writestr("uploads\\photo.webp", b"two")
        payload.seek(0)
        response = self._post_restore_payload(payload)
        self.assertEqual(response.status_code, 302)
        self.assertFalse((self.upload_dir / "photo.webp").exists())

    def test_restore_rejects_zip_symbolic_link(self):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("james_business.db", self.db_path.read_bytes())
            info = zipfile.ZipInfo("uploads/link.webp")
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            archive.writestr(info, b"../../outside.txt")
        payload.seek(0)
        response = self._post_restore_payload(payload)
        self.assertEqual(response.status_code, 302)
        self.assertFalse((self.upload_dir / "link.webp").exists())


if __name__ == "__main__":
    unittest.main()
