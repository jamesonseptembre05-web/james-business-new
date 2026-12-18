"""Regression tests for customer-data privacy boundaries in the Flask app."""
import io
import unittest
from unittest.mock import patch, MagicMock
from werkzeug.datastructures import FileStorage

import app as application
from migrations.private_payment_storage import PRIVATE_MARKER


class CustomerDataPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.original_csrf = application.app.config.get("WTF_CSRF_ENABLED")
        application.app.config["WTF_CSRF_ENABLED"] = False

    def tearDown(self):
        application.app.config["WTF_CSRF_ENABLED"] = self.original_csrf

    def test_payment_paths_are_never_converted_to_public_urls(self):
        with application.app.app_context():
            self.assertEqual(application.image_url("payments/proof.jpg"), "")
            self.assertEqual(
                application.image_url(PRIVATE_MARKER + "payments/proof.jpg"), ""
            )

    def test_payment_upload_uses_private_helper_not_public_bucket(self):
        file = FileStorage(
            stream=io.BytesIO(b"\xff\xd8\xff" + b"0" * 16),
            filename="proof.jpg",
            content_type="image/jpeg",
        )
        with patch.object(
            application, "upload_private_payment_proof",
            return_value=PRIVATE_MARKER + "payments/random_proof.jpg",
        ) as private_upload, patch("app.urlopen") as public_upload:
            result = application.save_image(file, "payments")
        self.assertEqual(result, PRIVATE_MARKER + "payments/random_proof.jpg")
        private_upload.assert_called_once()
        public_upload.assert_not_called()

    def test_payment_proof_endpoint_is_owner_only_and_not_cacheable(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.execute.return_value.fetchone.return_value = {
            "proof_image": PRIVATE_MARKER + "payments/proof.jpg"
        }
        client = application.app.test_client()
        with patch.object(application, "connect", return_value=connection), \
             patch.object(application, "account_is_active", return_value=True), \
             patch.object(
                 application, "download_private_payment_proof",
                 return_value=(b"image-data", "image/jpeg"),
             ):
            with client.session_transaction(base_url="https://localhost") as session:
                session["admin"] = True
                session["role"] = "owner"
            response = client.get("/admin/order/7/payment-proof", base_url="https://localhost")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "private, no-store, max-age=0")
            self.assertEqual(response.headers["X-Robots-Tag"], "noindex, nofollow")

    def test_non_owner_cannot_open_payment_proof_endpoint(self):
        client = application.app.test_client()
        with client.session_transaction(base_url="https://localhost") as session:
            session["admin"] = True
            session["role"] = "codirector"
        with patch.object(application, "account_is_active", return_value=True):
            response = client.get("/admin/order/7/payment-proof", base_url="https://localhost")
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
