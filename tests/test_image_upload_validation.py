"""Image upload validation rejects unsafe formats and oversized payloads."""
import io
import unittest
from unittest.mock import patch

from werkzeug.datastructures import FileStorage

import app as application


class ImageUploadValidationTests(unittest.TestCase):
    def test_accepts_only_supported_extensions(self):
        for filename in ("photo.jpg", "photo.JPEG", "photo.png", "photo.webp"):
            with self.subTest(filename=filename):
                self.assertTrue(application.allowed_file(filename))
        for filename in ("photo.gif", "photo.svg", "photo.php", "no-extension"):
            with self.subTest(filename=filename):
                self.assertFalse(application.allowed_file(filename))

    def test_checks_file_signature_against_declared_extension(self):
        samples = (
            ("photo.jpg", b"\xff\xd8\xffpayload", True),
            ("photo.jpeg", b"\xff\xd8\xffpayload", True),
            ("photo.png", b"\x89PNG\r\n\x1a\npayload", True),
            ("photo.webp", b"RIFFxxxxWEBPpayload", True),
            ("photo.png", b"\xff\xd8\xffpayload", False),
            ("photo.jpg", b"not-an-image", False),
            ("photo.webp", b"RIFFxxxxNOPEpayload", False),
        )
        for filename, data, expected in samples:
            with self.subTest(filename=filename, expected=expected):
                self.assertEqual(
                    application.valid_image_content(filename, data), expected
                )

    def test_rejects_invalid_image_before_any_storage_write(self):
        upload = FileStorage(
            stream=io.BytesIO(b"not-an-image"),
            filename="payload.png",
            content_type="image/png",
        )
        with patch.object(application, "urlopen") as storage_request:
            with self.assertRaisesRegex(ValueError, "Kontni fichye a"):
                application.save_image(upload, folder="products")
        storage_request.assert_not_called()

    def test_rejects_oversized_image_before_storage_write(self):
        upload = FileStorage(
            stream=io.BytesIO(b"x" * (5 * 1024 * 1024 + 1)),
            filename="large.jpg",
            content_type="image/jpeg",
        )
        with patch.object(application, "urlopen") as storage_request:
            with self.assertRaisesRegex(ValueError, "5 MB"):
                application.save_image(upload, folder="products")
        storage_request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
