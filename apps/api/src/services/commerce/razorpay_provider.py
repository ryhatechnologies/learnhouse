"""
Razorpay payment provider adapter.

Talks to Razorpay's REST API over httpx rather than pulling in the `razorpay`
SDK: the two calls we need are trivial, and avoiding a dependency keeps the
supply chain smaller for code that handles money.

Two provider-specific facts drive this module, and getting either wrong breaks
payments in a way that is hard to debug:

1. **Razorpay signs the raw body ALONE.** `X-Razorpay-Signature` is
   `HMAC_SHA256(raw_body, webhook_secret)` — no timestamp, no prefix, no
   concatenation. The generic verifier in `webhook_security.py` signs
   `{timestamp}.{body}`, so reusing it here would reject every genuine Razorpay
   webhook. That also means Razorpay webhooks have no built-in replay window;
   replay protection comes from event-id idempotency in `record_payment_event`
   instead.

2. **The webhook secret is NOT the API key secret.** Razorpay signs with the
   secret configured on the webhook itself in the dashboard. Signing with
   `key_secret` is a common and silent misconfiguration.

Amounts are integer paise throughout, which is also Razorpay's native unit, so
no conversion happens anywhere in this file.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any, Optional

import httpx
from fastapi import HTTPException

from config.config import get_learnhouse_config

RAZORPAY_API_BASE = "https://api.razorpay.com/v1"
SIGNATURE_HEADER = "x-razorpay-signature"

# Razorpay event names that mean money was actually captured. `order.paid` and
# `payment.captured` both fire for the same capture, which is precisely why
# event-level idempotency matters — both will arrive.
CAPTURED_EVENTS = frozenset({"order.paid", "payment.captured"})
FAILED_EVENTS = frozenset({"payment.failed"})


class RazorpayNotConfigured(Exception):
    """
    Raised when Razorpay is used without credentials.

    Deliberately distinct from a signature failure so a misconfiguration is not
    reported to a caller as "invalid signature", which would send whoever is
    debugging it down the wrong path entirely.
    """


class RazorpaySignatureError(Exception):
    """Raised when a webhook signature cannot be verified."""


def _config():
    return get_learnhouse_config().payments_config.razorpay


def is_configured() -> bool:
    return _config().is_configured


def publishable_key_id() -> str:
    """
    The `key_id`, which is safe to hand to a browser.

    Exposed as a function so callers never reach into the private config accessor,
    and so there is exactly one place that decides what is publishable. `key_secret`
    has no equivalent and must never leave the server.
    """
    config = _config()
    if not config.key_id:
        raise RazorpayNotConfigured("Razorpay key_id is not configured")
    return config.key_id


def verify_webhook_signature(*, body: bytes, signature: Optional[str]) -> None:
    """
    Verify an inbound Razorpay webhook.

    Raises on failure and returns None on success, so a caller cannot mistake a
    falsy return value for a verified request.

    Fails closed: with no webhook secret configured, every request is rejected.
    Treating "unconfigured" as "skip verification" would let anyone mint free
    entitlements by POSTing a fabricated capture event.
    """
    secret = _config().webhook_secret
    if not secret:
        raise RazorpayNotConfigured(
            "Razorpay webhook secret is not configured; refusing to accept webhooks"
        )
    if not signature:
        raise RazorpaySignatureError("Missing X-Razorpay-Signature header")

    expected = hmac.new(
        secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()

    # Constant-time. A short-circuiting `==` leaks how many leading bytes
    # matched, which is enough to forge a signature byte by byte.
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise RazorpaySignatureError("Razorpay signature mismatch")


def verify_payment_signature(
    *, order_id: str, payment_id: str, signature: Optional[str]
) -> None:
    """
    Verify the client-side handler signature returned by Razorpay Checkout.

    This is a DIFFERENT scheme from the webhook: it is
    `HMAC_SHA256("{order_id}|{payment_id}", key_secret)` and it uses the API key
    secret, not the webhook secret.

    Verifying this proves the browser's success callback is genuine, but it must
    NOT be the thing that grants access — a client can always be manipulated.
    Entitlement comes from the webhook only. This exists so the redirect page can
    show an honest "payment received" state without lying to the user.
    """
    config = _config()
    if not config.key_secret:
        raise RazorpayNotConfigured("Razorpay key_secret is not configured")
    if not signature:
        raise RazorpaySignatureError("Missing payment signature")

    payload = f"{order_id}|{payment_id}".encode("utf-8")
    expected = hmac.new(
        config.key_secret.encode("utf-8"), payload, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise RazorpaySignatureError("Razorpay payment signature mismatch")


def _auth_header() -> dict[str, str]:
    config = _config()
    if not config.is_configured:
        raise RazorpayNotConfigured("Razorpay key_id/key_secret are not configured")
    token = base64.b64encode(
        f"{config.key_id}:{config.key_secret}".encode("utf-8")
    ).decode("ascii")
    return {"Authorization": f"Basic {token}"}


async def create_provider_order(
    *,
    amount_minor: int,
    currency: str,
    receipt: str,
    notes: Optional[dict[str, Any]] = None,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """
    Create an order at Razorpay and return its response.

    `receipt` carries our own order uuid so a Razorpay order can always be traced
    back to a local one during reconciliation, even if a webhook is lost.

    A provider error is surfaced as a 502 rather than a 500: the failure is
    upstream, and conflating the two makes real outages look like our own bugs.
    """
    if amount_minor <= 0:
        raise HTTPException(
            status_code=400, detail="Razorpay requires a positive amount"
        )

    payload = {
        "amount": amount_minor,  # paise; already our storage unit
        "currency": currency,
        "receipt": receipt,
        "notes": notes or {},
        # Capture automatically so an authorised payment cannot sit uncaptured
        # and silently expire.
        "payment_capture": 1,
    }

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(
                f"{RAZORPAY_API_BASE}/orders",
                json=payload,
                headers=_auth_header(),
            )
    except httpx.RequestError as error:
        raise HTTPException(
            status_code=502, detail=f"Could not reach Razorpay: {error.__class__.__name__}"
        ) from None

    if response.status_code >= 400:
        # Do not echo the provider body verbatim; it can contain key fragments
        # and internal detail that should not reach an end user.
        raise HTTPException(
            status_code=502,
            detail=f"Razorpay rejected the order request (HTTP {response.status_code})",
        )

    return response.json()


def extract_event(payload: dict[str, Any]) -> dict[str, Optional[str]]:
    """
    Pull the fields we act on out of a Razorpay webhook payload.

    Razorpay nests the entity under `payload.<entity>.entity`, and which entity is
    present depends on the event, so this normalises both shapes rather than
    forcing every caller to know the layout.

    Returns `receipt` where available: that is our own order uuid, and it is the
    reliable link back to a local order when a payment id is not enough.
    """
    event = payload.get("event")
    body = payload.get("payload") or {}

    payment_entity = (body.get("payment") or {}).get("entity") or {}
    order_entity = (body.get("order") or {}).get("entity") or {}

    return {
        "event": event,
        "payment_id": payment_entity.get("id"),
        "provider_order_id": payment_entity.get("order_id") or order_entity.get("id"),
        "receipt": order_entity.get("receipt") or payment_entity.get("receipt"),
        "status": payment_entity.get("status") or order_entity.get("status"),
    }


def is_captured_event(event_name: Optional[str]) -> bool:
    return event_name in CAPTURED_EVENTS


def is_failed_event(event_name: Optional[str]) -> bool:
    return event_name in FAILED_EVENTS
