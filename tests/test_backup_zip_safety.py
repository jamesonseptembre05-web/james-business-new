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

from backup.zip_safety import validate_zip_infos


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


if __name__ == "__main__":
    unittest.main()
