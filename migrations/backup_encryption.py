"""Authenticated encryption for JAMES BUSINESS backup archives.

The key must be generated once and stored separately from the backup files in
BACKUP_ENCRYPTION_KEY (a Fernet URL-safe base64 key). Never derive it from the
Flask secret, database password, or backup API token.
"""
from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken

MAGIC = b"JAMES-BUSINESS-ENCRYPTED-BACKUP-V1\\n"


class BackupEncryptionError(ValueError):
    """Raised when backup encryption cannot be performed safely."""


def _fernet(key: str | bytes | None = None) -> Fernet:
    raw = key if key is not None else os.environ.get("BACKUP_ENCRYPTION_KEY", "")
    if isinstance(raw, str):
        raw = raw.encode("ascii", errors="strict")
    if not raw:
        raise BackupEncryptionError(
            "BACKUP_ENCRYPTION_KEY pa konfigire; backup la pa ka rete san chifreman."
        )
    try:
        return Fernet(raw)
    except (TypeError, ValueError) as error:
        raise BackupEncryptionError("BACKUP_ENCRYPTION_KEY pa gen yon fòma Fernet valab.") from error


def encrypt_backup_payload(archive_bytes: bytes, *, key: str | bytes | None = None) -> bytes:
    """Return a versioned, authenticated encrypted backup container."""
    if not isinstance(archive_bytes, bytes) or not archive_bytes.startswith(b"PK\\x03\\x04"):
        raise BackupEncryptionError("Done backup la pa yon achiv ZIP ki valab.")
    return MAGIC + _fernet(key).encrypt(archive_bytes)


def decrypt_backup_payload(payload: bytes, *, key: str | bytes | None = None) -> bytes:
    """Authenticate and decrypt a versioned backup; never return partial plaintext."""
    if not isinstance(payload, bytes) or not payload.startswith(MAGIC):
        raise BackupEncryptionError("Fòma backup chifre a pa rekonèt.")
    token = payload[len(MAGIC):]
    try:
        archive_bytes = _fernet(key).decrypt(token)
    except InvalidToken as error:
        raise BackupEncryptionError(
            "Kle a pa koresponn oswa backup la modifye/domaje."
        ) from error
    if not archive_bytes.startswith(b"PK\\x03\\x04"):
        raise BackupEncryptionError("Kontni backup dechifre a pa yon ZIP valab.")
    return archive_bytes
