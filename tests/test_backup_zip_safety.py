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


if __name__ == "__main__":
    unittest.main()
