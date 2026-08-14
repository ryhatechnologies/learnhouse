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

from datetime import datetime

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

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

        payload = {
            "provider_event_id": "evt_1",
            "event_type": "payment_intent.succeeded",
            "order_uuid": "order_webhook_1",
        }
        first = await client.post(
            f"/api/v1/orgs/{org.id}/payments/webhook", json=payload
        )
        assert first.status_code == 200
        assert first.json()["status"] == "applied"

        second = await client.post(
            f"/api/v1/orgs/{org.id}/payments/webhook", json=payload
        )
        assert second.status_code == 200
        assert second.json()["status"] == "duplicate"

    async def test_webhook_for_unknown_order_is_404(self, client, org):
        response = await client.post(
            f"/api/v1/orgs/{org.id}/payments/webhook",
            json={
                "provider_event_id": "evt_missing",
                "event_type": "payment_intent.succeeded",
                "order_uuid": "no-such-order",
            },
        )
        assert response.status_code == 404
