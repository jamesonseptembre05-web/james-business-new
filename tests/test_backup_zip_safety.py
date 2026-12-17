import io
import tempfile
import unittest
from pathlib import Path

from backup.zip_safety import copy_stream_bounded, iter_regular_files, safe_zip_parts


class SafeZipPathTests(unittest.TestCase):
    def test_accepts_normal_nested_paths(self):
        self.assertEqual(safe_zip_parts("uploads/products/photo.webp"),
                         ("uploads", "products", "photo.webp"))

    def test_rejects_traversal_absolute_drive_and_nul_paths(self):
        bad_paths = (
            "../outside.txt",
            "uploads/../../outside.txt",
            "uploads//photo.webp",
            "uploads/./photo.webp",
            "/etc/passwd",
            "C:/outside.txt",
            "folder\\..\\outside.txt",
            "bad\x00name.txt",
            "",
        )
        for name in bad_paths:
            with self.subTest(name=repr(name)):
                with self.assertRaises(ValueError):
                    safe_zip_parts(name)


class UploadWalkTests(unittest.TestCase):
    def test_yields_nested_regular_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            nested = root / "products"
            nested.mkdir()
            file_path = nested / "photo.webp"
            file_path.write_bytes(b"image")
            found = list(iter_regular_files(root))
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0][0], file_path)
            self.assertEqual(found[0][1], Path("products/photo.webp"))

    def test_rejects_upload_root_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            actual = base / "actual"
            actual.mkdir()
            link = base / "uploads-link"
            try:
                link.symlink_to(actual, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are unavailable on this platform")
            with self.assertRaises(ValueError):
                list(iter_regular_files(link))

    def test_rejects_file_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "uploads"
            root.mkdir()
            outside = Path(directory) / "outside.txt"
            outside.write_text("private", encoding="utf-8")
            link = root / "linked.txt"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are unavailable on this platform")
            with self.assertRaises(ValueError):
                list(iter_regular_files(root))

    def test_rejects_directory_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "uploads"
            root.mkdir()
            outside = Path(directory) / "outside"
            outside.mkdir()
            try:
                (root / "linked-dir").symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are unavailable on this platform")
            with self.assertRaises(ValueError):
                list(iter_regular_files(root))


class BoundedStreamTests(unittest.TestCase):
    def test_copies_stream_within_limit(self):
        target = io.BytesIO()
        copied = copy_stream_bounded(io.BytesIO(b"abcdef"), target, 6, chunk_size=2)
        self.assertEqual(copied, 6)
        self.assertEqual(target.getvalue(), b"abcdef")

    def test_rejects_actual_stream_over_limit_without_writing_overflow(self):
        target = io.BytesIO()
        with self.assertRaises(ValueError):
            copy_stream_bounded(io.BytesIO(b"abcdef"), target, 5, chunk_size=2)
        self.assertEqual(target.getvalue(), b"abcdef"[:4])

    def test_zero_limit_accepts_only_empty_stream(self):
        target = io.BytesIO()
        self.assertEqual(copy_stream_bounded(io.BytesIO(b""), target, 0), 0)
        with self.assertRaises(ValueError):
            copy_stream_bounded(io.BytesIO(b"x"), target, 0)



import stat
import zipfile

from backup.zip_safety import validate_zip_infos, extract_zip_member_bounded, collect_regular_files_bounded


class ZipMetadataTests(unittest.TestCase):
    @staticmethod
    def info(name, size=1, mode=stat.S_IFREG | 0o600):
        item = zipfile.ZipInfo(name)
        item.file_size = size
        item.external_attr = mode << 16
        return item

    def test_accepts_single_database_and_normal_upload(self):
        infos = [
            self.info("james_business.db", 20),
            self.info("uploads/photo.webp", 10),
        ]
        checked = validate_zip_infos(infos, max_entries=2, max_uncompressed_bytes=30)
        self.assertEqual([entry[1] for entry in checked],
                         [("james_business.db",), ("uploads", "photo.webp")])

    def test_rejects_missing_or_duplicate_database(self):
        with self.assertRaises(ValueError):
            validate_zip_infos([self.info("uploads/photo.webp")])
        with self.assertRaises(ValueError):
            validate_zip_infos([
                self.info("james_business.db"),
                self.info("james_business.db"),
            ])

    def test_rejects_duplicate_normalized_names(self):
        with self.assertRaises(ValueError):
            validate_zip_infos([
                self.info("james_business.db"),
                self.info("uploads\\photo.webp"),
                self.info("uploads/photo.webp"),
            ])

    def test_rejects_entry_count_and_declared_size_limits(self):
        with self.assertRaises(ValueError):
            validate_zip_infos([
                self.info("james_business.db"),
                self.info("uploads/a.bin"),
            ], max_entries=1)
        with self.assertRaises(ValueError):
            validate_zip_infos([
                self.info("james_business.db", 4),
            ], max_uncompressed_bytes=3)

    def test_rejects_symlink_and_special_file_metadata(self):
        symlink = self.info("uploads/link", mode=stat.S_IFLNK | 0o777)
        fifo = self.info("uploads/fifo", mode=stat.S_IFIFO | 0o600)
        with self.assertRaises(ValueError):
            validate_zip_infos([self.info("james_business.db"), symlink])
        with self.assertRaises(ValueError):
            validate_zip_infos([self.info("james_business.db"), fifo])


class BoundedZipExtractionTests(unittest.TestCase):
    def make_archive(self, payload):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("uploads/photo.bin", payload)
        buffer.seek(0)
        return zipfile.ZipFile(buffer, "r")

    def test_extracts_member_within_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "photo.bin"
            with self.make_archive(b"image-data") as archive:
                info = archive.getinfo("uploads/photo.bin")
                copied = extract_zip_member_bounded(archive, info, target, 20)
            self.assertEqual(copied, 10)
            self.assertEqual(target.read_bytes(), b"image-data")

    def test_oversized_member_preserves_existing_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "photo.bin"
            target.write_bytes(b"original")
            with self.make_archive(b"0123456789") as archive:
                info = archive.getinfo("uploads/photo.bin")
                with self.assertRaises(ValueError):
                    extract_zip_member_bounded(archive, info, target, 5)
            self.assertEqual(target.read_bytes(), b"original")
            self.assertEqual(list(Path(directory).glob(".zip-extract-*.tmp")), [])

    def test_requires_existing_trusted_parent_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "missing" / "photo.bin"
            with self.make_archive(b"x") as archive:
                info = archive.getinfo("uploads/photo.bin")
                with self.assertRaises(ValueError):
                    extract_zip_member_bounded(archive, info, target, 10)



class BoundedUploadInventoryTests(unittest.TestCase):
    def test_collects_files_and_aggregate_size(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.bin").write_bytes(b"123")
            (root / "b.bin").write_bytes(b"4567")
            files, total = collect_regular_files_bounded(root, max_files=2, max_bytes=7)
            self.assertEqual(len(files), 2)
            self.assertEqual(total, 7)
            self.assertEqual(sum(item[2] for item in files), 7)

    def test_rejects_file_count_over_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.bin").write_bytes(b"a")
            (root / "b.bin").write_bytes(b"b")
            with self.assertRaises(ValueError):
                collect_regular_files_bounded(root, max_files=1, max_bytes=10)

    def test_rejects_aggregate_size_over_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.bin").write_bytes(b"123")
            (root / "b.bin").write_bytes(b"456")
            with self.assertRaises(ValueError):
                collect_regular_files_bounded(root, max_files=5, max_bytes=5)


if __name__ == "__main__":
    unittest.main()
