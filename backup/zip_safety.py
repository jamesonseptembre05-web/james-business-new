"""Small, side-effect-free primitives for safe backup ZIP handling.

These helpers are intentionally not wired into Flask routes yet. Route integration
must follow isolated tests and a separate regression review.
"""
import os
import stat
from pathlib import Path, PurePosixPath


def safe_zip_parts(name):
    """Return normalized ZIP path parts, rejecting unsafe or ambiguous paths."""
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("Invalid empty or NUL-containing ZIP path")
    normalized = name.replace("\\", "/")
    raw_parts = normalized.split("/")
    parts = PurePosixPath(normalized).parts
    if (
        normalized.startswith("/")
        or not parts
        or any(part in ("", ".", "..") for part in raw_parts)
        or ":" in parts[0]
    ):
        raise ValueError("Unsafe ZIP path")
    return parts


def iter_regular_files(root):
    """Yield regular files below root; reject symlinks and special files."""
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Upload root must be a directory")

    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        kept_dirs = []
        for dirname in sorted(dirnames):
            candidate = current_path / dirname
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise ValueError("Symbolic links are not allowed in upload backups")
            if not stat.S_ISDIR(mode):
                raise ValueError("Non-directory entry found in upload directory")
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            candidate = current_path / filename
            mode = candidate.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise ValueError("Symbolic links are not allowed in upload backups")
            if not stat.S_ISREG(mode):
                raise ValueError("Only regular files may be backed up")
            resolved = candidate.resolve(strict=True)
            try:
                relative = resolved.relative_to(root)
            except ValueError as error:
                raise ValueError("Upload file resolves outside upload root") from error
            yield candidate, relative


def copy_stream_bounded(source, target, max_bytes, chunk_size=64 * 1024):
    """Copy no more than max_bytes, enforcing the limit on actual streamed bytes."""
    if not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("max_bytes must be a non-negative integer")
    if not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")

    copied = 0
    while True:
        chunk = source.read(min(chunk_size, max_bytes - copied + 1))
        if not chunk:
            return copied
        if copied + len(chunk) > max_bytes:
            raise ValueError("Stream exceeds configured byte limit")
        target.write(chunk)
        copied += len(chunk)
