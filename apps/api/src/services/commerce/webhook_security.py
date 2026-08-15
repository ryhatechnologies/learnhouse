"""
Inbound payment-webhook signature verification.

A payment webhook is the single most security-sensitive endpoint in a commerce
system: it is the only thing that grants paid access, and it is reachable by
anyone on the internet. Without signature verification, a forged POST creates
free entitlements and fake ledger entries.

Design decisions, each because the naive version is exploitable:

- **Fails closed.** No configured secret means every request is rejected. The
  alternative — treating "unconfigured" as "skip verification" — turns a
  deployment oversight into an open door.
- **Constant-time comparison.** `hmac.compare_digest`, never `==`. A short-circuit
  string compare leaks how many leading bytes matched, which is enough to forge a
  signature byte by byte over many attempts.
- **Timestamped, with a replay window.** Signing the body alone lets an attacker
  capture one valid request and replay it forever. The timestamp is inside the
  signed payload so it cannot be edited without invalidating the signature.
- **Signed over raw bytes.** Verification runs on the exact body received, not on
  a re-serialised parse of it. `json.dumps` of a parsed body reorders keys and
  changes whitespace, so the recomputed digest would not match.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Optional

DEFAULT_TOLERANCE_SECONDS = 300
"""
How much clock skew to allow. Five minutes matches Stripe's default: long enough
for real network and clock drift, short enough that a captured request is not
replayable for long.
"""

SIGNATURE_HEADER = "x-payment-signature"
TIMESTAMP_HEADER = "x-payment-timestamp"


class WebhookVerificationError(Exception):
    """
    Raised when a webhook cannot be trusted.

    Callers must translate this to a 4xx and MUST NOT process the payload. The
    message is deliberately coarse — telling a caller whether the timestamp or
    the digest failed helps them iterate toward a forgery.
    """


def compute_signature(*, secret: str, timestamp: str, body: bytes) -> str:
    """
    Compute the expected hex signature for a request.

    The signed payload is `{timestamp}.{body}`, which binds the two together: a
    valid signature for one timestamp is not valid for another, so an attacker
    cannot take a captured signature and pair it with a fresh timestamp to defeat
    the replay window.
    """
    payload = timestamp.encode("utf-8") + b"." + body
    return hmac.new(
        secret.encode("utf-8"), payload, hashlib.sha256
    ).hexdigest()


def verify_webhook_signature(
    *,
    secret: Optional[str],
    signature_header: Optional[str],
    timestamp_header: Optional[str],
    body: bytes,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    now: Optional[float] = None,
) -> None:
    """
    Verify a webhook, raising `WebhookVerificationError` if it cannot be trusted.

    Returns None on success so a caller cannot accidentally treat a falsy return
    value as "verified".

    `now` is injectable purely so the replay-window behaviour is testable without
    sleeping or mocking the clock.
    """
    if not secret:
        # Fail closed. An unconfigured secret is a deployment error, not
        # permission to skip the check.
        raise WebhookVerificationError(
            "Payment webhook secret is not configured; refusing to accept webhooks"
        )
    if not signature_header or not timestamp_header:
        raise WebhookVerificationError("Missing webhook signature headers")

    try:
        sent_at = int(timestamp_header)
    except (TypeError, ValueError):
        raise WebhookVerificationError("Malformed webhook timestamp") from None

    current = time.time() if now is None else now
    # Absolute difference, so a timestamp far in the FUTURE is rejected too. A
    # one-sided check would let an attacker send a far-future timestamp and
    # replay that request indefinitely.
    if abs(current - sent_at) > tolerance_seconds:
        raise WebhookVerificationError("Webhook timestamp outside tolerance window")

    expected = compute_signature(
        secret=secret, timestamp=timestamp_header, body=body
    )

    # Strip an optional "sha256=" prefix, which several providers include.
    provided = signature_header.strip()
    if provided.lower().startswith("sha256="):
        provided = provided[len("sha256=") :]

    # Constant-time. Never `==`.
    if not hmac.compare_digest(expected, provided.lower()):
        raise WebhookVerificationError("Webhook signature mismatch")
