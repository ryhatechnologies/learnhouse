"""
Tests for inbound payment-webhook signature verification.

This endpoint is the only thing that grants paid access and it is reachable by
anyone on the internet, so the tests below are adversarial by design. Each one
corresponds to a concrete way the naive implementation gets exploited: an
unconfigured secret treated as "skip the check", a captured request replayed
forever, a timestamp swapped to defeat the replay window, a digest compared with
`==`, or a body re-serialised before hashing.
"""

import hashlib
import hmac
import time

import pytest

from src.services.commerce.webhook_security import (
    DEFAULT_TOLERANCE_SECONDS,
    WebhookVerificationError,
    compute_signature,
    verify_webhook_signature,
)

SECRET = "a" * 40  # >= 32 chars, as the config validator requires.
BODY = b'{"provider_event_id":"evt_1","event_type":"payment_intent.succeeded"}'


def _signed(body: bytes = BODY, *, at: int | None = None, secret: str = SECRET):
    ts = str(int(time.time()) if at is None else at)
    return ts, compute_signature(secret=secret, timestamp=ts, body=body)


class TestHappyPath:
    def test_accepts_a_correctly_signed_request(self):
        ts, sig = _signed()
        # Returns None rather than True, so a caller cannot mistake a falsy
        # return for a verified request.
        assert (
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
            )
            is None
        )

    def test_accepts_a_sha256_prefixed_signature(self):
        """Several providers send `sha256=<hex>`."""
        ts, sig = _signed()
        verify_webhook_signature(
            secret=SECRET,
            signature_header=f"sha256={sig}",
            timestamp_header=ts,
            body=BODY,
        )

    def test_accepts_an_uppercase_hex_signature(self):
        ts, sig = _signed()
        verify_webhook_signature(
            secret=SECRET,
            signature_header=sig.upper(),
            timestamp_header=ts,
            body=BODY,
        )


class TestFailsClosed:
    def test_rejects_when_no_secret_is_configured(self):
        """
        The most important case. An unconfigured secret must reject everything;
        treating it as "verification disabled" turns a deployment oversight into
        an open door that mints free entitlements.
        """
        ts, sig = _signed()
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=None,
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_when_secret_is_empty_string(self):
        ts, sig = _signed()
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret="",
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_missing_signature_header(self):
        ts, _ = _signed()
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=None,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_missing_timestamp_header(self):
        _, sig = _signed()
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=None,
                body=BODY,
            )


class TestForgery:
    def test_rejects_a_wrong_signature(self):
        ts = str(int(time.time()))
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header="0" * 64,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_a_signature_made_with_a_different_secret(self):
        ts, sig = _signed(secret="b" * 40)
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_a_tampered_body(self):
        """
        The whole point: an attacker who edits the payload — say, pointing it at
        a different order — must invalidate the signature.
        """
        ts, sig = _signed()
        tampered = BODY.replace(b"evt_1", b"evt_2")
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=ts,
                body=tampered,
            )

    def test_rejects_a_body_signed_without_the_timestamp(self):
        """
        Signing the body alone (no timestamp binding) must not validate. If it
        did, one captured signature would be replayable with any timestamp.
        """
        ts = str(int(time.time()))
        body_only = hmac.new(
            SECRET.encode(), BODY, hashlib.sha256
        ).hexdigest()
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=body_only,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_a_garbage_signature_value(self):
        ts, _ = _signed()
        for bad in ("", "not-hex", "sha256=", "sha256=zz"):
            with pytest.raises(WebhookVerificationError):
                verify_webhook_signature(
                    secret=SECRET,
                    signature_header=bad,
                    timestamp_header=ts,
                    body=BODY,
                )


class TestReplayWindow:
    def test_rejects_an_expired_timestamp(self):
        """A captured request must stop working once the window passes."""
        old = int(time.time()) - (DEFAULT_TOLERANCE_SECONDS + 60)
        ts, sig = _signed(at=old)
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
            )

    def test_rejects_a_far_future_timestamp(self):
        """
        A one-sided (past-only) check would let an attacker send a far-future
        timestamp and replay that request indefinitely.
        """
        future = int(time.time()) + (DEFAULT_TOLERANCE_SECONDS + 60)
        ts, sig = _signed(at=future)
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
            )

    def test_accepts_within_the_window(self):
        recent = int(time.time()) - (DEFAULT_TOLERANCE_SECONDS - 30)
        ts, sig = _signed(at=recent)
        verify_webhook_signature(
            secret=SECRET,
            signature_header=sig,
            timestamp_header=ts,
            body=BODY,
        )

    def test_tolerance_is_evaluated_against_the_injected_clock(self):
        """`now` is injectable so this is deterministic rather than sleeping."""
        base = 1_700_000_000
        ts, sig = _signed(at=base)
        verify_webhook_signature(
            secret=SECRET,
            signature_header=sig,
            timestamp_header=ts,
            body=BODY,
            now=base + 10,
        )
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=sig,
                timestamp_header=ts,
                body=BODY,
                now=base + DEFAULT_TOLERANCE_SECONDS + 1,
            )

    def test_rejects_a_malformed_timestamp(self):
        _, sig = _signed()
        for bad in ("not-a-number", "", "12.5", "1e9"):
            with pytest.raises(WebhookVerificationError):
                verify_webhook_signature(
                    secret=SECRET,
                    signature_header=sig,
                    timestamp_header=bad,
                    body=BODY,
                )

    def test_timestamp_cannot_be_swapped_for_a_fresh_one(self):
        """
        Binding the timestamp into the signed payload is what makes the replay
        window meaningful: a captured signature paired with a current timestamp
        must fail.
        """
        old = int(time.time()) - 10_000
        _, old_sig = _signed(at=old)
        fresh_ts = str(int(time.time()))
        with pytest.raises(WebhookVerificationError):
            verify_webhook_signature(
                secret=SECRET,
                signature_header=old_sig,
                timestamp_header=fresh_ts,
                body=BODY,
            )


class TestSignatureStability:
    def test_signature_is_deterministic(self):
        assert compute_signature(
            secret=SECRET, timestamp="1700000000", body=BODY
        ) == compute_signature(secret=SECRET, timestamp="1700000000", body=BODY)

    def test_whitespace_differences_change_the_signature(self):
        """
        Why verification must run on raw bytes: a re-serialised body differs in
        whitespace and key order, so its digest would not match the sender's.
        """
        a = compute_signature(secret=SECRET, timestamp="1", body=b'{"a":1}')
        b = compute_signature(secret=SECRET, timestamp="1", body=b'{ "a": 1 }')
        assert a != b
