"""Route-level regression tests for encrypted backup downloads and restores."""
import os
import sqlite3
import tempfile
import unittest
import zipfile
import io
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import app as application
from migrations.backup_encryption import MAGIC, decrypt_backup_payload


class BackupRouteEncryptionTests(unittest.TestCase):
    def _owner_session(self, client):
        with client.session_transaction(base_url="https://localhost") as session:
            session["admin"] = True
            session["role"] = "owner"
            session["authenticated_at"] = __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ).timestamp()

    def _run_backup(self, endpoint, *, token=None, encryption_key=True, expected_status=200):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "business.db"
            uploads = Path(directory) / "uploads"
            uploads.mkdir()
            connection = sqlite3.connect(db_path)
            connection.execute("CREATE TABLE backup_test (value TEXT)")
            connection.execute("INSERT INTO backup_test VALUES ('private customer record')")
            connection.commit()
            connection.close()

            key = Fernet.generate_key().decode("ascii")
            env = {"BACKUP_ENCRYPTION_KEY": key} if encryption_key else {}
            if token:
                env["BACKUP_API_TOKEN"] = token
            client = application.app.test_client()
            if endpoint == "/admin/backup":
                self._owner_session(client)
                request_headers = {}
            else:
                request_headers = {"Authorization": f"Bearer {token}"}

            with patch.object(application, "DB_PATH", str(db_path)), \
                 patch.object(application, "UPLOAD_DIR", uploads), \
                 patch.object(application, "account_is_active", return_value=True), \
                 patch.object(application, "add_supabase_storage_to_zip", return_value=0), \
                 patch.object(application, "add_supabase_private_storage_to_zip", return_value=0), \
                 patch.dict(os.environ, env, clear=False):
                response = client.get(endpoint, headers=request_headers, base_url="https://localhost")

            self.assertEqual(response.status_code, expected_status)
            if expected_status != 200:
                return
            self.assertTrue(response.data.startswith(MAGIC))
            plaintext = decrypt_backup_payload(response.data, key=key)
            self.assertTrue(plaintext.startswith(b"PK\x03\x04"))
            self.assertNotIn(b"private customer record", response.data)
            return plaintext

    def test_manual_backup_route_returns_encrypted_payload(self):
        self._run_backup("/admin/backup")

    def test_automatic_backup_route_returns_encrypted_payload(self):
        self._run_backup("/api/automatic-backup", token="test-backup-token-with-enough-length")

    def test_backup_route_fails_closed_when_encryption_key_is_missing(self):
        self._run_backup("/admin/backup", encryption_key=False, expected_status=503)

    def test_uploaded_encrypted_backup_is_decrypted_before_zip_restore(self):
        key = Fernet.generate_key()
        payload = application.encrypt_backup_payload(
            b"PK\x03\x04test-zip-payload", key=key
        )
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"BACKUP_ENCRYPTION_KEY": key.decode("ascii")}
        ):
            path = Path(directory) / "uploaded.zip"
            path.write_bytes(payload)
            self.assertTrue(application._prepare_uploaded_backup(path))
            self.assertEqual(path.read_bytes(), b"PK\x03\x04test-zip-payload")

    def test_legacy_zip_restore_remains_backward_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.zip"
            path.write_bytes(b"PK\x03\x04legacy-zip")
            self.assertFalse(application._prepare_uploaded_backup(path))
            self.assertEqual(path.read_bytes(), b"PK\x03\x04legacy-zip")


    def test_supabase_storage_restore_route_restores_only_selected_bucket(self):
        key = Fernet.generate_key()
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("supabase/products/photo.jpg", b"photo")
            archive.writestr("supabase-private/orders/proof.jpg", b"proof")
        encrypted = application.encrypt_backup_payload(payload.getvalue(), key=key)
        client = application.app.test_client()
        self._owner_session(client)
        with patch.object(application, "restore_supabase_storage_from_zip", return_value=1) as restore_mock, \
             patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": key.decode("ascii")}), \
             patch.dict(application.app.config, {"WTF_CSRF_ENABLED": False}):
            response = client.post(
                "/admin/restore-storage",
                data={
                    "storage_kind": "photos",
                    "confirm_storage_restore": "yes",
                    "storage_backup_file": (io.BytesIO(encrypted), "james_business_backup.zip"),
                },
                content_type="multipart/form-data",
                base_url="https://localhost",
            )
        self.assertEqual(response.status_code, 302)
        restore_mock.assert_called_once()
        self.assertEqual(restore_mock.call_args.kwargs["archive_prefix"], "supabase")
        self.assertEqual(restore_mock.call_args.kwargs["bucket_env"], "SUPABASE_BUCKET")

    def test_supabase_storage_restore_route_rejects_unknown_bucket(self):
        client = application.app.test_client()
        self._owner_session(client)
        with patch.dict(application.app.config, {"WTF_CSRF_ENABLED": False}):
            response = client.post(
                "/admin/restore-storage",
                data={"storage_kind": "unknown", "confirm_storage_restore": "yes"},
                base_url="https://localhost",
            )
        self.assertEqual(response.status_code, 400)

    def test_postgres_backup_archive_uses_portable_database_document(self):
        from unittest.mock import MagicMock
        fake_connection = MagicMock()
        fake_connection.__enter__.return_value = fake_connection
        with patch.object(application, "DB_BACKEND", "postgres"), \
             patch.object(application, "connect", return_value=fake_connection), \
             patch.object(application, "export_postgres_backup", return_value=b'{"format":"test"}'), \
             patch.object(application, "add_supabase_storage_to_zip", return_value=0), \
             patch.object(application, "add_supabase_private_storage_to_zip", return_value=0):
            archive_buffer = application._build_backup_archive("20261218_000000_UTC")
        with zipfile.ZipFile(io.BytesIO(archive_buffer.getvalue())) as archive:
            self.assertIn("james_business_postgres.json", archive.namelist())
            self.assertNotIn("james_business.db", archive.namelist())
            self.assertEqual(archive.read("james_business_postgres.json"), b'{"format":"test"}')

    def test_postgres_restore_route_uses_empty_schema_restore_guard(self):
        from unittest.mock import MagicMock
        key = Fernet.generate_key()
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("james_business_postgres.json", b"valid-postgres-backup")
        encrypted = application.encrypt_backup_payload(payload.getvalue(), key=key)
        fake_connection = MagicMock()
        fake_connection.__enter__.return_value = fake_connection
        client = application.app.test_client()
        self._owner_session(client)
        expected_tables = (
            "products", "special_gallery", "product_media", "orders", "settings",
            "team_members", "staff_accounts", "staff_tasks", "staff_notifications",
            "staff_task_reports",
        )
        with patch.object(application, "DB_BACKEND", "postgres"), \
             patch.object(application, "connect", return_value=fake_connection), \
             patch.object(application, "restore_postgres_backup", return_value={name: 1 for name in expected_tables}) as restore_mock, \
             patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": key.decode("ascii")}), \
             patch.dict(application.app.config, {"WTF_CSRF_ENABLED": False}):
            response = client.post(
                "/admin/restore",
                data={
                    "confirm_restore": "yes",
                    "backup_file": (io.BytesIO(encrypted), "james_business_backup.zip"),
                },
                content_type="multipart/form-data",
                base_url="https://localhost",
            )
        self.assertEqual(response.status_code, 302)
        restore_mock.assert_called_once_with(fake_connection, b"valid-postgres-backup")


if __name__ == "__main__":
    unittest.main()
