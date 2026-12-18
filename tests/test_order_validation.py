"""Checkout rejects incomplete customer details and unsupported payment methods."""
import unittest
from unittest.mock import patch

import app as application


class CheckoutValidationTests(unittest.TestCase):
    def setUp(self):
        self.previous_testing = application.app.config.get("TESTING", False)
        self.previous_csrf = application.app.config.get("WTF_CSRF_ENABLED", True)
        application.app.config["TESTING"] = True
        application.app.config["WTF_CSRF_ENABLED"] = False
        self.client = application.app.test_client()
        self.items = [{"product": {"id": 1, "name": "Moulin Modèl 180", "price": 65000}, "quantity": 1}]
        self.items_patch = patch.object(application, "get_cart_products", return_value=self.items)
        self.render_patch = patch.object(application, "render_template", return_value="checkout form")
        self.save_patch = patch.object(application, "save_image")
        self.items_patch.start()
        self.render_patch.start()
        self.save_patch.start()

    def tearDown(self):
        self.items_patch.stop()
        self.render_patch.stop()
        self.save_patch.stop()
        application.app.config["TESTING"] = self.previous_testing
        application.app.config["WTF_CSRF_ENABLED"] = self.previous_csrf

    def test_rejects_missing_customer_contact_and_address(self):
        response = self.client.post("/panye/kòmande", data={
            "customer": "", "phone": "", "address": "", "method": "Lajan kach (nan men)"
        })
        self.assertEqual(response.status_code, 200)
        application.save_image.assert_not_called()

    def test_rejects_unsupported_payment_method(self):
        response = self.client.post("/panye/kòmande", data={
            "customer": "Customer", "phone": "50900000000",
            "address": "Delmas", "method": "Bitcoin"
        })
        self.assertEqual(response.status_code, 200)
        application.save_image.assert_not_called()

    def test_requires_payment_reference_and_proof_for_mobile_wallets(self):
        for method in ("MonCash", "NatCash"):
            with self.subTest(method=method):
                response = self.client.post("/panye/kòmande", data={
                    "customer": "Customer", "phone": "50900000000",
                    "address": "Delmas", "method": method
                })
                self.assertEqual(response.status_code, 200)
                application.save_image.assert_not_called()


if __name__ == "__main__":
    unittest.main()
