"""
Tests for the Razorpay adapter.

The cases that matter most here are the ones that distinguish Razorpay's scheme
from the generic one. Razorpay signs the raw body ALONE with the webhook secret,
while the client-side handler signature is over `{order_id}|{payment_id}` with
the API key secret. Using the wrong secret or the wrong payload for either is a
silent misconfiguration: signatures simply never match, and the failure looks
like a network problem rather than a config error.
"""

import hashlib
import hmac

import pytest

from src.services.commerce import razorpay_provider as rp

WEBHOOK_SECRET = "w" * 40
KEY_SECRET = "k" * 40
BODY = b'{"event":"order.paid","payload":{"order":{"entity":{"id":"order_x","receipt":"order_local_1"}}}}'


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("LEARNHOUSE_RAZORPAY_KEY_ID", "rzp_test_abc123")
    monkeypatch.setenv("LEARNHOUSE_RAZORPAY_KEY_SECRET", KEY_SECRET)
    monkeypatch.setenv("LEARNHOUSE_RAZORPAY_WEBHOOK_SECRET", WEBHOOK_SECRET)


def _webhook_sig(body: bytes = BODY, secret: str = WEBHOOK_SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class TestWebhookSignature:
    def test_accepts_a_body_only_signature(self, configured):
        """
        Razorpay signs the raw body with NO timestamp. Returns None on success so
        a falsy return cannot be mistaken for verification.
        """
        assert (
            rp.verify_webhook_signature(body=BODY, signature=_webhook_sig())
            is None
        )

    def test_rejects_a_timestamp_prefixed_signature(self, configured):
        """
        Guards against reusing the generic `{timestamp}.{body}` verifier here.
        If that scheme were applied, real Razorpay webhooks would all fail.
        """
        wrong = hmac.new(
            WEBHOOK_SECRET.encode(), b"1700000000." + BODY, hashlib.sha256
        ).hexdigest()
        with pytest.raises(rp.RazorpaySignatureError):
            rp.verify_webhook_signature(body=BODY, signature=wrong)

    def test_rejects_signature_made_with_key_secret(self, configured):
        """
        The most likely real misconfiguration: signing with the API key secret
        instead of the webhook secret.
        """
        wrong = _webhook_sig(secret=KEY_SECRET)
        with pytest.raises(rp.RazorpaySignatureError):
            rp.verify_webhook_signature(body=BODY, signature=wrong)

    def test_rejects_tampered_body(self, configured):
        with pytest.raises(rp.RazorpaySignatureError):
            rp.verify_webhook_signature(
                body=BODY.replace(b"order_x", b"order_y"),
                signature=_webhook_sig(),
            )

    def test_rejects_missing_signature(self, configured):
        with pytest.raises(rp.RazorpaySignatureError):
            rp.verify_webhook_signature(body=BODY, signature=None)

    def test_accepts_uppercase_hex(self, configured):
        rp.verify_webhook_signature(body=BODY, signature=_webhook_sig().upper())

    def test_fails_closed_when_unconfigured(self, monkeypatch):
        """
        No secret must reject everything. Treating unconfigured as "skip the
        check" would let anyone POST a fabricated capture and get free access.
        """
        monkeypatch.delenv("LEARNHOUSE_RAZORPAY_WEBHOOK_SECRET", raising=False)
        with pytest.raises(rp.RazorpayNotConfigured):
            rp.verify_webhook_signature(body=BODY, signature=_webhook_sig())


class TestPaymentSignature:
    def test_accepts_a_valid_handler_signature(self, configured):
        payload = b"order_x|pay_y"
        sig = hmac.new(KEY_SECRET.encode(), payload, hashlib.sha256).hexdigest()
        assert (
            rp.verify_payment_signature(
                order_id="order_x", payment_id="pay_y", signature=sig
            )
            is None
        )

    def test_rejects_signature_made_with_webhook_secret(self, configured):
        """The handler signature uses key_secret, not the webhook secret."""
        payload = b"order_x|pay_y"
        wrong = hmac.new(
            WEBHOOK_SECRET.encode(), payload, hashlib.sha256
        ).hexdigest()
        with pytest.raises(rp.RazorpaySignatureError):
            rp.verify_payment_signature(
                order_id="order_x", payment_id="pay_y", signature=wrong
            )

    def test_rejects_swapped_ids(self, configured):
        """Order matters in the concatenation; reversing it must not verify."""
        sig = hmac.new(
            KEY_SECRET.encode(), b"order_x|pay_y", hashlib.sha256
        ).hexdigest()
        with pytest.raises(rp.RazorpaySignatureError):
            rp.verify_payment_signature(
                order_id="pay_y", payment_id="order_x", signature=sig
            )


class TestEventExtraction:
    def test_extracts_from_an_order_paid_payload(self):
        payload = {
            "event": "order.paid",
            "payload": {
                "order": {
                    "entity": {"id": "order_rzp_1", "receipt": "order_local_1"}
                }
            },
        }
        result = rp.extract_event(payload)
        assert result["event"] == "order.paid"
        assert result["provider_order_id"] == "order_rzp_1"
        assert result["receipt"] == "order_local_1"

    def test_extracts_from_a_payment_captured_payload(self):
        payload = {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_1",
                        "order_id": "order_rzp_1",
                        "status": "captured",
                    }
                }
            },
        }
        result = rp.extract_event(payload)
        assert result["payment_id"] == "pay_1"
        assert result["provider_order_id"] == "order_rzp_1"
        assert result["status"] == "captured"

    def test_tolerates_an_empty_or_unknown_payload(self):
        """A malformed webhook must not raise a KeyError and become a 500."""
        assert rp.extract_event({})["event"] is None
        assert rp.extract_event({"event": "x", "payload": {}})["payment_id"] is None

    def test_classifies_capture_and_failure_events(self):
        assert rp.is_captured_event("order.paid")
        assert rp.is_captured_event("payment.captured")
        assert not rp.is_captured_event("payment.authorized")
        assert rp.is_failed_event("payment.failed")
        assert not rp.is_failed_event("order.paid")


class TestOrderCreationGuards:
    async def test_rejects_a_non_positive_amount(self, configured):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await rp.create_provider_order(
                amount_minor=0, currency="INR", receipt="order_local_1"
            )
        assert exc.value.status_code == 400

    async def test_refuses_when_unconfigured(self, monkeypatch):
        monkeypatch.delenv("LEARNHOUSE_RAZORPAY_KEY_ID", raising=False)
        monkeypatch.delenv("LEARNHOUSE_RAZORPAY_KEY_SECRET", raising=False)
        with pytest.raises(rp.RazorpayNotConfigured):
            await rp.create_provider_order(
                amount_minor=10_000, currency="INR", receipt="order_local_1"
            )
