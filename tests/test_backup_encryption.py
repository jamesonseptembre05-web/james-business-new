import io
import unittest
import zipfile

from cryptography.fernet import Fernet

from migrations.backup_encryption import (
    MAGIC,
    BackupEncryptionError,
    decrypt_backup_payload,
    encrypt_backup_payload,
)


def zip_bytes():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("BACKUP_README.txt", "test backup")
    return stream.getvalue()


class BackupEncryptionTests(unittest.TestCase):
    def setUp(self):
        self.key = Fernet.generate_key()
        self.archive = zip_bytes()

    def test_round_trip_authenticated_backup(self):
        encrypted = encrypt_backup_payload(self.archive, key=self.key)
        self.assertTrue(encrypted.startswith(MAGIC))
        self.assertNotIn(b"test backup", encrypted)
        self.assertEqual(decrypt_backup_payload(encrypted, key=self.key), self.archive)

    def test_missing_key_fails_closed(self):
        with self.assertRaises(BackupEncryptionError):
            encrypt_backup_payload(self.archive, key=b"")

    def test_wrong_key_is_rejected(self):
        encrypted = encrypt_backup_payload(self.archive, key=self.key)
        with self.assertRaises(BackupEncryptionError):
            decrypt_backup_payload(encrypted, key=Fernet.generate_key())

    def test_tampering_is_rejected(self):
        encrypted = encrypt_backup_payload(self.archive, key=self.key)
        damaged = encrypted[:-1] + (b"A" if encrypted[-1:] != b"A" else b"B")
        with self.assertRaises(BackupEncryptionError):
            decrypt_backup_payload(damaged, key=self.key)

    def test_unencrypted_legacy_zip_is_not_mistaken_for_encrypted(self):
        with self.assertRaises(BackupEncryptionError):
            decrypt_backup_payload(self.archive, key=self.key)

    def test_non_zip_payload_cannot_be_encrypted(self):
        with self.assertRaises(BackupEncryptionError):
            encrypt_backup_payload(b"customer data", key=self.key)


if __name__ == "__main__":
    unittest.main()
