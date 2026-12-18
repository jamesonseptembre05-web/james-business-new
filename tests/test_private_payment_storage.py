"""Unit tests for private customer payment-proof storage; no real HTTP requests."""
import io
import unittest
from unittest.mock import patch

from migrations.private_payment_storage import (
    PRIVATE_MARKER,
    download_private_payment_proof,
    upload_private_payment_proof,
)


class FakeResponse(io.BytesIO):
    def __init__(self, data=b"ok", status=200, content_type="image/jpeg"):
        super().__init__(data)
        self.status = status
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class PrivatePaymentStorageTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "test-only-secret",
            "SUPABASE_PRIVATE_BUCKET": "james-business-private",
            "SUPABASE_BUCKET": "james-business-photos",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_upload_uses_private_bucket_and_never_returns_public_url(self):
        requests = []

        def fake(request, timeout=30):
            requests.append(request)
            return FakeResponse()

        reference = upload_private_payment_proof(
            b"image-bytes", "random_proof.jpg", "image/jpeg", urlopen_fn=fake
        )
        self.assertEqual(reference, PRIVATE_MARKER + "payments/random_proof.jpg")
        self.assertIn("/james-business-private/payments/random_proof.jpg", requests[0].full_url)
        self.assertNotIn("james-business-photos", requests[0].full_url)
        self.assertEqual(requests[0].method, "POST")
        self.assertEqual(requests[0].get_header("X-upsert"), "false")

    def test_download_requires_private_reference_and_returns_private_object(self):
        requests = []

        def fake(request, timeout=30):
            requests.append(request)
            return FakeResponse(b"jpeg-data", content_type="image/jpeg")

        data, content_type = download_private_payment_proof(
            PRIVATE_MARKER + "payments/random_proof.jpg", urlopen_fn=fake
        )
        self.assertEqual(data, b"jpeg-data")
        self.assertEqual(content_type, "image/jpeg")
        self.assertEqual(requests[0].method, "GET")
        self.assertIn("/object/authenticated/james-business-private/payments/", requests[0].full_url)

    def test_rejects_public_or_traversal_references_before_network(self):
        for reference in (
            "https://example.supabase.co/storage/v1/object/public/james-business-photos/payments/a.jpg",
            PRIVATE_MARKER + "payments/../secret.jpg",
            PRIVATE_MARKER + "products/a.jpg",
        ):
            with self.subTest(reference=reference):
                with self.assertRaises(ValueError):
                    download_private_payment_proof(
                        reference, urlopen_fn=lambda *a, **k: self.fail("network must not run")
                    )

    def test_upload_fails_closed_without_private_bucket(self):
        with patch.dict("os.environ", {"SUPABASE_PRIVATE_BUCKET": ""}):
            with self.assertRaisesRegex(ValueError, "Depo prive"):
                upload_private_payment_proof(
                    b"image", "proof.jpg", "image/jpeg",
                    urlopen_fn=lambda *a, **k: self.fail("network must not run"),
                )

    def test_rejects_non_image_download(self):
        with self.assertRaisesRegex(ValueError, "pa yon imaj"):
            download_private_payment_proof(
                PRIVATE_MARKER + "payments/proof.jpg",
                urlopen_fn=lambda *a, **k: FakeResponse(b"not-image", content_type="text/html"),
            )


if __name__ == "__main__":
    unittest.main()
