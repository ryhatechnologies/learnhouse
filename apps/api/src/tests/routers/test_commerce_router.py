"""
Router tests for src/routers/commerce.py.

These exist mainly to pin one class of bug. `authorization_verify_based_on_org_admin_status`
RETURNS a bool and does not raise, and it expects an organisation *uuid* rather
than its integer id. The first version of this router awaited it and discarded
the result, which meant the refund and payout endpoints performed no
authorization at all — any authenticated user could refund any order or approve
their own payout.

That failure is invisible to a happy-path test, because a legitimate admin gets
a 200 either way. It only shows up if you assert that a NON-admin is refused. So
the tests below drive the endpoints as a regular non-admin user and require 403.
"""

import hashlib
import hmac
import json
import time
from datetime import datetime

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlmodel import select

from src.core.events.database import get_db_session
from src.db.commerce.ledger import (  # noqa: F401 — registers tables
    CreatorPayoutAccount,
    LedgerEntry,
    LedgerTransaction,
    Payout,
    PayoutStatus,
)
from src.db.commerce.orders import (  # noqa: F401 — registers tables
    Order,
    OrderStatus,
    PaymentEvent,
    PaymentProvider,
    Refund,
)
from src.db.commerce.tax import Coupon, CouponRedemption, TaxRule  # noqa: F401
from src.routers.commerce import router as commerce_router
from src.security.auth import get_current_user
from src.services.commerce.webhook_security import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    compute_signature,
)

WEBHOOK_SECRET = "t" * 40


@pytest.fixture(autouse=True)
def webhook_secret(monkeypatch):
    """
    Configure a signing secret for the whole module.

    get_learnhouse_config() re-reads the environment on every call and does not
    cache, so setting the variable here is enough for the endpoint to see it.
    """
    monkeypatch.setenv("LEARNHOUSE_PAYMENT_WEBHOOK_SECRET", WEBHOOK_SECRET)


async def _post_signed(client, org_id: int, payload: dict):
    """
    POST a correctly signed webhook.

    The signature is computed over the exact bytes sent, which is why the body is
    serialised once here and passed as `content` rather than via `json=` — the
    latter would re-serialise and could change the bytes the server hashes.
    """
    body = json.dumps(payload, separators=(",", ":")).encode()
    ts = str(int(time.time()))
    return await client.post(
        f"/api/v1/orgs/{org_id}/payments/webhook",
        content=body,
        headers={
            "content-type": "application/json",
            TIMESTAMP_HEADER: ts,
            SIGNATURE_HEADER: compute_signature(
                secret=WEBHOOK_SECRET, timestamp=ts, body=body
            ),
        },
    )


@pytest.fixture
async def app(db, regular_user):
    application = FastAPI()
    application.include_router(commerce_router, prefix="/api/v1")
    application.dependency_overrides[get_db_session] = lambda: db
    application.dependency_overrides[get_current_user] = lambda: regular_user
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
async def client(app):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def _paid_order(db, org, user_id: int, course_id: int) -> Order:
    order = Order(
        order_uuid="order_router_1",
        org_id=org.id,
        user_id=user_id,
        course_id=course_id,
        status=OrderStatus.PAID,
        currency="INR",
        subtotal_minor=118_000,
        discount_minor=0,
        tax_minor=18_000,
        total_minor=118_000,
        tax_rate_bps=1_800,
        tax_inclusive=True,
        provider=PaymentProvider.MANUAL,
        idempotency_key="router-key-1",
        paid_at=datetime.utcnow(),
        creation_date=datetime.utcnow(),
        update_date=datetime.utcnow(),
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return order


class TestRefundAuthorization:
    async def test_non_admin_cannot_refund(
        self, client, db, org, regular_user, course
    ):
        """
        The regression test for the discarded-boolean bug. A non-admin must be
        refused; if authorization is skipped this returns 200 and money moves.
        """
        order = await _paid_order(db, org, regular_user.id, course.id)
        response = await client.post(
            f"/api/v1/orgs/{org.id}/orders/{order.order_uuid}/refund",
            json={"amount_minor": 1_000},
        )
        assert response.status_code == 403

        # And the order must be untouched.
        await db.refresh(order)
        assert order.refunded_minor == 0
        assert order.status == OrderStatus.PAID

    async def test_refund_on_missing_order_is_404_not_500(
        self, client, org
    ):
        response = await client.post(
            f"/api/v1/orgs/{org.id}/orders/does-not-exist/refund",
            json={"amount_minor": 1_000},
        )
        # 403 (not admin) or 404 (no such order) are both acceptable; a 500 is not.
        assert response.status_code in (403, 404)


class TestPayoutAuthorization:
    async def test_non_admin_cannot_approve_payout(
        self, client, db, org, regular_user
    ):
        payout = Payout(
            payout_uuid="payout_router_1",
            org_id=org.id,
            creator_user_id=regular_user.id,
            amount_minor=10_000,
            currency="INR",
            status=PayoutStatus.REQUESTED,
            requested_by_user_id=regular_user.id,
            creation_date=datetime.utcnow(),
            update_date=datetime.utcnow(),
        )
        db.add(payout)
        await db.commit()

        response = await client.post(
            f"/api/v1/orgs/{org.id}/earnings/payouts/{payout.payout_uuid}/approve"
        )
        assert response.status_code == 403

        await db.refresh(payout)
        assert payout.status == PayoutStatus.REQUESTED
        assert payout.approved_by_user_id is None

    async def test_non_admin_cannot_settle_payout(
        self, client, db, org, regular_user
    ):
        payout = Payout(
            payout_uuid="payout_router_2",
            org_id=org.id,
            creator_user_id=regular_user.id,
            amount_minor=10_000,
            currency="INR",
            status=PayoutStatus.APPROVED,
            requested_by_user_id=regular_user.id,
            approved_by_user_id=999,
            creation_date=datetime.utcnow(),
            update_date=datetime.utcnow(),
        )
        db.add(payout)
        await db.commit()

        response = await client.post(
            f"/api/v1/orgs/{org.id}/earnings/payouts/{payout.payout_uuid}/settle"
        )
        assert response.status_code == 403

        await db.refresh(payout)
        assert payout.status == PayoutStatus.APPROVED


class TestOrderReads:
    async def test_user_sees_only_their_own_orders(
        self, client, db, org, regular_user, course
    ):
        await _paid_order(db, org, regular_user.id, course.id)
        # Someone else's order in the same org.
        other = Order(
            order_uuid="order_someone_else",
            org_id=org.id,
            user_id=regular_user.id + 500,
            course_id=course.id,
            status=OrderStatus.PAID,
            currency="INR",
            subtotal_minor=5_000,
            tax_minor=0,
            total_minor=5_000,
            provider=PaymentProvider.MANUAL,
            idempotency_key="router-key-other",
            creation_date=datetime.utcnow(),
            update_date=datetime.utcnow(),
        )
        db.add(other)
        await db.commit()

        response = await client.get(f"/api/v1/orgs/{org.id}/orders")
        assert response.status_code == 200
        uuids = {row["order_uuid"] for row in response.json()}
        assert "order_router_1" in uuids
        # Purchase history must not leak across users.
        assert "order_someone_else" not in uuids

    async def test_reading_another_users_order_requires_admin(
        self, client, db, org, regular_user, course
    ):
        other = Order(
            order_uuid="order_private",
            org_id=org.id,
            user_id=regular_user.id + 500,
            course_id=course.id,
            status=OrderStatus.PAID,
            currency="INR",
            subtotal_minor=5_000,
            tax_minor=0,
            total_minor=5_000,
            provider=PaymentProvider.MANUAL,
            idempotency_key="router-key-private",
            creation_date=datetime.utcnow(),
            update_date=datetime.utcnow(),
        )
        db.add(other)
        await db.commit()

        response = await client.get(
            f"/api/v1/orgs/{org.id}/orders/order_private"
        )
        assert response.status_code == 403

    async def test_order_response_hides_provider_identifiers(
        self, client, db, org, regular_user, course
    ):
        order = await _paid_order(db, org, regular_user.id, course.id)
        order.provider_payment_id = "pi_secret_123"
        db.add(order)
        await db.commit()

        response = await client.get(
            f"/api/v1/orgs/{org.id}/orders/{order.order_uuid}"
        )
        assert response.status_code == 200
        assert "pi_secret_123" not in response.text
        assert "provider_payment_id" not in response.json()


class TestWebhookSignature:
    """
    The webhook is the only endpoint that grants paid access and it is
    internet-reachable, so an unsigned or missigned request must be refused
    before anything is parsed or persisted.
    """

    async def test_unsigned_request_is_rejected(
        self, client, db, org, regular_user, course
    ):
        order = Order(
            order_uuid="order_unsigned",
            org_id=org.id,
            user_id=regular_user.id,
            course_id=course.id,
            status=OrderStatus.PENDING,
            currency="INR",
            subtotal_minor=118_000,
            tax_minor=18_000,
            total_minor=118_000,
            provider=PaymentProvider.MANUAL,
            idempotency_key="router-unsigned",
            creation_date=datetime.utcnow(),
            update_date=datetime.utcnow(),
        )
        db.add(order)
        await db.commit()

        response = await client.post(
            f"/api/v1/orgs/{org.id}/payments/webhook",
            json={
                "provider_event_id": "evt_forged",
                "event_type": "payment_intent.succeeded",
                "order_uuid": "order_unsigned",
            },
        )
        assert response.status_code == 401

        # And critically, the order must not have been settled.
        await db.refresh(order)
        assert order.status == OrderStatus.PENDING
        assert order.paid_at is None

    async def test_bad_signature_is_rejected(self, client, org):
        response = await client.post(
            f"/api/v1/orgs/{org.id}/payments/webhook",
            json={
                "provider_event_id": "evt_bad",
                "event_type": "payment_intent.succeeded",
                "order_uuid": "whatever",
            },
            headers={
                SIGNATURE_HEADER: "0" * 64,
                TIMESTAMP_HEADER: str(int(time.time())),
            },
        )
        assert response.status_code == 401


class TestWebhookIdempotency:
    async def test_replayed_event_is_reported_as_duplicate(
        self, client, db, org, regular_user, course
    ):
        """
        A provider that delivers the same event twice must not apply it twice.
        The second call reports 'duplicate' rather than re-running the effect.
        """
        order = Order(
            order_uuid="order_webhook_1",
            org_id=org.id,
            user_id=regular_user.id,
            course_id=course.id,
            status=OrderStatus.PENDING,
            currency="INR",
            subtotal_minor=118_000,
            tax_minor=18_000,
            total_minor=118_000,
            tax_rate_bps=1_800,
            tax_inclusive=True,
            provider=PaymentProvider.MANUAL,
            idempotency_key="router-webhook-1",
            creation_date=datetime.utcnow(),
            update_date=datetime.utcnow(),
        )
        db.add(order)
        await db.commit()

        first = await _post_signed(
            client,
            org.id,
            {
                "provider_event_id": "evt_1",
                "event_type": "payment_intent.succeeded",
                "order_uuid": "order_webhook_1",
            },
        )
        assert first.status_code == 200
        assert first.json()["status"] == "applied"

        second = await _post_signed(
            client,
            org.id,
            {
                "provider_event_id": "evt_1",
                "event_type": "payment_intent.succeeded",
                "order_uuid": "order_webhook_1",
            },
        )
        assert second.status_code == 200
        assert second.json()["status"] == "duplicate"

    async def test_webhook_for_unknown_order_is_404(self, client, org):
        response = await _post_signed(
            client,
            org.id,
            {
                "provider_event_id": "evt_missing",
                "event_type": "payment_intent.succeeded",
                "order_uuid": "no-such-order",
            },
        )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# Razorpay webhook
# ---------------------------------------------------------------------------

RAZORPAY_WEBHOOK_SECRET = "r" * 40


@pytest.fixture
def razorpay_configured(monkeypatch):
    monkeypatch.setenv("LEARNHOUSE_RAZORPAY_KEY_ID", "rzp_test_abc123")
    monkeypatch.setenv("LEARNHOUSE_RAZORPAY_KEY_SECRET", "k" * 40)
    monkeypatch.setenv("LEARNHOUSE_RAZORPAY_WEBHOOK_SECRET", RAZORPAY_WEBHOOK_SECRET)


async def _post_razorpay(client, org_id: int, payload: dict, *, secret=None):
    """
    POST a Razorpay webhook signed the way Razorpay signs: HMAC-SHA256 of the
    raw body alone, with no timestamp.
    """
    body = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(
        (secret or RAZORPAY_WEBHOOK_SECRET).encode(), body, hashlib.sha256
    ).hexdigest()
    return await client.post(
        f"/api/v1/orgs/{org_id}/payments/razorpay/webhook",
        content=body,
        headers={"content-type": "application/json", "x-razorpay-signature": sig},
    )


async def _pending_razorpay_order(db, org, user_id, course_id, uuid="order_rzp_local"):
    order = Order(
        order_uuid=uuid,
        org_id=org.id,
        user_id=user_id,
        course_id=course_id,
        status=OrderStatus.PENDING,
        currency="INR",
        subtotal_minor=118_000,
        tax_minor=18_000,
        total_minor=118_000,
        tax_rate_bps=1_800,
        tax_inclusive=True,
        provider=PaymentProvider.RAZORPAY,
        idempotency_key=f"idem-{uuid}",
        provider_metadata={"razorpay_order_id": "order_rzp_remote"},
        creation_date=datetime.utcnow(),
        update_date=datetime.utcnow(),
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return order


def _captured_payload(receipt="order_rzp_local", event_id="evt_rzp_1"):
    return {
        "id": event_id,
        "event": "order.paid",
        "payload": {
            "order": {"entity": {"id": "order_rzp_remote", "receipt": receipt}},
            "payment": {"entity": {"id": "pay_rzp_1", "order_id": "order_rzp_remote"}},
        },
    }


class TestRazorpayWebhook:
    async def test_unsigned_request_is_rejected(
        self, client, db, org, regular_user, course, razorpay_configured
    ):
        order = await _pending_razorpay_order(db, org, regular_user.id, course.id)
        response = await client.post(
            f"/api/v1/orgs/{org.id}/payments/razorpay/webhook",
            json=_captured_payload(),
        )
        assert response.status_code == 401
        await db.refresh(order)
        assert order.status == OrderStatus.PENDING

    async def test_wrong_secret_is_rejected(
        self, client, db, org, regular_user, course, razorpay_configured
    ):
        order = await _pending_razorpay_order(db, org, regular_user.id, course.id)
        response = await _post_razorpay(
            client, org.id, _captured_payload(), secret="x" * 40
        )
        assert response.status_code == 401
        await db.refresh(order)
        assert order.status == OrderStatus.PENDING

    async def test_capture_settles_the_order_and_grants_access(
        self, client, db, org, regular_user, course, razorpay_configured
    ):
        from src.db.trail_runs import TrailRun

        order = await _pending_razorpay_order(db, org, regular_user.id, course.id)
        response = await _post_razorpay(client, org.id, _captured_payload())
        assert response.status_code == 200
        assert response.json()["status"] == "applied"

        await db.refresh(order)
        assert order.status == OrderStatus.PAID
        assert order.provider_payment_id == "pay_rzp_1"

        runs = (
            await db.execute(
                select(TrailRun).where(
                    TrailRun.user_id == regular_user.id,
                    TrailRun.course_id == course.id,
                )
            )
        ).scalars().all()
        assert len(runs) == 1

    async def test_replayed_event_does_not_apply_twice(
        self, client, db, org, regular_user, course, razorpay_configured
    ):
        await _pending_razorpay_order(db, org, regular_user.id, course.id)
        first = await _post_razorpay(client, org.id, _captured_payload())
        assert first.json()["status"] == "applied"
        second = await _post_razorpay(client, org.id, _captured_payload())
        assert second.json()["status"] == "duplicate"

    async def test_unknown_receipt_is_404(
        self, client, org, razorpay_configured
    ):
        response = await _post_razorpay(
            client, org.id, _captured_payload(receipt="no-such-order")
        )
        assert response.status_code == 404

    async def test_non_actionable_event_is_ignored(
        self, client, db, org, regular_user, course, razorpay_configured
    ):
        """payment.authorized must be recorded but must not settle the order."""
        order = await _pending_razorpay_order(db, org, regular_user.id, course.id)
        payload = _captured_payload(event_id="evt_authorized")
        payload["event"] = "payment.authorized"
        response = await _post_razorpay(client, org.id, payload)
        assert response.status_code == 200
        assert response.json()["status"] == "ignored"
        await db.refresh(order)
        assert order.status == OrderStatus.PENDING

    async def test_failed_event_marks_order_failed(
        self, client, db, org, regular_user, course, razorpay_configured
    ):
        order = await _pending_razorpay_order(db, org, regular_user.id, course.id)
        payload = _captured_payload(event_id="evt_failed")
        payload["event"] = "payment.failed"
        response = await _post_razorpay(client, org.id, payload)
        assert response.status_code == 200
        await db.refresh(order)
        assert order.status == OrderStatus.FAILED

    async def test_fails_closed_when_secret_unset(
        self, client, db, org, regular_user, course, monkeypatch
    ):
        monkeypatch.delenv("LEARNHOUSE_RAZORPAY_WEBHOOK_SECRET", raising=False)
        await _pending_razorpay_order(db, org, regular_user.id, course.id)
        response = await _post_razorpay(client, org.id, _captured_payload())
        assert response.status_code == 503

    async def test_cross_tenant_webhook_cannot_settle_another_orgs_order(
        self, client, db, org, other_org, regular_user, course, razorpay_configured
    ):
        """An org-scoped lookup must refuse a receipt belonging to another tenant."""
        order = await _pending_razorpay_order(db, org, regular_user.id, course.id)
        response = await _post_razorpay(
            client, other_org.id, _captured_payload()
        )
        assert response.status_code == 404
        await db.refresh(order)
        assert order.status == OrderStatus.PENDING
