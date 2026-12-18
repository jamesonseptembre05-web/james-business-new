"""Route-level regression tests for encrypted backup downloads and restores."""
import os
import sqlite3
import tempfile
import unittest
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

            with patch.object(application, "DB_PATH", str(db_path)), \\
                 patch.object(application, "UPLOAD_DIR", uploads), \\
                 patch.object(application, "account_is_active", return_value=True), \\
                 patch.object(application, "add_supabase_storage_to_zip", return_value=0), \\
                 patch.object(application, "add_supabase_private_storage_to_zip", return_value=0), \\
                 patch.dict(os.environ, env, clear=False):
                response = client.get(endpoint, headers=request_headers, base_url="https://localhost")

            self.assertEqual(response.status_code, expected_status)
            if expected_status != 200:
                return
            self.assertTrue(response.data.startswith(MAGIC))
            plaintext = decrypt_backup_payload(response.data, key=key)
            self.assertTrue(plaintext.startswith(b"PK\\x03\\x04"))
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
            b"PK\\x03\\x04test-zip-payload", key=key
        )
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"BACKUP_ENCRYPTION_KEY": key.decode("ascii")}
        ):
            path = Path(directory) / "uploaded.zip"
            path.write_bytes(payload)
            self.assertTrue(application._prepare_uploaded_backup(path))
            self.assertEqual(path.read_bytes(), b"PK\\x03\\x04test-zip-payload")

    def test_legacy_zip_restore_remains_backward_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.zip"
            path.write_bytes(b"PK\\x03\\x04legacy-zip")
            self.assertFalse(application._prepare_uploaded_backup(path))
            self.assertEqual(path.read_bytes(), b"PK\\x03\\x04legacy-zip")


if __name__ == "__main__":
    unittest.main()
