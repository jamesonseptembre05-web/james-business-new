"""Small, side-effect-free primitives for safe backup ZIP handling.

These helpers are used by the Flask backup and restore routes. Keep route
integration covered by isolated tests and a separate regression review.
"""
import os
import stat
import tempfile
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
    root = Path(root)
    if root.is_symlink():
        raise ValueError("Upload root must not be a symbolic link")
    root = root.resolve(strict=True)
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


def validate_zip_infos(infos, max_entries=3000, max_uncompressed_bytes=600 * 1024 * 1024):
    """Validate ZIP metadata before extraction; return normalized names.

    This is an early metadata gate. Callers must still enforce actual streamed
    bytes with copy_stream_bounded while extracting each member.
    """
    if len(infos) > max_entries:
        raise ValueError("ZIP contains too many entries")
    seen = set()
    total_size = 0
    normalized_names = []
    database_count = 0

    for info in infos:
        raw_name = info.filename
        is_directory = info.is_dir()
        name = raw_name[:-1] if is_directory and raw_name.endswith("/") else raw_name
        parts = safe_zip_parts(name)
        normalized = "/".join(parts)
        if normalized in seen:
            raise ValueError("ZIP contains duplicate entry names")
        seen.add(normalized)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            raise ValueError("ZIP symbolic links are not allowed")
        if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError("ZIP contains an unsupported filesystem entry")
        if is_directory and mode == stat.S_IFREG:
            raise ValueError("ZIP directory has inconsistent file metadata")
        if not is_directory and mode == stat.S_IFDIR:
            raise ValueError("ZIP file has inconsistent directory metadata")
        if not is_directory and normalized == "james_business.db":
            database_count += 1
        if info.file_size < 0:
            raise ValueError("ZIP entry has an invalid size")
        total_size += info.file_size
        if total_size > max_uncompressed_bytes:
            raise ValueError("ZIP exceeds the declared uncompressed size limit")
        normalized_names.append((info, parts, is_directory))

    if database_count != 1:
        raise ValueError("ZIP must contain exactly one james_business.db")
    return normalized_names


def extract_zip_member_bounded(archive, info, target, max_bytes):
    """Extract one ZIP member atomically, enforcing its actual streamed size.

    The caller must validate the ZIP member name and choose a trusted target path
    before calling this helper. The destination's parent directory must exist.
    A failed or oversized extraction leaves any existing destination untouched.
    """
    target = Path(target)
    if not target.parent.is_dir():
        raise ValueError("Extraction target directory must already exist")
    fd, temporary_name = tempfile.mkstemp(
        prefix=".zip-extract-", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "wb") as output:
            with archive.open(info, "r") as source:
                copied = copy_stream_bounded(source, output, max_bytes)
            output.flush()
            os.fsync(output.fileno())
        if copied != info.file_size:
            raise ValueError("Extracted size does not match ZIP metadata")
        os.replace(temporary_name, target)
        return copied
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def collect_regular_files_bounded(root, max_files=3000, max_bytes=600 * 1024 * 1024):
    """Collect safe upload files while enforcing count and aggregate-size limits."""
    if not isinstance(max_files, int) or max_files < 0:
        raise ValueError("max_files must be a non-negative integer")
    if not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("max_bytes must be a non-negative integer")

    collected = []
    total_size = 0
    for path, relative in iter_regular_files(root):
        size = path.stat().st_size
        if len(collected) + 1 > max_files:
            raise ValueError("Upload backup contains too many files")
        if size < 0 or total_size + size > max_bytes:
            raise ValueError("Upload backup exceeds configured byte limit")
        collected.append((path, relative, size))
        total_size += size
    return collected, total_size
